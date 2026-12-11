"""Move user memory between catalog identities without discarding distinct records."""

from __future__ import annotations

import sqlite3

from server.db.connection import DatabaseManager


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def migrate_user_canonical_key(db: DatabaseManager, old_ck: str, new_ck: str) -> None:
    """Merge all canonical-key tables atomically; preserve each user's best progress/rating.

    Discover tables so optional AI/subtitle caches and older schemas are covered too.
    Unique relationships already present on the destination are deduplicated, while
    rows with independent identities (comments, annotations, events) keep their IDs.
    Unexpected constraints propagate, leaving the old catalog entry intact.
    """
    if old_ck == new_ck:
        return
    with db.user_db() as conn:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        for table in tables:
            name = str(table["name"])
            quoted = _quote(name)
            columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({quoted})")}
            if "canonical_key" not in columns:
                continue
            unique_keys = []
            for index in conn.execute(f"PRAGMA index_list({quoted})").fetchall():
                if index["unique"] and not index["partial"]:
                    key = [r["name"] for r in conn.execute(f"PRAGMA index_info({_quote(index['name'])})")]
                    if "canonical_key" in key and all(key):
                        unique_keys.append(key)
            rows = conn.execute(
                f"SELECT rowid AS _merge_rowid, * FROM {quoted} WHERE canonical_key = ?", (old_ck,)
            ).fetchall()
            for row in rows:
                try:
                    conn.execute(
                        f"UPDATE {quoted} SET canonical_key = ? WHERE rowid = ?",
                        (new_ck, row["_merge_rowid"]),
                    )
                    continue
                except sqlite3.IntegrityError:
                    # Only deduplicate a proven collision on the *new* identity.
                    dest = None
                    for key in unique_keys:
                        where = " AND ".join(f"{_quote(col)} IS ?" for col in key)
                        values = [new_ck if col == "canonical_key" else row[col] for col in key]
                        dest = conn.execute(
                            f"SELECT rowid AS _merge_rowid, * FROM {quoted} WHERE {where}", values
                        ).fetchone()
                        if dest is not None:
                            break
                    if dest is None:
                        raise
                updates = {}
                if name == "history":
                    for col in ("position", "duration", "finished", "client_ts", "played_at"):
                        if col in columns:
                            updates[col] = max(row[col], dest[col])
                    if "plays" in columns:
                        updates["plays"] = row["plays"] + dest["plays"]
                elif name == "user_ratings":
                    updates["score"] = max(row["score"], dest["score"])
                    if "updated_at" in columns:
                        updates["updated_at"] = max(row["updated_at"], dest["updated_at"])
                if updates:
                    assignments = ", ".join(f"{_quote(col)} = ?" for col in updates)
                    conn.execute(
                        f"UPDATE {quoted} SET {assignments} WHERE rowid = ?",
                        (*updates.values(), dest["_merge_rowid"]),
                    )
                conn.execute(f"DELETE FROM {quoted} WHERE rowid = ?", (row["_merge_rowid"],))
