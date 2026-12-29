"""Owner-only provenance and explicit resolution of an ambiguous subscription clue.

Confirmation is intentionally unable to transfer the post's text, artwork, claim,
resource links or any download permission. Those require separate evidence.
"""
from __future__ import annotations

from collections import Counter
import hashlib

from server.db.canonical import codes_equivalent
from server.db.connection import utc_now_iso
from server.domains.radar_shelf import number_key
from server.ingest import work_records as works
from server.ingest import work_index
from server.ingest.work_cards import index, denied_keys


_ISSUES = """FROM work_unresolved i LEFT JOIN work_issue_details d
             ON i.user_id=d.user_id AND i.reference=d.reference
             WHERE i.user_id=? AND coalesce(d.resolved_key,'')=''"""
_COLUMNS = """SELECT i.reference,i.channel,i.reason,i.title,i.seen_at,d.origin,d.suggested """
_MESSAGES = {
    "permission": "未获准保存资料。请先检查本人的片库编辑权限，再核对作品编号。",
    "identity": "作品编号缺失或同一帖提到多部。确认一部的编号即可建档，其他作品与链接不会跟着合并。",
}


def _rev(uid, row):
    return hashlib.sha256(works.dumps([uid, *row]).encode()).hexdigest()


def _sources(c, uid):
    return c.execute("SELECT channel,origin,canonical_key,last_seen FROM work_origins WHERE user_id=? "
                     "ORDER BY channel,origin,canonical_key", (uid,))


def source_groups(c, uid, view):
    buckets = {}
    for channel, label, key, last_seen in _sources(c, uid):
        group = view.groups.get(key)
        if not group or not group.matches("") or not works.text(label):
            continue
        pair = channel, label
        if pair not in buckets:
            buckets[pair] = dict(key=source_key(uid, *pair), channel=channel, label=label, total=0, review=0, last_seen="")
        data = buckets[pair]
        data["total"] += 1
        data["review"] += int(group.matches("review"))
        if last_seen and str(last_seen) > data["last_seen"]:
            data["last_seen"] = str(last_seen)
    return sorted(buckets.values(), key=lambda d: (-d["review"], -d["total"], d["label"], d["key"]))


