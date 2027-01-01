"""Combine the caller's source evidence for the requested page. Never count source rows as works."""
from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from contextlib import ExitStack, contextmanager

from server.load_metrics import mark
from server.db.personal_catalog import account, can_archive
from server.downloads import queue
from server.ingest.inventory import inventory_scope, owned_condition
from server.ingest.source_clues import delivery_info, public_notes
from server.ingest.work_index import WorkIndex, revision
from server.ingest import work_records as records

LABELS = {
    "waiting_login": "等待连接网盘", "waiting_space": "等待空间", "waiting_quota": "等待额度",
    "waiting_destination": "等待选择文件夹", "waiting_resource": "等待可用资源",
    "queued": "已确认 · 等待提交", "sending": "正在提交", "submitted": "已提交 · 等待开始",
    "running": "云端下载中", "downloaded": "云端已完成 · 等待片库核对",
    "needs_review": "回执待核实 · 请先核对原任务", "failed": "任务失败 · 可查看原因",
    "completed": "已核对到文件", "paused": "已暂停",
}


def loads(raw, default=None):
    if default is None:
        default = {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, type(default)) else default
    except (TypeError, ValueError):
        return default


def denied_keys(db, uid):
    """Private groups take priority, even if the caller also has a matching subscription."""
    allowed = inventory_scope(db, uid)
    with db.catalog_db() as c:
        denied = {r[0] for r in c.execute(
            "SELECT DISTINCT ci.canonical_key FROM group_members g JOIN smart_groups s ON s.id=g.group_id "
            "JOIN catalog_items ci ON ci.id=g.item_id WHERE s.visibility_mode='private'")}
        if allowed is not None:
            condition, params = owned_condition(allowed)
            denied.update(r[0] for r in c.execute(
                f"SELECT ci.canonical_key FROM catalog_items ci WHERE NOT {condition}", params))
    return denied


def _actor_scope(pool, uid: int, actor_id: int) -> tuple[set[str], set[str]]:
    if actor_id <= 0:
        return set(), set()
    allowed = inventory_scope(pool.db, uid)
    denied = denied_keys(pool.db, uid)
    with pool.db.catalog_for_user(uid) as cat:
        row = cat.execute("SELECT id,canonical_name,aliases_json FROM actors WHERE id=?", (actor_id,)).fetchone()
        if not row:
            return set(), set()
        names = {str(row["canonical_name"]).strip()} if row["canonical_name"] else set()
        for alias in loads(row["aliases_json"], []):
            if isinstance(alias, str) and alias.strip():
                names.add(alias.strip())
        if allowed is not None:
            cond, params = owned_condition(allowed)
            keys = {
                r[0]
                for r in cat.execute(
                    f"SELECT DISTINCT ci.canonical_key FROM catalog_items ci JOIN item_actors ia ON ia.item_id=ci.id "
                    f"WHERE ia.actor_id=? AND {cond}",
                    (actor_id, *params),
                )
                if r[0] not in denied
            }
        else:
            keys = {
                r[0]
                for r in cat.execute(
                    "SELECT DISTINCT ci.canonical_key FROM catalog_items ci JOIN item_actors ia ON ia.item_id=ci.id "
                    "WHERE ia.actor_id=?",
                    (actor_id,),
                )
                if r[0] not in denied
            }
    return keys, names


_WI_VERSION_TABLES = (
    "subscription_pool_items", "work_decisions", "personal_works", "work_sync_entries",
    "work_sync_sources", "tombstone_ledger", "radar_items", "work_review_cache",
    "work_prior_choices", "radar_catalogue", "radar_subscriptions", "work_unresolved",
    "work_issue_details", "sniff_scoped", "plugin_registry", "users",
)


_index_lock = threading.Lock()
_INDEX_TTL = 15.0


def _stamp(pool, plugin):
    modules = tuple(sorted(getattr(plugin, "_loaded_modules", {}).copy())) if plugin else ()
    # Only a registered history provider may consume application settings.
    # A scan heartbeat must not evict an unrelated work list.
    extra = ("app_settings",) if modules or getattr(plugin, "_review_history", None) else ()
    return pool.db.version(*_WI_VERSION_TABLES, *extra), modules


