"""Read-time artwork for already scoped works. Never associate a person by title."""
from collections import defaultdict
from functools import lru_cache
import time
import json
import stat
from pathlib import Path

from server.domains.library_art import reader_art
from server.ingest.inventory import source_condition
from server.media.cloud_guard import is_path_on_cloud_mount
from server.media.scene_art import still_refs, valid_ref


def additions(db, user_id, rows):
    """A temporary frame belongs to one permitted source, even on a multi-file work."""
    allowed = defaultdict(set)
    for row in rows:
        allowed[row["canonical_key"]].add(row["sid"])
    if not user_id or not allowed:
        return {}
    result = reader_art(db, user_id)
    with db.user_db() as conn:
        selected = {ck: (sid, ready, ms) for ck, sid, ready, ms in conn.execute(
            "SELECT canonical_key,file_id,ready,ms FROM temp_cover WHERE user_id IN (1,?) "
            "ORDER BY CASE WHEN user_id=? THEN 1 ELSE 0 END", (user_id, user_id))}
    safe = {}
    for key, ids in allowed.items():
        art = result.get(key)
        if not art:
            continue
        if art[2]:
            safe[key] = art
            continue
        sid, ready, ms = selected.get(key, (None, False, 0))
        if ready and sid in ids and isinstance(ms, int):
            path = db.db_dir.parent / "assets" / "frames" / str(sid) / f"{ms}.cover.jpg"
            if not path.is_symlink() and usable(str(path), []):
                safe[key] = art
    return safe


def creator_art(db, conn, user_id, libraries, page):
    ids = sorted({i for item in page for i in item["_works"]})
    sql, args = source_condition(libraries)
    rows = conn.execute(
        "SELECT ci.canonical_key,cs.id sid FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
        f"WHERE ci.id IN (SELECT value FROM json_each(?)) AND {sql}", (json.dumps(ids), *args))
    return additions(db, user_id, rows)


def usable(ref, roots):
    if not _usable(ref, tuple(map(str, roots)), int(time.monotonic() // 30)):
        return False
    # The cached path classification cannot establish that a file still exists.
    try:
        info = Path(ref).stat()
        return stat.S_ISREG(info.st_mode) and info.st_size > 0
    except OSError:
        return False


@lru_cache(maxsize=16384)
def _usable(ref, roots, bucket):
    if not ref or ref.startswith(("//", chr(92), "http:", "https:")) or not valid_ref(ref):
        return False
    try:
        path = Path(ref)
        return (path.is_absolute() and not is_path_on_cloud_mount(ref, roots)
                and not is_path_on_cloud_mount(path.resolve(), roots)
                and path.is_file() and path.stat().st_size > 0)
    except (OSError, RuntimeError, ValueError):
        return False


def decorate(rows, personal, roots):
    """Resolve only catalog metadata and managed art, never seek media on a page request."""
    for row in rows:
        picked = personal.get(row["canonical_key"])
        if picked and picked[2]:
            row["manual_art"] = True
            row["poster_path"] = picked[0]
            row["art"] = list(dict.fromkeys(picked[:2]))
            continue
        refs = [row["poster_path"], row["fanart_path"]]
        refs.extend(still_refs(row["extrafanart_json"])[:6])
        images = []
        for ref in dict.fromkeys(refs):
            if usable(ref, roots):
                images.append(ref)
                if len(images) == 3:
                    break
        if picked and not images:
            images.append(picked[0])
        row["art"] = images


def montage(members):
    """First take one picture per work, then fill spare slots with other stills."""
    refs = [m["art"] if "art" in m else [m["poster_path"] or m["fanart_path"]] for m in members]
    return list(dict.fromkeys(r[i] for i in range(3) for r in refs if len(r) > i and r[i]))[:3]
