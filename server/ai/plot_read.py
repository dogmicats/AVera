"""Versioned, unsigned inputs to the plot shelf and its film/actor pages."""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import unicodedata
from collections import defaultdict
from itertools import chain

from server.db.actor_identity import available
from server.db.packed_rows import packed_rows
from server.db.text_norm import to_simplified


# These summaries contain no user, library or permission decisions. The reader
# always intersects them with a fresh authorized scope, in one SQLite snapshot.
_FACET_ADD = """
    INSERT INTO plot_facet_works VALUES(NEW.canonical_key) ON CONFLICT DO NOTHING;
    INSERT INTO plot_facet_tags VALUES(NEW.tag_name,NULL)
        ON CONFLICT(tag_name) DO UPDATE SET n=NULL WHERE n IS NOT NULL;
"""
_FACET_REMOVE = """
    DELETE FROM plot_facet_works WHERE canonical_key=OLD.canonical_key AND NOT EXISTS (
        SELECT 1 FROM media_plot_tags WHERE canonical_key=OLD.canonical_key);
    DELETE FROM plot_facet_tags WHERE tag_name=OLD.tag_name AND NOT EXISTS (
        SELECT 1 FROM media_plot_tags WHERE tag_name=OLD.tag_name);
    UPDATE plot_facet_tags SET n=NULL WHERE tag_name=OLD.tag_name AND n IS NOT NULL;
"""
_FACET_TRIGGERS = {
    "plot_facet_added": ("INSERT", _FACET_ADD),
    "plot_facet_removed": ("DELETE", _FACET_REMOVE),
    "plot_facet_changed": ("UPDATE OF canonical_key,tag_name", _FACET_REMOVE + _FACET_ADD),
}
_FACET_READY = (
    "(SELECT count(*)=3 FROM sqlite_master WHERE type='trigger' AND tbl_name='media_plot_tags' "
    "AND name IN ('plot_facet_added','plot_facet_removed','plot_facet_changed'))"
)
_LIVE_COUNT = "(SELECT count(*) FROM media_plot_tags b WHERE b.tag_name=t.tag_name)"


def ensure_plot_facets(conn):
    """Bootstrap once; a changed label is counted live until the next startup.

    Recounting a popular label from a trigger would make imports quadratic.
    Marking the label dirty works with IGNORE, REPLACE and key merges as well
    as incremental edits, and rolls back with the original statement.
    """
    conn.execute("SAVEPOINT ensure_plot_facets")
    try:
        intact = conn.execute(f"SELECT {_FACET_READY} AND (SELECT count(*)=2 FROM sqlite_master "
                              "WHERE type='table' AND name IN ('plot_facet_works','plot_facet_tags'))").fetchone()[0]
        if not intact:
            for name in _FACET_TRIGGERS:
                conn.execute(f"DROP TRIGGER IF EXISTS {name}")
            conn.execute("CREATE TABLE IF NOT EXISTS plot_facet_works("
                         "canonical_key TEXT PRIMARY KEY) WITHOUT ROWID")
            conn.execute("CREATE TABLE IF NOT EXISTS plot_facet_tags("
                         "tag_name TEXT PRIMARY KEY,n INTEGER) WITHOUT ROWID")
            conn.execute("DELETE FROM plot_facet_works")
            conn.execute("DELETE FROM plot_facet_tags")
            conn.execute("INSERT INTO plot_facet_works SELECT DISTINCT canonical_key FROM media_plot_tags")
            conn.execute("INSERT INTO plot_facet_tags SELECT tag_name,count(*) FROM media_plot_tags GROUP BY tag_name")
            for name, (action, statements) in _FACET_TRIGGERS.items():
                conn.execute(f"CREATE TRIGGER {name} AFTER {action} ON media_plot_tags BEGIN {statements} END")
        else:
            conn.execute(f"UPDATE plot_facet_tags AS t SET n={_LIVE_COUNT} WHERE n IS NULL")
        # The indexed columns are also the edition reader's entire projection;
        # it must not load the chapters_json pages to select an ID.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(media_chapters)")}
        if {"canonical_key", "updated_at", "id", "subtitle_sha256", "status"} <= columns:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_shelf_chapter_choice "
                         "ON media_chapters(canonical_key,updated_at DESC,id DESC,subtitle_sha256) "
                         "WHERE status='ok'")
        _ensure_shelf_schema(conn, reset=not intact)
    except BaseException:
        conn.execute("ROLLBACK TO ensure_plot_facets")
        raise
    finally:
        conn.execute("RELEASE ensure_plot_facets")
    _fill_shelf(conn)


