"""Account-specific, reversible hiding of unowned catalog records.

A preference is inert whenever the work has *any* source, even an offline
one. It never changes a skip decision, source, group or shared metadata.
"""
from __future__ import annotations

import json
import sqlite3

from server.db.connection import utc_now_iso
from server.db.text_norm import norm_query
from server.ingest.inventory import source_condition


def _matching(catalog, pairs, *, details=False):
    if not pairs:
        return []
    owned, args = source_condition(None)
    cols = "ci.id,ci.canonical_key,ci.number,ci.title" if details else "ci.id,ci.canonical_key"
    return catalog.execute(
        f"SELECT {cols} FROM json_each(?) h JOIN catalog_items ci ON ci.id=json_extract(h.value,'$[0]') "
        "AND ci.canonical_key=json_extract(h.value,'$[1]') WHERE NOT EXISTS ("
        "SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND " + owned + ")",
        (json.dumps(pairs, ensure_ascii=False), *args),
    ).fetchall()


def _entries(db, uid, *, details=False):
    if type(uid) is not int or uid < 1:
        return []
    with db.user_db() as c:
        pairs = [tuple(r) for r in c.execute(
            "SELECT item_id,canonical_key FROM personal_hidden_metadata WHERE user_id=?", (uid,),
        )]
    if not pairs:
        return []
    with db.catalog_db() as cat:
        return _matching(cat, pairs, details=details)


def active_ids(db, uid):
    if type(uid) is not int or uid < 1:
        return set()
    # Keep the owner and identity check inside one SQLite statement. Explicit
    # main.* references are essential: personal overlays are NOT shared rows.
    owned, args = source_condition(None)
    with db.catalog_for_user(uid) as cat:
        row = cat.execute(
            "SELECT json_group_array(ci.id) FROM personal.personal_hidden_metadata h "
            "JOIN main.catalog_items ci ON ci.id=h.item_id AND ci.canonical_key=h.canonical_key "
            "WHERE h.user_id=? AND NOT EXISTS (SELECT 1 FROM main.catalog_sources cs "
            "WHERE cs.item_id=ci.id AND " + owned + ")",
            (uid, *args),
        ).fetchone()
    return set(json.loads(row[0]))


def remember(c: sqlite3.Connection, catalog: sqlite3.Connection, uid, pairs):
    """Offline maintenance only. Caller verifies the exact set before committing."""
    if type(uid) is not int or uid < 1 or not c.in_transaction:
        raise ValueError("请先核对账号并开启保存事务。")
    if not c.execute("SELECT 1 FROM users WHERE id=? AND is_disabled=0", (uid,)).fetchone():
        raise ValueError("该账号目前不可用。")
    expected = list(pairs)
    selected = set(expected)
    if (not expected or len(selected) != len(expected)
            or selected != {tuple(r) for r in _matching(catalog, expected)}):
        raise ValueError("片库或选择有变化，本次没有隐藏资料。")
    before = c.total_changes
    when = utc_now_iso()
    c.executemany(
        "INSERT INTO personal_hidden_metadata(user_id,item_id,canonical_key,hidden_at) VALUES (?,?,?,?) "
        "ON CONFLICT(user_id,item_id,canonical_key) DO NOTHING",
        ((uid, iid, ck, when) for iid, ck in expected),
    )
    return c.total_changes - before


def listing(db, uid, private_ids, query, offset):
    needle = norm_query(query).casefold()
    rows = []
    for iid, key, number, title in _entries(db, uid, details=True):
        if iid in private_ids:
            continue
        if needle and not any(needle in norm_query(v or "").casefold() for v in (key, number, title)):
            continue
        rows.append({"id": iid, "canonical_key": key, "number": number or "", "title": title or ""})
    rows.sort(key=lambda r: (r["number"] or r["canonical_key"], r["id"]))
    return {"items": rows[offset:offset+30], "total": len(rows), "offset": offset}


def restore(db, uid, iid, private_ids):
    if iid in private_ids:
        return False
    with db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        pairs = [tuple(r) for r in c.execute(
            "SELECT item_id,canonical_key FROM personal_hidden_metadata WHERE user_id=? AND item_id=?",
            (uid, iid),
        )]
        with db.catalog_db() as cat:
            matched = _matching(cat, pairs)
        if len(matched) != 1:
            return False
        return c.execute(
            "DELETE FROM personal_hidden_metadata WHERE user_id=? AND item_id=? AND canonical_key=?",
            (uid, *matched[0]),
        ).rowcount == 1
