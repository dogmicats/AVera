"""A private view across provider downloads and server-side local copies.

The count-only view returns no titles, targets, paths or provider identities.
A preview is read on demand, never by contacting a receiver or probing media.
"""
from __future__ import annotations

from server.downloads import observation, queue as q

LIMIT = 6
_CLOUD_LABELS = {
    "queued": "排队中", "sending": "正在提交", "submitted": "已提交", "running": "下载中",
    "waiting_login": "等待连接", "waiting_destination": "待选目录", "waiting_quota": "等待额度",
    "waiting_space": "等待空间", "waiting_resource": "等资源", "needs_review": "待核实",
    "downloaded": "云端完成，待入库", "completed": "已入库", "failed": "未完成",
}

# One ranking for totals and preview. Include at least one in-flight task and
# one actionable interruption even if the rest of the queue has thousands of items.
_CLOUD = f"""WITH jobs AS (
    SELECT id AS seq,*, EXISTS(SELECT 1 FROM download_rotations r
          WHERE r.task_id=download_tasks.task_id AND r.user_id=download_tasks.user_id
          AND r.outcome='parked') AS parked, CASE
        WHEN state='completed' THEN 4
        WHEN paused OR migration_hold THEN 3
        WHEN ({q.REVIEW_KIND})='waiting' THEN 2
        WHEN state='waiting_quota' AND issue NOT IN ('waiting_login','unavailable','folder_changed','receiver_changed','access') THEN 2
        WHEN state IN ('waiting_login','waiting_destination','waiting_resource',
                       'waiting_space','needs_review','failed')
             OR issue IN ('waiting_login','unavailable','folder_changed','selection_wait','upgrade_wait','upgrade_recheck') THEN 1
        WHEN state IN ('sending','submitted','running') THEN 0
        ELSE 2 END AS rank
    FROM download_tasks WHERE user_id=? AND state!='cancelled'
) """
_LOCAL = """, jobs AS (
    SELECT *, CASE WHEN observed='ready' THEN 4
                   WHEN observed='paused' THEN 3
                   WHEN observed IN ('failed','missing') THEN 1
                   WHEN observed IN ('copying','checking','indexing') THEN 0
                   ELSE 2 END AS rank FROM visible WHERE observed!='cancelled'
) """


def _bucket(rank):
    return 'done' if rank == 4 else 'attention' if rank in (1, 3) else 'active'


def _cloud(row, can, providers):
    key = row["state"]
    reason = q.reason(row)
    # Don't repeat a plain state, or the common setup action on every line.
    if not row["issue"] and (key in ("queued", "running", "sending", "submitted", "completed")
                             or (key == "waiting_login" and not row["account_ref"] and can)):
        reason = ""
    status = _CLOUD_LABELS.get(key, "状态待核实")
    if row.get("intermediate") and key in observation.LIVE:
        status = "中转排队 · 等待开始" if key=="submitted" else "中转执行中"
    provider = providers.get(row["provider"])
    setup = can and bool(provider) and (
        key in ("waiting_login", "waiting_destination") or row["issue"] in ("waiting_login", "folder_changed")
    )
    if row["migration_hold"]:
        status, reason, setup = "保留原单", "旧任务未交接，不会自动发送。", False
    elif row["paused"]:
        status, reason, setup = "已暂停", "继续后按原选择排队。", False
    elif key in q.WAIT and key != "waiting_resource" and provider and provider["state"] == "unavailable":
        status, reason, setup = "等待服务恢复", q.REASONS["unavailable"], True
    elif row["issue"] == "owned_unconfirmed" and row.get("inventory_checked_at"):
        ownership = "目标版本已入库" if row.get("matched_source_id") else "曾核实入库"
        response = {"failed": "网盘回报失败", "downloaded": "网盘已确认下载完成"}.get(
            row.get("remote_outcome"), "网盘回执未确认")
        status, setup = ownership + " · " + response, False
        reason = row.get("reason", reason)
    elif row["issue"] == "owned_unconfirmed":
        status, setup = "片库已有 · 网盘回执未知", False
    elif row["issue"] == "upgrade_recheck":
        status, setup = "等待版本核对", False
    elif row.get("parked") and row["issue"] in ("cancel_pending", "cancel_unknown"):
        status, reason = "中转已让位", "等原网盘确认结果，暂不改投或重发。"
    elif key == "needs_review" and row["rank"] == 2:
        status, reason = "等待自动核对", "片库有变化时会自动核对原目录，请勿重发。"
    elif row["issue"] in ("cancel_pending", "cancel_unknown"):
        status = "等待取消确认" if row["issue"] == "cancel_pending" else "取消结果待核实"
    elif row.get("observation"):
        info = row["observation"]
        status = {"waiting": "正在等空位", "stalled": "长时间无进展",
                  "unknown": "暂时无法核实"}.get(info["status"], status)
        reason = row.get("observed_reason", reason)
    if provider:
        name = q.safe_text(provider["name"], 48)
        if name:
            status = name + " · " + status
    title = q.safe_text(row["title"], 160) or q.safe_text(row["canonical_key"]) or "下载任务"
    mark = q.safe_text(row["target_mark"], 24)
    return dict(kind="cloud", id=row["task_id"], title=(title + " · " + mark if mark else title),
                status=status, detail=reason, bytes_done=0, bytes_total=0, rate_bps=None,
                progress=None if (row["issue"] in ("owned_unconfirmed", "upgrade_recheck")
                                  or key == "needs_review" and not row["progress"]
                                  or row.get("observation", {}).get("status") == "unknown" and not row["progress"])
                else row["progress"],
                actions=[a for a in q.actions(row) if a not in ("cancel", "dismiss")] if can else [], revision=row["revision"],
                needs_setup=setup, problem=row["rank"] == 1 and key in ("needs_review", "failed"),
                bucket=_bucket(row["rank"]))


