"""Small transaction-local generation tokens for verified album inputs.

The token table stores no profiles or paths. Tokens cover all
attributes (including historical aliases), not just those with review labels.
"""
import json

_EVENTS = {'insert': 'NEW', 'update': 'OLD NEW', 'delete': 'OLD'}


def ready(conn, prefix=""):
    return conn.execute(
        f"SELECT count(*)=5 FROM {prefix}sqlite_master WHERE "
        "(type='trigger' AND tbl_name='still_attrs' AND name IN "
        "('album_input_insert','album_input_update','album_input_delete')) OR "
        "(type='table' AND name IN ('album_input_versions','album_frames'))").fetchone()[0]


def ensure(conn):
    if ready(conn):
        return
    conn.execute("SAVEPOINT album_versions")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS album_input_versions("
                     "canonical_key TEXT PRIMARY KEY, token BLOB NOT NULL) WITHOUT ROWID")
        conn.execute("CREATE TABLE IF NOT EXISTS album_frames("
                     "canonical_key TEXT PRIMARY KEY, marker BLOB NOT NULL, payload BLOB NOT NULL) WITHOUT ROWID")
        conn.execute("DELETE FROM album_frames")
        conn.execute("DELETE FROM album_input_versions")
        conn.execute("INSERT INTO album_input_versions SELECT canonical_key,randomblob(16) "
                     "FROM still_attrs WHERE canonical_key IS NOT NULL GROUP BY canonical_key")
        for event, affected in _EVENTS.items():
            conn.execute(f"DROP TRIGGER IF EXISTS album_input_{event}")
            statements = []
            if "OLD" in affected:
                statements.append("DELETE FROM album_input_versions WHERE canonical_key=OLD.canonical_key;")
            for source in affected.split():
                key = source + ".canonical_key"
                statements.append(f"DELETE FROM album_frames WHERE canonical_key={key};")
                statements.append("INSERT INTO album_input_versions(canonical_key,token) "
                                  f"SELECT {key},randomblob(16) WHERE {key} IS NOT NULL "
                                  f"AND EXISTS (SELECT 1 FROM still_attrs WHERE canonical_key={key}) "
                                  "ON CONFLICT(canonical_key) DO UPDATE SET token=excluded.token;")
            conn.execute(f"CREATE TRIGGER album_input_{event} AFTER {event} ON still_attrs BEGIN "
                         + " ".join(statements) + " END")
    except Exception:
        conn.execute("ROLLBACK TO album_versions")
        raise
    finally:
        conn.execute("RELEASE album_versions")


def read(db, albums):
    if not ready(db, "personal."):
        return {}
    return dict(db.execute(
        "SELECT canonical_key,token FROM personal.album_input_versions "
        "WHERE canonical_key IN (SELECT value FROM json_each(?))",
        (json.dumps(list(albums)),)))