def _optional_facets(conn, sql, fallback, args=()):
    """Fail closed on partial upgrades. Check the triggers in the read snapshot."""
    try:
        # Both columns are NOT NULL in a real facet row. Read the marker first
        # so a damaged summary never supplies any counts or label names.
        rows = packed_rows(conn, f"SELECT NULL,NULL WHERE NOT {_FACET_READY} UNION ALL SELECT * FROM ({sql})",
                           args, columns=("tag_name", "n"))
    except sqlite3.OperationalError as error:
        if not str(error).startswith("no such table: plot_facet_"):
            raise
    else:
        first = next(rows, None)
        if first is None:
            return ()
        if first[0] is not None:
            return chain((first,), rows)
    return packed_rows(conn, fallback, args, columns=("tag_name", "n"))


def tag_names(conn):
    """Legacy numeric links need every colliding name, not every film binding."""
    return (name for name, _ in _optional_facets(
        conn, "SELECT tag_name,1 FROM plot_facet_tags ORDER BY tag_name",
        "SELECT DISTINCT tag_name,1 FROM media_plot_tags",
    ))


def tagged_keys(conn, label):
    values = packed_rows(conn, "SELECT DISTINCT canonical_key FROM media_plot_tags "
                         "WHERE lower(tag_name) = ? ORDER BY created_at DESC",
                         (label,), columns=("canonical_key",))
    return tuple(ck for ck, in values)


def _broad_filter(works, totals):
    return f"""
        WITH works AS ({works}), scope AS (
            SELECT canonical_key, canonical_key IN (
                SELECT value FROM json_each(?) WHERE value IS NOT NULL
            ) AS allowed FROM works
        ), plan AS (
            SELECT sum(allowed) * 3 >= count(*) * 2 AS subtract FROM scope
        ), subset AS (
            SELECT tag_name AS tag, count(*) AS n FROM media_plot_tags
            WHERE canonical_key IN (
                SELECT canonical_key FROM scope WHERE allowed != (SELECT subtract FROM plan)
            ) GROUP BY tag_name
        )
        SELECT tag, n FROM subset WHERE NOT (SELECT subtract FROM plan)
        UNION ALL
        SELECT tag_name, total - coalesce(n, 0) FROM ({totals})
        LEFT JOIN subset ON tag = tag_name WHERE total > coalesce(n, 0)
        ORDER BY 2 DESC, 1 LIMIT 160
    """


_WORKS = "SELECT DISTINCT canonical_key FROM media_plot_tags"
_TOTALS = ("SELECT tag_name,count(*) AS total FROM media_plot_tags "
           "WHERE (SELECT subtract FROM plan)")
_ORIGINAL = _broad_filter(_WORKS + " LIMIT -1", _TOTALS + " GROUP BY tag_name")
_SUMMARIZED = _broad_filter(
    "SELECT canonical_key FROM plot_facet_works",
    f"SELECT tag_name,coalesce(n,{_LIVE_COUNT}) AS total FROM plot_facet_tags t "
    "LIMIT (SELECT CASE WHEN subtract THEN -1 ELSE 0 END FROM plan)",
)


def filter_tags(conn, visible):
    """Subtract omitted works (including orphans) for broad grants only."""
    if not visible:
        return []
    args = (json.dumps(list(visible)),)
    if len(visible) < 4096:
        rows = conn.execute("""
            SELECT tag_name, count(*) FROM media_plot_tags
            WHERE canonical_key IN (SELECT value FROM json_each(?))
            GROUP BY tag_name ORDER BY count(*) DESC, tag_name LIMIT 160
        """, args)
    else:
        rows = _optional_facets(conn, _SUMMARIZED, _ORIGINAL, args)
    return [{"name": name, "count": count} for name, count in rows]


