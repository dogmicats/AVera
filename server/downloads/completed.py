"""Summarize finished directions by work, not by physical copy."""
from __future__ import annotations

import json

from server.downloads import queue
from server.downloads.inboxes import explain
from server.downloads.planning import display
from server.ingest.inventory import inventory_scope
from server.media.creator_titles import locked_title, presentation_title


def _group_key(key):
    try:
        return queue.work_key(key)
    except (AttributeError, ValueError):
        return ""


def _display_title(work):
    label = queue.safe_text(work["display_title"], 220)
    title = queue.safe_text(work["title"], 220)
    if not label and work["content_type"] == "cn_selfie" and not locked_title(work["locked_fields_json"]):
        label = presentation_title(title)
    return label or title


def listing(ctx, uid, *, offset=0, limit=30, q="", scope="all"):
    with ctx.db.user_db() as c:
        c.execute("BEGIN")
        queue.check_user(c, uid)
        admin = c.execute("SELECT role='admin' FROM users WHERE id=?", (uid,)).fetchone()[0]
        orders = [dict(x) for x in c.execute(
            "SELECT task_id,canonical_key,work_key,title,updated_at,state,provider,item_id,issue FROM download_tasks "
            "WHERE user_id=? AND state='completed'", (uid,),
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
            columns = {r[1] for r in cat.execute("PRAGMA table_info(catalog_items)")}
            label = "display_title" if "display_title" in columns else "'' AS display_title"
            works = {x["id"]: x for x in cat.execute(
                f"SELECT id,canonical_key,number,title,content_type,locked_fields_json,{label} "
                "FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) "
                "OR canonical_key IN (SELECT value FROM json_each(?))",
                (json.dumps([v["item_id"] for v in local + orders if v["item_id"]]),
                 json.dumps([v["canonical_key"] for v in orders])),
            )}
            if allowed is not None:
                accessible = {r[0] for r in cat.execute(
                    "SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed)),),
                )}
                denied = denied | (works.keys() - accessible)
        by_key = {v["canonical_key"]: v for v in works.values()}
        hidden = {_group_key(v["canonical_key"]) for i, v in works.items() if i in denied}
        groups = {}

        def add(row, direction):
            work = works.get(row["item_id"]) or by_key.get(row.get("canonical_key"))
            if row["item_id"] in denied or (work and work["id"] in denied) or (direction == "local" and not work):
                return
            key = work["canonical_key"] if work else row["canonical_key"]
            wk = _group_key(key)
            if not wk or wk in hidden:
                return
            if wk not in groups:
                title = queue.safe_text(row["title"], 150) or key
                number = (queue.safe_text(work["number"], 180) if work else "") or key
                groups[wk] = dict(number=number, title=title, item_id=work["id"] if work else None,
                                  display_title=(_display_title(work) if work else "") or title,
                                  updated_at="", local=[], cloud=[])
            group = groups[wk]
            group["updated_at"] = max(group["updated_at"], row["updated_at"])
            row.pop("title", None)
            if direction == "local":
                row["target_name"] = queue.safe_text(row["target_name"], 96) or "本地媒体库"
            group[direction].append(row)

        for task in orders:
            add(task, "cloud")
        for job in local:
            add(job, "local")
        needle = q.strip().casefold()
        filtered = [g for g in groups.values() if (scope == "all" or g[scope]) and
                    (not needle or any(needle in g[k].casefold() for k in ("number", "title", "display_title")))]
        items = sorted(filtered, key=lambda v: (v["updated_at"], v["number"]), reverse=True)[offset:offset + limit]
        selected = [row for group in items for row in group["cloud"]]
        display(c, uid, selected)
        explain(ctx.downloads, c, uid, selected)
        for group in items:
            for task in group["cloud"]:
                task.pop("item_id", None)
                if task["issue"] == "owned_unconfirmed":
                    task.update(receipt_uncertain=True)
                    task.setdefault("reason", queue.reason(task))
                task["already_present"] = task.pop("issue", "") in ("upgrade_owned", "owned_unconfirmed")
                task.pop("work_key", None)
            group["local"].sort(key=lambda v: v["updated_at"], reverse=True)
            group["cloud"].sort(key=lambda v: v["updated_at"], reverse=True)
        return dict(items=items, total=len(filtered))
