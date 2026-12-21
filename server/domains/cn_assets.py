"""Small idle batches. Never move, delete, merge or enqueue media."""
import hashlib
from pathlib import Path
import stat
import threading
import time

from server.domains.cn_discovery import group_candidates, load_rows, uid
from server.ingest.cn_directory import get, put
from server.media.cloud_guard import active_transfer_or_cast, get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import is_heavy_ffmpeg_busy
from server.media.fingerprint import extract_smart_frame_poster

_LOCK = threading.Lock()
_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".ts", ".flv"}
_BATCH = 64 * 1024 * 1024


def version(row):
    return uid("v1", row["canonical_key"], row["sid"], row["source_version"],
               row["library_key"], row["file_path"], row["file_size"], row["oshash"])


def verified_group(rows, proofs):
    values = {proofs.get(version(r)) for r in rows}
    return len(values) == 1 and None not in values


def busy(db):
    if active_transfer_or_cast(db) or is_heavy_ffmpeg_busy():
        return True
    from server.media.cloud_cover_drip import RECENT_PLAY_YIELD_SEC
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - RECENT_PLAY_YIELD_SEC))
    with db.user_db() as c:
        return bool(c.execute("SELECT 1 WHERE EXISTS(SELECT 1 FROM history WHERE played_at>=?) "
                              "OR EXISTS(SELECT 1 FROM play_progress WHERE at>=?)", (cutoff, cutoff)).fetchone())


def local(r, roots, excluded):
    if r["provider"] != "local" or r["is_strm"] or not r["is_online"] or r["file_size"] <= 0:
        return None
    root = roots.get(r["library_key"])
    path = Path(r["file_path"])
    if not root or path.suffix.lower() not in _EXT or not path.is_absolute():
        return None
    if path.anchor.startswith("\\\\") or ".." in path.parts or is_path_on_cloud_mount(path, excluded):
        return None
    try:
        if not path.is_relative_to(root) or path.is_symlink() or path.resolve(strict=True) != path:
            return None
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != r["file_size"]:
            return None
        return path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    except (OSError, RuntimeError):
        return None


def compare(rows, roots, excluded, db, stop, deadline):
    """Proof is historical and scope-bound. Missing files and partial reads prove nothing."""
    evidence = {}
    sources = [local(r, roots, excluded) for r in rows]
    if not all(sources):
        return {}
    for r, src in zip(rows, sources):
        total = 0
        digest = hashlib.sha256()
        with src[0].open("rb") as stream:
            while True:
                if stop() or time.monotonic() >= deadline or busy(db):
                    return {}
                chunk = stream.read(4 * 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > r["file_size"]:
                    return {}
                digest.update(chunk)
        if total != r["file_size"]:
            return {}
        evidence[version(r)] = digest.hexdigest()
    if sources != [local(r, roots, excluded) for r in rows]:
        return {}
    return evidence


def missing(r):
    return (not r["poster_path"] and not r["fanart_path"] and r["locked_fields_json"] == "[]"
            and r["provider"] == "local" and r["is_online"] and not r["is_strm"])


def publish(db, r, poster):
    # Compare both sides of the join after decoding. A later scan or manual change wins.
    from server.domains.creators import _NOT_PRIVATE
    with db.catalog_db() as conn:
        conn.execute("PRAGMA busy_timeout=100")
        return conn.execute(
            "UPDATE catalog_items AS ci SET poster_path=? WHERE ci.id=? AND ci.canonical_key=? "
            "AND ci.updated_at=? AND ci.content_type='cn_selfie' AND ci.poster_path='' AND ci.fanart_path='' "
            f"AND ci.locked_fields_json='[]' AND {_NOT_PRIVATE} AND EXISTS (SELECT 1 FROM catalog_sources s "
            "JOIN libraries l ON l.library_key=s.library_key WHERE s.item_id=ci.id AND s.id=? "
            "AND s.library_key=? AND s.file_path=? AND s.file_size=? AND s.updated_at=? "
            "AND s.provider='local' AND l.provider='local' AND s.is_strm=0 AND s.is_online=1)",
            (poster, r["id"], r["canonical_key"], r["updated_at"], r["sid"], r["library_key"],
             r["file_path"], r["file_size"], r["source_version"])).rowcount


def batch(db, assets, *, stop=lambda: False, limit=4):
    if not _LOCK.acquire(blocking=False):
        return {"state": "busy"}
    try:
        return _run(db, Path(assets), stop, min(8, max(0, limit)))
    finally:
        _LOCK.release()


def _run(db, assets, stop, limit):
    if stop() or busy(db):
        return {"state": "busy"}
    cloud, excluded = get_cloud_mount_scope(db)
    with db.catalog_db() as conn:
        roots = {k: Path(p) for k, p in conn.execute(
            "SELECT library_key,root_path FROM libraries WHERE provider='local' AND read_only=1")
                 if k not in cloud and p and Path(p).is_absolute()}
        rows = load_rows(conn, set(roots))
    with db.user_db() as conn:
        progress = get(conn, "cn_frame_progress", {})
        proofs = get(conn, "cn_equality_v1", {})
    after = progress.get("after", 0)
    from server.domains.library_art import reader_art
    known = reader_art(db, 1)
    ordered = sorted((r for r in rows if missing(r) and r["canonical_key"] not in known),
                     key=lambda r: (r["sid"] <= after, r["sid"]))
    deadline = time.monotonic() + 12
    count = checked = visited = 0
    dest = assets / "frame_posters"
    if dest.is_symlink():
        return {"state": "unsafe"}
    for r in ordered[:limit * 4]:
        if stop() or count >= limit or time.monotonic() >= deadline or busy(db):
            break
        after = r["sid"]
        src = local(r, roots, excluded)
        if not src:
            continue
        visited += 1
        stamp = uid("art", version(r), src[1])[4:]
        poster = extract_smart_frame_poster(src[0], dest, oshash=stamp,
                                             duration_sec=r["duration_sec"], timeout=4)
        if (poster and not stop() and not busy(db) and src == local(r, roots, excluded)
                and not Path(poster).is_symlink()):
            count += publish(db, r, poster)
    # Never hash a whole library. Only complete small groups use the idle byte budget.
    remaining = _BATCH
    for group in group_candidates(rows):
        size = sum(r["file_size"] for r in group)
        if size > remaining or all(version(r) in proofs for r in group):
            continue
        if stop() or time.monotonic() >= deadline or busy(db):
            break
        try:
            result = compare(group, roots, excluded, db, stop, deadline)
        except OSError:
            result = {}
        remaining -= size
        proofs.update(result)
        checked += len(result)
    progress = dict(after=after, attempted=visited, filled=count, checked=checked,
                    state="complete" if not stop() and not busy(db) else "paused")
    with db.user_db() as conn:
        conn.execute("PRAGMA busy_timeout=100")
        conn.execute("BEGIN IMMEDIATE")
        put(conn, "cn_frame_progress", progress)
        if checked:
            current = {version(r) for r in rows}
            put(conn, "cn_equality_v1", dict([(k, v) for k, v in proofs.items() if k in current][-4000:]))
    return progress
