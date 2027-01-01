"""Parse the shared still facts once. No memberships, user weights or live file grants."""
from __future__ import annotations

import hashlib
import json
import threading
import weakref

from server.cache import TTLCache
from server.ai import still_index

_lock = threading.Lock()
_indexes = weakref.WeakKeyDictionary()


_MATCH = r"instr(attrs_json,'gallery_v1') OR instr(attrs_json,'\u')"
_COLUMNS = "canonical_key,still_ref,attrs_json,updated_at"
_VERSION = 1
_READY = """SELECT count(*)=3 FROM sqlite_master WHERE type='trigger' AND tbl_name='still_attrs'
            AND name IN ('visual_fact_added','visual_fact_removed','visual_fact_changed')"""


def _facts(source):
    from .library import count_review, still_proof
    from .terms import TERMS

    rows = []
    for ck, ref, raw, when in source:
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                continue
            proof = data.get("gallery_v1")
            if not isinstance(proof, dict):
                continue
            labels = proof.get("labels")
            subjects = proof.get("subjects")
            values = list(labels) if isinstance(labels, list) else []
            if isinstance(subjects, list):
                for subject in subjects:
                    if isinstance(subject, list):
                        values.extend(subject)
            terms = frozenset(v for v in values if isinstance(v, str) and v in TERMS)
            if terms:
                rows.append((ck, ref, still_proof(ref, data), count_review(data, when),
                             terms, still_index.usable(data)))
        except (ValueError, TypeError, AttributeError):
            continue
    return rows


def _definition():
    from .library import _INODE_CHANGE_TIME
    from .terms import TERMS
    return hashlib.sha256(repr((_VERSION, _INODE_CHANGE_TIME, sorted(TERMS))).encode()).hexdigest()


def _pack(ck, facts):
    compact = [(ref, None if proof is None else proof[1], review, sorted(labels), usable)
               for _, ref, proof, review, labels, usable in facts]
    if not isinstance(ck, str):
        return None
    try:
        payload = json.dumps(compact, separators=(',', ':')).encode()
    except (TypeError, ValueError):
        # SQLite allows BLOBs even in text columns. Leave irregular works live.
        return None
    return hashlib.sha256(ck.encode() + b'\0' + payload).digest() + payload


def _unpack(ck, blob):
    if not isinstance(ck, str) or not isinstance(blob, bytes) or hashlib.sha256(ck.encode() + b'\0' + blob[32:]).digest() != blob[:32]:
        return None
    try:
        return [(ck, ref, None if digest is None else (ref, digest),
                 tuple(review) if review is not None else None, frozenset(terms), usable)
                for ref, digest, review, terms, usable in json.loads(blob[32:])]
    except (TypeError, ValueError):
        return None


def _works(conn, keys):
    # Preserve the original rowid order within each work. Keep the live view
    # and the projection in a single snapshot, even for an empty or dirty work.
    if not keys:
        return {}
    if any(not isinstance(k, str) for k in keys):
        return {k: _facts(conn.execute(f"SELECT {_COLUMNS} FROM still_attrs WHERE canonical_key=? "
                                       f"AND ({_MATCH}) ORDER BY rowid", (k,))) for k in keys}
    data = conn.execute(
        f"SELECT {_COLUMNS} FROM still_attrs WHERE canonical_key IN (SELECT value FROM json_each(?)) "
        f"AND ({_MATCH}) ORDER BY rowid", (json.dumps(keys),))
    groups = {}
    for fact in _facts(data):
        groups.setdefault(fact[0], []).append(fact)
    return groups


def _ready(conn):
    if not conn.execute(_READY).fetchone()[0]:
        return False
    return (conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND "
                         "name IN ('visual_work_facts','visual_fact_format')").fetchone()[0] == 2
            and conn.execute("SELECT 1 FROM visual_fact_format WHERE id=?", (_definition(),)).fetchone())


