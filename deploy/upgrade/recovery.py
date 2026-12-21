"""Private, bootable recovery slots. The regular user backup/export is independent.

Only the installer's own live data tree is eligible. An external library, mount
or hard link must never be traversed or become the target of retention.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import sys
from contextlib import closing
from pathlib import Path

from .packages import atomic, digest, regular, sync_dir
from .snapshot import DATABASES, capture_pair, verify_pair

_KEYS = {"assets", "db", "plugins"}
_PAIR = {Path("db", name + suffix) for name in DATABASES for suffix in ("", "-wal", "-shm", "-journal")}


def check_layout(root: Path, *, immutable=False):
    assert_private_tree(root)
    if (root.resolve() != root or not root.is_dir()
            or {p.name for p in root.iterdir()} != _KEYS
            or not all((root / k).is_dir() and (root / k).resolve() == root / k for k in _KEYS)):
        raise ValueError("layout")
    for name in DATABASES:
        regular(root / "db" / name)
    uri = (root / "db/catalog.db").as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    with closing(sqlite3.connect(uri, uri=True)) as c:
        c.execute("PRAGMA trusted_schema=OFF")
        for provider, raw in c.execute("SELECT provider,root_path FROM libraries"):
            if provider not in ("local", "strm"):
                continue
            # Lexical test only. Never traverse an external or cloud media mount for an update.
            if not raw or not Path(raw).is_absolute() or ".." in Path(raw).parts:
                raise ValueError("ambiguous library")
            media = Path(raw)
            if media == root or media in root.parents or root in media.parents:
                raise ValueError("media inside installation")


def _raise(exc):
    raise exc


def assert_private_tree(root: Path):
    """Reject nested mounts before walking. ismount alone misses same-device bind mounts."""
    if root.resolve() != root or root.is_mount():
        raise ValueError("placement")
    if sys.platform != "linux":
        return
    for line in Path("/proc/self/mountinfo").read_text(encoding="utf8", errors="surrogateescape").splitlines():
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split(" ")[4]))
        if mount == root or root in mount.parents:
            raise ValueError("mount")


def _entries(root: Path):
    assert_private_tree(root)
    base_device = root.stat().st_dev
    for parent, dirs, files in os.walk(root, onerror=_raise):
        parent = Path(parent)
        for leaf in sorted(dirs + files):
            p = parent / leaf
            rel = p.relative_to(root)
            info = p.lstat()
            if (p.resolve() != p or info.st_dev != base_device or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("mount or link")
            if stat.S_ISDIR(info.st_mode):
                if p.is_mount():
                    raise ValueError("mount")
                yield rel, None
            else:
                yield rel, regular(p)


def size(root):
    check_layout(root)
    return sum(info.st_size for _, info in _entries(root) if info is not None)


def _clone_file(src, dest, info):
    with src.open("rb") as original, dest.open("xb") as out:
        if not os.path.samestat(info, os.fstat(original.fileno())):
            raise ValueError("changed")
        shutil.copyfileobj(original, out, 1 << 20)
        out.flush()
        os.fsync(out.fileno())
    after = regular(src)
    if (not os.path.samestat(info, after) or after.st_size != info.st_size or after.st_mtime_ns != info.st_mtime_ns
            or digest(src) != digest(dest)):
        raise ValueError("changed")
    shutil.copystat(src, dest, follow_symlinks=False)


def clone_live(root: Path, dest: Path):
    """Build the isolated successor after admission has closed and the old writer has exited."""
    check_layout(root)
    if (dest.resolve() != dest or dest in root.parents or root in dest.parents or dest == root
            or root.stat().st_dev != dest.parent.stat().st_dev):
        raise ValueError("placement")
    dest.mkdir(mode=0o700)
    capture_pair(root / "db", dest / "db")
    verify_pair(dest / "db")
    for rel, info in _entries(root):
        if rel in _PAIR:
            continue
        target = dest / rel
        if info is None:
            if rel != Path("db"):
                target.mkdir(mode=0o700)
        else:
            if rel == Path("db/pair.json"):
                raise ValueError("reserved name")
            _clone_file(root / rel, target, info)
    verify_pair(dest / "db")
    (dest / "db/pair.json").unlink()
    for folder, _, _ in os.walk(dest, topdown=False):
        sync_dir(Path(folder))
    sync_dir(dest.parent)
    check_layout(dest)


def fingerprint(root: Path, *, immutable=False):
    check_layout(root, immutable=immutable)
    # No file names or account data are exposed by the public status route.
    return {p.as_posix(): [digest(root / p), info.st_size, stat.S_IMODE(info.st_mode)] if info else None
            for p, info in _entries(root) if not (p.parent == Path("db") and p.name.endswith("-shm"))}


def seal(directory: Path, data: Path, target: str, settings: dict):
    if not re.fullmatch("[a-f0-9]{64}", target):
        raise ValueError("target")
    details = dict(previous=target, files=fingerprint(data), settings=settings)
    atomic(directory / "seal.json", json.dumps(details, sort_keys=True).encode())
    return digest(directory / "seal.json")


def verify(directory: Path, data: Path, checksum: str, *, immutable=False):
    record = directory / "seal.json"
    if digest(record) != checksum:
        raise ValueError("seal")
    before = json.loads(record.read_bytes())
    if before["files"] != fingerprint(data, immutable=immutable):
        raise ValueError("recovery changed")
    return before


def discard(directory: Path, base: Path, allowed: frozenset[str]):
    """Remove only explicitly marked installer scratch data, after checking the entire scope."""
    if (directory.parent != base or directory.name not in allowed or not directory.name
            or base != base.resolve() or directory.resolve() != directory or not directory.is_dir()
            or directory.is_mount() or (base / "live") == directory):
        raise ValueError("unsafe cleanup")
    for _ in _entries(directory):
        pass
    shutil.rmtree(directory)
    sync_dir(base)