def _shelf_batches(conn, args):
    """Group one primary-key range at a time, without sorting the whole tag table."""
    batches = defaultdict(list)
    for ck, raw in conn.execute(
        "SELECT k.value,(SELECT json_group_array(json_array(created_at,tags)) FROM ("
        "SELECT created_at,json_group_array(tag_name) AS tags FROM media_plot_tags "
        "WHERE canonical_key=k.value AND tag_name!='' GROUP BY created_at)) "
        "FROM json_each(?) k", args,
    ):
        # Use arrays, not JSON object keys, to preserve embedded NULs. Keep
        # each tag list packed until its position in the sampling stream.
        for created, tags in json.loads(raw):
            batches[created].append((ck, tags))
    for created in sorted(batches, reverse=True):
        for ck, tags in sorted(batches.pop(created)):
            yield ck, created, json.loads(tags) if isinstance(tags, str) else tags


def _shelf_bindings(conn, visible):
    """Preserve each tag's (created_at DESC, canonical_key) stream.

    A chapter links many tags at once. Sort batches of one work at a time,
    rather than sorting every tag binding by three text fields. Never assume
    a work was tagged just once. References to a given work share one string.
    """
    args = (json.dumps(sorted(visible)),)
    if len(visible) < 1024:
        for tag, latest, raw in conn.execute(
            "SELECT tag_name,MAX(created_at),json_group_array(canonical_key) FROM ("
            "SELECT tag_name,canonical_key,created_at FROM media_plot_tags "
            "WHERE canonical_key IN (SELECT value FROM json_each(?)) AND tag_name != '' "
            "ORDER BY tag_name,created_at DESC,canonical_key) GROUP BY tag_name", args,
        ):
            yield tag, latest, json.loads(raw)
        return

    groups = {}
    for ck, created, tags in _shelf_batches(conn, args):
        for tag in tags:
            if tag not in groups:
                groups[tag] = (created, [])
            groups[tag][1].append(ck)
    for tag in sorted(groups):
        latest, keys = groups.pop(tag)
        yield tag, latest, keys


# The projection is a secondary ordering of work keys only. Each binding
# contributes one key, never a user, edition, quote, cover or signed URL.
# A source write removes the affected lists in its own transaction. Readers
# reconstruct missing labels directly until the next startup.
_SHELF_TRIGGERS = {
    "shelf_added": ("INSERT", "NEW.tag_name"),
    "shelf_removed": ("DELETE", "OLD.tag_name"),
    "shelf_changed": ("UPDATE OF canonical_key,tag_name,created_at", "OLD.tag_name,NEW.tag_name"),
}
_SHELF_LIMIT = 48 * 1024 * 1024
_SHELF_TAG_LIMIT = 65536
_SHELF_BINDING_LIMIT = 2_000_000


def shelf_revision(conn):
    """A source generation, including writes through another SQLite client."""
    row = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE (type='trigger' AND tbl_name='media_plot_tags' "
        "AND name IN ('shelf_added','shelf_removed','shelf_changed','plot_facet_added',"
        "'plot_facet_removed','plot_facet_changed')) OR (type='table' AND name IN "
        "('plot_shelf_order','plot_shelf_clock','plot_facet_tags','plot_facet_works'))"
    ).fetchone()
    if row[0] == 10:
        stamp = conn.execute("SELECT generation FROM plot_shelf_clock WHERE id=1").fetchone()
        if stamp is not None:
            return stamp[0]
    return None


def shelf_works(conn, catalog, revision, visibility, group):
    """Only the tagged, visible records contribute to a shelf.

    Include legacy installations without either projection. SQLite prefers
    the UNIQUE(canonical_key) index; the covering projection avoids loading
    the much wider catalogue rows just for two flags.
    """
    where, args = [], []
    if revision is not None:
        sql = "SELECT json_group_array(canonical_key) FROM plot_facet_works"
        if group is not None:
            sql += " WHERE canonical_key IN (SELECT value FROM json_each(?))"
        args.append(conn.execute(sql, (json.dumps(list(group)),) if group is not None else ()).fetchone()[0])
        where.append("canonical_key IN (SELECT value FROM json_each(?))")
    elif group is not None:
        where.append("canonical_key IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(list(group)))
    if visibility is not None:
        where.append("id IN (SELECT item_id FROM catalog_sources "
                     "WHERE library_key IN (SELECT value FROM json_each(?)))")
        args.append(json.dumps(visibility))
    sql = "SELECT canonical_key,id,fanart_path!='',extrafanart_json!='[]' FROM catalog_items"
    if catalog.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND tbl_name='catalog_items' "
                       "AND name='idx_plot_catalog_art'").fetchone():
        sql += " INDEXED BY idx_plot_catalog_art"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return {ck: (iid, bool(fan), bool(stills), ck) for ck, iid, fan, stills in packed_rows(
        catalog, sql, args, columns=("canonical_key", "id", "has_fanart", "has_stills"))}