def _local(row, service, targets):
    job = service._snapshot_job(row, targets)
    done, total = job["bytes_done"], job["bytes_total"]
    phase = job.get("phase")
    if phase == "checking":
        done = job.get("checked_bytes", 0)
    progress = min(100 if job["state"] == "ready" else 99, max(0, done * 100 // total)) if total > 0 else None
    if (job.get("outcome") or phase in ("verifying", "waiting_review", "probe", "indexing")
            or (job["state"] in ("checking", "indexing") and phase not in ("checking", "transferring"))):
        progress = None
    actions = []
    if job["can_pause"]:
        actions.append("pause")
    if job["can_retry"] and row["job_id"] != row["identity"]:
        actions.append("resume" if row["observed"] == "paused" else "retry")
    return dict(kind="local", id=job["job_id"], title=q.safe_text(job["title"], 160) or "本地保存",
                status="正在暂停" if job.get("pausing") else job["status_text"],
                detail=job["message"] or q.safe_text(job["target_name"], 48),
                progress=progress,
                bytes_done=done, bytes_total=total, rate_bps=job.get("rate_bps"),
                rate_kind=job.get("rate_kind"), eta_seconds=job.get("eta_seconds"), phase=job.get("phase"),
                actions=actions, revision=row["generation"], needs_setup=False, problem=row["rank"] == 1,
                bucket=_bucket(row["rank"]))


def _candidates(c, sql, args, local, totals, details):
    # The outer LIMIT is bounded per source, not per user's total history.
    groups = dict(c.execute(sql + "SELECT rank,count(*) FROM jobs GROUP BY rank", args))
    for rank, count in groups.items():
        totals[_bucket(rank)] += count
    if not details or not groups:
        return []
    order = ("seq" if local else "priority DESC, legacy_order IS NULL, legacy_order, seq")
    rows = []
    for rank in sorted(groups):
        # Keep a recent outcome if space permits. Never hide an active transfer for history.
        sort = order if rank in (0, 2) else "updated_at DESC, seq DESC"
        if rank == 1 and not local:
            sort = "state IN ('needs_review','failed') DESC, " + sort
        for index, row in enumerate(c.execute(
            sql + "SELECT * FROM jobs WHERE rank=? ORDER BY " + sort + " LIMIT ?",
            (*args, rank, 2 if rank == 4 else LIMIT),
        )):
            rows.append((rank, index, local, dict(row)))
    return rows


def snapshot(ctx, uid, *, details):
    center, local = ctx.downloads, ctx.local_copies
    entries = center.plugins.download_providers() if details else {}
    from server.downloads.rotation import GROUP
    totals = dict(active=0, attention=0, done=0)
    items = []
    setup = False
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        q.check_user(c, uid, write=False)
        role, download = c.execute("SELECT role,can_download FROM users WHERE id=?", (uid,)).fetchone()
        admin = role == "admin"
        can = admin or bool(download)
        rows = _candidates(c, _CLOUD, [uid], False, totals, details)
        required = c.execute("SELECT count(*) FROM download_tasks WHERE user_id=? AND ("+GROUP+")='action'",
                             (uid,)).fetchone()[0] if can else 0
        failed_total = c.execute("SELECT count(*) FROM download_tasks WHERE user_id=? AND state='failed' AND migration_hold=0",
                                 (uid,)).fetchone()[0] if can else 0
        if details and can:
            archived = {t["task_id"]: t for _, _, _, t in rows if t["issue"] == "owned_unconfirmed"}
            if archived:
                from server.downloads import inboxes, reconcile
                reconcile.explain(center, c, uid, archived, inboxes._roots(center.db, uid))
            _, roles = observation.queues(c, uid, entries)
            for _, _, _, rec in rows:
                rec["intermediate"] = bool(entries.get(rec["provider"],{}).get("rotation"))
                info = observation.describe(c, rec, entries.get(rec["provider"]), roles)
                if info:
                    item = q.present(rec)
                    observation.explain(item, info, rec["issue"])
                    rec.update(observation=info, observed_reason=item["reason"])
        if admin:
            sql, args, _ = local.visible_jobs(c, uid)
            local_jobs = sql + ")" + _LOCAL
            failed_local = c.execute(local_jobs+"SELECT count(*) FROM jobs WHERE rank=1",args).fetchone()[0]
            required += failed_local
            failed_total += failed_local
            rows += _candidates(c, local_jobs, args, True, totals, details)
    if details:
        providers = {}
        if can:
            # Use the very same scoped account information as the full center.
            services = center.listing(uid, limit=1)["providers"]
            providers = {p["id"]: p for p in services}
            setup = any(p["state"] in ("waiting_login", "unavailable") or
                        any(not folder["name"] for folder in p["destinations"]) for p in services)
        targets = local._targets(local._libraries()) if any(t[2] for t in rows) else {}
        # First representative per unresolved group, then interleave jobs from each queue.
        rows.sort(key=lambda t: (t[0] == 4, t[1] != 0, t[0], t[1], t[2]))
        for _, _, on_disk, row in rows[:LIMIT]:
            items.append(_local(row, local, targets) if on_disk else _cloud(row, can, providers))
    return dict(user_id=uid, active=totals["active"], attention=totals["attention"],
                can_local=admin, setup=setup, items=items,
                **({"requires_action": required} if required!=totals["attention"] else {}),
                **({"failed_count": failed_total} if failed_total else {}))
