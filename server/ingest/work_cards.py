"""Combine the caller's source evidence for the requested page. Never count source rows as works."""
from __future__ import annotations

import json
from collections import defaultdict

from server.db.personal_catalog import account, can_archive
from server.downloads import queue
from server.ingest.inventory import inventory_scope, owned_condition
from server.ingest.source_clues import delivery_info, public_notes
from server.ingest.work_index import WorkIndex, revision
from server.ingest import work_records as records

LABELS = {
    "waiting_login": "等待连接网盘", "waiting_space": "等待空间", "waiting_quota": "等待额度",
    "waiting_destination": "等待选择文件夹", "waiting_resource": "等待可用资源",
    "queued": "已确认 · 等待提交", "sending": "正在提交", "submitted": "服务已接收",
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


def index(pool, conn, uid, search="", *, only=""):
    # A privately received recommendation may be viewed even if an unrelated shared source is denied.
    return WorkIndex(conn, uid, plugin=pool.reviews.ctx.plugins if pool.reviews else None, search=search, only=only)


def _work_data(c, uid, keys):
    arg = uid, json.dumps(keys)
    origins, resources, jobs = defaultdict(list), defaultdict(list), defaultdict(list)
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
    return origins, resources, jobs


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


def _links(key, metas, origins, sniffed):
    values = {}
    for name, links in [*((m.get("feed_name") or "", m.get("links")) for m in metas),
                        *((r["origin"], loads(r["resources_json"], [])) for r in origins),
                        ("资源记录", sniffed)]:
        for link in records.checked_links(links, key):
            identity = queue.resource_key(link)
            it = values.setdefault(identity, {"uri": link, "sources": []})
            if name and name not in it["sources"] and records.text(name, 80):
                it["sources"].append(records.text(name, 80))
    return list(values.values())


def card(group, rows, older, deliveries, current, pool, origins, sniffed, jobs):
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
    }
    reasons = [r["description"] for r in origins if r["description"]]
    # Keep release, source arrival, archive creation and subscription evidence separate.
    entry["review"] = dict(origins=origin_names, reasons=list(dict.fromkeys(reasons)), notes=entry["clue_notes"],
                            received_at=min((r["first_seen"] for r in origins if r["first_seen"]), default=""),
                            available_at=(current or {}).get("available_at") or "")
    return entry, metas, values


def listing(pool, uid, channel, state, limit, offset, search, *, reveal=None, only=""):
    with pool.db.user_db() as c:
        c.execute("BEGIN")
        from server.ingest.work_intake import filter_feed, filtered_counts
        idx = index(pool, c, uid, search, only=only)
        specific = channel.startswith("@feed.")
        selected_source = filter_feed(c, uid, idx, channel) if specific else ""
        if specific:
            channel = ""
        counts = filtered_counts(idx, channel) if (channel or search or specific) else idx.counts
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
        origins, resources, jobs = _work_data(c, uid, keys)
        can_write = can_archive(account(c, uid))
    inv = pool._inventory_snapshot(uid, set(keys))
    items = []
    metadata = {}
    for group, rows in groups:
        k = group.key
        entry, metas, values = card(group, rows, idx.archive, deliveries, inv.get(k), pool,
                                    origins[k], resources[k], jobs[k])
        if reveal is not None:
            return {"items": values, "canonical_key": k}
        items.append(entry)
        metadata[k] = metas
    result = dict(ok=True, items=items, total=total, offset=offset, has_more=offset + len(items) < total,
                  counts=counts, counts_by_state=counts, issues=idx.issues, selected_source=selected_source,
                  legacy_sources={"matched": len(idx.archive.rss), "unconfirmed": len(idx.archive.uncertain)})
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
        origins, resources, jobs = _work_data(conn, uid, [key])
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