def _fresh(hit, stamp, now):
    return hit is not None and hit[0] == stamp and now - hit[1] < _INDEX_TTL


@contextmanager
def indexed_read(pool, uid):
    """Join only cold, unfiltered reads, before opening a SQLite snapshot.

    Recheck the version after every wakeup. The first reader publishes only
    the index, never a caller's transaction, channel selection or page.
    """
    owner = threading.get_ident()
    plugin = pool.reviews.ctx.plugins if pool.reviews else None
    leader = None
    deadline = time.monotonic() + 3.0
    with ExitStack() as scope:
        while True:
            key = (uid, _stamp(pool, plugin))
            with _index_lock:
                if _fresh(getattr(pool, "_work_index_cache", {}).get(uid), key[1], time.monotonic()):
                    break
                flights = getattr(pool, "_work_index_flights", None)
                if flights is None:
                    flights = pool._work_index_flights = {}
                current = flights.get(key)
                if current is None:
                    leader = threading.Event()
                    flights[key] = (owner, leader)
                    break
                if current[0] == owner:
                    break  # A local review adapter cannot wait for its own caller.
            started = time.perf_counter_ns()
            ready = current[1].wait(max(0.0, deadline - time.monotonic()))
            mark(6, time.perf_counter_ns() - started)
            if not ready:
                # A stalled external adapter must not pin all readers behind it.
                break
        try:
            conn = scope.enter_context(pool.db.user_db())
            conn.execute("BEGIN")
            view = index(pool, conn, uid)
        finally:
            if leader is not None:
                with _index_lock:
                    del flights[key]
                    leader.set()
        yield conn, view


def index(pool, conn, uid, search="", *, only="", actor_keys=None, actor_names=None):
    # A privately received recommendation may be viewed even if an unrelated shared source is denied.
    plugin = pool.reviews.ctx.plugins if pool.reviews else None
    if not search and not only and actor_keys is None and actor_names is None and conn.total_changes == 0:
        stamp = _stamp(pool, plugin)
        started = time.monotonic()
        with _index_lock:
            cache = getattr(pool, "_work_index_cache", None)
            if cache is None:
                cache = pool._work_index_cache = {}
            hit = cache.get(uid)
        if _fresh(hit, stamp, started):
            mark(4)
            return hit[2].clone()
        mark(5)
        built = WorkIndex(conn, uid, plugin=plugin)
        with _index_lock:
            current = cache.get(uid)
            if (current is None or current[1] <= started) and stamp == _stamp(pool, plugin):
                if len(cache) >= 8 and uid not in cache:
                    del cache[next(iter(cache))]
                cache[uid] = (stamp, started, built)
        return built.clone()
    return WorkIndex(
        conn, uid, plugin=plugin,
        search=search, only=only, actor_keys=actor_keys, actor_names=actor_names,
    )


def _work_data(c, uid, keys):
    arg = uid, json.dumps(keys)
    origins, resources, jobs = defaultdict(list), defaultdict(list), defaultdict(list)
    sniff_checks = {}
    for row in c.execute("SELECT * FROM work_origins WHERE user_id=? AND canonical_key IN "
                         "(SELECT value FROM json_each(?)) ORDER BY first_seen,origin", arg):
        origins[row["canonical_key"]].append(row)
    for key, uri in c.execute("SELECT canonical_key,uri FROM sniff_scoped WHERE user_id=? AND "
                              "canonical_key IN (SELECT value FROM json_each(?)) ORDER BY created_at DESC", arg):
        resources[key].append(uri)
    for row in c.execute("SELECT task_id,canonical_key,state,priority,paused,provider,progress,target_mark "
                         "FROM download_tasks WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?)) "
                         "AND state!='cancelled' ORDER BY updated_at DESC,id DESC", arg):
        jobs[row["canonical_key"]].append(dict(row))
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pool_sniff_checks'").fetchone():
        for row in c.execute(
            "SELECT canonical_key,checked_at,found_count,status FROM pool_sniff_checks "
            "WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?))", arg,
        ):
            sniff_checks[row["canonical_key"]] = dict(row)
    return origins, resources, jobs, sniff_checks


HISTORY_LABELS = {"queued": "此前已选择 · 原任务排队中", "verify": "此前已选择 · 原回执待核实",
                  "uncertain": "历史选择需要核对", "ignored": "此前已跳过"}


