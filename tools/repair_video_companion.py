"""Offline, single-record repair for a previously indexed bundled advertisement.

Call preview() first. apply() requires the reviewed digest AND an independently
verified backup of the stopped service. No filesystem or network media access.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
import sqlite3

from server.db.canonical import is_domain_companion, is_junk_ad_video, normalize_number


def _path(row):
    return PurePosixPath(row["file_path"].replace("\\", "/"))


def _proof(c, sid):
    row = c.execute(
        "SELECT s.*,i.canonical_key FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id "
        "WHERE s.id=? AND s.provider='local' AND s.is_strm=0", (sid,),
    ).fetchone()
    if not row or not is_domain_companion(row["file_path"], row["file_size"]):
        raise ValueError("该条目不是明确的附带视频。")
    others = c.execute(
        "SELECT * FROM catalog_sources WHERE item_id=? AND id<>? ORDER BY id", (row["item_id"], sid)
    ).fetchall()
    candidates = [s for s in others if s["library_key"] == row["library_key"] and s["is_online"]
                  and _path(s).parent == _path(row).parent and s["file_size"] > 16 * row["file_size"]
                  and not is_junk_ad_video(_path(s).name) and normalize_number(_path(s).stem) == row["canonical_key"]]
    if not candidates or normalize_number(_path(row).parent.name) != row["canonical_key"]:
        raise ValueError("未能确认同目录和同作品的正片，保留记录。")
    if c.execute(
        "SELECT 1 FROM local_copy_proofs WHERE origin_source_id=? OR local_source_id=? "
        "UNION ALL SELECT 1 FROM video_fingerprints WHERE source_id=? "
        "UNION ALL SELECT 1 FROM duplicate_candidates WHERE source_a_id=? OR source_b_id=? LIMIT 1", (sid,)*5,
    ).fetchone():
        raise ValueError("该记录已有其他用途，保留并复核。")
    payload = json.dumps([dict(row), [dict(s) for s in others]], sort_keys=True)
    return dict(digest=hashlib.sha256(payload.encode()).hexdigest(), siblings=len(others), item_id=row["item_id"])


def preview(db, sid):
    with db.catalog_db() as c:
        c.execute("BEGIN")
        return _proof(c, sid)


def apply(db, sid, *, expected_digest, backup_path):
    uri = backup_path.resolve(strict=True).as_uri() + "?mode=ro"
    backup = sqlite3.connect(uri, uri=True)
    try:
        backup.row_factory = sqlite3.Row
        if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok" or _proof(backup, sid)["digest"] != expected_digest:
            raise ValueError("回退副本与当前核对结果不符。")
    finally:
        backup.close()
    with db.user_db() as u, db.catalog_db() as c:
        u.execute("BEGIN IMMEDIATE")
        c.execute("BEGIN IMMEDIATE")
        if backup_path.samefile(c.execute("PRAGMA database_list").fetchone()[2]):
            raise ValueError("需要独立回退副本。")
        proof = _proof(c, sid)
        if proof["digest"] != expected_digest:
            raise ValueError("片源发生变化，请重新核对。")
        if u.execute("SELECT 1 FROM local_copy_jobs WHERE source_id=? OR local_source_id=?", (sid, sid)).fetchone():
            raise ValueError("片源已有保存任务，保留记录。")
        if c.execute("DELETE FROM catalog_sources WHERE id=? AND item_id=?", (sid, proof["item_id"])).rowcount != 1:
            raise ValueError("片源发生变化。")
        return proof
