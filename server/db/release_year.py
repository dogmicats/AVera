"""Shared inclusive release-year filter for browsing and saved groups."""

from __future__ import annotations

import json
import sqlite3


def year_bounds(lower: object, upper: object) -> tuple[str, str]:
    """Accept both the web client's strings and numeric saved filter values."""
    start, end = str(lower or "").strip(), str(upper or "").strip()
    return start if start.isdigit() else "", end if end.isdigit() else ""


def matches_release_year(release: object, start: str, end: str) -> bool:
    if not start and not end:
        return True
    year = str(release or "")[:4]
    if len(year) != 4 or not year.isdigit() or year == "0000":
        return False
    return (not start or year >= start) and (not end or year <= end)


def repair_group_years(conn: sqlite3.Connection) -> None:
    """Catalog v7. Intersect the old rule set without replaying personal filters as another user."""
    for gid, raw in conn.execute("SELECT id, filter_json FROM smart_groups").fetchall():
        try:
            spec = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(spec, dict):
            continue
        start, end = year_bounds(spec.get("year_from"), spec.get("year_to"))
        if not start and not end:
            continue
        members = conn.execute(
            "SELECT gm.item_id, ci.release_date FROM group_members gm "
            "JOIN catalog_items ci ON ci.id = gm.item_id "
            "WHERE gm.group_id = ? AND gm.membership_source = 'rule'", (gid,),
        )
        outside = [(gid, iid) for iid, date in members if not matches_release_year(date, start, end)]
        conn.executemany("DELETE FROM group_members WHERE group_id = ? AND item_id = ?", outside)
        conn.execute(
            "UPDATE smart_groups SET item_count = (SELECT COUNT(*) FROM group_members WHERE group_id = ?) "
            "WHERE id = ?", (gid, gid),
        )
