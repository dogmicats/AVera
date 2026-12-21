"""Exact, many-to-many performer spellings shared by all catalogue writers."""
from __future__ import annotations

import json
import sqlite3
import unicodedata

from server.db.text_norm import norm_query


def key(value: str) -> str:
    """Keep punctuation and word boundaries. A phonetic hit is not an identity."""
    if not isinstance(value, str):
        return ""
    return norm_query(value).casefold()


def spelling(value: str) -> str:
    return unicodedata.normalize("NFC", value.strip()).casefold()


def words(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [s.strip() for s in value if isinstance(s, str) and s.strip()] if isinstance(value, list) else []


def valid_alias(value):
    return (isinstance(value, str) and 1 < len(value.strip()) <= 80 and value.isprintable()
            and key(value) not in {"未知", "佚名", "其他", "不详", "不明", "匿名", "素人", "多人",
                                   "unknown", "uncategorized", "anonymous", "n/a", "none", "null"}
            and not any(s in value for s in ("://", "@", "/", "、", ",", "，", "&", "|", "<", ">"))
            and any(c.isalpha() for c in value))


def available(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='actor_name_changes'").fetchone() is not None


def refresh(c: sqlite3.Connection) -> None:
    """Refresh only dirty rows. Retain the first pre-edit value until the transaction finishes."""
    changed = c.execute(
        "SELECT a.id,a.canonical_name,a.aliases_json FROM actor_name_changes d "
        "JOIN actors a ON a.id=d.actor_id WHERE d.dirty=1"
    ).fetchall()
    if not changed:
        return
    c.executemany("DELETE FROM actor_name_keys WHERE actor_id=?", ((r[0],) for r in changed))
    c.executemany("INSERT INTO actor_name_keys(actor_id,name_key) VALUES(?,?)",
                  ((aid, k) for aid, name, raw in changed for k in
                   {key(t) for t in [name, *words(raw)] if t}))
    c.execute("DELETE FROM actor_name_changes WHERE check_added=0")
    c.execute("UPDATE actor_name_changes SET dirty=0 WHERE dirty=1")


def candidates(c, name):
    normalized = key(name)
    if not normalized:
        return []
    return c.execute(
        "SELECT a.* FROM actor_name_keys n JOIN actors a ON a.id=n.actor_id WHERE n.name_key=?",
        (normalized,),
    ).fetchall()


def resolve(c, name, *, indexed=True, separate=False):
    """An exact existing credit wins. Never use popularity to break a tie."""
    exact = c.execute("SELECT * FROM actors WHERE canonical_name=?", (name,)).fetchone()
    if exact:
        return exact
    if not indexed:
        rows = c.execute("SELECT * FROM actors WHERE lower(canonical_name)=lower(?)", (name,)).fetchall()
    else:
        rows = candidates(c, name)
    if len(rows) != 1 or separate:
        return None
    row = rows[0]
    if spelling(name) == spelling(row["canonical_name"]):
        return row
    if indexed and row["auto_match_enabled"] and valid_alias(name):
        if row["creator_kind"] == "jav_actor" or any(spelling(s) == spelling(name) for s in words(row["aliases_json"])):
            return row
    return None


def remember(c, actor_id: int, names, now: str) -> int:
    row = c.execute("SELECT canonical_name,aliases_json,locked_fields_json,auto_match_enabled "
                    "FROM actors WHERE id=?", (actor_id,)).fetchone()
    if not row or not row["auto_match_enabled"] or {"aliases", "aliases_json"} & set(words(row["locked_fields_json"])):
        return 0
    try:
        aliases = json.loads(row["aliases_json"])
    except (ValueError, TypeError):
        return 0
    if not isinstance(aliases, list) or not all(isinstance(s, str) for s in aliases):
        return 0
    seen = {spelling(n) for n in [row["canonical_name"], *aliases]}
    old = len(aliases)
    for n in names:
        if valid_alias(n) and spelling(n) not in seen:
            aliases.append(n.strip())
            seen.add(spelling(n))
    if len(aliases) != old:
        c.execute("UPDATE actors SET aliases_json=?,updated_at=? WHERE id=?",
                  (json.dumps(aliases, ensure_ascii=False), now, actor_id))
    return len(aliases) - old


def credits(c, item_id, names, now, *, locked=False):
    """Register a whole cast. Two credited spellings in one cast are not aliases by inference."""
    names = list(dict.fromkeys(n.strip() for n in names if isinstance(n, str) and n.strip()))
    indexed = available(c)
    if indexed:
        refresh(c)
    # Evaluate against the same pre-write cast. A second ambiguous alias cannot
    # silently collapse a second role onto the first.
    selected = [(n, resolve(c, n, indexed=indexed)) for n in names]
    seen_ids = set()
    ambiguous = set()
    for _, row in selected:
        if row and row["id"] in seen_ids:
            ambiguous.add(row["id"])
        if row:
            seen_ids.add(row["id"])
    result = []
    for name, row in selected:
        if row and row["id"] in ambiguous and row["canonical_name"] != name:
            row = None
        if row is None:
            c.execute("INSERT OR IGNORE INTO actors(canonical_name,updated_at) VALUES(?,?)", (name, now))
            row = c.execute("SELECT id,canonical_name FROM actors WHERE canonical_name=?", (name,)).fetchone()
        elif indexed and not locked and row["creator_kind"] == "jav_actor":
            remember(c, row["id"], [name], now)
        c.execute("INSERT OR IGNORE INTO item_actors(item_id,actor_id) VALUES(?,?)", (item_id, row["id"]))
        result.append(row["canonical_name"])
    return list(dict.fromkeys(result))
