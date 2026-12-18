"""Paired database recovery for a fenced local instance, independent of the app.

Only installer-private, newly allocated slots are accepted. Media volumes,
generated cache trees and raw credentials are not part of this copier.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import ExitStack, closing
from pathlib import Path

DATABASES = ("catalog.db", "user.db")


def _check(conn):
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("database")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
        raise ValueError("empty")


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _regular(path):
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        raise ValueError("unexpected file")


def verify_pair(slot: Path) -> None:
    seal = slot / "pair.json"
    _regular(seal)
    hashes = json.loads(seal.read_bytes())
    if set(hashes) != set(DATABASES):
        raise ValueError("incomplete")
    for name in DATABASES:
        path = slot / name
        _regular(path)
        if _digest(path) != hashes[name]:
            raise ValueError("changed")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            _check(db)


def capture_pair(source: Path, slot: Path) -> None:
    """Run inside an installer fence. Hold both writer reservations until both copies close."""
    if source.resolve() != source or slot.resolve() != slot or source in slot.parents:
        raise ValueError("placement")
    slot.mkdir(mode=0o700)
    hashes = {}
    with ExitStack() as stack:
        for name in DATABASES:
            path = source / name
            _regular(path)
            lock = stack.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)))
            lock.execute("BEGIN IMMEDIATE")
        for name in DATABASES:
            dest = slot / name
            with closing(sqlite3.connect((source / name).as_uri() + "?mode=ro", uri=True)) as src:
                _check(src)
                with closing(sqlite3.connect(dest)) as out:
                    src.backup(out)
                    out.execute("PRAGMA journal_mode=DELETE")
                    _check(out)
            with dest.open("r+b") as handle:
                os.fsync(handle.fileno())
            hashes[name] = _digest(dest)
    with (slot / "pair.json").open("x", encoding="utf-8") as seal:
        json.dump(hashes, seal)
        seal.flush()
        os.fsync(seal.fileno())
    if os.name == "posix":
        for folder in (slot, slot.parent):
            fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    verify_pair(slot)
