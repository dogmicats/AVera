"""Shared ownership/intent gate for autonomous background queues.

First-principles rule:
Undecided subscription-only works (zero rows in ``catalog_sources`` AND not
explicitly marked in ``watch_later``) must NEVER consume automatic background
queues (chapters plot split, subtitle auto-fetch, vision still indexing, or
batch LLM metadata translation). Manual single-item triggers remain unaffected.
"""

from __future__ import annotations

from typing import Any

from server.db.connection import DatabaseManager


def owned_item_keys(db: DatabaseManager) -> set[str]:
    """Return canonical_keys that have at least one source in ``catalog_sources``."""
    with db.catalog_db() as cconn:
        return {
            str(r[0])
            for r in cconn.execute(
                "SELECT DISTINCT ci.canonical_key "
                "FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id"
            ).fetchall()
            if r[0]
        }


def wanted_item_keys(db: DatabaseManager) -> set[str]:
    """Return canonical_keys explicitly marked by the user in ``watch_later``."""
    with db.user_db() as uconn:
        tbl = uconn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='watch_later'"
        ).fetchone()
        if not tbl:
            return set()
        return {
            str(r[0])
            for r in uconn.execute("SELECT DISTINCT canonical_key FROM watch_later").fetchall()
            if r[0]
        }


def auto_queue_eligible_keys(db: DatabaseManager) -> set[str]:
    """Canonical keys allowed into autonomous background queues (owned ∪ watch_later)."""
    return owned_item_keys(db) | wanted_item_keys(db)


def is_auto_queue_eligible(db: DatabaseManager, canonical_key: str) -> bool:
    """Fast single-item eligibility check."""
    ck = str(canonical_key or "").strip()
    if not ck:
        return False
    with db.catalog_db() as cconn:
        row = cconn.execute(
            "SELECT 1 FROM catalog_items ci "
            "JOIN catalog_sources cs ON cs.item_id = ci.id "
            "WHERE ci.canonical_key = ? LIMIT 1",
            (ck,),
        ).fetchone()
        if row:
            return True
    with db.user_db() as uconn:
        tbl = uconn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='watch_later'"
        ).fetchone()
        if tbl:
            row = uconn.execute(
                "SELECT 1 FROM watch_later WHERE canonical_key = ? LIMIT 1",
                (ck,),
            ).fetchone()
            if row:
                return True
    return False