def _progress(group, item, jobs, count):
    if group.state == "fulfilled" and item["target_met"]:
        return "已获得目标版本" if item["target_online"] else "已有目标版本 · 暂时离线"
    if jobs:
        first = jobs[0]
        return "已暂停" if first["paused"] else LABELS.get(first["state"], "请核对下载进度")
    if group.history:
        return HISTORY_LABELS[group.history]
    if group.state == "wanted":
        if item["target_met"]:
            return "已获得目标版本" if item["target_online"] else "已有目标版本 · 暂时离线"
        if item["owned"]:
            return "已有其他版本 · 仍等目标版"
        return "有资源可选 · 尚未下载" if count else "已想看 · 等待可用资源"
    if group.state == "deferred":
        return "稍后决定"
    if group.state == "cancelled":
        return "已取消想看"
    return ""


_VERSION_ORDER = ("流出", "无码", "LTX", "破解", "中字", "4K", "1080P", "720P", "HDR", "60FPS")
_CRACKED_MARKS = frozenset({"破解", "LTX", "流出", "无码"})


def link_matches_wait_target(marks: list[str] | set[str], wait_target: dict | None) -> bool:
    if not wait_target or not isinstance(wait_target, dict):
        return True
    mset = set(marks or ())
    min_ed = str(wait_target.get("min_edition") or "")
    if min_ed == "cracked" and not (mset & _CRACKED_MARKS):
        return False
    if min_ed == "ltx" and not (mset & {"LTX", "流出", "无码"}):
        return False
    if min_ed == "uncensored" and not (mset & {"流出", "无码"}):
        return False
    if wait_target.get("subtitled") and "中字" not in mset:
        return False
    min_res = int(wait_target.get("min_resolution") or 0)
    resolution = max((height for mark, height in (("4K", 2160), ("1080P", 1080), ("720P", 720))
                      if mark in mset), default=0)
    return resolution >= min_res


def _link_size_bytes(uri: str) -> int:
    low = uri.lower()
    if low.startswith("ed2k:"):
        parts = uri.split("|")
        if len(parts) > 3 and parts[3].isdigit():
            return int(parts[3])
        return 0
    m = re.search(r"[?&]xl=(\d+)", uri, re.I)
    return int(m.group(1)) if m else 0


def _fmt_size_text(num_bytes: int) -> str:
    if num_bytes <= 0:
        return ""
    if num_bytes >= 1024**3:
        return f"{num_bytes / (1024**3):.2f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / (1024**2):.0f} MB"
    return f"{num_bytes / 1024:.0f} KB"


def _links(key, metas, origins, sniffed):
    from server.downloads.links import file_marks, filename
    from server.scraper.quality import quality_score_of

    values = {}
    order = 0
    for name, links in [*((m.get("feed_name") or "", m.get("links")) for m in metas),
                        *((r["origin"], loads(r["resources_json"], [])) for r in origins),
                        ("资源记录", sniffed)]:
        for link in records.checked_links(links, key):
            identity = queue.resource_key(link)
            it = values.get(identity)
            if it is None:
                proto = "ed2k" if link.lower().startswith("ed2k:") else "magnet"
                try:
                    leaf = filename(link)
                except ValueError:
                    leaf = ""
                marks_set = set(file_marks(leaf)) if leaf else set()
                ordered_marks = [m for m in _VERSION_ORDER if m in marks_set] + sorted(marks_set - set(_VERSION_ORDER))
                fsize = _link_size_bytes(link)
                q_score, _ = quality_score_of(ordered_marks, fsize)
                version_key = "|".join(ordered_marks)
                version_label = " · ".join(ordered_marks) if ordered_marks else "普通版"
                it = {
                    "uri": link,
                    "protocol": proto,
                    "label": leaf,
                    "size_text": _fmt_size_text(fsize),
                    "marks": ordered_marks,
                    "version_key": version_key,
                    "version_label": version_label,
                    "quality_score": q_score,
                    "sources": [],
                    "_size": fsize,
                    "_order": order,
                }
                values[identity] = it
                order += 1
            if name and name not in it["sources"] and records.text(name, 80):
                it["sources"].append(records.text(name, 80))
    ranked = sorted(values.values(), key=lambda x: (-x["quality_score"], -x["_size"], x["_order"]))
    for entry in ranked:
        entry.pop("_size", None)
        entry.pop("_order", None)
    return ranked


