"""Safe status for the source owner. Never call a plugin while rendering a page."""
from __future__ import annotations

import json
import time

from server.ingest import work_records as works
from server.ingest.source_changes import stamp


_MESSAGES = {
    "verification_required": ("登录已失效，无法获取新内容。", "请在原站重新验证，再回来同步。"),
    "offline": ("暂时无法连接来源。", "连接恢复后再同步，无需重复登录。"),
    "partial": ("只收到部分资料，尚未确认完整清单。", "稍后再同步，会从上次进度继续。"),
    "stale": ("来源已有一段时间没有更新。", "请检查来源是否正常，再回来同步。"),
    "cache_only": ("暂时只有上次保存的清单。", "请核对来源状态，确认已更新后再同步。"),
    "blocked": ("此来源暂不可用。", "请检查来源是否启用以及账号授权。"),
    "rate_limited": ("来源暂时限制了访问频率。", "请等限制解除后再同步。"),
    "expiring": ("来源的登录即将到期。", "请在原站完成验证。"),
    "restoring": ("正在核对新资料和遗漏的作品。", "可以先离开，稍后回来查看。"),
}


def bindings(host):
    schedules = getattr(host, "_schedule_handlers", {}) or {}
    return {k: item["work_source"] for k, item in list(schedules.items()) if item.get("work_source")}


def restricted(c, host, uid):
    """Include dormant jobs so a removed plugin doesn't expose its history."""
    sources = bindings(host)
    jobs = {s.job for s in sources.values()}
    jobs.update(row[0] for row in c.execute("SELECT job_id FROM work_sync_sources"))
    account = works.account(c, uid) if uid else None
    if not account or account["role"] != "admin" or account["is_disabled"]:
        return jobs
    for source in sources.values():
        if source.owner == uid and c.execute(
            "SELECT 1 FROM plugin_registry WHERE plugin_id=? AND enabled=1 AND status='loaded' "
            "AND NOT EXISTS(SELECT 1 FROM work_sync_sources WHERE job_id=? AND scope!=?)",
            (source.plugin, source.job, source.scope),
        ).fetchone():
            jobs.discard(source.job)
    return jobs


def may_manage(db, host, uid, job):
    with db.user_db() as c:
        return job not in restricted(c, host, uid)


def _clock(value):
    return stamp(value) if value else ""


def may_sync(job, health):
    return bool(job["enabled"]) and health["status"] != "restoring" and not (
        health["status"] == "rate_limited" and health["retry_at"] and health["retry_at"] > stamp(time.time()))


