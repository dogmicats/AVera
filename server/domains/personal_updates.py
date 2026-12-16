"""Account-local arrivals. Observing a result and acknowledging it are distinct."""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict

from server.ai.radar_sources import LABELS
from server.db.connection import utc_now_iso
from server.ingest.inventory import remote_key
from server.ingest.pool import apply_radar_choice, radar_paused
from server.ingest.source_clues import _safe_label

PAGE_SIZE = 12


def _label(text) -> str:
    value = _safe_label(str(text or ""))
    if re.search(r"(?:^|\s)(?:[A-Za-z]:[\\/]|\\\\|/(?:mnt|home|volume\d*|data|media)/)", value, re.I):
        return ""
    return value


def _day_start(offset_min: int) -> str:
    local = dt.timezone(dt.timedelta(minutes=offset_min))
    now = dt.datetime.fromisoformat(utc_now_iso()).astimezone(local)
    return now.replace(hour=0, minute=0, second=0).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _subjects(ctx, uid: int):
    active, incomplete = {}, []
    for sub in ctx.search_curate.list_radar_subscriptions(user_id=uid)["items"]:
        name = _label(sub["target_value"])
        kind = sub["kind"]
        if not name or kind not in LABELS:
            continue
        label = LABELS[kind] + "「" + name + "」"
        active[kind, sub["target_value"]] = (label, sub.get("created_at") or "")
        if sub.get("last_status") in ("error", "partial"):
            # A raw provider error may contain a request URL. Only expose which
            # check is incomplete, not its arguments, and never count it as news.
            if sub.get("last_fetched"):
                reason = "只拿到部分结果，剩下的还要再查"
            elif sub.get("last_sync"):
                reason = "这次没查完，已保留上次查到的内容"
            else:
                reason = "还没查完，暂时不能确定有没有新作"
            incomplete.append({"target": label, "reason": reason})
    return active, incomplete


def _followed(conn, uid, active, rows):
    keys = [row["canonical_key"] for row in rows if row["kind"] == "follow"]
    matches = defaultdict(list)
    if not keys or not active:
        return matches
    for r in conn.execute(
        "SELECT canonical_key,kind,actor_key,state,meta_json FROM radar_items WHERE user_id=? "
        "AND canonical_key IN (SELECT value FROM json_each(?)) "
        "AND state NOT IN ('ignored','folded_compilation') ORDER BY updated_at,kind,actor_key",
        (uid, json.dumps(keys)),
    ):
        subject = active.get((r["kind"], r["actor_key"]))
        if subject:
            matches[r["canonical_key"]].append((subject, r["state"], r["meta_json"]))
    return matches


def _waiting_reason(meta: dict) -> str:
    target = meta.get("wait_target") or {}
    terms = []
    if target.get("require_local"):
        terms.append("本地")
    if target.get("min_resolution"):
        terms.append(f'{int(target["min_resolution"])}p 及以上')
    if target.get("subtitled"):
        terms.append("中文字幕")
    return "你等的" + ("、".join(terms) + "版本" if terms else "作品") + "已入库"


def _card(pool, row, matches, owned):
    ck = row["canonical_key"]
    wanted = False
    if row["feature"]:
        if not owned:
            return None
        added = next((s for s in owned["editions"] if s.source_id == row["source_id"]), None)
        if not added:
            return None
        feature = row["feature"]
        if feature == "zh":
            if not added.measured.subtitled:
                return None
            reason = "收藏的作品有了中文字幕"
        elif feature in ("1080", "2160") and added.measured.resolution >= int(feature):
            reason = f"收藏的作品有了更清晰的版本 · {feature}p"
        else:
            return None
        meta = owned
        availability = {"matched_item_id": added.item_id, "matched_source_id": added.source_id}
    elif row["kind"] == "ready":
        if row["decision"] != "fulfilled" or not owned:
            return None
        meta = json.loads(row["meta_json"] or "{}")
        reason = _waiting_reason(meta)
        availability = pool._availability(owned, meta)
        # A revoked library, replaced cut or removed subtitle is not a playable
        # match. Do not substitute a different edition from another library.
        if not availability["target_met"]:
            return None
    else:
        valid = [(subject[0], state, data) for subject, state, data in matches
                 if subject[1] <= row["observed_at"]]
        if not valid:
            return None
        labels = list(dict.fromkeys(v[0] for v in valid))
        reason = "你在追的" + "、".join(labels[:3])
        if len(labels) > 3:
            reason += f"等 {len(labels)} 个关注"
        wanted = any(state == "wanted" for _, state, _ in valid)
        meta = json.loads(valid[0][2] or "{}")
        availability = pool._availability(owned, {})
    source = next((s for s in (owned or {}).get("editions", [])
                   if s.source_id == availability["matched_source_id"]), None)
    if not source:
        status = "已想看，等片源" if wanted else "尚未入库"
    elif not source.online:
        status = "已入库，片源暂时离线"
    elif source.remote:
        status = "有远端片源，播放时确认连接"
    else:
        status = "有本地文件" if source.local else "已有片源"
    number = _label(meta.get("number") or ck)
    if remote_key(number) or re.match(r"^(?:CR|NS)-[A-F0-9]{12,}$", number):
        number = ""
    title = _label(meta.get("title"))
    if title == ck and not number:
        title = ""
    return {
        "id": row["id"], "kind": row["kind"], "read": row["seen_at"] is not None,
        "at": row["observed_at"], "title": title or number or "关注的作品", "number": number,
        "reason": reason, "status": status,
        "item_id": availability["matched_item_id"], "source_id": availability["matched_source_id"],
        "can_want": row["kind"] == "follow" and not wanted and not owned,
    }


