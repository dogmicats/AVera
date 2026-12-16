"""One explicitly confirmed metadata row. No filesystem or personal-database writes."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException


def removal_revision(row: sqlite3.Row) -> str:
    """Tie a confirmation to the exact record on screen, even across same-second changes."""
    data = json.dumps(dict(row), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode()).hexdigest()


def retired(conn: sqlite3.Connection, iid: int) -> bool:
    # A retired current ID must never resolve as another film's legacy ID.
    return conn.execute("SELECT 1 FROM retired_catalog_ids WHERE id=?", (iid,)).fetchone() is not None


def _counts(conn, memberships):
    for membership in memberships:
        conn.execute("UPDATE smart_groups SET item_count=(SELECT COUNT(*) FROM group_members "
                     "WHERE group_id=smart_groups.id) WHERE id=?", (membership["group_id"],))


@dataclass
class _Prior:
    deadline: float
    user: int
    item: int
    key: str
    rows: dict[str, list[dict]]


class MetadataRemoval:
    """Short per-admin undo window on this server. No persisted copies of removed text."""
    WINDOW = 120
    LIMIT = 8
    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self):
        self._lock = threading.Lock()
        self._undo: dict[str, _Prior] = {}

    def _purge(self):
        now = time.monotonic()
        for key in list(self._undo):
            if self._undo[key].deadline <= now:
                del self._undo[key]

    @staticmethod
    def _snapshot(conn, row):
        iid, ck = row["id"], row["canonical_key"]
        tables = {"catalog_items": [dict(row)]}
        for table in ("item_actors", "item_completeness", "group_members"):
            tables[table] = [dict(r) for r in conn.execute(
                f"SELECT * FROM {table} WHERE item_id=?", (iid,))]
        tables["catalog_fts"] = [dict(r) for r in conn.execute(
            "SELECT rowid,* FROM catalog_fts WHERE rowid=? AND canonical_key=?", (iid, ck))]
        tables["scrape_raw_cache"] = [dict(r) for r in conn.execute(
            "SELECT * FROM scrape_raw_cache WHERE canonical_key=?", (ck,))]
        return tables

    def remove(self, db, uid: int, iid: int, expected: str) -> dict:
        with self._lock:
            self._purge()
            with db.catalog_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
                if row is None:
                    raise HTTPException(404, "这条资料已不在片库，请返回片库刷新。")
                if conn.execute("SELECT 1 FROM catalog_sources WHERE item_id=?", (iid,)).fetchone():
                    raise HTTPException(409, "这部作品已有片源或占位文件，已保留资料。请刷新后查看文件。")
                if not secrets.compare_digest(removal_revision(row), expected):
                    raise HTTPException(409, "资料已变化，没有删除。请刷新后重新核对。")
                ck = row["canonical_key"]
                rows = self._snapshot(conn, row)
                undoable = len(json.dumps(rows, ensure_ascii=False, default=str).encode()) <= self.MAX_BYTES
                conn.execute("DELETE FROM catalog_fts WHERE rowid=? AND canonical_key=?", (iid, ck))
                conn.execute("DELETE FROM scrape_raw_cache WHERE canonical_key=?", (ck,))
                conn.execute("INSERT INTO retired_catalog_ids(id) VALUES(?)", (iid,))
                conn.execute("DELETE FROM catalog_items WHERE id=?", (iid,))
                _counts(conn, rows["group_members"])
            if not undoable:
                return {"ok": True}
            while len(self._undo) >= self.LIMIT:
                self._undo.pop(next(iter(self._undo)))
            key = secrets.token_urlsafe(24)
            self._undo[key] = _Prior(time.monotonic() + self.WINDOW, uid, iid, ck, rows)
            return {"ok": True, "undo_key": key, "undo_seconds": self.WINDOW}

    def restore(self, db, uid: int, iid: int, key: str) -> dict:
        with self._lock:
            self._purge()
            old = self._undo.get(key)
            if not old or old.user != uid or old.item != iid:
                raise HTTPException(404, "这次撤销已不可用，请返回片库核对。")
            try:
                with db.catalog_db() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if not retired(conn, iid) or conn.execute(
                        "SELECT 1 FROM catalog_items WHERE id=? OR canonical_key=?", (iid, old.key)
                    ).fetchone():
                        raise HTTPException(409, "片库中已有新记录，未覆盖。请返回片库查看。")
                    # All table names are internal constants. Columns came from the
                    # same connection schema. Never consume record data from a client.
                    for table, rows in old.rows.items():
                        for row in rows:
                            columns = ", ".join(f'"{col}"' for col in row)
                            placeholders = ",".join("?" * len(row))
                            conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                                         tuple(row.values()))
                    conn.execute("DELETE FROM retired_catalog_ids WHERE id=?", (iid,))
                    _counts(conn, old.rows["group_members"])
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "关联资料已变化，未覆盖现有内容。请返回片库核对。") from exc
            del self._undo[key]
            return {"ok": True}
