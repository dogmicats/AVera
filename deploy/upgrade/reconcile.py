"""Cross-database and cross-schema reconciliation basis for upgrades.

Only counts, digests and non-identifying commitments are kept. Paths, titles,
account references and other private values never leave this module.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import ExitStack, closing
from pathlib import Path

from .continuity import catalog_journal, personal_journal
from .packages import regular
from .plugins import PluginSnapshot

FORMAT = "avera-reconcile-v1"
_EMPTY_COMMITMENT = hashlib.sha256(b"avera-plugins-empty-v1").hexdigest()


class ReconciliationError(RuntimeError):
    """A cross-database or cross-schema reconciliation mismatch."""


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _rows_digest(rows) -> str:
    return hashlib.sha256(_canonical(rows)).hexdigest()


def _summary(rows) -> dict:
    return {"count": len(rows), "digest": _rows_digest(rows)}


def _select(db: sqlite3.Connection, table: str, columns: tuple[str, ...], statement: str):
    existing = {row[1] for row in db.execute("PRAGMA table_info(" + table + ")")}
    if not existing or not set(columns) <= existing:
        # Older layouts may predate a table or column; both sides of a
        # reconciliation see the same empty projection and stay comparable.
        return []
    return [tuple(row) for row in db.execute(statement)]


def _personal_rows(db, table, fields, timestamp):
    # Incremental imports use edit times to protect manual changes. Partial
    # early exports still need their original projection if no date exists.
    existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    if not set(fields) <= existing:
        return []
    if timestamp in existing:
        fields = (*fields, timestamp)
    return list(db.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY 1, 2"))


def _open(path: Path) -> sqlite3.Connection:
    regular(path)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=1")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("database")
    except Exception:
        conn.close()
        raise
    return conn


def capture_basis(data_root: Path, *, plugin_snapshot: PluginSnapshot | None = None) -> dict:
    catalog_path = data_root / "db" / "catalog.db"
    user_path = data_root / "db" / "user.db"
    try:
        with ExitStack() as stack:
            catalog = stack.enter_context(closing(_open(catalog_path)))
            user = stack.enter_context(closing(_open(user_path)))

            cver = catalog.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
            uver = user.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
            schema = {"catalog": int(cver), "user": int(uver)}

            libraries = _select(
                catalog, "libraries",
                ("library_key", "provider", "root_path", "read_only", "writeback_enabled"),
                "SELECT library_key, provider, root_path, read_only, writeback_enabled "
                "FROM libraries ORDER BY library_key")
            items = _select(
                catalog, "catalog_items", ("id", "canonical_key"),
                "SELECT id, canonical_key FROM catalog_items ORDER BY id")
            sources = _select(
                catalog, "catalog_sources",
                ("id", "item_id", "library_key", "provider", "is_online", "is_strm"),
                "SELECT id, item_id, library_key, provider, is_online, is_strm "
                "FROM catalog_sources ORDER BY id")
            catalog_section = {
                **catalog_journal(catalog, schema["catalog"]),
                "libraries": _summary(libraries),
                "catalog_items": _summary(items),
                "catalog_sources": _summary(sources),
            }

            users = _select(user, "users", ("id", "role", "is_disabled"),
                            "SELECT id, role, is_disabled FROM users ORDER BY id")
            favorites = _personal_rows(user, "favorites", ("user_id", "canonical_key"), "created_at")
            ratings = _personal_rows(user, "user_ratings", ("user_id", "canonical_key", "score"), "updated_at")
            history = _select(user, "history", ("user_id", "canonical_key", "position"),
                              "SELECT user_id, canonical_key, position FROM history ORDER BY 1, 2")
            tasks = _select(user, "download_tasks",
                            ("user_id", "task_id", "state", "request_id", "remote_id", "revision"),
                            "SELECT user_id, task_id, state, request_id, remote_id, revision "
                            "FROM download_tasks ORDER BY task_id")
            local = _select(user, "local_copy_jobs",
                            ("user_id", "job_id", "item_id", "source_id", "state"),
                            "SELECT user_id, job_id, item_id, source_id, state "
                            "FROM local_copy_jobs ORDER BY job_id")
            reading = _select(user, "reading_jobs", ("user_id", "ticket", "canonical_key", "state"),
                              "SELECT user_id, ticket, canonical_key, state "
                              "FROM reading_jobs ORDER BY ticket")
            registry = _select(user, "plugin_registry",
                               ("plugin_id", "version", "slot", "status", "enabled"),
                               "SELECT plugin_id, version, slot, status, enabled "
                               "FROM plugin_registry ORDER BY plugin_id")
            user_section = {
                **personal_journal(user, schema["user"]),
                "users": _summary(users),
                "favorites": _summary(favorites),
                "user_ratings": _summary(ratings),
                "history": _summary(history),
                "download_tasks": _summary(tasks),
                "local_copy_jobs": _summary(local),
                "reading_jobs": _summary(reading),
                "plugin_registry": _summary(registry),
            }

            item_ids = {row[0] for row in items}
            item_keys = {row[1] for row in items}
            source_ids = {row[0] for row in sources}
            cross_db = {
                "matched_favorites": sum(1 for row in favorites if row[1] in item_keys),
                "matched_ratings": sum(1 for row in ratings if row[1] in item_keys),
                "matched_history": sum(1 for row in history if row[1] in item_keys),
                "matched_local_copies": sum(
                    1 for row in local if row[2] in item_ids and row[3] in source_ids),
            }
    except ReconciliationError:
        raise
    except Exception:
        raise ReconciliationError("双库对账读取失败。") from None

    if plugin_snapshot is not None:
        plugins = plugin_snapshot.public_summary()
    else:
        plugins = {"count": 0, "orders_count": 0, "orders_commitment": "",
                   "commitment": _EMPTY_COMMITMENT}
    core = {
        "format": FORMAT,
        "schema": schema,
        "catalog": catalog_section,
        "user": user_section,
        "cross_db": cross_db,
        "plugins": plugins,
    }
    return dict(core, digest=hashlib.sha256(_canonical(core)).hexdigest())


def verify_reconciliation(before: dict, after: dict, *, mode: str = "upgrade") -> None:
    if mode not in ("upgrade", "rollback"):
        raise ValueError("mode")
    if mode == "rollback":
        if after != before:
            raise ReconciliationError("回退后双库或插件对账不一致。")
        return
    if (int(after["schema"]["catalog"]) < int(before["schema"]["catalog"])
            or int(after["schema"]["user"]) < int(before["schema"]["user"])):
        raise ReconciliationError("升级后对账不一致：schema。")
    for category in ("catalog", "user", "cross_db", "plugins"):
        if after[category] != before[category]:
            raise ReconciliationError("升级后对账不一致：" + category + "。")


def assess_downgrade(current: dict, target_schema: dict[str, int]) -> dict:
    blocked = [key for key in ("catalog", "user")
               if int(current["schema"][key]) > int(target_schema[key])]
    preserved_counts = {key: current["user"][key]["count"] for key in (
        "favorites", "user_ratings", "history", "download_tasks", "reading_jobs")}
    if not blocked:
        message = "目标版本与当前数据结构兼容，可保留新增记录安全回退。"
    else:
        message = "目标版本数据结构旧于当前版本，直接回退可能无法读取新数据；已保留最新状态。"
    return {
        "lossless": not blocked,
        "blocked_dbs": blocked,
        "current_schema": dict(current["schema"]),
        "target_schema": dict(target_schema),
        "preserved_counts": preserved_counts,
        "message": message,
    }