def ensure_visual_facts(conn):
    """One compact, unsigned input per tagged work. No permissions or user state.

    Writers invalidate in the same transaction as the original facts. Never
    reparse JSON from a per-image trigger or block a foreground read on repair.
    """
    conn.execute("SAVEPOINT visual_inputs")
    try:
        if not _ready(conn):
            conn.execute("CREATE TABLE IF NOT EXISTS visual_work_facts("
                         "canonical_key TEXT PRIMARY KEY, payload BLOB) WITHOUT ROWID")
            conn.execute("CREATE TABLE IF NOT EXISTS visual_fact_format(id TEXT PRIMARY KEY)")
            conn.execute("DELETE FROM visual_fact_format")
            conn.execute("INSERT INTO visual_fact_format VALUES(?)", (_definition(),))
            conn.execute("DELETE FROM visual_work_facts")
            conn.execute("INSERT INTO visual_work_facts(canonical_key) "
                         f"SELECT DISTINCT canonical_key FROM still_attrs WHERE {_MATCH}")
            for name, op, refs in (('added', 'INSERT', ['NEW']), ('removed', 'DELETE', ['OLD']),
                                   ('changed', 'UPDATE', ['OLD', 'NEW'])):
                statements = []
                for ref in refs:
                    match = _MATCH.replace("attrs_json", f"{ref}.attrs_json")
                    statements.append(f"INSERT INTO visual_work_facts SELECT {ref}.canonical_key,NULL "
                                      f"WHERE {match} ON CONFLICT DO UPDATE SET payload=NULL "
                                      "WHERE payload IS NOT NULL;")
                if 'OLD' in refs:
                    statements.append("DELETE FROM visual_work_facts WHERE canonical_key=OLD.canonical_key "
                                      "AND NOT EXISTS(SELECT 1 FROM still_attrs WHERE "
                                      f"canonical_key=OLD.canonical_key AND ({_MATCH}));")
                conn.execute(f"DROP TRIGGER IF EXISTS visual_fact_{name}")
                affected = " OR ".join(_MATCH.replace("attrs_json", f"{ref}.attrs_json") for ref in refs)
                conn.execute(f"CREATE TRIGGER visual_fact_{name} AFTER {op} ON still_attrs "
                             f"WHEN {affected} BEGIN " + " ".join(statements) + " END")
        keys = [row[0] for row in conn.execute(
            "SELECT canonical_key FROM visual_work_facts WHERE payload IS NULL")]
        groups = _works(conn, keys)
        conn.executemany("UPDATE visual_work_facts SET payload=? WHERE canonical_key=?",
                         ((_pack(ck, groups.get(ck, ())), ck) for ck in keys))
    except BaseException:
        conn.execute("ROLLBACK TO visual_inputs")
        raise
    finally:
        conn.execute("RELEASE visual_inputs")


def _read(db):
    with db.user_db() as conn:
        if not conn.in_transaction:
            conn.execute("BEGIN")
        if not _ready(conn):
            return tuple(_facts(conn.execute(f"SELECT {_COLUMNS} FROM still_attrs WHERE {_MATCH}")))
        rows, dirty = [], []
        for ck, blob in conn.execute("SELECT canonical_key,payload FROM visual_work_facts"):
            work = _unpack(ck, blob)
            if work is None:
                dirty.append(ck)
            else:
                rows.extend(work)
        for work in _works(conn, dirty).values():
            rows.extend(work)
        return tuple(rows)


def parsed(db):
    if not hasattr(db, "version"):
        return _read(db)
    with _lock:
        cache = _indexes.get(db)
        if cache is None:
            cache = _indexes[db] = TTLCache(600, 1)
    return cache.get_or_create((), lambda: _read(db), version=db.version("still_attrs"), shared=True)


def visual_candidates(db, terms, active_only, layout):
    works = {}
    for ck, _, proof, review, tags, usable in parsed(db):
        if not usable or ck == "_dims":
            continue
        selected = {t for t in tags if t in terms and t not in active_only and t not in layout}
        if selected:
            entries = works.setdefault(str(ck), {})
            entries.setdefault((proof, review), set()).update(selected)
    return works