def _attach_sync_status(ctx, c, uid, feeds, view):
    from server.ingest import source_health
    if not feeds:
        return source_health.feeds(c, ctx.plugins, uid, feeds, view)
    u_row = c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
    is_admin = bool(u_row and str(u_row["role"] or "") == "admin")

    # Map plugin display name -> scheduled caretaker job (if any)
    plugin_jobs_by_name = {}
    sched_handlers = getattr(ctx.plugins, "_schedule_handlers", None) or {}
    if sched_handlers:
        by_pid = {}
        for jid, meta in sched_handlers.items():
            if meta.get("work_source"):
                # Scoped subscriptions are attached by identity after this
                # backwards-compatible lookup, never by a display-name match.
                continue
            pid = str(meta.get("plugin_id") or "")
            if pid and pid not in by_pid:
                by_pid[pid] = jid
        if by_pid:
            job_rows = {
                r["job_id"]: dict(r)
                for r in c.execute(
                    "SELECT job_id,name,category,enabled,schedule_mode,sla_minutes,state,"
                    "last_run_at,last_ok_at,last_summary,last_error FROM caretaker_jobs WHERE category='plugin'"
                )
            }
            for r in c.execute("SELECT plugin_id,name FROM plugin_registry WHERE enabled=1"):
                pid = str(r["plugin_id"] or "")
                pname = str(r["name"] or "").strip()
                jid = by_pid.get(pid)
                if pname and jid and jid in job_rows:
                    plugin_jobs_by_name[pname] = (pid, job_rows[jid])

    # Map actor target_value (casefolded) -> radar_subscriptions + radar_checks row for this user
    radar_subs = {}
    has_checks = bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='radar_checks'").fetchone())
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='radar_subscriptions'").fetchone():
        if has_checks:
            sql = (
                "SELECT s.id,s.kind,s.target_value,"
                "coalesce(rc.last_sync,'') AS last_sync,coalesce(rc.last_attempt,'') AS last_attempt,"
                "coalesce(rc.last_status,'never') AS last_status,coalesce(rc.last_error,'') AS last_error,"
                "coalesce(rc.last_fetched,0) AS last_fetched,coalesce(rc.last_added,0) AS last_added "
                "FROM radar_subscriptions s LEFT JOIN radar_checks rc USING(user_id,kind,target_value) "
                "WHERE s.user_id=? AND s.kind='actor'"
            )
        else:
            sql = (
                "SELECT id,kind,target_value,'' AS last_sync,'' AS last_attempt,'never' AS last_status,"
                "'' AS last_error,0 AS last_fetched,0 AS last_added "
                "FROM radar_subscriptions WHERE user_id=? AND kind='actor'"
            )
        for r in c.execute(sql, (uid,)):
            tv = str(r["target_value"] or "").strip()
            if tv:
                radar_subs[tv.casefold()] = dict(r)
    if has_checks:
        for r in c.execute(
            "SELECT 0 AS id,kind,target_value,coalesce(last_sync,'') AS last_sync,"
            "coalesce(last_attempt,'') AS last_attempt,coalesce(last_status,'never') AS last_status,"
            "coalesce(last_error,'') AS last_error,coalesce(last_fetched,0) AS last_fetched,"
            "coalesce(last_added,0) AS last_added FROM radar_checks WHERE user_id=? AND kind='actor'",
            (uid,),
        ):
            tv = str(r["target_value"] or "").strip()
            if tv and tv.casefold() not in radar_subs:
                radar_subs[tv.casefold()] = dict(r)

    for feed in feeds:
        label = str(feed.get("label") or "").strip()
        if label in plugin_jobs_by_name:
            pid, job = plugin_jobs_by_name[label]
            feed["sync"] = {
                "kind": "plugin_job",
                "job_id": job["job_id"],
                "plugin_id": pid,
                "last_sync_at": job.get("last_run_at") or "",
                "last_ok_at": job.get("last_ok_at") or "",
                "last_summary": job.get("last_summary") or "",
                "last_error": job.get("last_error") or "",
                "schedule_mode": job.get("schedule_mode") or "night_only",
                "sla_minutes": int(job.get("sla_minutes") or 360),
                "state": job.get("state") or "healthy",
                "enabled": bool(job.get("enabled")),
                "can_sync": is_admin,
                "can_configure": is_admin,
            }
            continue
        actor_name = ""
        for pfx in ("演员追更 · ", "演员追更·"):
            if label.startswith(pfx):
                actor_name = label[len(pfx):].strip()
                break
        if actor_name and actor_name.casefold() in radar_subs:
            sub = radar_subs[actor_name.casefold()]
            fetched = sub.get("last_fetched")
            added = sub.get("last_added")
            summary = ""
            if fetched is not None or added is not None:
                summary = f"上次查到 {int(fetched or 0)} 条，新增 {int(added or 0)} 部"
            feed["sync"] = {
                "kind": "actor_radar",
                "sub_id": sub["id"],
                "actor_name": sub["target_value"],
                "last_sync_at": sub.get("last_attempt") or sub.get("last_sync") or "",
                "last_ok_at": sub.get("last_sync") or "",
                "last_summary": summary,
                "last_error": sub.get("last_error") or "",
                "last_status": sub.get("last_status") or "never",
                "schedule_mode": "night_only",
                "sla_minutes": 1440,
                "state": "needs_attention" if sub.get("last_status") == "error" else "healthy",
                "enabled": True,
                "can_sync": True,
                "can_configure": False,
            }
            continue
        feed["sync"] = {
            "kind": "passive",
            "last_sync_at": feed.get("last_seen") or "",
            "last_ok_at": feed.get("last_seen") or "",
            "last_summary": "",
            "last_error": "",
            "schedule_mode": "",
            "sla_minutes": 0,
            "state": "healthy",
            "enabled": True,
            "can_sync": False,
            "can_configure": False,
        }
    return source_health.feeds(c, ctx.plugins, uid, feeds, view)


def source_key(uid, channel, origin):
    return "@feed." + hashlib.sha256(works.dumps([uid, channel, origin]).encode()).hexdigest()[:24]


def filter_feed(c, uid, view, selected):
    """Filter before counting and paging. A display feed is never a writable channel."""
    pair = next(((ch, label) for ch, label in c.execute(
        "SELECT DISTINCT channel,origin FROM work_origins WHERE user_id=?", (uid,))
        if source_key(uid, ch, label) == selected), None)
    if not pair:
        view.matches = set()
        return ""
    keys = {k for k, in c.execute(
        "SELECT canonical_key FROM work_origins WHERE user_id=? AND channel=? AND origin=?", (uid, *pair))}
    if pair[0] == "rss_forum":
        from server.ingest.source_changes import stamp
        for key, at, historical in c.execute(
                "SELECT e.canonical_key,e.changed,e.historical FROM work_sync_entries e "
                "JOIN work_sync_sources s USING(scope) WHERE s.user_id=? AND s.origin=? "
                "AND e.outcome IN ('visible','tracking','owned')", (uid, pair[1])):
            group = view.groups.get(key)
            if group and key in keys:
                group.stamp = group.first = stamp(at)
                group.backfill = bool(historical)
    view.matches = keys if view.matches is None else view.matches.intersection(keys)
    return works.text(pair[1], 80)