def _ensure_shelf_schema(conn, reset):
    if not reset and shelf_revision(conn) is not None:
        return
    for name in _SHELF_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute("CREATE TABLE IF NOT EXISTS plot_shelf_order("
                 "tag_name TEXT PRIMARY KEY, latest TEXT NOT NULL, keys_json BLOB NOT NULL, proof BLOB NOT NULL)")
    conn.execute("DELETE FROM plot_shelf_order")
    conn.execute("CREATE TABLE IF NOT EXISTS plot_shelf_clock("
                 "id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL)")
    conn.execute("INSERT INTO plot_shelf_clock VALUES(1,1) ON CONFLICT(id) DO UPDATE SET generation=generation+1")
    for name, (event, labels) in _SHELF_TRIGGERS.items():
        conn.execute(f"CREATE TRIGGER {name} AFTER {event} ON media_plot_tags BEGIN "
                     f"DELETE FROM plot_shelf_order WHERE tag_name IN ({labels}); "
                     "UPDATE plot_shelf_clock SET generation=generation+1 WHERE id=1; END")


def _tag_ranges(conn, labels):
    """Read a small set of changed labels in the same order as _shelf_bindings."""
    for start in range(0, len(labels), 128):
        batch = labels[start:start + 128]
        params = ",".join("?" * len(batch))
        for tag, latest, raw in conn.execute(
            "SELECT tag_name,MAX(created_at),json_group_array(canonical_key) FROM ("
            "SELECT tag_name,canonical_key,created_at FROM media_plot_tags "
            f"WHERE tag_name IN ({params}) AND tag_name!='' "
            "ORDER BY tag_name,created_at DESC,canonical_key) GROUP BY tag_name",
            batch,
        ):
            yield tag, latest, json.loads(raw)


def _order_proof(name, latest, raw):
    digest = hashlib.sha256(json.dumps((name, latest), ensure_ascii=False).encode())
    digest.update(raw)
    return digest.digest()


def _fill_shelf(conn):
    revision = shelf_revision(conn)
    if revision is None:
        return
    count, bindings = conn.execute("SELECT count(*),sum(n) FROM plot_facet_tags").fetchone()
    if not count or count > _SHELF_TAG_LIMIT or (bindings or 0) > _SHELF_BINDING_LIMIT:
        return
    missing = {tag for tag, in conn.execute(
        "SELECT t.tag_name FROM plot_facet_tags t WHERE tag_name!='' AND NOT EXISTS "
        "(SELECT 1 FROM plot_shelf_order p WHERE p.tag_name=t.tag_name)")}
    if not missing:
        return
    size = conn.execute("SELECT coalesce(sum(length(keys_json)),0) FROM plot_shelf_order").fetchone()[0]
    if size or len(missing) <= 128:
        ordered = _tag_ranges(conn, list(missing))
    else:
        keys = {k for k, in conn.execute("SELECT canonical_key FROM plot_facet_works")}
        ordered = _shelf_bindings(conn, keys)
    # Prepare outside the write transaction. Abort if any source changed in
    # the meantime. A partial or absent projection always has a live fallback.
    rows = []
    for tag, latest, keys in ordered:
        if tag not in missing:
            continue
        raw = json.dumps(keys, ensure_ascii=False, separators=(",", ":")).encode()
        size += len(raw)
        if size > _SHELF_LIMIT:
            return
        rows.append((tag, latest, raw, _order_proof(tag, latest, raw)))
    conn.execute("SAVEPOINT publish_shelf")
    try:
        updated = conn.execute("UPDATE plot_shelf_clock SET generation=generation WHERE id=1 AND generation=?",
                               (revision,))
        if updated.rowcount:
            conn.executemany("INSERT OR IGNORE INTO plot_shelf_order VALUES(?,?,?,?)", rows)
    except BaseException:
        conn.execute("ROLLBACK TO publish_shelf")
        raise
    finally:
        conn.execute("RELEASE publish_shelf")