def card(group, rows, older, deliveries, current, pool, origins, sniffed, jobs, sniff_check=None):
    entry = rows[0].copy()
    uid = entry["user_id"]
    key = entry["canonical_key"]
    metas = [loads(r["meta_json"]) for r in rows]
    head = next((m for m, r in zip(metas, rows) if r["id"] == group.lead), metas[0])
    entry.pop("meta_json")
    entry["source_channel"], entry["source_label"] = older.source(entry, metas[0])
    entry["state"] = entry["decision"] = group.state
    title = next((records.text(m.get("title")) for m in metas if records.text(m.get("title"))
                  and m["title"] != key), key)
    entry["title"] = title
    entry["number"] = key
    entry["ingest_note"] = records.text(entry.get("ingest_note"), 400)
    entry["origins"] = list(dict.fromkeys(n for m in metas for n in m.get("origins", []) if records.text(n)))
    notes = [n for m, r in zip(metas, rows) for n in public_notes(m, r.get("ingest_note") or "")]
    notes.extend(n for r in origins for n in loads(r["notes_json"], []))
    entry["clue_notes"] = list(dict.fromkeys(x for n in notes if (x := records.text(n, 240))))[:32]
    entry["delivery"] = delivery_info(deliveries.get(group.lead), group.state)
    entry.update(pool._availability(current, head))
    values = _links(key, metas, origins, sniffed)
    # Listing carries protocol and identity only. Full links require the user's explicit resource action.
    summaries = [{"protocol": v["uri"].split(":", 1)[0].lower(), "sources": v["sources"],
                  "id": queue.digest(uid, key, queue.resource_key(v["uri"]))} for v in values]
    payload = {k: head[k] for k in ("version_tags", "file_size", "score", "wait_target", "picked_by_plugin",
                                    "creator_clue", "drama_clue", "pool_origin") if k in head}
    payload.update(title=title, links=summaries, feed_name=entry["source_label"])
    if current and isinstance(head.get("compare"), dict):
        payload["compare"] = {k: v for k, v in head["compare"].items() if k in (
            "incoming_label", "incoming_score", "candidate_score", "candidate_label")}
        payload["compare"].update(current_label=current["label"], current_score=current["score"])
    entry["payload"] = payload
    origin_names = list(dict.fromkeys([r["origin"] for r in origins] or
                         [older.source(r, m)[1] or records.label(r["channel"]) for r, m in zip(rows, metas)]))
    wait_target = entry.get("wait_target")
    avail_marks_set: set[str] = set()
    cracked_count = 0
    matching_count = 0
    for v in values:
        vm = set(v.get("marks") or ())
        avail_marks_set.update(vm)
        if vm & _CRACKED_MARKS:
            cracked_count += 1
        if link_matches_wait_target(vm, wait_target):
            matching_count += 1
    avail_marks = [m for m in _VERSION_ORDER if m in avail_marks_set]
    sniff_status = str((sniff_check or {}).get("status") or "")
    sniffed_at = str((sniff_check or {}).get("checked_at") or "")
    if values:
        resource_state = "ready" if (not wait_target or matching_count > 0) else "edition_missing"
    elif sniff_status == "empty":
        resource_state = "searched_empty"
    else:
        resource_state = "unsearched"
    entry["work"] = {
        "archived": bool(group.first or current), "item_id": entry.get("matched_item_id"),
        "availability": "online" if entry["is_online"] else "offline" if entry["owned"] else "none",
        "stage": group.history or group.state, "revision": revision(group.rows, group.version),
        "origin_count": len(origin_names), "resource_count": len(values), "first_seen": group.first,
        "historical": group.backfill, "jobs": jobs,
        "progress_label": _progress(group, entry, jobs, len(values)),
        "marks": list((current or {}).get("marks", [])),
        "new_marks": sorted({v for m in metas for v in m.get("version_tags", []) if records.text(v)}
                            .difference((current or {}).get("marks", []))),
        "available_marks": avail_marks,
        "cracked_resource_count": cracked_count,
        "matching_resource_count": matching_count,
        "resource_state": resource_state,
        "sniffed_at": sniffed_at,
        "sniff_status": sniff_status,
        "noise_reason": group.noise_reason,
    }
    reasons = [r["description"] for r in origins if r["description"]]
    # Keep release, source arrival, archive creation and subscription evidence separate.
    entry["review"] = dict(origins=origin_names, reasons=list(dict.fromkeys(reasons)), notes=entry["clue_notes"],
                            received_at=min((r["first_seen"] for r in origins if r["first_seen"]), default=""),
                            available_at=(current or {}).get("available_at") or "")
    return entry, metas, values


