"""Pick a timeline per reader before grouping, ranking or quoting chapters."""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from itertools import count
import json

from server.ai.subtitle_access import _tag
from server.ingest.inventory import inventory_scope

CHOICE_TABLES = ("stream_choice", "subtitle_choice", "subtitle_sidecars", "chapter_tracks", "users", "libraries")


@lru_cache(maxsize=128)
def _probe_cursor(database, uid, order):
    # Only keep the next page number. Never cache grants, paths, or a negative verdict.
    return count()


def probe_batch(db, uid, scores, *, pending=None):
    ranked = sorted(scores, key=scores.get, reverse=True)
    if len(ranked) <= 8:
        return ranked
    cursor = _probe_cursor(str(db.user_path), uid, hash(tuple(ranked)))
    start = 8 * (next(cursor) % ((len(ranked) + 7) // 8))
    if pending and start + 8 < len(ranked):
        pending()
    return ranked[start:start + 8]


def bind_chapter(conn, key, digest, prompt, track):
    """Keep the decoded chapter digest linked to the actual input, even on a cache hit."""
    if not track:
        return
    sub, source = track
    # A cached file is named by the original bytes, not the decoded UTF-8.
    # Only an existing sidecar receipt can locate that file on an edition.
    links = [source] if source else conn.execute(
        "SELECT source_id,library_key,path_tag FROM subtitle_sidecars WHERE canonical_key=? AND subtitle_id=?",
        (key, sub),
    ).fetchall()
    if not links:
        return
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chapter_tracks ("
        "chapter_id INTEGER NOT NULL REFERENCES media_chapters(id) ON DELETE CASCADE,"
        "source_id INTEGER NOT NULL,library_key TEXT NOT NULL,path_tag TEXT NOT NULL,subtitle_id TEXT NOT NULL,"
        "PRIMARY KEY(chapter_id,source_id,subtitle_id))"
    )
    for sid, lib, tag in links:
        conn.execute(
            "INSERT INTO chapter_tracks(chapter_id,source_id,library_key,path_tag,subtitle_id) "
            "SELECT id,?,?,?,? FROM media_chapters WHERE canonical_key=? AND subtitle_sha256=? AND prompt_ver=? "
            "ON CONFLICT(chapter_id,source_id,subtitle_id) DO UPDATE SET "
            "library_key=excluded.library_key,path_tag=excluded.path_tag "
            "WHERE library_key!=excluded.library_key OR path_tag!=excluded.path_tag",
            (sid, lib, tag, sub, key, digest, prompt),
        )


def chapter_ids(db, conn, keys, uid, *, allowed=None, source_id=0, ok_only=True, recovery=None):
    """Return selected row IDs and titles where a work-wide tag is not evidence.

    Resolve the player's edition using *all* sources for ambiguity, then only
    visible sources for playback. Lists never open media or sidecars. Direct
    requests may provide a narrow set of legacy matches for local proof.
    """
    keys = set(keys)
    if not keys:
        return {}, set()
    if uid:
        current = inventory_scope(db, uid)
        if current is not None:
            allowed = current if allowed is None else current.intersection(allowed)
    encoded = json.dumps(list(keys))
    where = " IN (SELECT value FROM json_each(?))"
    visible = defaultdict(dict)
    counts = defaultdict(int)
    replaced = set()
    with db.catalog_db() as catalog:
        for ck, sid, lib, path, size, oshash, changed in catalog.execute(
            "SELECT i.canonical_key,s.id,s.library_key,s.file_path,s.file_size,s.oshash,o.replaced_at "
            "FROM catalog_items i JOIN catalog_sources s ON s.item_id=i.id "
            "LEFT JOIN source_observations o ON o.source_id=s.id WHERE i.canonical_key" + where +
            " ORDER BY s.is_online DESC,s.id", (encoded,)
        ):
            counts[ck] += 1
            if allowed is None or lib in allowed:
                visible[ck][sid] = (lib, path, size, oshash)
                if changed:
                    replaced.add(sid)
    choices = dict(conn.execute("SELECT canonical_key,file_key FROM stream_choice WHERE user_id=? AND canonical_key"
                                + where, (uid, encoded)))
    pins = dict(conn.execute("SELECT canonical_key,subtitle_id FROM subtitle_choice WHERE user_id=? AND canonical_key"
                             + where, (uid, encoded)))
    selected = {}
    for ck, sources in visible.items():
        choice = choices.get(ck, "")
        sid = source_id or next((s for s in sources if choice in (str(s), f"f{s}")), next(iter(sources)))
        if sid in sources:
            lib, path, size, oshash = sources[sid]
            selected[ck] = (sid, lib, _tag(path, size, oshash))

    def current(ck, sid, lib, tag):
        source = selected.get(ck)
        if not source or source[:2] != (sid, lib):
            return False
        if "." in tag:
            return source[2] == tag
        return sid not in replaced and source[2].split(".")[0] == tag

    bound = defaultdict(set)
    valid = defaultdict(set)
    for ck, sub, sid, lib, tag in conn.execute(
        "SELECT canonical_key,subtitle_id,source_id,library_key,path_tag FROM subtitle_sidecars WHERE canonical_key"
        + where, (encoded,)
    ):
        bound[ck].add(sub)
        if current(ck, sid, lib, tag):
            valid[ck].add(sub)
    tracks = defaultdict(set)
    mismatched = set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chapter_tracks'").fetchone():
        for ck, rid, sub, sid, lib, tag in conn.execute(
            "SELECT m.canonical_key,m.id,t.subtitle_id,t.source_id,t.library_key,t.path_tag "
            "FROM media_chapters m JOIN chapter_tracks t ON t.chapter_id=m.id WHERE m.canonical_key"
            + where, (encoded,)
        ):
            bound[ck].add(sub)
            if current(ck, sid, lib, tag):
                valid[ck].add(sub)
                tracks[rid].add(sub)
            elif ck in selected and selected[ck][0] == sid and "." in tag:
                mismatched.add(rid)
    ambiguous = {k for k in keys if counts[k] > 1 or bound[k] - valid[k]}
    ambiguous.update(ck for ck, (sid, _, _) in selected.items() if sid in replaced)
    result = {}
    recoverable = defaultdict(set)
    for ck, rid, digest in conn.execute(
        "SELECT canonical_key,id,subtitle_sha256 FROM media_chapters WHERE canonical_key" + where +
        (" AND status='ok'" if ok_only else "") + " ORDER BY updated_at DESC,id DESC", (encoded,)
    ):
        if ck in result or (ck not in selected and (allowed is not None or counts[ck] or source_id)):
            continue
        # A sidecar receipt names the content by its 24-digit SHA prefix.
        # Unknown imports remain readable on the legacy single-edition path.
        sid = digest[:24] if len(digest) == 64 else ""
        matched = tracks[rid]
        if rid in mismatched and not matched:
            continue
        if sid in valid[ck]:
            matched.add(sid)
        pin_miss = pins.get(ck) in valid[ck] and pins[ck] not in matched
        if (ck in ambiguous and not matched) or pin_miss:
            if sid and ck in selected:
                recoverable[ck].add(digest)
            continue
        result[ck] = rid
    missing = recoverable.keys() - result.keys()
    if recovery and missing:
        from server.ai.subtitles import SubtitlePlotService

        # Bound synchronous work even when a common word matches the whole catalog.
        recovered = set()
        for key in recovery(missing):
            if key in missing and SubtitlePlotService.recover_chapter_track(
                db, conn, key, uid, selected[key], recoverable[key]
            ):
                recovered.add(key)
        if recovered:
            ids, _ = chapter_ids(db, conn, recovered, uid, allowed=allowed, source_id=source_id, ok_only=ok_only)
            result.update(ids)
    return result, ambiguous


def chapter_row(db, conn, key, uid, *, source_id=0, allowed=None, recover=False):
    ids, ambiguous = chapter_ids(db, conn, [key], uid, allowed=allowed, source_id=source_id,
                                 ok_only=False, recovery=iter if recover else None)
    row = conn.execute("SELECT * FROM media_chapters WHERE id=? AND canonical_key=?", (ids.get(key), key)).fetchone()
    return row, key in ambiguous
