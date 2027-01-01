"""Bounded local file hints for gallery ranking. No memberships or image bytes.

A hint does not authorize a file open or prove that a selected image is current.
The CLI builds the same cache from read-only DBs and assets before a rollout.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import logging
import os
from pathlib import Path
import sqlite3
import struct
import sys
import tempfile
import threading
import weakref

from server.media.cloud_guard import cloud_mount_matcher, get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.scene_art import still_refs

NAME = "gallery-locations-v1.bin"
_LIMIT = 262_144
# SHA-256 of canonical reference, directory generation, then _stamp + WebP substitution.
_STAMP = struct.Struct("<QQqIq?")
_ENTRY = 32 + 16 + _STAMP.size
# A zero-size file can never be a valid _stamp. Absence is an explicit state,
# distinct from a rejected path, a permission error or an unprobed reference.
_ABSENT = bytes(_STAMP.size)
MISSING = object()
_LOCK = threading.RLock()
_LOG = logging.getLogger(__name__)


def _key(raw):
    return hashlib.sha256(os.fsencode(raw)).digest()


def _generation(parent):
    info = parent.stat()
    return _key(str((info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)))[:16]


def _remember(album, raw, key):
    """Track only hashes, including fallbacks for absent and rejected candidates."""
    if album is None or len(album) >= _LIMIT:
        return None  # On overflow, invalidate conservatively for every change.
    album.setdefault(key, None)
    # A filesystem event reports the normalized spelling of the file. Map
    # alternate spellings and WebP substitutions back to their original keys.
    if os.sep + "." + os.sep in raw or os.sep * 2 in raw:
        raw = os.path.normpath(raw)
        alias = _key(raw)
        album[alias] = (album.get(alias) or set()) | {key}
    if raw.lower().endswith((".jpg", ".jpeg", ".png")):
        alias = _key(raw.rsplit(".", 1)[0] + ".webp")
        album[alias] = (album.get(alias) or set()) | {key}
    return album


class _Changes:
    """Drain local Linux directory events at snapshot boundaries, without a worker.

    Directory mtime cannot tell us about an overwrite, including one with a
    restored mtime. Events are only hints for invalidation, never authorization.
    """
    def __init__(self):
        self.fd = -1
        self.album = None
        self.album_revision = 0
        self.watches = {}
        self.bound = {}
        if sys.platform == "linux":
            import ctypes
            try:
                self.libc = ctypes.CDLL(None)
                self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
                if self.fd >= 0:
                    weakref.finalize(self, os.close, self.fd)
            except (AttributeError, OSError):
                self.fd = -1

    def add(self, parent):
        if self.fd < 0:
            return False
        if parent in self.bound:
            return True
        if len(self.watches) >= 8192:
            return False
        # MODIFY, ATTRIB, CLOSE_WRITE, MOVE, CREATE, DELETE, DELETE/MOVE_SELF;
        # ONLYDIR | DONT_FOLLOW. Never watch the contents of a linked directory.
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(parent), 0x03000FCE)
        if wd < 0:
            return False
        self.watches[wd] = parent
        self.bound[parent] = wd
        return True

    def drain(self, entries):
        changed = False
        while self.fd >= 0:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            except OSError:
                self.fd = -1
                entries.clear()
                self.album_revision += 1
                return True
            if not data:
                break
            pos = 0
            while pos < len(data):
                wd, mask, _, length = struct.unpack_from("iIII", data, pos)
                pos += 16
                name = os.fsdecode(data[pos:pos + length].rstrip(b"\0"))
                pos += length
                # Queue overflow, unmount or replacing a watched directory.
                if not name or wd not in self.watches:
                    entries.clear()
                    self.album_revision += 1
                    self.bound.pop(self.watches.pop(wd, None), None)
                    changed = True
                    continue
                path = self.watches[wd] / name
                key = _key(path)
                # Keep global changes for other consumers (e.g. home rankings).
                # A new cover in a shared resources directory must not evict
                # a completely unrelated, already authorized album.
                if self.album is None or key in self.album:
                    self.album_revision += 1
                    if self.album is not None:
                        for alias in self.album[key] or ():
                            if entries.pop(alias, None) is not None:
                                changed = True
                if entries.pop(key, None) is not None:
                    changed = True
                if path.suffix.lower() == ".webp":
                    for suffix in (".jpg", ".jpeg", ".png"):
                        if entries.pop(_key(path.with_suffix(suffix)), None) is not None:
                            changed = True
                # A restored image may be absent from both the hints and the album.
                if mask & (0x80 | 0x100) and path.suffix.lower() in (".webp", ".jpg", ".jpeg", ".png", ".avif"):
                    changed = True
        return changed


class _Locations:
    def __init__(self, root, filename):
        self.root, self.filename = root, filename
        self.entries = {}
        self.revision = 0
        self.changes = _Changes()
        if filename is None:
            return
        try:
            with filename.open("rb") as file:
                data = file.read(_ENTRY * _LIMIT + 33)
            payload = memoryview(data)[32:]
            if (not payload or len(payload) % _ENTRY or len(payload) > _ENTRY * _LIMIT
                    or data[:32] != hashlib.sha256(payload).digest()):
                return
            self.entries = {data[n:n+32]: data[n+32:n+_ENTRY]
                            for n in range(32, len(data), _ENTRY)}
        except FileNotFoundError:
            pass
        except OSError:
            _LOG.warning("Gallery file hints unreadable; using live locations")

    def publish(self):
        if not self.filename or not self.entries:
            return
        blob = bytearray()
        for key, value in self.entries.items():
            blob.extend(key)
            blob.extend(value)
        with tempfile.NamedTemporaryFile(dir=self.filename.parent, prefix=".gallery-", delete=False) as temp:
            try:
                temp.write(hashlib.sha256(blob).digest())
                temp.write(blob)
                temp.close()
                os.replace(temp.name, self.filename)
            finally:
                temp.close()
                Path(temp.name).unlink(missing_ok=True)


def locations(db, root):
    with _LOCK:
        cache = getattr(db, "_gallery_locations", None)
        if cache is None or cache.root != root:
            folder = getattr(db, "db_dir", None)
            filename = None
            if folder and not Path(folder).resolve().is_relative_to(root):
                filename = Path(folder) / NAME
            cache = db._gallery_locations = _Locations(root, filename)
        if cache.changes.drain(cache.entries):
            cache.revision += 1
        return cache


def discard(db, raw):
    with _LOCK:
        cache = getattr(db, "_gallery_locations", None)
        if cache is not None:
            key = _key(raw)
            cache.entries.pop(key, None)
            if cache.changes.album is None or key in cache.changes.album:
                cache.changes.album_revision += 1
            cache.revision += 1


def include(db, photos):
    """Likes can add an unindexed photo after the main album was built."""
    with _LOCK:
        cache = getattr(db, "_gallery_locations", None)
        if cache is not None:
            for photo in photos:
                cache.changes.album = _remember(cache.changes.album, photo.original, _key(photo.original))


class Batch:
    """Short-lived, cloud-scoped directory checks. Only trusted locations can be saved."""
    def __init__(self, cache, clouds, *, album=False):
        self.cache = cache
        self.collect = album
        self.active = {} if album else None
        self.start_revision = cache.revision
        self.clouds = clouds
        self._cloud = cloud_mount_matcher(clouds or [])
        self.parents = {}
        self.by_name = {}
        self.folders = set()
        self.dirty = False

    def directory(self, parent):
        if parent not in self.parents:
            valid = None
            try:
                base = self.cache.root
                for part in parent.relative_to(base).parts:
                    base = base / part
                    if base.is_symlink() or getattr(base, "is_junction", lambda: False)():
                        raise ValueError
                if parent.resolve(strict=True) == parent:
                    with _LOCK:
                        watched = self.cache.changes.add(parent)
                    valid = (_generation(parent), watched)
            except (OSError, RuntimeError, ValueError):
                pass
            self.parents[parent] = valid
        return self.parents[parent]

    def remember(self, raw):
        self.active = _remember(self.active, raw, _key(raw))

    def matches(self, photo, directory_generation):
        value = self.cache.entries.get(_key(photo.original))
        return (value is not None and value[:16] == directory_generation
                and not self._cloud(photo.original) and _STAMP.unpack_from(value, 16)[:-1] == photo.stamp)

    def hint(self, raw, *, summary=False):
        if not isinstance(raw, str) or len(raw) > 4096:
            return
        key = _key(raw)
        if self.collect:
            self.active = _remember(self.active, raw, key)
        value = self.cache.entries.get(key)
        if not value:
            return
        # The key binds the exact spelling checked by the live resolver. Parse
        # each managed parent once per batch, and create no Path for misses.
        name = os.path.dirname(raw)
        if name not in self.by_name:
            directory = Path(name)
            if (".." in directory.parts or
                    (self.clouds and is_path_on_cloud_mount(directory, self.clouds))):
                return
            self.by_name[name] = self.directory(directory)
        parent = self.by_name[name]
        if not parent or value[:16] != parent[0] or (summary and not parent[1]):
            return
        if self.clouds and self._cloud(raw):
            return
        if value.endswith(_ABSENT):
            return MISSING if parent[1] and not summary else None
        stamp = _STAMP.unpack_from(value, 16)
        # Ranking and compact album observations accept this spelling. File
        # operations still use checked paths and revalidate the actual file.
        # An already canonical POSIX spelling needs no second path parse.
        if (summary and os.name == "posix" and not stamp[-1] and raw.startswith("/")
                and "//" not in raw and "/./" not in raw and not raw.endswith(("/", "/.", "/.."))):
            return raw, stamp[:-1]
        path = Path(raw)
        if self.clouds and str(path) != raw and is_path_on_cloud_mount(path, self.clouds):
            return
        if stamp[-1]:
            path = path.with_suffix(".webp")
        return path, stamp[:-1]

    def record(self, raw, location):
        if not location:
            return
        path, stamp = location
        parent = self.directory(path.parent)
        if not parent:
            return
        try:
            value = parent[0] + _STAMP.pack(*stamp, str(path) != raw and Path(raw) != path)
        except (OverflowError, struct.error):
            return
        self._store(raw, value)

    def absent(self, raw, parent):
        # Called only after the live resolver has received ENOENT for the
        # original AND any supported substitution in a managed directory.
        state = self.parents.get(parent)
        if state and state[1]:
            self._store(raw, state[0] + _ABSENT)

    def _store(self, raw, value):
        key = _key(raw)
        with _LOCK:
            entries = self.cache.entries
            if (len(entries) < _LIMIT or key in entries) and entries.get(key) != value:
                entries[key] = value
                self.dirty = True

    def save(self):
        with _LOCK:
            if self.collect:
                # Another reader could have drained events against the previous
                # album during this load. In that case the next reader rechecks.
                if self.start_revision != self.cache.revision:
                    self.cache.changes.album_revision += 1
                self.cache.changes.album = self.active
            if self.dirty:
                try:
                    self.cache.publish()
                except OSError:
                    _LOG.warning("Cannot persist gallery hints; live checks remain enabled")


def _readonly(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def build(db_dir: Path, assets_dir: Path, output_dir: Path):
    """One offline pass. Keep mounted DBs read-only, write only to a private output."""
    from .library import _picture

    class Reader:
        def catalog_db(self):
            return _readonly(db_dir / "catalog.db")

    reader = Reader()
    _, clouds = get_cloud_mount_scope(reader)
    root = assets_dir.absolute()
    if (root.is_symlink() or root.resolve(strict=True) != root or is_path_on_cloud_mount(root, clouds)
            or output_dir.resolve().is_relative_to(root)):
        raise ValueError("Use local managed assets and a private cache directory")
    output_dir.mkdir(exist_ok=True, parents=True)
    cache = _Locations(root, None)
    batch = Batch(cache, clouds)

    def add(ref):
        if not isinstance(ref, str) or not os.path.isabs(ref) or _key(ref) in cache.entries:
            return
        batch.record(ref, _picture(root, ref, clouds, batch))

    with reader.catalog_db() as db:
        for row in db.execute("SELECT extrafanart_json FROM catalog_items"):
            for ref in still_refs(row[0]):
                add(ref)
    with _readonly(db_dir / "user.db") as db:
        for row in db.execute("SELECT json_extract(fields_json,'$.stills') FROM personal_works "
                              "WHERE json_valid(fields_json)"):
            for ref in still_refs(row[0]):
                add(ref)
        for row in db.execute("SELECT still_ref FROM still_attrs"):
            add(row[0])
    cache.filename = output_dir / NAME
    cache.publish()
    return len(cache.entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("db-dir", "assets-dir", "output-dir"):
        parser.add_argument("--" + flag, type=Path, required=True)
    print("gallery file locations:", build(**vars(parser.parse_args())))