@contextmanager
def _listing_read(pool, uid, search, only, actor_keys, actor_names, window):
    actor = actor_keys is not None or actor_names is not None
    if not search and not only and not (actor and window):
        with indexed_read(pool, uid) as (conn, view):
            if actor:
                if view.actor_compatible:
                    from server.ingest.work_index import actor_matches
                    view.matches = actor_matches(conn, uid, actor_keys, actor_names)
                else:
                    view = index(pool, conn, uid, actor_keys=actor_keys, actor_names=actor_names)
            yield conn, view
        return
    # Searches, release-window actor rows and explicit single-work requests
    # keep the full metadata path. Never share their filtered results.
    with pool.db.user_db() as conn:
        conn.execute("BEGIN")
        yield conn, index(pool, conn, uid, search, only=only,
                          actor_keys=actor_keys, actor_names=actor_names)


def listing(pool, uid, channel, state, limit, offset, search, *, reveal=None, only="", actor_id=0,
            gap=None, discovered_after="", release_window=""):
    actor_keys, actor_names = (None, None)
    if actor_id > 0:
        actor_keys, actor_names = _actor_scope(pool, uid, actor_id)
    with _listing_read(pool, uid, search, only, actor_keys, actor_names, release_window) as (c, idx):
        from server.ingest.work_intake import filter_feed, filtered_counts
        from server.ingest.pick_scope import narrow, facets
        scope = narrow(idx, gap, discovered_after, release_window)
        badges = facets(c, uid, idx, state) if reveal is None and not only else {}
        specific = channel.startswith("@feed.")
        selected_source = filter_feed(c, uid, idx, channel) if specific else ""
        if specific:
            channel = ""
        counts = filtered_counts(idx, channel) if (channel or idx.matches is not None) else idx.counts
        counts["all"] = sum(g.matches("") and (not channel or channel in g.channels)
                            and (idx.matches is None or g.key in idx.matches) for g in idx.groups.values())
        if only:
            page = list(idx.groups.values())
            total = len(page)
        elif reveal is not None:
            found = next((g for g in idx.groups.values() if g.matches("") and
                          any(x["id"] == reveal for x in g.rows)), None)
            if not found:
                raise LookupError("已无法查看这些资源。")
            if found.history:
                raise LookupError("请先核对已有历史记录。")
            page = [found]
            total = 1
        else:
            matches = idx.view(channel, state)
            page = matches[offset:offset + limit]
            total = len(matches)
        groups = list(idx.rows(c, uid, page, channel))
        args = uid, json.dumps([r["id"] for e in page for r in e.rows])
        deliveries = {r[0]: r[1] for r in c.execute(
            "SELECT item_id,state FROM pool_deliveries WHERE user_id=? AND item_id IN "
            "(SELECT value FROM json_each(?))", args)}
        keys = [e.key for e in page]
        origins, resources, jobs, sniff_checks = _work_data(c, uid, keys)
        if state == "wanted" and reveal is None and not only:
            # The banner describes the whole account, independent of page and filters.
            wanted = [g for g in idx.groups.values() if g.state == "wanted" and not g.history]
            wanted_rows = list(idx.rows(c, uid, wanted))
            wanted_keys = [g.key for g in wanted]
            wanted_origins, wanted_resources, wanted_jobs, _ = _work_data(c, uid, wanted_keys)
        can_write = can_archive(account(c, uid))
    inv = pool._inventory_snapshot(uid, set(keys))
    if state == "wanted" and reveal is None and not only:
        all_inv = pool._inventory_snapshot(uid, set(wanted_keys))
        ready_wanted_count = 0
        for group, rows in wanted_rows:
            metas = [loads(r["meta_json"]) for r in rows]
            head = next((m for m, r in zip(metas, rows) if r["id"] == group.lead), metas[0])
            if wanted_jobs[group.key] or pool._availability(all_inv.get(group.key), head)["target_met"]:
                continue
            links = _links(group.key, metas, wanted_origins[group.key], wanted_resources[group.key])
            if any(link_matches_wait_target(link.get("marks") or [], head.get("wait_target")) for link in links):
                ready_wanted_count += 1
    items = []
    metadata = {}
    for group, rows in groups:
        k = group.key
        entry, metas, values = card(group, rows, idx.archive, deliveries, inv.get(k), pool,
                                    origins[k], resources[k], jobs[k], sniff_checks.get(k))
        if reveal is not None:
            return {"items": values, "canonical_key": k}
        entry["discovered_at"] = idx.discovered.get(k, "")
        items.append(entry)
        metadata[k] = metas
    result = dict(ok=True, items=items, total=total, offset=offset, has_more=offset + len(items) < total,
                  counts=counts, counts_by_state=counts, issues=idx.issues, selected_source=selected_source,
                  scope=scope, source_counts=badges,
                  legacy_sources={"matched": len(idx.archive.rss), "unconfirmed": len(idx.archive.uncertain)})
    if state == "wanted" and reveal is None and not only:
        result["ready_wanted_count"] = ready_wanted_count
    if pool.reviews:
        result["review_settings"] = pool.reviews.populate(uid, items, metadata, can_write)
    return result