def status(c, source, uid, job, *, now=None):
    from server.caretaker.service import _eligible_at, _parse_iso
    if source.owner != uid:
        raise PermissionError
    now = int(time.time()) if now is None else now
    record = c.execute("SELECT * FROM work_sync_sources WHERE scope=? AND user_id=?",
                       (source.scope, uid)).fetchone()
    row = dict(record) if record else {}
    stats = json.loads(row.get("receipt") or "{}")
    value = row.get("health", "cache_only")
    last = row.get("complete", 0)
    upstream = row.get("upstream", 0)
    expiry = row.get("expires", 0)
    job = dict(job)
    when = _parse_iso(job.get("last_run_at", ""))
    next_at = ""
    if when and job["enabled"] and job["schedule_mode"] != "manual":
        next_at = stamp(_eligible_at(when, job["schedule_mode"], int(job["sla_minutes"])).timestamp())
    in_flight = int(row.get("last_job", "").partition(".")[2] or 0) >= now
    if not job["enabled"]:
        value = "blocked"
    elif in_flight:
        value = "restoring"
    elif value == "restoring":
        value = "partial"
    elif value == "ok":
        if not upstream or not last or upstream != last or not row["imported"]:
            value = "cache_only"
        elif now - last > source.max_age or (expiry and expiry <= now):
            value = "stale"
        elif expiry and expiry <= now + min(48 * 3600, source.max_age * 2):
            value = "expiring"
    if value == "ok":
        added, fixed = stats.get("new_count", 0), stats.get("repaired_count", 0)
        message = f"新增 {added} 部" if added else "本次无新增"
        if fixed:
            message += f"，补齐或更新 {fixed} 部"
        tip = ""
    else:
        message, tip = _MESSAGES.get(value, _MESSAGES["partial"])
        if value == "verification_required" and source.recovery == "original":
            tip = "请在原来的登录工具中完成本人验证，更新清单后回来同步。"
        if not job["enabled"]:
            message, tip = "已暂停同步。", "在管家的后台任务中重新启用这个来源。"
        elif value == "cache_only" and not last and not row:
            message, tip = "尚未同步。", "可以立即同步，也可以等待下次自动检查。"
        if last and value not in ("expiring", "restoring"):
            message += "原有作品已保留。"
    unresolved = c.execute(
        "SELECT count(*) FROM work_unresolved u JOIN work_issue_details d USING(user_id,reference) "
        "WHERE u.user_id=? AND d.origin=? AND d.resolved_key='' AND u.channel='rss_forum'",
        (uid, source.origin)).fetchone()[0]
    # Display a trustworthy source time only after the library commit. An
    # adapter reading an old file advances observed_at but not source_ok_at.
    return dict(status=value, message=message, next_step=tip, source_ok_at=_clock(last),
                observed_at=_clock(row.get("returned")), imported_at=_clock(row.get("imported")),
                next_at=next_at, retry_at=_clock(row.get("retry_at")), has_snapshot=bool(last),
                new_count=stats.get("new_count"), repaired_count=stats.get("repaired_count"),
                unresolved=unresolved, held_link_count=stats.get("held_link_count"),
                unchanged_count=stats.get("unchanged_count"), visible_count=stats.get("visible_count"))


def feeds(c, host, uid, current, view):
    active = bindings(host)
    from server.ingest.work_intake import source_key
    from server.ingest.source_changes import CHANNEL
    excluded = restricted(c, host, uid)
    by_label = {(r["channel"],r["label"]): r for r in current}
    for origin, job in c.execute("SELECT origin,job_id FROM work_sync_sources WHERE user_id=?", (uid,)):
        if job in excluded or job not in active:
            # Do not claim that an old item arrival represents today's live
            # source, or offer a command from a different plugin of that name.
            feed = by_label.get((CHANNEL, origin))
            if feed:
                feed.pop("sync", None)
    for jid, source in active.items():
        if jid in excluded or source.owner != uid:
            continue
        job = c.execute("SELECT * FROM caretaker_jobs WHERE job_id=? AND category='plugin'", (jid,)).fetchone()
        if not job:
            continue
        health = status(c, source, uid, job)
        feed = by_label.get((CHANNEL, source.origin))
        if feed is None:
            feed = dict(channel=CHANNEL, key=source_key(uid, CHANNEL, source.origin), label=source.origin,
                        total=0, review=0, last_seen="")
            current.append(feed)
        # Use the same account view as the picker. Compilations have their own
        # tab, and a later skip or private group must not inflate these numbers.
        history = folded = 0
        for key, historical in c.execute(
            "SELECT canonical_key,historical FROM work_sync_entries WHERE scope=? "
            "AND outcome IN ('visible','tracking','owned')", (source.scope,)):
            group = view.groups.get(key)
            if group and group.state == "folded_compilation":
                folded += 1
            elif group and group.matches("") and historical:
                history += 1
        feed["history_count"] = history
        health["folded_count"] = folded
        health["visible_count"] = feed["total"]
        can = may_sync(job, health)
        feed["sync"] = dict(kind="plugin_job", job_id=jid, plugin_id=source.plugin,
                            last_sync_at=job["last_run_at"], last_ok_at=health["source_ok_at"],
                            last_summary=health["message"], last_error="", schedule_mode=job["schedule_mode"],
                            sla_minutes=job["sla_minutes"], health=health,
                            state="healthy" if health["status"] == "ok" else "needs_attention",
                            enabled=bool(job["enabled"]), can_sync=can, can_configure=True)
    return current