def filtered_counts(view, channel):
    counts = Counter()
    for group in view.groups.values():
        if channel and channel not in group.channels:
            continue
        if view.matches is not None and group.key not in view.matches:
            continue
        counts[group.state] += 1
        for state in ("recent", "history", "review"):
            if group.matches(state):
                counts[state] += 1
    for state in ("recent", "history", "review", "wanted", "folded_compilation"):
        counts.setdefault(state, 0)
    return counts


def extract_intake_candidates(title: str, raw_suggested: str = "") -> list[str]:
    from server.ingest.pool import extract_all_numbers
    normalized = number_key(raw_suggested)
    candidates = extract_all_numbers(f"{normalized} {raw_suggested} {title}")
    result = []
    for candidate in candidates:
        key = number_key(candidate)
        if key and not any(codes_equivalent(key, existing) for existing in result):
            result.append(key)
    return result


def describe(ctx, uid, offset, limit, *, kind="all"):
    if kind not in ("all", "single", "multi", "none"):
        raise ValueError("无效的核对类型。")
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        can = works.can_archive(works.account(c, uid))
        view = index(ctx.pool, c, uid)
        rows = c.execute(_COLUMNS + _ISSUES + " ORDER BY i.seen_at DESC,i.reference", (uid,)).fetchall()
        prepared = []
        counts = Counter()
        for row in rows:
            candidates = extract_intake_candidates(row["title"] or "", row["suggested"] or "")
            rkind = "single" if len(candidates) == 1 else "multi" if candidates else "none"
            counts[rkind] += 1
            if kind == "all" or kind == rkind:
                prepared.append((row, candidates, rkind))
        total = len(prepared)
        items = []
        for row, candidates, rkind in prepared[offset:offset + limit]:
            items.append(dict(ref=row["reference"], revision=_rev(uid, row), seen_at=row["seen_at"],
                              title=works.text(row["title"], 180) or "缺少可靠作品编号",
                              source=works.text(row["origin"], 80) or works.label(row["channel"]),
                              suggested=row["suggested"] or (candidates[0] if rkind == "single" else ""), can_confirm=can,
                              candidates=candidates[:5], resolution_kind=rkind, can_dismiss=True,
                              message=(_MESSAGES["permission"] if row["reason"] == "permission" else
                                       f"已自动识别番号 {candidates[0]}，可一键采纳收录" if rkind == "single" else
                                       "标题含多个番号，点选需要的一部即可收录，或直接忽略" if rkind == "multi" else
                                       "未检测到标准番号（多为特典、合集或活动帖），不需要可直接忽略")))
        feeds = _attach_sync_status(ctx, c, uid, source_groups(c, uid, view), view)
        return dict(feeds=feeds, items=items, total=total, has_more=offset + len(items) < total,
                    history_conflicts=view.counts["needs_review"], summary=dict(total=len(rows), single_count=counts["single"], multi_count=counts["multi"], none_count=counts["none"]))


def dismiss(ctx, uid, reference, revision=""):
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(_COLUMNS + _ISSUES + " AND i.reference=?", (uid, reference)).fetchone()
        if not row or revision and _rev(uid, row) != revision:
            raise ValueError("线索已更新或已处理，请刷新后再核对。")
        c.execute("INSERT INTO work_issue_details VALUES(?,?,?,'',?,?) ON CONFLICT(user_id,reference) DO UPDATE SET resolved_key=excluded.resolved_key,resolved_at=excluded.resolved_at",
                  (uid, reference, works.text(row["origin"], 80), "__dismissed__", utc_now_iso()))
    return dict(ok=True, dismissed=True, ref=reference)


