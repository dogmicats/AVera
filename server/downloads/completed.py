"""Summarize finished directions by work, not by physical copy."""
from __future__ import annotations

import json

from server.downloads import queue as q
from server.downloads.inboxes import explain
from server.downloads.planning import display
from server.ingest.inventory import inventory_scope


def _group_key(key):
    try:
        return q.work_key(key)
    except (AttributeError, ValueError):
        return ""


def listing(ctx, uid, *, offset=0, limit=30):
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        q.check_user(c, uid)
        admin = c.execute("SELECT role='admin' FROM users WHERE id=?", (uid,)).fetchone()[0]
        orders = [dict(x) for x in c.execute(
            "SELECT task_id,canonical_key,work_key,title,updated_at,state,provider,item_id,issue FROM download_tasks "
            "WHERE user_id=? AND state IN ('completed','downloaded')", (uid,),
        )]
        local = []
        if admin:
            sql, params, _ = ctx.local_copies.visible_jobs(c, uid)
            local = [dict(x) for x in c.execute(sql + ") SELECT item_id,local_source_id,updated_at,title,"
                                                "target_name FROM visible WHERE observed='ready'", params)]
        if not orders and not local:
            return dict(items=[], total=0)
        denied = ctx.smart_groups.get_hidden_item_ids(user_id=uid)
        allowed = inventory_scope(ctx.db, uid)
        with ctx.db.catalog_db() as cat:
            works = {x["id"]: x["canonical_key"] for x in cat.execute(
                "SELECT id,canonical_key FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) "
                "OR canonical_key IN (SELECT value FROM json_each(?))",
                (json.dumps([v["item_id"] for v in local]), json.dumps([v["canonical_key"] for v in orders])),
            )}
            if allowed is not None:
                accessible = {r[0] for r in cat.execute(
                    "SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed)),),
                )}
                denied = denied | (works.keys() - accessible)
        hidden = {_group_key(k) for i, k in works.items() if i in denied and k}
        groups = {}

        def add(row, key, direction):
            wk = _group_key(key)
            if not wk or wk in hidden:
                return
            group = groups.setdefault(wk, dict(number=key, title=q.safe_text(row["title"], 150) or key,
                                               updated_at="", local=[], cloud=[]))
            group["updated_at"] = max(group["updated_at"], row["updated_at"])
            row.pop("title", None)
            if direction == "local":
                row["target_name"] = q.safe_text(row["target_name"], 96) or "本地媒体库"
            group[direction].append(row)

        for task in orders:
            add(task, task["canonical_key"], "cloud")
        for job in local:
            if job["item_id"] in works and job["item_id"] not in denied:
                add(job, works[job["item_id"]], "local")
        items = sorted(groups.values(), key=lambda v: (v["updated_at"],v["number"]), reverse=True)[offset:offset + limit]
        selected = [row for group in items for row in group["cloud"]]
        display(c, uid, selected)
        explain(ctx.downloads, c, uid, selected)
        for group in items:
            for task in group["cloud"]:
                task.pop("item_id", None)
                if task["issue"] == "owned_unconfirmed":
                    task.update(receipt_uncertain=True)
                    task.setdefault("reason", q.reason(task))
                task["already_present"] = task.pop("issue", "") in ("upgrade_owned", "owned_unconfirmed")
                task.pop("work_key", None)
            group["local"].sort(key=lambda v: v["updated_at"], reverse=True)
            group["cloud"].sort(key=lambda v: v["updated_at"], reverse=True)
        return dict(items=items, total=len(groups))
