"""Account-scoped catalog reads. Shared readers cannot see a subscription-only work.

A subscription can precede a file by years. The durable identity is the canonical
key, also used by ratings, collections and history. No private data is copied to
the shared catalog when a scan encounters that key. The combined read view then
uses the shared ID and fills only empty, unlocked metadata for the owner.
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from server.auth import parse_allowed_library_ids

# Positive, opaque and exactly representable on clients using JavaScript numbers.
FIRST_PERSONAL_ID = 1 << 46


def new_id() -> int:
    return FIRST_PERSONAL_ID | secrets.randbits(46)


def can_archive(row) -> bool:
    return bool(row and not row["is_disabled"] and (
        row["role"] == "admin" or (
            row["can_edit_meta"] and parse_allowed_library_ids(row["allowed_library_ids_json"]) is None
        )
    ))


def account(c, uid):
    return c.execute(
        "SELECT role,can_edit_meta,allowed_library_ids_json,is_disabled FROM users WHERE id=?", (uid,),
    ).fetchone()


def _columns(conn, table, fields):
    """Keep SELECT * compatible with the native schema, including optional columns."""
    result = []
    for column in conn.execute(f"PRAGMA main.table_info({table})"):
        name = column["name"]
        if not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", name):
            raise RuntimeError("无法核对作品资料的字段。")
        value = fields.get(name)
        if value is None:
            default = column["dflt_value"]
            if default is None or not re.fullmatch(r"(?:[0-9.-]+|'[\w\[\]{}.-]*')", default):
                default = "NULL"
            value = f"coalesce(c.{name},{default})"
        result.append(f'{value} AS "{name}"')
    return ",".join(result)


def _fields():
    fields = {
        "id": "coalesce(c.id,p.id)", "canonical_key": "p.canonical_key",
        "created_at": "min(coalesce(nullif(c.created_at,''),p.created_at),p.created_at)",
        "updated_at": "max(coalesce(c.updated_at,''),p.updated_at)",
        "number": "coalesce(nullif(c.number,''),p.canonical_key)",
        "has_metadata": "max(coalesce(c.has_metadata,0),coalesce(json_extract(p.fields_json,'$.has_metadata'),0))",
    }
    # Use only fixed column/JSON names. Never execute values supplied by a feed.
    for column in ("title", "original_title", "plot", "actors_json", "tags_json", "studio",
                   "series", "publisher", "director", "release_date", "runtime_sec",
                   "poster_path", "extrafanart_json", "content_type", "scores_json"):
        name = {"actors_json": "actors", "tags_json": "tags", "poster_path": "cover",
                "extrafanart_json": "stills", "scores_json": "scores"}.get(column, column)
        default = {"actors": "'[]'", "tags": "'[]'", "stills": "'[]'", "scores": "'{}'",
                   "runtime_sec": "0", "title": "p.canonical_key"}.get(name, "''")
        current = f"c.{column}"
        empty = f"{current} IS NULL OR {current} IN ('','[]','{{}}',0)"
        if column == "title":
            empty += " OR c.title=p.canonical_key"
        locked = ("EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(c.locked_fields_json) "
                  f"THEN c.locked_fields_json ELSE '[]' END) WHERE value IN ('{column}','{name}'))")
        fields[column] = (f"CASE WHEN ({empty}) AND NOT {locked} "
                          f"THEN coalesce(json_extract(p.fields_json,'$.{name}'),{current},{default}) "
                          f"ELSE coalesce({current},{default}) END")
    return fields


def install(conn, user_path: Path, uid: int, *, item_ids=None):
    """Install TEMP views only on this short-lived, explicitly owner-scoped reader."""
    if type(uid) is not int or uid < 1:
        return
    conn.execute("ATTACH DATABASE ? AS personal", (user_path.resolve().as_uri() + "?mode=ro",))
    owner = conn.execute("SELECT role,can_edit_meta,allowed_library_ids_json,is_disabled "
                         "FROM personal.users WHERE id=?", (uid,)).fetchone()
    if not can_archive(owner) or not conn.execute(
            "SELECT 1 FROM personal.personal_works WHERE user_id=? LIMIT 1", (uid,)).fetchone():
        return
    # The coalesced ID and compound cast view prevent SQLite from pushing a
    # point lookup down to personal_works. Select both kinds of bookmarks first
    # and constrain each branch by the indexed canonical key before reading JSON.
    shared = private = cast = ""
    if item_ids is not None:
        ids = tuple(item_ids)
        if any(type(i) is not int for i in ids):
            raise ValueError("Expected integer catalog IDs")
        # View definitions reject parameters. Only validated integers enter SQL.
        values = ",".join(map(str, dict.fromkeys(ids))) or "NULL"
        conn.execute(f"""CREATE TEMP VIEW requested_work_keys AS
            SELECT canonical_key FROM main.catalog_items WHERE id IN ({values})
            UNION SELECT canonical_key FROM personal.personal_works
            WHERE user_id={uid} AND id IN ({values})""")
        keys = "(SELECT canonical_key FROM requested_work_keys)"
        shared = f"c.canonical_key IN {keys} AND "
        private = f" AND p.canonical_key IN {keys}"
        cast = f" WHERE item_id IN (SELECT id FROM main.catalog_items WHERE canonical_key IN {keys})"
    conn.execute(f"""CREATE TEMP VIEW catalog_items AS
        SELECT c.* FROM main.catalog_items c WHERE {shared}NOT EXISTS (
            SELECT 1 FROM personal.personal_works p WHERE p.user_id={uid} AND p.canonical_key=c.canonical_key)
        UNION ALL SELECT {_columns(conn, 'catalog_items', _fields())}
        FROM personal.personal_works p LEFT JOIN main.catalog_items c ON c.canonical_key=p.canonical_key
        WHERE p.user_id={uid}{private}""")
    conn.execute(f"""CREATE TEMP VIEW work_provenance AS
        SELECT coalesce(c.id,p.id) AS item_id,p.first_origin AS origin,p.credits_json
        FROM personal.personal_works p LEFT JOIN main.catalog_items c ON c.canonical_key=p.canonical_key
        WHERE p.user_id={uid}{private}""")
    # Only read cast relations in this account. Never create a shared actor from a private feed.
    cast_fields = {"id": "p.id", "canonical_name": "p.name", "gender": "''"}
    conn.execute(f"""CREATE TEMP VIEW actors AS SELECT * FROM main.actors
        UNION ALL SELECT {_columns(conn, 'actors', cast_fields)}
        FROM personal.personal_cast p LEFT JOIN main.actors c ON c.canonical_name=p.name
        WHERE p.user_id={uid} AND c.id IS NULL""")
    conn.execute(f"""CREATE TEMP VIEW item_actors AS
        SELECT item_id,actor_id FROM main.item_actors{cast}
        UNION SELECT coalesce(c.id,p.id), coalesce(a.id,b.id)
        FROM personal.personal_works p
        LEFT JOIN main.catalog_items c ON c.canonical_key=p.canonical_key
        JOIN json_each(p.fields_json,'$.actors') j
        LEFT JOIN main.actors a ON a.canonical_name=j.value
        LEFT JOIN personal.personal_cast b ON b.name=j.value AND b.user_id=p.user_id
        WHERE p.user_id={uid}{private} AND coalesce(a.id,b.id) IS NOT NULL
          AND (c.id IS NULL OR (c.actors_json IN ('','[]') AND NOT EXISTS (
              SELECT 1 FROM main.item_actors i WHERE i.item_id=c.id)
              AND NOT EXISTS (SELECT 1 FROM json_each(c.locked_fields_json)
                              WHERE value IN ('actors','actors_json'))))""")


def resolve_id(conn, uid: int, iid: int):
    """Old local bookmarks keep working when the first physical source is indexed."""
    if iid < FIRST_PERSONAL_ID:
        return iid
    row = conn.execute(
        "SELECT ci.id FROM personal.personal_works pw JOIN catalog_items ci "
        "ON ci.canonical_key=pw.canonical_key WHERE pw.user_id=? AND pw.id=?", (uid, iid),
    ).fetchone()
    return row[0] if row else iid