def library_status(ctx, uid: int, iid: int):
    """Reuse exactly the same user-scoped card on the formal work, including zero-source titles."""
    from server.db.personal_catalog import resolve_id
    from server.ingest.work_index import unopened_revision, prior_stages
    with ctx.db.catalog_for_user(uid) as cat:
        row = cat.execute("SELECT id,canonical_key FROM catalog_items WHERE id=?",
                          (resolve_id(cat, uid, iid),)).fetchone()
    if not row or row[0] in ctx.smart_groups.get_hidden_item_ids(user_id=uid):
        raise LookupError
    key = row[1]
    if key in denied_keys(ctx.db, uid):
        raise LookupError
    ctx.pool.reconcile_fulfilled(user_id=uid, canonical_key=key)
    items = listing(ctx.pool, uid, "", "", 1, 0, "", only=key)["items"]
    if items:
        item = items[0]
        with ctx.db.user_db() as c:
            latest = c.execute(
                "SELECT item_id,previous_json,decision FROM work_decisions WHERE user_id=? AND canonical_key=?",
                (uid, key),
            ).fetchone()
        item["can_revert"] = bool(latest and latest[0] == item["id"] and latest[1] != "{}"
                                  and latest[2] == item["state"])
        return item
    # Merely inspecting a shared catalog work never creates a pool event or an acquisition goal.
    existing = ctx.pool._inventory_snapshot(uid, {key}).get(key)
    history = ctx.plugins.review_history(uid, [key])
    with ctx.db.user_db() as conn:
        old = prior_stages(conn, uid, {key}, history).get(key)
        skipped = conn.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?",
                               (uid, key)).fetchone()
        origins, resources, jobs, sniff_checks = _work_data(conn, uid, [key])
    state = ("tombstoned" if skipped or old == "ignored" else "wanted" if old in ("queued", "verify")
             else "needs_review" if old else "untracked")
    fact = ctx.pool._availability(existing, {})
    label = "有片源" if fact["is_online"] else "片源离线" if existing else "暂无片源"
    origin_names = list(dict.fromkeys(r["origin"] for r in origins[key]))
    current = dict(id=None, canonical_key=key, state=state, **fact)
    current["review"] = dict(origins=origin_names, reasons=[], notes=[])
    current["work"] = dict(archived=True, item_id=row[0], revision=unopened_revision(uid, row[0], key),
                           stage=old or state, status_label="已收录 · " + label,
                           availability="online" if fact["is_online"] else "offline" if existing else "none",
                           progress_label=HISTORY_LABELS.get(old, ""), origin_count=len(origin_names),
                           resource_count=len(_links(key, [], origins[key], resources[key])),
                           marks=sorted((existing or {}).get("marks", [])), new_marks=[], jobs=jobs[key])
    return current
