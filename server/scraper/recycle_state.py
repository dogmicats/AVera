"""An offline source is still owned unless an active recycle receipt proves otherwise."""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path, PurePosixPath


def _path(raw):
    return str(raw or "").replace("\\", "/")


def signature(path, key, sid, original, library):
    """Bind a new receipt to its particular file, without reading the movie."""
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or not st.st_ino:
        raise ValueError("无法确认普通文件的身份，请手动检查。")
    fields = [key, int(sid), _path(original), library, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:20]


def parts(receipt):
    name = PurePosixPath(_path(receipt["recycled_path"])).name
    return re.fullmatch(r"\d{8}T\d{6}Z(?:-([0-9a-f]{20}))?_(\d+)_(.+)", name, re.S)


def matches(receipt, source):
    """Match historical receipts without looking at the mount or guessing by title."""
    if receipt["restored_at"] or source["is_online"]:
        return False
    original = _path(receipt["original_path"])
    recycled = PurePosixPath(_path(receipt["recycled_path"]))
    if (not original or _path(source["file_path"]) != original
            or recycled.parent.name != ".avera_recycle"
            or not source["created_at"] or not receipt["deleted_at"]
            or source["created_at"] > receipt["deleted_at"]):
        return False
    prefix = parts(receipt)
    return bool(prefix and prefix[2] == str(source["id"])
                and prefix[3] == PurePosixPath(original).name
                and recycled.is_absolute() == PurePosixPath(original).is_absolute()
                and PurePosixPath(original).is_relative_to(recycled.parent.parent)
                and ".." not in recycled.parts and ".." not in PurePosixPath(original).parts)


def visible_sources(conn, key, sources):
    if all(s["is_online"] for s in sources):
        return sources
    receipts = conn.execute("SELECT * FROM recycle_bin_records WHERE canonical_key=? AND restored_at=''",
                            (key,)).fetchall()
    return [s for s in sources if not any(matches(rec, s) for rec in receipts)]


def offline_id(conn, receipt):
    rows = conn.execute(
        "SELECT s.id,s.is_online,s.file_path,s.created_at FROM catalog_sources s "
        "JOIN catalog_items i ON i.id=s.item_id WHERE i.canonical_key=? AND s.is_online=0",
        (receipt["canonical_key"],))
    return next((s["id"] for s in rows if matches(receipt, s)), None)


def verify_stored(receipt, root, library):
    """Re-authorize a receipt before any mutation. Unknown states retain the record."""
    from server.scraper.organize_guard import safe

    original = safe(root, Path(receipt["original_path"]))
    stored = safe(root, Path(receipt["recycled_path"]))
    parsed = parts(receipt)
    if (not parsed or parsed[3] != original.name or stored.parent.name != ".avera_recycle"
            or stored.parent.parent not in (root, original.parent)):
        raise ValueError("回收位置与原件不符合，请先核对记录。")
    # A receipt from before file identities were captured can only be checked
    # against the original name, directory, source ID and saved file size.
    if (stored.lstat().st_size != receipt["file_size"] or
            (parsed[1] and signature(stored, receipt["canonical_key"], parsed[2], original, library) != parsed[1])):
        raise ValueError("回收文件已变化，未操作，请先核对原件。")
    return stored