def _ordered_shelf(conn, visible):
    if len(visible) < 1024 or shelf_revision(conn) is None:
        yield from _shelf_bindings(conn, visible)
        return
    size = conn.execute("SELECT count(*) FROM plot_facet_tags").fetchone()[0]
    if (size > _SHELF_TAG_LIMIT or not conn.execute("SELECT 1 FROM plot_shelf_order LIMIT 1").fetchone()
            or len(visible) * 3 < conn.execute("SELECT count(*) FROM plot_facet_works").fetchone()[0]):
        yield from _shelf_bindings(conn, visible)
        return
    allowed = {ck: ck for ck in visible}
    repair = []
    items = {}
    first = []
    for name, count, latest, raw, proof in conn.execute(
        "SELECT t.tag_name,t.n,p.latest,p.keys_json,p.proof FROM plot_facet_tags t "
        "LEFT JOIN plot_shelf_order p ON p.tag_name=t.tag_name WHERE t.tag_name!=''"
    ):
        if (not isinstance(raw, bytes) or not isinstance(latest, str)
                or proof != _order_proof(name, latest, raw)):
            repair.append(name)
            continue
        try:
            keys = json.loads(raw)
        except ValueError:
            repair.append(name)
            continue
        if not isinstance(keys, list) or not keys or len(keys) != count:
            repair.append(name)
            continue
        kept = [value for key in keys if (value := allowed.get(key)) is not None]
        if kept:
            if kept[0] != keys[0]:
                first.append((name, kept[0]))
            items[name] = (latest, kept)
    # A single import may dirty hundreds of labels. Batch the indexed
    # ranges rather than switching back to every binding at an arbitrary cut.
    for name, latest, keys in _tag_ranges(conn, repair):
        kept = [key for key in keys if key in visible]
        if kept:
            if kept[0] != keys[0]:
                first.append((name, kept[0]))
            items[name] = (latest, kept)
    # The newest work can be hidden. Resolve the first remaining timestamp
    # from the primary key instead of exposing the global maximum.
    for start in range(0, len(first), 256):
        batch = first[start:start + 256]
        values = ",".join(["(?,?)"] * len(batch))
        for name, created in conn.execute(
            f"WITH wanted(tag_name,canonical_key) AS (VALUES {values}) "
            "SELECT t.tag_name,t.created_at FROM wanted w CROSS JOIN media_plot_tags t "
            "WHERE t.tag_name=w.tag_name AND t.canonical_key=w.canonical_key",
            tuple(chain.from_iterable(batch)),
        ):
            items[name] = (created, items[name][1])
    for name in sorted(items):
        yield name, *items.pop(name)


def shelf_samples(conn, art_by_ck, picked, ambiguous):
    """Aggregate only visible, unambiguous works in the original deterministic sampling order."""
    visible = art_by_ck.keys() - ambiguous
    if not visible:
        return
    for tag, latest, keys in _ordered_shelf(conn, visible):
        samples = ([], [])
        seen = [0, 0]
        rng = None
        for ck in keys:
            kind = 0 if ck in picked else 1
            cap = 24 if kind == 0 else 16
            pool = samples[kind]
            seen[kind] += 1
            if len(pool) < cap:
                pool.append(ck)
            else:
                if rng is None:
                    rng = random.Random(hashlib.md5(tag.encode("utf-8")).digest()[:8])
                index = rng.randrange(seen[kind])
                if index < cap:
                    pool[index] = ck
        yield tag, len(keys), latest, samples[0] + samples[1]


def current_libraries(db, user_id, requested):
    # Never replay a projection for grants which the reader no longer holds.
    if user_id:
        from server.ingest.inventory import inventory_scope
        live = inventory_scope(db, user_id)
        if live is not None:
            return live if requested is None else live.intersection(requested)
    return requested


def actor_key(name):
    return "".join(to_simplified(unicodedata.normalize("NFKC", str(name))).casefold().split())


