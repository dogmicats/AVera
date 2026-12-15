"""Manual single-source association. No filesystem or provider operations."""

from __future__ import annotations

import hashlib
import json

from server.db.connection import utc_now_iso
from server.ingest.inventory import source_condition
from server.providers.base import source_filename


def _manual(row):
    info = json.loads(row["media_info_json"] or "{}")
    mark = info.get("manual_assignment")
    return mark if isinstance(mark, dict) and mark.get("to") == row["item_id"] else {}


def _version(row):
    # A stale browser must not move a replacement file, another assignment
    # or a file that has since been reclassified.
    parts = [row[k] for k in ("id", "item_id", "library_key", "file_path", "file_size",
                              "oshash", "stream_ref", "updated_at", "canonical_key")]
    return hashlib.sha256(json.dumps([*parts, _manual(row)], sort_keys=True).encode()).hexdigest()[:24]


def _rows(conn, allowed, extra="", args=()):
    valid, params = source_condition(allowed)
    return conn.execute(
        "SELECT cs.*, ci.canonical_key, ci.title, ci.number, lib.name AS library "
        "FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id "
        "LEFT JOIN libraries lib ON lib.library_key=cs.library_key "
        "WHERE cs.provider IN ('local','strm') AND cs.file_path!='' AND " + valid +
        " AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
        "WHERE gm.item_id=cs.item_id AND sg.visibility_mode='private') " + extra,
        (*params, *args),
    )


def _card(row):
    return {
        "id": row["id"], "owner_id": row["item_id"], "title": row["title"],
        "number": row["number"] or row["canonical_key"], "file": source_filename(row["file_path"]),
        "library": row["library"] or "", "size": row["file_size"], "duration": row["duration_sec"],
        "version": _version(row), "is_strm": bool(row["is_strm"]), "assigned": bool(_manual(row)),
    }


def _target(conn, target_id):
    item = conn.execute(
        "SELECT id,canonical_key FROM catalog_items i WHERE id=? AND NOT EXISTS "
        "(SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
        "WHERE gm.item_id=i.id AND sg.visibility_mode='private')", (target_id,),
    ).fetchone()
    if not item:
        raise ValueError("条目不存在或在私密分组中。请核对片库后再试。")
    return item["canonical_key"]


def files_for(ctx, target_id, allowed, search, offset, *, pending_key=""):
    term = search.strip().casefold()
    with ctx.db.catalog_db() as conn:
        key = pending_key or _target(conn, target_id)
        assigned = [_card(r) for r in _rows(conn, allowed, "AND cs.item_id=?", (target_id,)) if _manual(r)]
        rows = []
        if term:
            for r in _rows(conn, allowed, "AND cs.item_id!=? AND cs.is_online=1 ORDER BY cs.id DESC", (target_id,)):
                name = source_filename(r["file_path"])
                if not any(term in str(value or "").casefold() for value in (name, r["title"], r["number"])):
                    continue
                if offset:
                    offset -= 1
                    continue
                rows.append(_card(r))
                if len(rows) == 21:
                    break
    return {"items": rows[:20], "more": len(rows) > 20, "assigned": assigned, "target": key}


def assign(ctx, user_id, allowed, target_id, *, source_id, version, target, undo=False, create_item=None):
    from server.ingest.local_copies import ACTIVE

    stale = "文件或归属已变化，请刷新后重新核对。"
    with ctx.db.user_db() as user:
        if user.execute(
            "SELECT 1 FROM local_copy_jobs WHERE (source_id=? OR local_source_id=?) "
            "AND state IN (SELECT value FROM json_each(?))", (source_id, source_id, json.dumps(ACTIVE)),
        ).fetchone():
            raise ValueError("此文件正在保存到本地库，等完成后再修改归属。")
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if create_item is not None:
            # A preview has no catalog id. The new item and the move commit (or roll back) together.
            if target_id or undo:
                raise ValueError(stale)
            target_id = create_item(conn)
        if _target(conn, target_id) != target:
            raise ValueError(stale)
        row = _rows(conn, allowed, "AND cs.id=?", (source_id,)).fetchone()
        if not row or _version(row) != version:
            raise ValueError(stale)
        old_id = row["item_id"]
        marker = _manual(row)
        info = json.loads(row["media_info_json"] or "{}")
        if undo:
            if old_id != target_id or not marker:
                raise ValueError(stale)
            destination = marker["from"]
            if _target(conn, destination) != marker["origin"]:
                raise ValueError("原条目已更名或合并。请从目标影片重新指定此文件。")
            info.pop("manual_assignment", None)
        else:
            if marker:
                raise ValueError("文件已手动指定。请先在当前条目的文件页撤销，再重新指定。")
            if old_id == target_id or not row["is_online"]:
                raise ValueError(stale)
            destination = target_id
            info["manual_assignment"] = {"from": old_id, "origin": row["canonical_key"], "to": target_id}
        conn.execute("UPDATE catalog_sources SET item_id=?, media_info_json=?, updated_at=? WHERE id=?",
                     (destination, json.dumps(info, ensure_ascii=False), utc_now_iso(), source_id))
        for iid in (old_id, destination):
            ctx.smart_groups.recompute_item(iid, user_id=user_id, connection=conn)
    ctx.query_builder.invalidate_snapshot()
    return {"ok": True, "item_id": destination, "old_item_id": old_id}
