"""On-disk projection of plain reviewed stills in the private source database.

No user, title, approval, permission, signed URL or personalized tag enters the
projection. The live owner's album query, source tokens, mount configuration
and current manifest observations must all agree. Rebuild only from the normal
resolver, on the existing background worker, after serving the foreground.
"""
import hashlib
import json
import logging
import sqlite3
import threading
from datetime import datetime
import time
from collections import defaultdict
from functools import lru_cache

from .match import Observation

_LIMIT = 64 * 1024 * 1024
_MAX_WORK = 1024 * 1024
_LOG = logging.getLogger("avera.gallery")


@lru_cache(1)
def _format():
    # Invalidate the projection on changes to classification or review rules.
    from pathlib import Path
    from . import archive, library, match, terms
    from server.ai import still_index
    from server.media import scene_art
    digest = hashlib.sha256(b'gallery-frames-1')
    for mod in (library, match, archive, terms, still_index, scene_art):
        digest.update(Path(mod.__file__).read_bytes())
    return digest.digest()


def _prefix(root, boundary):
    return hashlib.sha256(_format() + str(root).encode() + boundary).digest()


def _encode(rows, signatures, prefix):
    data = []
    for p in rows:
        if (p.original != p.vector_ref or p.original != str(p.location) or not p.indexed
                or p.supplement or not p.pending_digest or p.pending_digest != p.cover_digest
                or p.stale_vector or p.observed <= 0):
            return
        source, indexed = signatures[p.id][4]
        data.append([p.original, p.stamp, sorted(p.derived.common),
                     [sorted(group) for group in p.derived.subjects], p.quality,
                     p.attributes, p.semantic_proof, p.observed, p.pending_digest,
                     source.hex(), indexed])
    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
    if len(payload) <= _MAX_WORK:
        return hashlib.sha256(prefix + payload).digest() + payload


def flush(ctx, stop):
    """Publish at most once per changed snapshot, yielding to real users."""
    pending = getattr(ctx.vision, "_pending_frames", None)
    snap = getattr(ctx.vision, "_picture_signatures", None)
    if not pending or not snap or pending != id(snap[0]):
        return
    interrupt = threading.Event()
    ctx.vision._publishing_frames = interrupt

    def busy():
        return (interrupt.is_set() or stop.is_set() or ctx.ingest_pipeline.playback_active()
                or ctx.vision._picture_signatures is not snap)

    try:
        if not busy() and save(ctx, snap[0], busy) is not False and not busy():
            ctx.vision._pending_frames = None
    finally:
        ctx.vision._publishing_frames = None


def save(ctx, photos, busy=lambda: False):
    snapshot = getattr(ctx.vision, "_picture_signatures", None)
    if not snapshot or snapshot[0] is not photos or len(photos) < 128:
        return
    _, signatures, current, _, works, _, tokens = snapshot
    if not current or not works or not tokens:
        return
    try:
        prefix = _prefix(ctx.settings.assets_dir.absolute(), current[0][0][0])
        by_work = defaultdict(list)
        for i, p in enumerate(photos.values()):
            if i % 1024 == 0 and busy():
                return False
            if p.key in works and p.key in tokens:
                by_work[p.key].append(p)
        with ctx.db.user_db() as conn:
            existing = dict(conn.execute("SELECT canonical_key,marker FROM album_frames"))
        batch, size = [], 0
        for i, (key, rows) in enumerate(by_work.items()):
            if i % 64 == 0 and busy():
                return False
            marker = hashlib.sha256(prefix + tokens[key] + works[key]).digest()
            if existing.get(key) == marker:
                continue
            packed = _encode(rows, signatures, marker)
            if not packed:
                continue
            batch.append((key, marker, packed, tokens[key]))
            size += len(packed)
            if size >= 512 * 1024:
                if busy():
                    return False
                _publish(ctx.db, batch)
                batch, size = [], 0
        if batch:
            if busy():
                return False
            _publish(ctx.db, batch)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        _LOG.warning("Album projection unavailable, keeping live reads")
        return False


def _publish(db, batch):
    # Compare-and-swap in the same transaction. Do not pin writers across
    # filesystem access or CPU work. Never evict the original evidence.
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        used = conn.execute("SELECT coalesce(sum(length(payload)),0) FROM album_frames").fetchone()[0]
        for key, marker, payload, token in batch:
            old = conn.execute("SELECT coalesce(length(f.payload),0) FROM album_input_versions v "
                               "LEFT JOIN album_frames f USING(canonical_key) "
                               "WHERE v.canonical_key=? AND v.token=?", (key, token)).fetchone()
            if old is None or used + len(payload) - old[0] > _LIMIT:
                continue
            conn.execute("INSERT OR REPLACE INTO album_frames VALUES(?,?,?)", (key, marker, payload))
            used += len(payload) - old[0]


def restore(db, inputs, albums, batch, uid, photos, signatures):
    from .library import Photo, _INODE_CHANGE_TIME
    if not _INODE_CHANGE_TIME or not inputs.tokens or not inputs.works or len(albums) < 128:
        return
    try:
        prefix = _prefix(batch.cache.root, inputs.current[0][0][0])
        rows = db.execute("SELECT canonical_key,marker,payload FROM personal.album_frames "
                          "WHERE canonical_key IN (SELECT value FROM json_each(?))",
                          (json.dumps(list(albums)),))
        now = time.time()
        for key, marker, payload in rows:
            if key not in inputs.tokens or key not in inputs.works:
                continue
            if marker != hashlib.sha256(prefix + inputs.tokens[key] + inputs.works[key]).digest():
                continue
            if not isinstance(payload, bytes) or hashlib.sha256(marker + payload[32:]).digest() != payload[:32]:
                continue
            mid, title, number, _, actor = albums[key]
            found = []
            for raw, stamp, labels, groups, quality, attr, semantic, first, sha, source, when in json.loads(payload[32:]):
                loc = batch.hint(raw, summary=True)
                if not isinstance(loc, tuple) or loc[1] != tuple(stamp) or str(loc[0]) != raw:
                    break
                path, stamp = loc
                # Summary hints require watched, matching parent generations.
                if first > now or datetime.fromisoformat(when.replace('Z', '+00:00')).timestamp() > now:
                    break
                pid = hashlib.sha256(json.dumps([uid, key, raw, stamp]).encode()).hexdigest()[:32]
                obs = Observation(frozenset(labels), tuple(map(frozenset, groups)))
                p = Photo(pid, mid, key, str(title or ""), str(number or key), raw, path, stamp,
                          obs, quality, attr, raw, semantic, first, actor, sha, sha, True)
                found.append((p, (mid, title, number, raw, (bytes.fromhex(source), when), actor, path, ())))
            else:
                if found:
                    inputs.reused.add(key)
                    for p, signature in found:
                        photos[p.id] = p
                        signatures[p.id] = signature
    except (OSError, TypeError, ValueError, sqlite3.Error):
        _LOG.warning("Partial album projection, checking remaining inputs live")
