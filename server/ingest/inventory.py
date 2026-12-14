"""Inventory evidence for subscriptions. Never probe disks or remote hosts on the read path."""

from __future__ import annotations

import json
from dataclasses import dataclass

from server.auth import parse_allowed_library_ids
from server.db.connection import DatabaseManager
from server.providers.base import compute_marks
from server.rbac import library_keys_for_ids


def inventory_scope(db: DatabaseManager, user_id: int) -> set[str] | None:
    """Background jobs do not have a request principal. Use the account's current grants."""
    with db.user_db() as conn:
        row = conn.execute("SELECT role, allowed_library_ids_json FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return None if user_id == 1 else set()  # Initial single-user bootstrap.
    ids = parse_allowed_library_ids(row["allowed_library_ids_json"])
    if row["role"] == "admin" or ids is None:
        return None
    return library_keys_for_ids(db, ids)


def source_condition(allowed: set[str] | None) -> tuple[str, tuple[str, ...]]:
    """SQL for alias cs. An offline file or remote provider ID still proves ownership."""
    sql = "(cs.file_path != '' OR cs.stream_ref != '' OR cs.external_id != '')"
    if allowed is None:
        return sql, ()
    return sql + " AND cs.library_key IN (SELECT value FROM json_each(?))", (json.dumps(sorted(allowed)),)


def owned_condition(allowed: set[str] | None) -> tuple[str, tuple[str, ...]]:
    """Correlated predicate for a catalog_items row aliased as ci."""
    sql, args = source_condition(allowed)
    return f"EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND {sql})", args


@dataclass(frozen=True)
class Edition:
    quality: int
    resolution: int
    subtitled: bool

    @classmethod
    def from_tags(cls, tags: list[str], external_sub: bool = False) -> Edition:
        marks = set(compute_marks(tags, has_external_sub=external_sub))
        upper = {str(t).upper() for t in tags}
        quality = 3 if marks & {"无码", "流出"} else 2 if "LTX" in marks else 1 if "破解" in marks else 0
        resolution = 2160 if "4K" in marks else 1080 if "1080P" in upper else 720 if "720P" in upper else 0
        return cls(quality, resolution, "中字" in marks)

    def meets(self, target: Edition) -> bool:
        # File size breaks ranking ties. It cannot replace a missing subtitle or resolution.
        return (self.quality >= target.quality and self.resolution >= target.resolution
                and (self.subtitled or not target.subtitled))
