"""Multi-Source Subscription Pool, Permanent Tombstone Ledger & Swipe Triage Deck (DESIGN_CARETAKER_ECOSYSTEM.md §2).

Invariants:
  - Raw discoveries stay separate. Verified subscriptions create one scoped library work per owner.
  - Multi-number auto-splitting: 1 post mentioning 8 numbers splits into 8 clean candidates with context notes.
  - Real-time 4-state reconciliation against live inventory: new | upgrade_available | owned_sufficient | tombstoned.
  - Auto-fulfillment: when a single visible source meets the requested edition, transitions to `fulfilled` and inherits `ingest_note`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Callable

from server.db.canonical import normalize_number, codes_equivalent
from server.db.number_alias import catalog_pairs, sibling, expand
from server.db.connection import DatabaseManager, utc_now_iso
from server.ingest import pool_sources, work_cards, work_index, work_records as works
from server.ingest.inventory import Edition, OwnedEdition, inventory_scope, library_aliases, remote_key, source_condition
from server.ingest.source_clues import add_clue, chosen_resource, clue_label, dedup_links, delivery_info, public_notes, send_to_tool
from server.media.cloud_guard import get_cloud_mount_scope
from server.scraper.quality import quality_score_of

_RADAR_CHANNELS = ("actor_radar", "western_radar")


def _wanted_rows(db, user_id, item_ids):
    if item_ids == []:
        return
    scope = "user_id=? AND decision='wanted'"
    args = [user_id]
    if item_ids is not None:
        scope += " AND id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(item_ids))
    # Bound this pass to existing IDs. Do not hold a read cursor across reservations.
    with db.user_db() as conn:
        last = conn.execute(f"SELECT max(id) FROM subscription_pool_items WHERE {scope}", args).fetchone()[0]
    cursor = 0
    while last and cursor < last:
        with db.user_db() as conn:
            rows = conn.execute(f"SELECT id,canonical_key,meta_json FROM subscription_pool_items WHERE {scope} "
                                "AND id>? AND id<=? ORDER BY id LIMIT 100", (*args, cursor, last)).fetchall()
        if not rows:
            break
        cursor = rows[-1]["id"]
        yield from rows


def dispatch_ready_wanted_items(ctx, user_id: int, *, item_ids: list[int] | None = None,
                                only_auto_download: bool = False, limit: int = 50,
                                provider: str = "") -> dict[str, Any]:
    """Reserve new wanted downloads through the ordinary selection transaction."""
    from collections import Counter
    from server.downloads import queue
    from server.ingest.work_cards import listing, link_matches_wait_target

    limit = max(1, min(500, int(limit)))
    explicit = provider.strip()
    if explicit and only_auto_download:
        raise ValueError("自动派发不支持手动覆盖目标云盘。")
    choices = ctx.downloads.choices(user_id)
    services = choices.get('services') or []
    if explicit and explicit not in {s['id'] for s in services}:
        raise ValueError("所选云盘服务不可用，请刷新后重试。")

    def already_queued(key):
        with ctx.db.user_db() as conn:
            return conn.execute(
                "SELECT 1 FROM download_tasks WHERE user_id=? AND work_key=? AND state!='cancelled' LIMIT 1",
                (user_id, queue.work_key(key)),
            ).fetchone() is not None

    dispatched = skipped = failed = examined = 0
    reasons = Counter()
    missing_protos = set()
    first_preview_note = ""
    has_more = False
    for row in _wanted_rows(ctx.db, user_id, item_ids):
        try:
            meta = json.loads(row['meta_json'] or '{}')
            if not isinstance(meta, dict):
                continue
        except (ValueError, TypeError):
            continue
        if only_auto_download and meta.get('auto_download') is not True:
            continue
        if dispatched >= limit:
            has_more = True
            break
        examined += 1
        try:
            if choices.get('restricted'):
                reasons['restricted'] += 1
            elif already_queued(row['canonical_key']):
                reasons['already_queued'] += 1
            else:
                links = listing(ctx.pool, user_id, '', '', 1, 0, '', reveal=row['id']).get('items') or []
                matching = [link for link in links if link.get('uri') and
                            link_matches_wait_target(link.get('marks') or [], meta.get('wait_target'))]
                reason = 'no_links' if not links else 'wait_target_unmet' if not matching else ''
                for link in matching:
                    proto = str(link.get('protocol') or '').lower()
                    route = (choices.get('routes') or {}).get(proto)
                    selected_provider = explicit or route
                    use_route = bool(route and not explicit)
                    if not selected_provider and not only_auto_download and len(services) == 1:
                        selected_provider = services[0]['id']
                        use_route = False
                    if not selected_provider:
                        missing_protos.add(proto)
                        reason = reason or 'no_route'
                        continue
                    pick = dict(item_id=row['id'], selected_uri=link['uri'], provider=selected_provider,
                                use_route=use_route)
                    preview = ctx.downloads.planning.preview(user_id, [pick]).get('items') or []
                    if preview and preview[0].get('existing'):
                        reason = 'already_queued'
                        break
                    if not preview or not preview[0].get('can_confirm'):
                        reason = 'preview_blocked'
                        if preview and not first_preview_note:
                            first_preview_note = preview[0].get('note') or ''
                        continue
                    try:
                        result = ctx.downloads.planning.select(user_id, plan_revision=preview[0]['revision'],
                                                               _wanted_auto=only_auto_download, **pick)
                    except ValueError:
                        if not already_queued(row['canonical_key']):
                            raise
                        reason = 'already_queued'
                        break
                    if result.get('created'):
                        dispatched += 1
                        reason = ''
                    else:
                        reason = 'already_queued'
                    break
                if reason:
                    reasons[reason] += 1
                else:
                    continue
            skipped += 1
        except (ValueError, LookupError, PermissionError, sqlite3.Error):
            failed += 1
        except Exception:
            # Never retry an uncertain submission.
            failed += 1
    message = '已检查想看资源和目标下载去向。'
    if not dispatched and reasons.get('no_route', 0) and reasons['no_route'] == max(reasons.values()):
        message = '尚未设置磁力/ED2K 默认去向云盘，请先选择目标云盘，或在下载中心设置默认去向。'
    return {'ok': True, 'dispatched': dispatched, 'skipped': skipped, 'failed': failed,
            'total_candidates': examined, 'has_more': has_more, 'skip_reasons': dict(reasons),
            'missing_route_protocols': sorted(missing_protos), 'preview_note': first_preview_note,
            'message': message}


def apply_radar_choice(conn, user_id: int, ck: str, state: str, now: str) -> None:
    """Run inside the radar transaction. A choice never dispatches to a downloader."""
    if state in ("ignored", "new"):
        conn.execute("DELETE FROM personal_updates WHERE user_id=? AND canonical_key=?", (user_id, ck))
    if state == "ignored":
        conn.execute(
            "INSERT OR IGNORE INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) "
            "VALUES(?,?,'user_ignored','radar',?)", (user_id, ck, now),
        )
        # Ignore is a work-level tombstone, shared with the existing '已忽略' list.
        conn.execute(
            "UPDATE subscription_pool_items SET decision='tombstoned', updated_at=? WHERE user_id=? "
            "AND canonical_key=? AND decision IN ('new','pending','wanted','upgrade_available','deferred')",
            (now, user_id, ck),
        )
    elif state in ("new", "wanted"):
        if state == "wanted":
            # An explicit wish can precede the channel's next import. Keep only
            # the title here. No guessed URLs, downloader hooks or new rule.
            conn.execute(
                "INSERT OR IGNORE INTO subscription_pool_items("
                "user_id,canonical_key,channel,decision,ingest_note,meta_json,created_at,updated_at) "
                "SELECT r.user_id,r.canonical_key,CASE WHEN json_extract(r.meta_json,'$.is_western') "
                "THEN 'western_radar' ELSE 'actor_radar' END,'wanted','',"
                "json_object('title',json_extract(r.meta_json,'$.title')),?,? FROM radar_items r "
                "WHERE r.user_id=? AND r.canonical_key=? AND r.state='wanted' "
                "AND NOT EXISTS(SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?) "
                "AND NOT EXISTS(SELECT 1 FROM subscription_pool_items "
                "WHERE user_id=? AND canonical_key=? AND channel IN (?,?)) LIMIT 1",
                (now, now, user_id, ck, user_id, ck, user_id, ck, *_RADAR_CHANNELS),
            )
        # A manual wish (including a specifically requested edition) has its own intent.
        conn.execute(
            "UPDATE subscription_pool_items SET decision=?, updated_at=? WHERE user_id=? AND canonical_key=? "
            "AND channel IN (?,?) AND (decision='wanted' OR "
            "(?='wanted' AND decision IN ('new','pending','upgrade_available')))",
            (state, now, user_id, ck, *_RADAR_CHANNELS, state),
        )


def radar_paused(conn, user_id: int) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND channel IN (?,?) AND decision='deferred'",
        (user_id, *_RADAR_CHANNELS),
    )}


_MULTI_NUM_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?<![A-Za-z0-9])FC2[-_\s]*(?:PPV[-_\s]*)?\d{5,8}(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])HEYZO[-_\s]*\d{3,5}(?!\d)", re.I),
    re.compile(r"(?<![A-Za-z0-9])\d{6}[-_]\d{2,3}(?!\d)"),
    re.compile(r"(?<![A-Za-z0-9])(?:\d{1,3}[A-Za-z]{2,7}|[A-Za-z]{2,6})[-_]\d{2,5}(?!\d)", re.I),
]

POOL_CHANNELS = ("actor_radar", "userscript_import", "rss_forum", "quality_upgrade", "manual_mcp")

BUILTIN_CHANNEL_META: dict[str, dict[str, Any]] = {
    "actor_radar": {
        "name": "演员追更雷达",
        "dispatch_mode": "manual_review",
        "poll_interval_minutes": 720,
    },
    "userscript_import": {
        "name": "油猴想看与片单导入",
        "dispatch_mode": "manual_review",
        "poll_interval_minutes": 0,
    },
    "rss_forum": {
        "name": "RSS 与论坛推荐流",
        "dispatch_mode": "manual_review",
        "poll_interval_minutes": 360,
    },
    "quality_upgrade": {
        "name": "洗版与破解升级源",
        "dispatch_mode": "manual_review",
        "poll_interval_minutes": 720,
    },
    "manual_mcp": {
        "name": "手动录入与 MCP 推送",
        "dispatch_mode": "manual_review",
        "poll_interval_minutes": 0,
    },
}

VALID_DISPATCH_MODES = ("manual_review", "auto_push")
_CUSTOM_CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{1,62}$")
_COMPILATION_RE = re.compile(
    r"(合集|总集|総集|精选|精選|ベスト|\bBEST\b|\bBOX\b|4時間|8時間|12時間|4小时|8小时|完全版|大全集|オムニバス|総集編)",
    re.I,
)

DEFAULT_AUTO_PUSH_FILTERS: dict[str, Any] = {
    "blocked_keywords": [],
    "skip_compilations": True,
    "max_per_run": 10,
    "require_links": False,
}


def normalize_channel_slug(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s in POOL_CHANNELS:
        return s
    # A feed title is private per owner. Even ASCII names must not become global custom channels.
    if s.startswith("rss:"):
        return pool_sources.RSS
    if _CUSTOM_CHANNEL_RE.match(s):
        return s
    return "manual_mcp"


def normalize_auto_push_filters(raw: Any) -> dict[str, Any]:
    out = {
        "blocked_keywords": list(DEFAULT_AUTO_PUSH_FILTERS["blocked_keywords"]),
        "skip_compilations": bool(DEFAULT_AUTO_PUSH_FILTERS["skip_compilations"]),
        "max_per_run": int(DEFAULT_AUTO_PUSH_FILTERS["max_per_run"]),
        "require_links": bool(DEFAULT_AUTO_PUSH_FILTERS["require_links"]),
    }
    if not isinstance(raw, dict):
        return out
    if "blocked_keywords" in raw and isinstance(raw["blocked_keywords"], list):
        out["blocked_keywords"] = [str(x).strip() for x in raw["blocked_keywords"] if str(x).strip()][:100]
    if "skip_compilations" in raw and raw["skip_compilations"] is not None:
        out["skip_compilations"] = bool(raw["skip_compilations"])
    if "max_per_run" in raw and raw["max_per_run"] is not None:
        out["max_per_run"] = max(1, min(200, int(raw["max_per_run"])))
    if "require_links" in raw and raw["require_links"] is not None:
        out["require_links"] = bool(raw["require_links"])
    return out


_NON_NUMBER_PREFIXES = frozenset({
    "LTX", "VFI", "FHD", "UHD", "HDR", "FPS", "AVC", "HEVC",
    "X264", "X265", "H264", "H265", "AAC", "FLAC", "DTS",
    "WEB", "RIP", "BD", "DVD", "RAW", "SUB", "CHS", "CHT",
    "MP4", "MKV", "WM", "SDR", "BIT",
})


def extract_all_numbers(text: str) -> list[str]:
    """Extract all distinct canonical movie numbers in text appearance order from a multi-movie post."""
    if not text:
        return []
    hits: list[tuple[int, str]] = []
    for pat in _MULTI_NUM_PATTERNS:
        for m in pat.finditer(text):
            ck = normalize_number(m.group(0))
            if ck and len(ck) >= 4:
                prefix = ck.split("-")[0].upper()
                if prefix in _NON_NUMBER_PREFIXES:
                    continue
                hits.append((m.start(), ck))
    hits.sort(key=lambda pair: pair[0])
    found: list[str] = []

    def equivalent(a, b):
        if codes_equivalent(a, b):
            return True
        # Three-digit distributor prefixes are only aliases when the
        # unprefixed spelling is also present in this very title.
        return (bool(re.match(r"^\d{3}[A-Z]", a)) and codes_equivalent(a[3:], b) or
                bool(re.match(r"^\d{3}[A-Z]", b)) and codes_equivalent(a, b[3:]))

    def preference(value):
        prefix, _, digits = value.partition("-")
        return (prefix.isalpha(), len(digits) >= 3, len(digits) == 3)

    for _, ck in hits:
        index = next((i for i, old in enumerate(found) if equivalent(old, ck)), None)
        if index is None:
            found.append(ck)
        elif preference(ck) > preference(found[index]):
            found[index] = ck
    return found


class SubscriptionPoolService:
    def __init__(
        self,
        db: DatabaseManager,
        *,
        event_emitter: Any | None = None,
        sniffer: Any | None = None,
    ) -> None:
        self.db = db
        self.event_emitter = event_emitter
        self.sniffer = sniffer
        self.reviews = None
        self._seed_builtin_channels()

    def interrupt_deliveries(self) -> None:
        with self.db.user_db() as conn:
            from server.downloads.queue import update as record_change

            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute("SELECT * FROM download_tasks WHERE state='sending'").fetchall():
                record_change(conn, dict(row), "interrupted", state="needs_review")
            conn.execute("UPDATE pool_deliveries SET state='unknown',updated_at=? WHERE state='sending'",
                         (utc_now_iso(),))

    def retry_delivery(self, user_id: int, item_id: int, runner):
        self.reconcile_fulfilled(user_id=user_id)
        return send_to_tool(self.db, user_id, item_id, runner, retry=True)

    def _seed_builtin_channels(self) -> None:
        now = utc_now_iso()
        default_filters = json.dumps(DEFAULT_AUTO_PUSH_FILTERS, ensure_ascii=False)
        with self.db.user_db() as uconn:
            for ch, meta in BUILTIN_CHANNEL_META.items():
                uconn.execute(
                    "INSERT OR IGNORE INTO pool_channels("
                    "channel, name, enabled, dispatch_mode, poll_interval_minutes, auto_push_filters_json, updated_at"
                    ") VALUES(?, ?, 1, ?, ?, ?, ?)",
                    (ch, meta["name"], meta["dispatch_mode"], int(meta["poll_interval_minutes"]), default_filters, now),
                )

    def get_channel_config(self, channel: str, *, auto_create: bool = True) -> dict[str, Any]:
        slug = normalize_channel_slug(channel)
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM pool_channels WHERE channel = ?", (slug,)).fetchone()
            if not row and auto_create:
                now = utc_now_iso()
                meta = BUILTIN_CHANNEL_META.get(slug) or {
                    "name": slug,
                    "dispatch_mode": "manual_review",
                    "poll_interval_minutes": 360,
                }
                uconn.execute(
                    "INSERT OR IGNORE INTO pool_channels("
                    "channel, name, enabled, dispatch_mode, poll_interval_minutes, auto_push_filters_json, updated_at"
                    ") VALUES(?, ?, 1, ?, ?, ?, ?)",
                    (
                        slug,
                        meta["name"],
                        meta["dispatch_mode"],
                        int(meta["poll_interval_minutes"]),
                        json.dumps(DEFAULT_AUTO_PUSH_FILTERS, ensure_ascii=False),
                        now,
                    ),
                )
                row = uconn.execute("SELECT * FROM pool_channels WHERE channel = ?", (slug,)).fetchone()
        if not row:
            return {
                "channel": slug,
                "name": slug,
                "is_builtin": slug in POOL_CHANNELS,
                "enabled": True,
                "dispatch_mode": "manual_review",
                "poll_interval_minutes": 360,
                "auto_push_filters": dict(DEFAULT_AUTO_PUSH_FILTERS),
                "updated_at": "",
            }
        return {
            "channel": str(row["channel"]),
            "name": str(row["name"] or row["channel"]),
            "is_builtin": str(row["channel"]) in POOL_CHANNELS,
            "enabled": bool(row["enabled"]),
            "dispatch_mode": str(row["dispatch_mode"] or "manual_review"),
            "poll_interval_minutes": int(row["poll_interval_minutes"] or 0),
            "auto_push_filters": normalize_auto_push_filters(json.loads(row["auto_push_filters_json"] or "{}")),
            "updated_at": str(row["updated_at"] or ""),
        }

    def list_channels(self, *, user_id: int = 1) -> dict[str, Any]:
        self.reconcile_fulfilled(user_id=user_id)
        with self.db.user_db() as uconn:
            rows = uconn.execute("SELECT * FROM pool_channels ORDER BY channel ASC").fetchall()
            existing_slugs = {str(r["channel"]) for r in rows}
            item_channels = [
                str(r[0])
                for r in uconn.execute(
                    "SELECT DISTINCT channel FROM subscription_pool_items WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            ]
        missing_builtins = any(ch not in existing_slugs for ch in POOL_CHANNELS)
        missing_custom = [
            slug for ch in item_channels
            if (slug := normalize_channel_slug(ch)) not in existing_slugs and slug not in POOL_CHANNELS
        ]
        if missing_builtins:
            self._seed_builtin_channels()
        if missing_builtins or missing_custom:
            with self.db.user_db() as uconn:
                for slug in dict.fromkeys(missing_custom):
                    uconn.execute(
                        "INSERT OR IGNORE INTO pool_channels("
                        "channel, name, enabled, dispatch_mode, poll_interval_minutes, auto_push_filters_json, updated_at"
                        ") VALUES(?, ?, 1, 'manual_review', 360, ?, ?)",
                        (slug, slug, json.dumps(DEFAULT_AUTO_PUSH_FILTERS, ensure_ascii=False), utc_now_iso()),
                    )
                rows = uconn.execute("SELECT * FROM pool_channels ORDER BY channel ASC").fetchall()
        # Account and source projection can invoke a local, read-only adapter.
        # Release the seed transaction before entering its installation lock.
        with work_cards.indexed_read(self, user_id) as (_, view):
            counts_by_ch = view.per_channel
            older = view.archive
        order_idx = {ch: i for i, ch in enumerate(POOL_CHANNELS)}
        channels = []
        for r in rows:
            slug = str(r["channel"])
            c_map = counts_by_ch.get(slug, {})
            if slug.startswith("rss:") and not c_map:
                continue
            channels.append({
                "channel": slug,
                "name": str(r["name"] or slug),
                "is_builtin": slug in POOL_CHANNELS,
                "enabled": bool(r["enabled"]),
                "dispatch_mode": str(r["dispatch_mode"] or "manual_review"),
                "poll_interval_minutes": int(r["poll_interval_minutes"] or 0),
                "auto_push_filters": normalize_auto_push_filters(json.loads(r["auto_push_filters_json"] or "{}")),
                "counts": c_map,
                "pending_count": sum(int(c_map.get(state, 0)) for state in ("new", "pending", "upgrade_available")),
                "wanted_count": int(c_map.get("wanted", 0)),
                "updated_at": str(r["updated_at"] or ""),
            })
        if older.uncertain:
            c_map = counts_by_ch.get(pool_sources.BATCH, {})
            channels.append({
                "channel": pool_sources.BATCH, "name": "历史批量", "is_builtin": True, "read_only": True,
                "enabled": True, "dispatch_mode": "manual_review", "poll_interval_minutes": 0,
                "auto_push_filters": {}, "counts": c_map,
                "pending_count": sum(c_map.get(s, 0) for s in ("new", "pending", "upgrade_available")),
                "wanted_count": c_map.get("wanted", 0), "updated_at": "",
            })
        channels.sort(key=lambda x: (0 if x["is_builtin"] else 1, order_idx.get(x["channel"], 999), x["channel"]))
        return {"ok": True, "channels": channels, "total": len(channels), "counts": view.summary()}

    def update_channel_config(self, channel: str, patch: dict[str, Any]) -> dict[str, Any]:
        raw = (channel or "").strip().lower()
        if not raw or (raw not in POOL_CHANNELS and not _CUSTOM_CHANNEL_RE.match(raw)):
            raise ValueError(f"非法订阅池标识：{channel!r}（仅允许小写字母、数字、冒号、连字符与下划线）")
        cur = self.get_channel_config(raw, auto_create=True)
        name = str(patch["name"]).strip()[:80] if patch.get("name") is not None else cur["name"]
        enabled = bool(patch["enabled"]) if patch.get("enabled") is not None else cur["enabled"]
        dispatch_mode = str(patch["dispatch_mode"]).strip().lower() if patch.get("dispatch_mode") is not None else cur["dispatch_mode"]
        if dispatch_mode not in VALID_DISPATCH_MODES:
            raise ValueError(f"dispatch_mode 仅支持 {', '.join(VALID_DISPATCH_MODES)}")
        poll_iv = (
            max(0, min(10080, int(patch["poll_interval_minutes"])))
            if patch.get("poll_interval_minutes") is not None
            else cur["poll_interval_minutes"]
        )
        filters = cur["auto_push_filters"]
        if patch.get("auto_push_filters") is not None:
            merged_f = {**filters, **(patch["auto_push_filters"] if isinstance(patch["auto_push_filters"], dict) else {})}
            filters = normalize_auto_push_filters(merged_f)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO pool_channels("
                "channel, name, enabled, dispatch_mode, poll_interval_minutes, auto_push_filters_json, updated_at"
                ") VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(channel) DO UPDATE SET name=excluded.name, enabled=excluded.enabled, "
                "dispatch_mode=excluded.dispatch_mode, poll_interval_minutes=excluded.poll_interval_minutes, "
                "auto_push_filters_json=excluded.auto_push_filters_json, updated_at=excluded.updated_at",
                (
                    raw,
                    name or raw,
                    1 if enabled else 0,
                    dispatch_mode,
                    poll_iv,
                    json.dumps(filters, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_channel_config(raw, auto_create=False)

    def _inventory_snapshot(self, user_id: int, keys: set[str]) -> dict[str, dict[str, Any]]:
        """Read only candidate keys. Rank all owned versions, including temporarily offline ones."""
        snap: dict[str, dict[str, Any]] = {}
        if not keys:
            return snap
        visible, scope = source_condition(inventory_scope(self.db, user_id))
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)
        # Resolve aliases once per catalog item, never by title alone. Normal
        # number-only lists retain the indexed lookup without scanning the library.
        aliases: dict[str, set[str]] = {}
        with self.db.catalog_db() as conn:
            for incoming, stored in catalog_pairs(conn, keys).items():
                aliases.setdefault(stored, set()).add(incoming)
            if any(remote_key(key) for key in keys):
                for row in conn.execute(
                    "SELECT canonical_key,external_ids_json,episode_no,studio,release_date,title,content_type "
                    "FROM catalog_items WHERE external_ids_json!='{}' OR content_type IN ('western','western_av','western_scene')"
                ):
                    matches = keys & library_aliases(row)
                    if matches:
                        aliases.setdefault(row["canonical_key"], set()).update(matches)
            for row in conn.execute(
                "SELECT ci.canonical_key, ci.title, ci.number, cs.version_tags_json, cs.file_size, cs.has_external_sub, cs.is_online,"
                "cs.item_id,cs.id AS source_id,cs.provider,cs.library_key,cs.file_path,cs.is_strm,cs.video_width,cs.created_at,"
                "cs.video_height,l.provider AS library_kind,CASE WHEN json_valid(cs.media_info_json) THEN "
                "json_extract(cs.media_info_json,'$.zh_subtitle') END AS zh_subtitle "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
                "LEFT JOIN libraries l ON l.library_key=cs.library_key "
                f"WHERE ci.canonical_key IN (SELECT value FROM json_each(?)) AND {visible} "
                "AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups gr ON gr.id=gm.group_id "
                "WHERE gm.item_id=ci.id AND gr.visibility_mode='private')",
                (json.dumps(sorted(keys.union(aliases))), *scope),
            ):
                key = row["canonical_key"]
                tags = json.loads(row["version_tags_json"] or "[]")
                sub = row["zh_subtitle"] == 1
                if row["zh_subtitle"] == 0:
                    tags = [t for t in tags if str(t).upper() not in ("中字", "SUB", "CHS", "CHT")]
                elif sub and "中字" not in tags:
                    tags.append("中字")
                score, label = quality_score_of(tags, int(row["file_size"] or 0), sub)
                evidence = OwnedEdition.from_source(row, Edition.from_tags(tags, sub), score, cloud_keys, cloud_roots)
                for ck in ({key} | aliases.get(key, set())) & keys:
                    entry = snap.setdefault(ck, {"stored_key": key, "item_id": row["item_id"], "score": -1, "editions": [], "is_online": False,
                                                  "title": row["title"], "number": row["number"]})
                    if row["created_at"] and (not entry.get("available_at") or row["created_at"] < entry["available_at"]):
                        entry["available_at"] = row["created_at"]
                    entry["editions"].append(evidence)
                    entry.setdefault("marks", set()).update(t for t in tags if isinstance(t, str))
                    entry["is_online"] |= evidence.online
                    if score > entry["score"]:
                        entry.update(score=score, label=label)
        return snap

    @staticmethod
    def _availability(owned: dict[str, Any] | None, payload: dict[str, Any]) -> dict:
        target = Edition.from_tags(payload.get("version_tags") or [])
        advanced = payload.get("wait_target")
        editions = (owned or {}).get("editions", [])
        matches = [source for source in editions if source.matches(target, advanced)]
        best = max(matches, key=lambda s: (s.online, s.local, s.score, -s.source_id), default=None)
        return {
            "owned": bool(owned), "is_online": bool(owned and owned["is_online"]),
            "target_met": bool(matches), "target_online": bool(best and best.online),
            "has_local": any(s.local for s in editions),
            "cloud_only": bool(editions) and all(s.remote for s in editions),
            "local_online": any(s.local and s.online for s in editions),
            "matched_item_id": best.item_id if best else None,
            "matched_source_id": best.source_id if best else None,
            "wait_target": advanced,
        }

    def set_target(self, item_id: int, target: dict | None, *, user_id: int, auto_download: bool | None = None) -> dict:
        """Private opt-in criteria. Updating a wish never hands it to a downloader."""
        if target and not any(target.values()):
            target = None
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT * FROM subscription_pool_items WHERE id=? AND user_id=?", (item_id, user_id),
            ).fetchone()
        if not row or row["decision"] in ("tombstoned", "deferred"):
            raise ValueError("这条内容当前不可设置等待条件，请刷新后重试。")
        ck = row["canonical_key"]
        prior = self.reviews.ctx.plugins.review_history(user_id, [ck]) if self.reviews else {}
        meta = json.loads(row["meta_json"] or "{}")
        if auto_download is not None:
            meta["auto_download"] = auto_download
        if target:
            meta["wait_target"] = target
        else:
            meta.pop("wait_target", None)
        owned = self._inventory_snapshot(user_id, {ck}).get(ck)
        evidence = self._availability(owned, meta)
        now = utc_now_iso()
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            work_index.guard_history(conn, user_id, ck, prior)
            changed = conn.execute(
                "UPDATE subscription_pool_items SET decision='wanted',meta_json=?,updated_at=? "
                "WHERE id=? AND user_id=? AND decision=? AND meta_json=? "
                "AND NOT EXISTS(SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?)",
                (json.dumps(meta, ensure_ascii=False), now, item_id, user_id, row["decision"], row["meta_json"], user_id, ck),
            ).rowcount
            if not changed:
                raise ValueError("这条内容已经变化，请刷新后重试。")
            work_index.record(conn, user_id, ck, item_id, "wanted", now)
            conn.execute("DELETE FROM personal_updates WHERE user_id=? AND pool_item_id=?", (user_id, item_id))
            if row["channel"] in _RADAR_CHANNELS:
                conn.execute("UPDATE radar_items SET state='wanted',updated_at=? WHERE user_id=? AND canonical_key=? "
                             "AND state NOT IN ('ignored','folded_compilation')", (now, user_id, ck))
        if owned and evidence["target_met"]:
            self._reconcile(user_id, {ck: owned}, announce=False)
        return {"state": "fulfilled" if evidence["target_met"] else "wanted", **evidence}

    def _classify_vs_inventory(
        self,
        canonical_key: str,
        incoming_tags: list[str],
        incoming_size: int,
        inv: dict[str, dict[str, Any]],
        tombstones: set[str],
    ) -> tuple[str, dict[str, Any]]:
        if canonical_key in tombstones:
            return "tombstoned", {}
        owned = inv.get(canonical_key)
        if not owned:
            return "new", {}
        inc_score, inc_label = quality_score_of(incoming_tags, incoming_size)
        if inc_score > owned["score"] + 50:
            return "upgrade_available", {
                "current_label": owned["label"],
                "current_score": owned["score"],
                "incoming_label": inc_label,
                "incoming_score": inc_score,
            }
        return "owned_sufficient", {"current_label": owned["label"]}

    def ingest_items(
        self,
        entries: list[dict[str, Any]],
        *,
        source_channel: str = "manual_mcp",
        blocked_keywords: list[str] | None = None,
        user_id: int = 1,
        clue_origin: str = "",
        from_plugin: bool = False,
        subscribed: bool | None = None,
        historical: bool = False,
        review_only: bool = False,
        radar_guard: Callable[[sqlite3.Connection], bool] | None = None,
        origin_label: str = "",
        index_links: bool = False,
    ) -> dict[str, Any]:
        """Ingest one or many candidates with multi-number splitting, per-channel filters, tombstone & auto_push."""
        channel = normalize_channel_slug(source_channel)
        if channel == "userscript_import":
            clue_origin = "companion"
        ch_cfg = self.get_channel_config(channel, auto_create=True)
        if not ch_cfg["enabled"]:
            return {
                "ok": True,
                "source_channel": channel,
                "dispatch_mode": ch_cfg["dispatch_mode"],
                "skipped_channel_disabled": True,
                "inserted_new": 0,
                "upgrade_available": 0,
                "auto_pushed": 0,
                "auto_pushed_keys": [],
                "skipped_owned": 0,
                "skipped_tombstone": 0,
                "skipped_tombstoned": 0,
                "skipped_deferred": 0,
                "already_wanted": 0,
                "merged_links": 0,
                "skipped_filtered": 0,
                "marked_wanted": 0,
                "filtered_items": 0,
                "results": [],
            }

        filters = ch_cfg["auto_push_filters"]
        dispatch_mode = ch_cfg["dispatch_mode"]
        ch_blocks = [str(b).strip().lower() for b in (filters.get("blocked_keywords") or []) if str(b).strip()]
        call_blocks = [b.strip().lower() for b in (blocked_keywords or []) if b.strip()]
        blocks = list(dict.fromkeys(ch_blocks + call_blocks))
        skip_compilations = bool(filters.get("skip_compilations", True))
        max_per_run = max(1, int(filters.get("max_per_run") or 10))
        require_links = bool(filters.get("require_links", False))

        if subscribed is None:
            subscribed = channel == pool_sources.RSS or channel in _RADAR_CHANNELS
        origin = works.text(origin_label, 80) or works.label(channel, source_channel)
        candidates = [(entry, *works.split_entry(entry)) for entry in entries if isinstance(entry, dict)]
        personal_added = 0
        unresolved = 0
        keys = {ck for _, numbers, _ in candidates for ck in numbers}
        inv = self._inventory_snapshot(user_id, keys)
        spelling = {k: v["stored_key"] for k, v in inv.items() if sibling(k) == v["stored_key"]}
        keys = expand(keys)
        # Read external history before taking the writer lock; no callbacks during the transaction.
        prior = self.reviews.ctx.plugins.review_history(user_id, keys) if self.reviews else {}
        for original, stored in spelling.items():
            inv.setdefault(stored, inv[original])
        with self.db.catalog_db() as catalog:
            existing = {r[0] for r in catalog.execute(
                "SELECT canonical_key FROM catalog_items WHERE canonical_key IN (SELECT value FROM json_each(?))",
                (works.dumps(sorted(keys)),))}
        inserted = 0
        upgrades = 0
        auto_pushed = 0
        auto_pushed_events: list[dict[str, Any]] = []
        skipped_owned = 0
        skipped_tombstone = 0
        skipped_filtered = 0
        results: list[dict[str, Any]] = []
        now = utc_now_iso()

        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            if radar_guard is not None and not radar_guard(uconn):
                return {"ok": False, "skipped_unfollowed": True, "inserted_new": 0, "auto_pushed": 0}
            tombstones = {r[0] for r in uconn.execute(
                "SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (user_id,)
            )}
            paused = radar_paused(uconn, user_id) if channel in _RADAR_CHANNELS else set()
            legacy = pool_sources.archive(uconn, user_id).keys if channel == pool_sources.RSS else {}
            sniffed_cks = {r[0] for r in uconn.execute(
                "SELECT DISTINCT canonical_key FROM sniff_scoped WHERE user_id=?", (user_id,)
            )} if require_links else set()
            account = works.account(uconn, user_id)
            can_archive = works.can_archive(account)
            explicitly_chosen = {row[0] for row in uconn.execute(
                "SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND "
                "decision IN ('wanted','deferred','tombstoned','fulfilled') UNION "
                "SELECT canonical_key FROM work_decisions WHERE user_id=?", (user_id, user_id),
            )}
            protected = work_index.prior_stages(uconn, user_id, keys, prior)
            tombstones = expand(tombstones)
            paused = expand(paused)
            guarded_spellings = expand(explicitly_chosen | set(protected))
            for entry, numbers, mixed in candidates:
                title = str(entry.get("title") or "").strip()
                body = str(entry.get("body") or "").strip()
                note_txt = str(entry.get("ingest_note") or "").strip() or body
                combined_txt = f"{title} {body} {note_txt}"
                combined_low = combined_txt.lower()
                # Title + body joint keyword blocklist (channel + call-level)
                if any(b in combined_low for b in blocks):
                    skipped_filtered += 1
                    results.extend({"canonical_key": ck, "status": "filtered", "outcome": "skipped_filtered"} for ck in numbers)
                    continue

                if mixed or (subscribed and not all(works.valid_key(k) for k in numbers)):
                    if not account or works.issue(uconn, user_id, channel, entry, "identity", now, origin=origin):
                        unresolved += 1
                if mixed:
                    # Split reliable IDs, never attach a post-wide plot, link or cover to each work.
                    shared_note = works.text(entry.get("ingest_note"), 360) if len(numbers) > 1 else ""
                    note_txt = "同帖备注（未指明具体作品） · " + shared_note if shared_note else ""
                    entry = {}
                    title = combined_txt = ""
                inc_tags = [v for v in entry.get("version_tags", []) or [] if isinstance(v, str)][:32]
                try:
                    inc_size = max(0, int(entry.get("file_size") or 0))
                except (TypeError, ValueError, OverflowError):
                    inc_size = 0
                candidates_links = entry.get("links")
                entry_links = works.checked_links(candidates_links, numbers[0]) if len(numbers) == 1 else []
                has_inline_links = bool(entry_links)
                is_compilation = bool(_COMPILATION_RE.search(combined_txt))
                meta_extra = {
                    "poster_url": str(entry.get("poster_url") or ""),
                    "score": works.rating(entry.get("score")),
                    "version_tags": inc_tags,
                    "file_size": inc_size,
                    "links": entry_links,
                }

                if from_plugin:
                    meta_extra["picked_by_plugin"] = True
                if channel in (pool_sources.MANUAL, pool_sources.RSS):
                    meta_extra["pool_origin"] = channel
                    if channel == pool_sources.RSS and (source_channel or "").lower().startswith("rss:"):
                        meta_extra["feed_name"] = pool_sources.feed_label(source_channel)
                if clue_origin:
                    meta_extra.update(origins=[clue_label(clue_origin)],
                                      clue_notes=[note_txt[:400]] if note_txt else [],
                                      creator_clue=clue_origin in ("creator", "drama"), links=dedup_links(entry_links)[:48])
                    if clue_origin == "drama":
                        meta_extra["drama_clue"] = True
                for original in numbers:
                    ck = spelling.get(original, original)
                    # Keep a multi-work post or a conflicting supplied identity out of the archive.
                    if ck != original and (mixed or set(extract_all_numbers(title)) - {ck, original}
                                           or (entry.get("canonical_key") and
                            normalize_number(str(entry["canonical_key"])) not in (original, ck))):
                        unresolved += 1
                        results.append({"canonical_key": original, "status": "needs_review"})
                        continue
                    verified = works.valid_key(ck)
                    info = works.normalized_fields(entry, ck) if verified else {}
                    if verified:
                        meta_extra.update({k: v for k, v in info.items() if k not in ("title", "cover")})
                        meta_extra["poster_url"] = info.get("cover", "")
                    trusted = entry_links
                    if subscribed and not verified and not remote_key(ck):
                        continue
                    explicit = not from_plugin and channel in (pool_sources.MANUAL, "userscript_import") and (
                        entry.get("state") == "wanted")
                    if (subscribed or explicit) and account and not can_archive:
                        if works.issue(uconn, user_id, channel, entry, "permission", now, origin=origin):
                            unresolved += 1
                    if verified and account:
                        if ck in protected and ck not in explicitly_chosen:
                            work_index.remember_history(uconn, user_id, ck, prior.get(ck, ()), now)
                        works.note_origin(uconn, user_id, ck, channel, origin, note_txt,
                                          entry.get("reason") or entry.get("match_reason"), trusted, now)
                        if (subscribed or explicit) and can_archive and ck not in tombstones:
                            personal_added += works.remember(uconn, user_id, ck, info, origin, now,
                                                             historical=historical, reused=ck in existing)
                    inv_state, cmp_info = self._classify_vs_inventory(ck, inc_tags, inc_size, inv, tombstones)
                    if inv_state == "tombstoned":
                        skipped_tombstone += 1
                        results.append({"canonical_key": ck, "status": "tombstoned", "outcome": "skipped_tombstoned"})
                        continue
                    # Store only links with a single verified identity, under the same transaction.
                    # A rejected page must leave neither orphans nor a detached, dispatchable resource.
                    if index_links and trusted and self.sniffer is not None:
                        self.sniffer.ingest_links_for_item(
                            ck, trusted, source_plugin=source_channel, user_id=user_id, connection=uconn,
                        )
                    receipt = add_clue(uconn, user_id, ck, clue_origin, entry_links, note_txt[:400], now,
                                       can_add=entry.get("state") == "wanted" and inv_state != "owned_sufficient")
                    if receipt and inv_state != "owned_sufficient":
                        skipped_filtered += 1
                        state = receipt["status"]
                        receipt["outcome"] = ("skipped_tombstoned" if state == "tombstoned" else
                                              "skipped_deferred" if state == "deferred" else
                                              "marked_wanted" if receipt.get("marked_wanted") else
                                              "merged_links" if state == "wanted" and receipt.get("links_added") else
                                              "already_wanted" if state == "wanted" else "skipped_filtered")
                        results.append(receipt)
                        continue
                    if inv_state == "owned_sufficient":
                        skipped_owned += 1
                        results.append({"canonical_key": ck, "status": "owned_sufficient", "outcome": "skipped_owned"})
                        continue

                    if ck in paused:
                        skipped_filtered += 1
                        results.append({"canonical_key": ck, "status": "deferred", "outcome": "skipped_deferred"})
                        continue
                    # A poll after upgrading AVera must not re-import or re-dispatch
                    # a known feed record as a new request under a second item id.
                    storage = channel
                    find = ("SELECT decision, meta_json, ingest_note FROM subscription_pool_items "
                            "WHERE user_id=? AND canonical_key=? AND channel=?")
                    previous = uconn.execute(find, (user_id, ck, storage)).fetchone()
                    is_legacy = previous is None and ck in legacy
                    if is_legacy:
                        storage = pool_sources.MANUAL
                        previous = uconn.execute(find, (user_id, ck, storage)).fetchone()
                    # A periodic refresh is not another user decision. Keep the chosen
                    # edition, even when a subsequent post omits the version tags.
                    if previous and previous["decision"] in ("wanted", "deferred", "tombstoned", "cancelled"):
                        if previous["decision"] == "wanted" and trusted:
                            old_meta = json.loads(previous["meta_json"] or "{}")
                            merged_links = dedup_links([*(old_meta.get("links") or []), *trusted])[:96]
                            if merged_links != (old_meta.get("links") or []):
                                old_meta["links"] = merged_links
                                uconn.execute(
                                    "UPDATE subscription_pool_items SET meta_json=?, updated_at=? "
                                    "WHERE user_id=? AND canonical_key=? AND channel=?",
                                    (json.dumps(old_meta, ensure_ascii=False), now, user_id, ck, storage),
                                )
                            else:
                                uconn.execute(
                                    "UPDATE subscription_pool_items SET updated_at=? WHERE user_id=? AND canonical_key=? AND channel=?",
                                    (now, user_id, ck, storage),
                                )
                        skipped_filtered += 1
                        outcome = {"wanted": "already_wanted", "deferred": "skipped_deferred",
                                   "tombstoned": "skipped_tombstoned"}.get(previous["decision"], "skipped_filtered")
                        results.append({"canonical_key": ck, "status": previous["decision"], "outcome": outcome})
                        continue
                    if previous and previous["decision"] == "fulfilled":
                        old = json.loads(previous["meta_json"] or "{}")
                        if old.get("wait_target") or inv_state != "upgrade_available" or set(old.get("version_tags") or []) == set(inc_tags):
                            skipped_filtered += 1
                            results.append({"canonical_key": ck, "status": "fulfilled"})
                            continue
                    pool_state = "upgrade_available" if inv_state == "upgrade_available" else str(entry.get("state") or "new")
                    if ck in protected and ck not in explicitly_chosen:
                        pool_state = "new"
                    if pool_state not in ("pending", "new", "upgrade_available") and not (
                            pool_state == "wanted" and (explicit or channel in _RADAR_CHANNELS and not from_plugin)):
                        pool_state = "new"  # A feed cannot make a choice or certify local delivery.
                    if pool_state == "upgrade_available":
                        upgrades += 1
                    elif previous is None:
                        inserted += 1

                    # Per-channel auto_push evaluation with safety filters
                    auto_push_reason = ""
                    promoted_auto = False
                    if (not review_only and ck == original and ck not in guarded_spellings
                            and sibling(ck) not in existing and not is_legacy and not mixed and not historical
                            and ck not in explicitly_chosen and ck not in protected
                            and dispatch_mode == "auto_push" and pool_state in ("new", "upgrade_available")):
                        if skip_compilations and is_compilation:
                            auto_push_reason = "filtered_compilation"
                        elif require_links and not (has_inline_links or ck in sniffed_cks):
                            auto_push_reason = "missing_required_links"
                        elif auto_pushed >= max_per_run:
                            auto_push_reason = "max_per_run_reached"
                        else:
                            pool_state = "wanted"
                            promoted_auto = True
                            auto_pushed += 1
                            auto_pushed_events.append({
                                "canonical_key": ck,
                                "channel": channel,
                                "auto_push": True,
                                "title": title or ck,
                                "ingest_note": note_txt[:400],
                                "links": entry_links,
                            })

                    payload = {**meta_extra, "title": title or ck, "compare": cmp_info}
                    # Preserve the owner's original web lead from a followed creator.
                    # It cannot be dispatched, indexed as a file, or exposed by card listing.
                    hints = []
                    if (channel in _RADAR_CHANNELS and origin_label and entry.get("creator_result") is True
                            and ck.startswith("CR-") and not mixed and isinstance(candidates_links, list)):
                        hints = works.creator_pages(candidates_links)
                        payload["links"] = dedup_links([*entry_links, *hints])[:96]
                    payload.pop("wait_target", None)  # An incoming feed cannot choose a personal target.
                    if previous:
                        old = json.loads(previous["meta_json"] or "{}")
                        # Do not manufacture one edition from two releases, nor
                        # erase a hand-kept cue on repeated discovery.
                        if not inc_tags and not inc_size:
                            payload.update(version_tags=old.get("version_tags", []), file_size=old.get("file_size", 0))
                        if not title:
                            payload["title"] = old.get("title") or ck
                        payload["poster_url"] = payload["poster_url"] or old.get("poster_url", "")
                        payload["links"] = dedup_links([*old.get("links", []), *entry_links, *hints])[:96]
                        if channel in ("western_radar", "actor_radar"):
                            note_txt = previous["ingest_note"] or note_txt
                        payload = {**old, **payload}
                        if previous["decision"] == pool_state and old == payload and (
                            not note_txt or note_txt == previous["ingest_note"]
                        ):
                            results.append({"canonical_key": ck, "status": pool_state,
                                            "outcome": "already_wanted" if pool_state == "wanted" else "unchanged"})
                            continue
                    uconn.execute(
                        "INSERT INTO subscription_pool_items("
                        "user_id, canonical_key, channel, decision, ingest_note, meta_json, created_at, updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(user_id, canonical_key, channel) DO UPDATE SET "
                        "decision=excluded.decision, "
                        "ingest_note=CASE WHEN excluded.ingest_note != '' THEN excluded.ingest_note ELSE subscription_pool_items.ingest_note END, "
                        "meta_json=excluded.meta_json, updated_at=excluded.updated_at",
                        (
                            user_id,
                            ck,
                            storage,
                            pool_state,
                            note_txt[:400],
                            json.dumps(payload, ensure_ascii=False),
                            now,
                            now,
                        ),
                    )
                    item_res: dict[str, Any] = {"canonical_key": ck, "status": pool_state, "compare": cmp_info,
                                                "outcome": "upgrade_available" if pool_state == "upgrade_available" else
                                                "inserted_new" if previous is None else "marked_wanted" if pool_state == "wanted" else "skipped_filtered"}
                    if promoted_auto:
                        item_res["auto_pushed"] = True
                    elif auto_push_reason:
                        item_res["auto_push_skipped"] = auto_push_reason
                    results.append(item_res)

        # Emit on_wanted lifecycle event AFTER commit so downstream plugins (e.g. 115 offline) see persisted state!
        if auto_pushed_events and callable(self.event_emitter):
            for ev in auto_pushed_events:
                try:
                    self.event_emitter("on_wanted", ev)
                except Exception:
                    pass

        messages = {"inserted_new": "已入池", "already_wanted": "已在想看中", "marked_wanted": "已设为想看",
                    "merged_links": "已合并线索", "upgrade_available": "可洗版", "skipped_owned": "库内已有片源",
                    "skipped_tombstoned": "已忽略", "skipped_deferred": "已暂缓", "skipped_filtered": "已过滤",
                    "unchanged": "已有记录，未更改", "needs_review": "需要核对"}
        for result in results:
            result.setdefault("outcome", "needs_review" if result.get("status") == "needs_review" else "skipped_filtered")
            result.setdefault("number", result.get("canonical_key", ""))
            result.setdefault("message", messages[result["outcome"]])
            if result["outcome"] == "inserted_new" and result.get("status") == "wanted":
                result["message"] = "已加入想看"
        return {
            "ok": True,
            "source_channel": channel,
            "dispatch_mode": dispatch_mode,
            "inserted_new": inserted,
            "personal_added": personal_added,
            "unresolved": unresolved,
            "upgrade_available": upgrades,
            "auto_pushed": auto_pushed,
            "auto_pushed_keys": [e["canonical_key"] for e in auto_pushed_events],
            "skipped_owned": skipped_owned,
            "skipped_tombstone": skipped_tombstone,
            "skipped_tombstoned": sum(r["outcome"] == "skipped_tombstoned" for r in results),
            "skipped_deferred": sum(r["outcome"] == "skipped_deferred" for r in results),
            "already_wanted": sum(r["outcome"] == "already_wanted" for r in results),
            "merged_links": sum(r["outcome"] == "merged_links" for r in results),
            "marked_wanted": sum(r["outcome"] == "marked_wanted" for r in results),
            "filtered_items": sum(r["outcome"] == "skipped_filtered" for r in results),
            "skipped_filtered": skipped_filtered,
            "results": results,
        }

    def list_pool(
        self,
        *,
        source_channel: str = "",
        state: str = "",
        limit: int = 80,
        user_id: int = 1,
        offset: int = 0,
        search: str = "",
        actor_id: int = 0,
        gap=None, discovered_after="", release_window="",
    ) -> dict[str, Any]:
        self.reconcile_fulfilled(user_id=user_id)
        return work_cards.listing(
            self, user_id, source_channel, state, limit, max(0, offset), search, actor_id=max(0, int(actor_id or 0)),
            gap=gap, discovered_after=discovered_after, release_window=release_window,
        )

    def summary(self, uid: int):
        self.reconcile_fulfilled(user_id=uid)
        with work_cards.indexed_read(self, uid) as (_, view):
            counts = view.summary()
        from server.ingest.inventory import owned_condition
        allowed = inventory_scope(self.db, uid)
        hidden = self.reviews.ctx.smart_groups.get_hidden_item_ids(user_id=uid) if self.reviews else set()
        allowed_key = None if allowed is None else tuple(sorted(allowed))
        hidden_key = tuple(sorted(hidden))
        cat_stamp = (
            uid,
            allowed_key,
            hidden_key,
            self.db.version("catalog_items", "catalog_sources", "libraries", "group_members", "smart_groups"),
            self.db.version("personal_works", "users"),
        )
        sum_cache: dict[tuple, tuple[int, int]] = getattr(self, "_summary_cat_cache", None)
        if sum_cache is None:
            sum_cache = {}
            self._summary_cat_cache = sum_cache
        hit = sum_cache.get(cat_stamp)
        if hit is not None:
            total, owned = hit
        else:
            check, args = owned_condition(allowed)
            with self.db.catalog_for_user(uid) as cat:
                total, owned = cat.execute(
                    f"SELECT count(*),coalesce(sum({check}),0) FROM catalog_items ci "
                    "WHERE ci.id NOT IN (SELECT value FROM json_each(?))", (*args, json.dumps(list(hidden))),
                ).fetchone()
            if len(sum_cache) >= 16:
                sum_cache.clear()
            sum_cache[cat_stamp] = (total, owned)
        counts.update(catalog_total=total if allowed is None else owned, owned=owned,
                      metadata_only=total-owned if allowed is None else 0)
        return counts

    @staticmethod
    def _normalize_decision(decision: str) -> str:
        key = (decision or "").strip().lower()
        return {"wanted": "want", "ignored": "tombstone", "skipped": "defer"}.get(key, key)

    def decide(
        self,
        item_id: int,
        decision: str,
        *,
        reason: str = "user_skipped",
        user_id: int = 1,
        revision: str = "",
        library: tuple[int, str] | None = None,
        target: dict | None = None,
        auto_download: bool | None = None,
    ) -> dict[str, Any]:
        """Swipe Triage decision: Y ('want') | N ('tombstone') | S ('defer')."""
        decision = self._normalize_decision(decision)
        if decision not in ("want", "tombstone", "defer", "cancel", "undo", "revert", "promote"):
            raise ValueError("请选择想看、跳过、稍后决定或撤销。")
        prior = {}
        if self.reviews:
            with self.db.user_db() as reader:
                probe = reader.execute("SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND id=?",
                                       (user_id, item_id)).fetchone()
            if probe or library:
                prior = self.reviews.ctx.plugins.review_history(user_id, [probe[0] if probe else library[1]])
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            created = not item_id and bool(library)
            if created:
                iid, ck = library
                if decision != "want" or revision != work_index.unopened_revision(user_id, iid, ck):
                    raise ValueError("请重新打开作品并确认想看。")
                if uconn.execute("SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=?",
                                 (user_id, ck)).fetchone():
                    raise ValueError("已经有新的记录，请刷新后核对。")
                work_index.guard_history(uconn, user_id, ck, prior)
                item_id = uconn.execute(
                    "INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,updated_at) "
                    "VALUES(?,?,'manual_mcp','pending',?,?)", (user_id, ck, now, now),
                ).lastrowid
                revision = ""
            row = uconn.execute(
                "SELECT * FROM subscription_pool_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            ).fetchone()
            if not row or (library and library[1] != row["canonical_key"]):
                raise FileNotFoundError("没有找到这部作品，请回到片库刷新。")
            ck = row["canonical_key"]
            work_index.guard_history(uconn, user_id, ck, prior)
            if revision and revision != work_index.current_revision(uconn, user_id, ck):
                raise ValueError("这部作品的状态已改变，请刷新后查看最新选择。")
            if decision == "revert":
                work_index.revert(uconn, user_id, ck, item_id, revision, now)
                return {"ok": True, "id": item_id, "canonical_key": ck, "decision": decision,
                        "revision": work_index.current_revision(uconn, user_id, ck)}
            if decision == "promote":
                uconn.execute(
                    "UPDATE radar_items SET state='promoted_regular', "
                    "meta_json=json_set(CASE WHEN json_valid(meta_json) THEN meta_json ELSE '{}' END,"
                    "'$.is_compilation',json('false'),'$.legit',json('true')), updated_at=? "
                    "WHERE user_id=? AND canonical_key=?",
                    (now, user_id, ck),
                )
                if not uconn.execute(
                    "SELECT 1 FROM radar_items WHERE user_id=? AND canonical_key=? AND state IN ('promoted_regular','legit')",
                    (user_id, ck),
                ).fetchone():
                    uconn.execute(
                        "INSERT INTO radar_items(user_id,kind,canonical_key,actor_key,source,meta_json,state,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (user_id, "actor", ck, "", "user_promote", '{"is_compilation":false,"legit":true}', "promoted_regular", now),
                    )
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='pending', updated_at=? "
                    "WHERE user_id=? AND canonical_key=? AND decision IN ('new','pending')",
                    (now, user_id, ck),
                )
                return {"ok": True, "id": item_id, "canonical_key": ck, "decision": decision,
                        "revision": work_index.current_revision(uconn, user_id, ck)}
            previous = work_index.before_choice(uconn, user_id, ck)
            if row["decision"] == "tombstoned" or uconn.execute(
                "SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?", (user_id, ck),
            ).fetchone():
                raise ValueError("已跳过这部作品。如需重选，请先在历史中恢复。")
            next_state = {"want": "wanted", "defer": "deferred", "tombstone": "tombstoned",
                          "cancel": "cancelled", "undo": "new"}[decision]
            if decision in ("cancel", "undo"):
                if not revision:
                    raise ValueError("请先刷新作品以核对操作范围。")
                if decision == "cancel" and not uconn.execute(
                    "SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=? AND decision='wanted'",
                    (user_id, ck),
                ).fetchone():
                    raise ValueError("这项选择来自其他记录，请先在原来的任务中核对。")
                uconn.execute("UPDATE subscription_pool_items SET decision=?,updated_at=? WHERE user_id=? "
                              "AND canonical_key=? AND decision NOT IN ('fulfilled','owned_sufficient')",
                              (next_state, now, user_id, ck))
                uconn.execute("UPDATE radar_items SET state='new',updated_at=? WHERE user_id=? "
                              "AND canonical_key=? AND state='wanted'", (now, user_id, ck))
                uconn.execute("DELETE FROM personal_updates WHERE user_id=? AND canonical_key=?", (user_id, ck))
            elif decision == "want":
                if not library and works.valid_key(ck) and works.can_archive(works.account(uconn, user_id)):
                    meta = work_cards.loads(row["meta_json"])
                    with self.db.catalog_db() as cat:
                        exists = cat.execute("SELECT 1 FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
                    works.remember(uconn, user_id, ck, works.normalized_fields(meta, ck),
                                   works.label(row["channel"]), now, reused=bool(exists))
                if row["channel"] in _RADAR_CHANNELS or uconn.execute(
                    "SELECT 1 FROM radar_items WHERE user_id=? AND canonical_key=?", (user_id, ck),
                ).fetchone():
                    uconn.execute(
                        "UPDATE radar_items SET state='wanted',updated_at=? WHERE user_id=? AND canonical_key=? "
                        "AND state NOT IN ('ignored','folded_compilation')", (now, user_id, ck),
                    )
                updated = work_cards.loads(row["meta_json"])
                if auto_download is not None:
                    updated["auto_download"] = auto_download
                if target is not None:
                    if any(target.values()):
                        updated["wait_target"] = target
                    else:
                        updated.pop("wait_target", None)
                # One active target wins across sources, while other source records and jobs stay intact.
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='cancelled',updated_at=? "
                    "WHERE user_id=? AND canonical_key=? AND id!=? AND decision='wanted'",
                    (now, user_id, ck, item_id),
                )
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='wanted', meta_json=?, updated_at=? WHERE id=?",
                    (works.dumps(updated), now, item_id),
                )
            elif decision == "defer":
                uconn.execute("DELETE FROM personal_updates WHERE user_id=? AND canonical_key=?", (user_id, ck))
                uconn.execute(
                    "UPDATE subscription_pool_items SET decision='deferred', updated_at=? WHERE user_id=? AND "
                    "canonical_key=? AND decision IN ('pending','new','wanted','upgrade_available','cancelled')",
                    (now, user_id, ck),
                )
            else:
                uconn.execute("UPDATE radar_items SET state='ignored',updated_at=? WHERE user_id=? AND canonical_key=? "
                              "AND state!='folded_compilation'", (now, user_id, ck))
                apply_radar_choice(uconn, user_id, ck, "ignored", now)
                uconn.execute(
                    "INSERT INTO tombstone_ledger(user_id, canonical_key, reason, source, created_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET reason=excluded.reason, created_at=excluded.created_at",
                    (user_id, ck, reason, row["channel"], now),
                )
            if decision in ("cancel", "undo", "defer", "tombstone"):
                uconn.execute(
                    "UPDATE subscription_pool_items SET meta_json=json_remove(meta_json,'$.auto_download') "
                    "WHERE user_id=? AND canonical_key=? AND json_valid(meta_json)", (user_id, ck))
            can_revert = not created and target is None
            work_index.record(uconn, user_id, ck, item_id, next_state, now, previous=previous if can_revert else None)
            latest = work_index.current_revision(uconn, user_id, ck)
        return {"ok": True, "id": item_id, "canonical_key": ck, "decision": decision, "revision": latest,
                "can_revert": can_revert}

    def batch_decide(
        self,
        item_ids: list[int],
        decision: str,
        *,
        reason: str = "user_batch",
        trigger_action: str = "",
        selected_uri: str = "",
        user_id: int = 1,
        action_runner: Any | None = None,
        revisions: dict[int, str] | None = None,
    ) -> dict[str, Any]:
        """Batch multi-select triage decision with per-item downstream action push receipts (DESIGN_CARETAKER_ECOSYSTEM.md §2.2)."""
        decision = self._normalize_decision(decision)
        if decision not in ("want", "tombstone", "defer"):
            raise ValueError("decision 仅支持 want / tombstone / defer")
        uniq_ids: list[int] = []
        for raw_id in (item_ids or [])[:200]:
            try:
                iid = int(raw_id)
                if iid > 0 and iid not in uniq_ids:
                    uniq_ids.append(iid)
            except (TypeError, ValueError):
                continue
        if not uniq_ids:
            raise ValueError("item_ids 不能为空")

        receipts: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0
        act_spec = (trigger_action or "").strip()
        if act_spec.startswith("download_bridge:") and not selected_uri:
            raise ValueError("请先选中要交给工具的一条资源。")
        if selected_uri and (len(uniq_ids) != 1 or not act_spec or decision != "want"):
            raise ValueError("请每次为一部作品选择一个接收工具。")

        seen = set()
        for iid in uniq_ids:
            try:
                with self.db.user_db() as uconn:
                    row = uconn.execute(
                        "SELECT id, canonical_key, channel, ingest_note, meta_json, decision "
                        "FROM subscription_pool_items WHERE id = ? AND user_id = ?",
                        (iid, user_id),
                    ).fetchone()
                    if row and selected_uri:
                        chosen_resource(uconn, user_id, row["canonical_key"], json.loads(row["meta_json"] or "{}"),
                                        uri=selected_uri)
                if not row:
                    failed += 1
                    receipts.append({"item_id": iid, "ok": False, "error": f"订阅池条目 #{iid} 不存在"})
                    continue

                if row["canonical_key"] in seen:
                    continue
                seen.add(row["canonical_key"])
                if revisions and iid not in revisions:
                    raise ValueError("这部作品的选择已经变化，请刷新。")
                res = self.decide(iid, decision, reason=reason, user_id=user_id,
                                  revision=(revisions or {}).get(iid, ""))
                ck = str(res["canonical_key"])
                meta = json.loads(row["meta_json"] or "{}")
                rec: dict[str, Any] = {
                    "item_id": iid,
                    "canonical_key": ck,
                    "channel": str(row["channel"]),
                    "decision": decision,
                    "ok": True,
                }
                if decision == "want":
                    # The user did not grant plugins a second dispatch via an interest event.
                    if act_spec and callable(action_runner):
                        outcome = send_to_tool(self.db, user_id, iid, action_runner, action=act_spec,
                                               selected_uri=selected_uri)
                        rec["delivery"] = outcome
                        rec["action_triggered"] = act_spec
                        rec["action_result"] = {"ok": outcome["state"] == "sent"}
                        if outcome["state"] != "sent":
                            rec["action_error"] = outcome["message"]
                succeeded += 1
                receipts.append(rec)
            except Exception as exc:
                failed += 1
                receipts.append({"item_id": iid, "ok": False, "error": str(exc)})

        return {
            "ok": True,
            "decision": decision,
            "requested": len(receipts),
            "succeeded": succeeded,
            "failed": failed,
            "failed_ids": [r["item_id"] for r in receipts if not r["ok"]],
            "trigger_action": act_spec,
            "delivery_sent": sum((r.get("delivery") or {}).get("state") == "sent" for r in receipts),
            "delivery_failed": sum((r.get("delivery") or {}).get("state") == "failed" for r in receipts),
            "delivery_unknown": sum((r.get("delivery") or {}).get("state") in ("unknown", "sending") for r in receipts),
            "receipts": receipts,
        }

    def list_tombstones(self, limit: int = 100, *, user_id: int = 1) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, reason, source AS source_channel, created_at FROM tombstone_ledger WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def restore_tombstone(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        ck = remote_key(canonical_key) or normalize_number(canonical_key) or canonical_key
        with self.db.user_db() as uconn:
            if uconn.execute("DELETE FROM tombstone_ledger WHERE canonical_key = ? AND user_id=?", (ck, user_id)).rowcount:
                uconn.execute(
                    "UPDATE radar_items SET state='new',updated_at=? WHERE user_id=? AND canonical_key=? "
                    "AND state IN ('ignored','wanted')", (utc_now_iso(), user_id, ck),
                )
            uconn.execute(
                "UPDATE subscription_pool_items SET decision='new', updated_at=? WHERE canonical_key=? AND user_id=? AND decision='tombstoned'",
                (utc_now_iso(), ck, user_id),
            )
            chosen = uconn.execute("SELECT id FROM subscription_pool_items WHERE user_id=? AND canonical_key=? "
                                   "ORDER BY updated_at DESC,id DESC LIMIT 1", (user_id, ck)).fetchone()
            if chosen:
                work_index.record(uconn, user_id, ck, chosen[0], "new", utc_now_iso())
        return {"ok": True, "canonical_key": ck, "restored": True}

    def reconcile_fulfilled(self, *, user_id: int = 1, canonical_key: str = "") -> int:
        """Recheck one newly scanned item or the outstanding requests for an account."""
        if canonical_key:
            keys = {canonical_key}
            return self._reconcile(user_id, self._inventory_snapshot(user_id, keys))
        stamps: dict[int, tuple] = getattr(self, "_reconcile_stamps", None)
        if stamps is None:
            stamps = {}
            self._reconcile_stamps = stamps
        cur_stamp = (
            self.db.version("catalog_items", "catalog_sources", "libraries", "group_members", "smart_groups"),
            self.db.version("subscription_pool_items", "users"),
        )
        if stamps.get(user_id) == cur_stamp:
            return 0
        with self.db.user_db() as conn:
            keys = {r[0] for r in conn.execute(
                "SELECT DISTINCT canonical_key FROM subscription_pool_items WHERE user_id=? "
                "AND decision IN ('new','pending','wanted','upgrade_available','deferred')", (user_id,)
            )}
        promoted = self._reconcile(user_id, self._inventory_snapshot(user_id, keys))
        stamps[user_id] = (
            self.db.version("catalog_items", "catalog_sources", "libraries", "group_members", "smart_groups"),
            self.db.version("subscription_pool_items", "users"),
        )
        return promoted

    def _reconcile(self, user_id: int, inv: dict[str, dict[str, Any]], *, announce: bool = True, only_wanted: bool = False) -> int:
        if not inv:
            return 0
        now = utc_now_iso()
        promoted = 0

        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, canonical_key, decision, ingest_note, meta_json FROM subscription_pool_items "
                "WHERE user_id = ? AND decision IN ('new', 'pending', 'wanted', 'upgrade_available', 'deferred') "
                "AND (?=0 OR decision='wanted') AND canonical_key IN (SELECT value FROM json_each(?))",
                (user_id, int(only_wanted), json.dumps(list(inv))),
            ).fetchall()
            for r in rows:
                ck = r["canonical_key"]
                owned = inv.get(ck)
                if not owned:
                    continue
                payload = json.loads(r["meta_json"] or "{}")
                if not self._availability(owned, payload)["target_met"]:
                    continue
                updated = uconn.execute(
                    "UPDATE subscription_pool_items SET decision='fulfilled', updated_at=? "
                    "WHERE id=? AND user_id=? AND decision=? AND meta_json=?",
                    (now, r["id"], user_id, r["decision"], r["meta_json"]),
                )
                if not updated.rowcount:
                    continue
                promoted += 1
                if announce and r["decision"] == "wanted":
                    uconn.execute(
                        "INSERT OR REPLACE INTO personal_updates(user_id,canonical_key,kind,pool_item_id,observed_at) "
                        "VALUES(?,?,'ready',?,?)", (user_id, ck, r["id"], now),
                    )
        # The owner already has this note. Joining it at read time avoids copying
        # private subscription information into another account's catalogue.
        return promoted