def updates(ctx, uid, *, period, offset_min, before, read_only=False, visible_keys=None):
    start = _day_start(offset_min)
    active, incomplete = _subjects(ctx, uid)
    # Some scans run under a different administrator. Reuse the original
    # inventory and its per-account visibility rather than that user's results.
    with ctx.db.user_db() as conn:
        pending = {r[0] for r in conn.execute(
            "SELECT DISTINCT canonical_key FROM subscription_pool_items WHERE user_id=? AND decision='wanted'",
            (uid,),
        )}
    if pending and not read_only:
        owned = ctx.pool._inventory_snapshot(uid, pending)
        if owned:
            ctx.pool._reconcile(uid, owned, only_wanted=True)
    with ctx.db.user_db() as conn:
        rows = conn.execute(
            "SELECT e.*,p.decision,p.meta_json FROM personal_updates e LEFT JOIN subscription_pool_items p "
            "ON p.id=e.pool_item_id AND p.user_id=e.user_id AND p.canonical_key=e.canonical_key "
            "WHERE e.user_id=? AND (e.seen_at IS NULL OR e.observed_at>=?) "
            "AND (e.feature='' OR EXISTS(SELECT 1 FROM favorites f WHERE f.user_id=e.user_id "
            "AND f.canonical_key=e.canonical_key AND f.created_at<=e.observed_at)) "
            "AND NOT EXISTS(SELECT 1 FROM tombstone_ledger t WHERE t.user_id=e.user_id AND t.canonical_key=e.canonical_key) "
            "ORDER BY e.id DESC", (uid, start),
        ).fetchall()
        drama_count = conn.execute(
            "SELECT count(*) FROM drama_tracking WHERE user_id=? AND following=1 AND unread_json!='[]'", (uid,)
        ).fetchone()[0]
        paused = radar_paused(conn, uid)
        followed = _followed(conn, uid, active, rows)
    keys = {r["canonical_key"] for r in rows if r["canonical_key"] not in paused}
    if visible_keys is not None and keys:
        keys = visible_keys(keys)
    inventory = ctx.pool._inventory_snapshot(uid, keys) if keys else {}
    unread = today = 0
    page = []
    for row in rows:
        key = row["canonical_key"]
        if key not in keys:
            continue
        card = _card(ctx.pool, row, followed.get(key, []), inventory.get(key))
        if not card:
            continue
        is_today = row["observed_at"] >= start
        unread += int(not card["read"])
        today += int(is_today)
        if before and row["id"] >= before or len(page) > PAGE_SIZE:
            continue
        eligible = is_today if period == "today" else not card["read"]
        if eligible:
            page.append(card)
    # A radar alias is not necessarily the work key. Resolve only the precise
    # visible edition already matched by this user's inventory, one page at a time.
    visible = page[:PAGE_SIZE]
    ids = [card["source_id"] for card in visible if card["source_id"]]
    keys_by_source = {}
    if ids:
        with ctx.db.catalog_db() as conn:
            keys_by_source = {
                (row["item_id"], row["source_id"]): row["canonical_key"]
                for row in conn.execute(
                    "SELECT i.id AS item_id,s.id AS source_id,i.canonical_key "
                    "FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id "
                    "WHERE s.id IN (SELECT value FROM json_each(?))", (json.dumps(ids),),
                )
            }
    for card in visible:
        card["canonical_key"] = keys_by_source.get((card["item_id"], card["source_id"]), "")
    # Series have their own explicit acknowledgment and are not pool or library events.
    return {**({"drama_unread": drama_count} if drama_count else {}),
            "unread": unread, "today": today, "incomplete": incomplete, "items": visible,
            "next_before": page[PAGE_SIZE - 1]["id"] if len(page) > PAGE_SIZE else None}


def record_seen(db, uid, ids):
    with db.user_db() as conn:
        return conn.execute(
            "UPDATE personal_updates SET seen_at=? WHERE user_id=? AND seen_at IS NULL "
            "AND id IN (SELECT value FROM json_each(?))", (utc_now_iso(), uid, json.dumps(ids)),
        ).rowcount


def request_from_update(ctx, uid, event_id):
    """Recheck the actual event, subscription, availability and decisions on submit."""
    active, _ = _subjects(ctx, uid)
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM personal_updates e WHERE e.user_id=? AND e.id=? AND e.kind='follow' "
            "AND NOT EXISTS(SELECT 1 FROM tombstone_ledger t WHERE t.user_id=e.user_id AND t.canonical_key=e.canonical_key)",
            (uid, event_id),
        ).fetchone()
        if not row or row["canonical_key"] in radar_paused(conn, uid):
            return False
        key = row["canonical_key"]
        matches = _followed(conn, uid, active, [row]).get(key, [])
        if not any(sub[1] <= row["observed_at"] for sub, _, _ in matches):
            return False
        if ctx.pool._inventory_snapshot(uid, {key}):
            return False
        now = utc_now_iso()
        conn.execute(
            "UPDATE radar_items SET state='wanted', updated_at=? WHERE user_id=? AND canonical_key=? "
            "AND state NOT IN ('ignored','folded_compilation')", (now, uid, key),
        )
        apply_radar_choice(conn, uid, key, "wanted", now)
        return True