def actor_names(conn, actor):
    """Keep one-hop alias semantics, including aliases with different whitespace."""
    needle = actor_key(actor)
    result = {needle}
    sql = "SELECT canonical_name,aliases_json FROM actors"
    args = ()
    if available(conn):
        sql += (" WHERE id IN (SELECT actor_id FROM actor_name_keys WHERE replace(name_key,' ','')=? "
                "UNION SELECT actor_id FROM actor_name_changes WHERE dirty=1)")
        args = (needle,)
    for name, raw in conn.execute(sql, args):
        names = {actor_key(n) for n in (name, *_strings(raw)) if n.strip()}
        if needle in names:
            result.update(names)
    return result


def _strings(raw):
    if not raw or raw == "[]":
        return set()
    try:
        decoded = json.loads(raw)
    except (ValueError, TypeError):
        return set()
    return {n for n in decoded if isinstance(n, str)} if isinstance(decoded, list) else set()


def film_index(db, keys, allowed):
    """Keep only order, actor membership and the unsigned top 16. No chapter or card payloads."""
    if not keys or (allowed is not None and not allowed):
        return (), ()
    with db.catalog_db() as conn:
        args = [json.dumps(keys)]
        scope = ""
        if allowed is not None:
            scope = (" AND EXISTS (SELECT 1 FROM catalog_sources s WHERE s.item_id=i.id "
                     "AND s.library_key IN (SELECT value FROM json_each(?)))")
            args.append(json.dumps(sorted(allowed)))
        films = {
            ck: (iid, bool(art), str(updated or ""), _strings(raw))
            for iid, ck, raw, art, updated in packed_rows(conn,
                "SELECT id,canonical_key,actors_json,"
                "(length(CAST(poster_path AS BLOB))>0 OR length(CAST(fanart_path AS BLOB))>0),"
                "updated_at FROM catalog_items i "
                "WHERE i.canonical_key IN (SELECT value FROM json_each(?))" + scope, args,
                columns=("id", "canonical_key", "actors_json", "art", "updated_at"))
        }
        by_id = {iid: names for iid, _, _, names in films.values()}
        for iid, name in packed_rows(conn,
            "SELECT ia.item_id,a.canonical_name FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
            "WHERE ia.item_id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(by_id)),),
            columns=("item_id", "canonical_name"),
        ):
            by_id[iid].add(name)
        counts = defaultdict(int)
        first = {}
        order = []
        for ck in keys:
            if ck not in films:
                continue
            iid, _, _, names = films[ck]
            for name in names:
                counts[name] += 1
                first.setdefault(name, iid)
            order.append((ck, iid, names))
        actors = [
            (name, counts[name], aid, avatar, first[name])
            for aid, name, gender, avatar in packed_rows(conn,
                "SELECT id,canonical_name,gender,avatar_path FROM actors "
                "WHERE canonical_name IN (SELECT value FROM json_each(?))", (json.dumps(list(counts)),),
                columns=("id", "canonical_name", "gender", "avatar_path"))
            if str(gender or "").lower() not in ("male", "m", "男")
        ]
    actors.sort(key=lambda row: (-row[1], row[0]))
    order.sort(key=lambda row: (not films[row[0]][1], films[row[0]][2]))
    return order, actors[:16]


def page_cards(db, keys, allowed):
    from server.providers.base import compute_marks

    if not keys:
        return {}, {}
    with db.catalog_db() as conn:
        cards = {row["canonical_key"]: dict(row) for row in conn.execute(
            "SELECT id,canonical_key,number,title,actors_json,tags_json,studio,release_date,"
            "runtime_sec,scores_json,poster_path,fanart_path FROM catalog_items "
            "WHERE canonical_key IN (SELECT value FROM json_each(?))", (json.dumps(keys),))}
        ids = [int(card["id"]) for card in cards.values()]
        tags, subtitles = defaultdict(set), set()
        for iid, raw, sub, library in conn.execute(
            "SELECT item_id,version_tags_json,has_external_sub,library_key FROM catalog_sources "
            "WHERE item_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)
        ):
            if allowed is not None and library not in allowed:
                continue
            tags[iid].update(json.loads(raw or "[]"))
            if sub:
                subtitles.add(iid)
        if allowed is not None:
            cards = {k: v for k, v in cards.items() if v["id"] in tags}
        return cards, {iid: compute_marks(tags[iid], has_external_sub=iid in subtitles) for iid in ids}