def batch_resolve(ctx, uid, action, targets):
    if action not in ("confirm_single", "dismiss_none", "dismiss_all"):
        raise ValueError("无效的批量操作。")
    if not isinstance(targets, list) or len(targets) > 80:
        raise ValueError("请提供当前预览的线索及版本。")
    seen = set()
    for target in targets:
        if (not isinstance(target, dict) or not isinstance(target.get("id"), str)
                or not target["id"] or not isinstance(target.get("revision"), str)
                or not target["revision"] or target["id"] in seen):
            raise ValueError("线索目标或版本无效，请刷新后重试。")
        seen.add(target["id"])
    with ctx.db.user_db() as c:
        rows = {row["reference"]: row for row in c.execute(_COLUMNS + _ISSUES, (uid,))
                if row["reference"] in seen}
    resolved = skipped = dismissed = 0
    for target in targets:
        row = rows.get(target["id"])
        if not row or _rev(uid, row) != target["revision"]:
            skipped += 1
            continue
        candidates = extract_intake_candidates(row["title"] or "", row["suggested"] or "")
        try:
            if action == "confirm_single" and len(candidates) == 1:
                confirm(ctx, uid, row["reference"], _rev(uid, row), candidates[0])
                resolved += 1
            elif action == "dismiss_all" or action == "dismiss_none" and not candidates:
                dismiss(ctx, uid, row["reference"], _rev(uid, row))
                dismissed += 1
            else:
                skipped += 1
        except (ValueError, PermissionError):
            skipped += 1
    with ctx.db.user_db() as c:
        remaining = c.execute("SELECT count(*) " + _ISSUES, (uid,)).fetchone()[0]
    return dict(ok=True, action=action, resolved=resolved, confirmed=resolved,
                dismissed=dismissed, skipped=skipped, remaining=remaining)


def confirm(ctx, uid, reference, revision, number):
    key = number_key(number)
    if not key:
        raise ValueError("请只填写一个可确认的作品编号，无法判断时可先保留线索。")
    now = utc_now_iso()
    prior = ctx.plugins.review_history(uid, [key])
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not works.can_archive(works.account(c, uid)):
            raise PermissionError("当前账号不能正式收录，请先核对片库权限。")
        row = c.execute(_COLUMNS + _ISSUES + " AND i.reference=?", (uid, reference)).fetchone()
        if not row or _rev(uid, row) != revision:
            raise ValueError("线索已更新或已处理，请刷新后再核对。")
        if (row["suggested"] and row["reason"] == "permission" and key != row["suggested"]):
            raise ValueError("这条线索已有确定的作品编号，请按原编号重试。")
        denied = denied_keys(ctx.db, uid)
        hidden = c.execute("SELECT canonical_key FROM personal_hidden_metadata WHERE user_id=? "
                           "UNION SELECT canonical_key FROM tombstone_ledger WHERE user_id=?", (uid, uid))
        if any(codes_equivalent(key, value) for value in denied) or any(codes_equivalent(key, row[0]) for row in hidden):
            raise ValueError("无法收录这部作品。请检查本人的隐藏或跳过记录及可访问的片库。")
        with ctx.db.catalog_db() as cat:
            reused = cat.execute("SELECT 1 FROM catalog_items WHERE canonical_key=?", (key,)).fetchone() is not None
        origin = works.text(row["origin"], 80) or works.label(row["channel"])
        owned = ctx.pool._inventory_snapshot(uid, {key}).get(key)
        added = works.remember(c, uid, key, {}, origin, now, reused=reused)
        works.note_origin(c, uid, key, row["channel"], origin, "", "", [], row["seen_at"] or now)
        # Keep the previously chosen goal, old task and explicit skips, even when
        # a different source supplies another clue for the same work.
        if not owned and not c.execute(
            "SELECT 1 FROM subscription_pool_items WHERE user_id=? AND canonical_key=? "
            "UNION SELECT 1 FROM work_decisions WHERE user_id=? AND canonical_key=?", (uid, key, uid, key)
        ).fetchone():
            stage = work_index.prior_stages(c, uid, {key}, prior).get(key)
            if stage:
                work_index.remember_history(c, uid, key, prior.get(key, ()), now)
            if stage != "ignored":
                c.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,"
                          "updated_at,meta_json) VALUES(?,?,?,'pending',?,?,?)",
                          (uid, key, row["channel"], now, now, works.dumps({"feed_name": origin})))
        c.execute("INSERT INTO work_issue_details VALUES(?,?,?,'',?,?) ON CONFLICT(user_id,reference) DO UPDATE "
                  "SET resolved_key=excluded.resolved_key,resolved_at=excluded.resolved_at",
                  (uid, reference, origin, key, now))
    return dict(canonical_key=key, added=added)
