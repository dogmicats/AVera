"""Pick a timeline per reader before grouping, ranking or quoting chapters."""
from __future__ import annotations

from collections import defaultdict
import json

from server.ai.subtitle_access import _tag
from server.ingest.inventory import inventory_scope

CHOICE_TABLES = ("stream_choice", "subtitle_choice", "subtitle_sidecars", "users", "libraries")


def chapter_ids(db, conn, keys, uid, *, allowed=None, source_id=0, ok_only=True):
    """Return selected row IDs and titles where a work-wide tag is not evidence.

    Resolve the player's edition using *all* sources for ambiguity, then only
    visible sources for playback. Do not read media or sidecars on a list path.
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
    with db.catalog_db() as catalog:
        for ck, sid, lib, path in catalog.execute(
            "SELECT i.canonical_key,s.id,s.library_key,s.file_path FROM catalog_items i "
            "JOIN catalog_sources s ON s.item_id=i.id WHERE i.canonical_key" + where +
            " ORDER BY s.is_online DESC,s.id", (encoded,)
        ):
            counts[ck] += 1
            if allowed is None or lib in allowed:
                visible[ck][sid] = (lib, path)
    choices = dict(conn.execute("SELECT canonical_key,file_key FROM stream_choice WHERE user_id=? AND canonical_key"
                                + where, (uid, encoded)))
    pins = dict(conn.execute("SELECT canonical_key,subtitle_id FROM subtitle_choice WHERE user_id=? AND canonical_key"
                             + where, (uid, encoded)))
    selected = {}
    for ck, sources in visible.items():
        choice = choices.get(ck, "")
        sid = source_id or next((s for s in sources if choice in (str(s), f"f{s}")), next(iter(sources)))
        if sid in sources:
            lib, path = sources[sid]
            selected[ck] = (sid, lib, _tag(path))
    bound = defaultdict(set)
    valid = defaultdict(set)
    for ck, sub, sid, lib, tag in conn.execute(
        "SELECT canonical_key,subtitle_id,source_id,library_key,path_tag FROM subtitle_sidecars WHERE canonical_key"
        + where, (encoded,)
    ):
        bound[ck].add(sub)
        if selected.get(ck) == (sid, lib, tag):
            valid[ck].add(sub)
    ambiguous = {k for k in keys if counts[k] > 1 or bound[k] - valid[k]}
    result = {}
    for ck, rid, digest in conn.execute(
        "SELECT canonical_key,id,subtitle_sha256 FROM media_chapters WHERE canonical_key" + where +
        (" AND status='ok'" if ok_only else "") + " ORDER BY updated_at DESC,id DESC", (encoded,)
    ):
        if ck in result or (ck not in selected and (allowed is not None or counts[ck] or source_id)):
            continue
        # A sidecar receipt names the content by its 24-digit SHA prefix.
        # Unknown imports remain readable on the legacy single-edition path.
        sid = digest[:24] if len(digest) == 64 else ""
        if ck in ambiguous and sid not in valid[ck]:
            continue
        if pins.get(ck) in valid[ck] and pins[ck] != sid:
            continue
        result[ck] = rid
    return result, ambiguous


def chapter_row(db, conn, key, uid, *, source_id=0, allowed=None):
    ids, ambiguous = chapter_ids(db, conn, [key], uid, allowed=allowed, source_id=source_id, ok_only=False)
    row = conn.execute("SELECT * FROM media_chapters WHERE id=? AND canonical_key=?", (ids.get(key), key)).fetchone()
    return row, key in ambiguous
