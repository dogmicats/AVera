"""Immutable selection receipts joined to live per-account, per-file evidence."""
from collections import Counter
import json

from server.downloads.queue import safe_text
from server.ingest.local_copies import ISSUES, LABELS, needs_review

PAGE = 50


def history(service, owner, batch_id, offset, allowed):
    with service.db.user_db() as conn:
        conn.execute("BEGIN")
        batch = conn.execute(
            "SELECT * FROM local_copy_batches WHERE user_id=? AND (?=0 OR id=?) ORDER BY id DESC LIMIT 1",
            (owner, batch_id, batch_id)).fetchone()
        if not batch:
            return {"batch": None}
        key = batch["id"]
        older = conn.execute("SELECT max(id) FROM local_copy_batches WHERE user_id=? AND id<?",
                             (owner, key)).fetchone()[0]
        newer = conn.execute("SELECT min(id) FROM local_copy_batches WHERE user_id=? AND id>?",
                             (owner, key)).fetchone()[0]
        picks = json.loads(batch["selection_json"])
        ids = [p[1] for p in picks if p[1]]
        sql, args, _ = service.visible_jobs(conn, owner, allowed=allowed, job_ids=ids)
        jobs = {r["job_id"]: dict(r) for r in conn.execute(sql + ") SELECT * FROM visible", args)}
        page_ids = [r[1] for r in picks[offset:offset + PAGE] if r[1] in jobs]
        last = {r["job_id"]: r for r in conn.execute(
            "SELECT * FROM local_copy_interruptions WHERE user_id=? AND job_id IN "
            "(SELECT value FROM json_each(?)) ORDER BY generation", (owner, json.dumps(page_ids)))}
    outcomes, intake = Counter(), Counter()
    rows = []
    for pos, (disposition, jid, source_id) in enumerate(picks):
        intake[disposition] += 1
        task = jobs.get(jid)
        if task and task["source_id"] != source_id:
            task = None
        if task:
            state = task["observed"]
            if needs_review(task):
                state = "review"
        else:
            state = "rejected" if disposition == "rejected" else "removed"
        outcomes[state] += 1
        if not offset <= pos < offset + PAGE:
            continue
        label = {"ready": "已就绪", "review": "待核对原任务", "removed": "记录已移除",
                 "rejected": "未加入"}.get(state, LABELS.get(state, "待核对"))
        if state in ("checking", "indexing", "copying"):
            label = service._snapshot_job(task, None)["status_text"]
        item = {"position": pos+1, "intake": disposition, "status": label, "state": state,
                "title": task["title"] if task else f"所选版本 #{source_id}", "reason": ""}
        if task:
            item.update(item_id=task["item_id"], job_id=jid, method=task["method"], label=task["label"])
            if state == "missing":
                item["reason"] = ISSUES["missing"]
            elif state in ("failed", "paused", "review", "cancelled"):
                item["reason"] = ISSUES.get(task["failure"], "请在任务列表中核对。")
            event = last.get(jid)
            if event and event["generation"] < task["generation"]:
                item["previous"] = {"at": event["happened_at"],
                                    "reason": ISSUES.get(event["failure"], "上次未完成").split("。")[0]}
        elif state == "rejected":
            item["reason"] = ISSUES["changed"]
        rows.append(item)
    return {"batch": {"id": key, "created_at": batch["created_at"], "target": safe_text(batch["target_name"], 120),
                      "total": len(picks), "intake": dict(intake), "outcomes": dict(outcomes),
                      "items": rows, "older": older, "newer": newer, "offset": offset, "page_size": PAGE}}
