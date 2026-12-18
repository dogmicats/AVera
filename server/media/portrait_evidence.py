"""Bounded cache of anonymous observations for local portrait selection.

Only an authorized source revision can retrieve a record. No names, user IDs,
image bytes, filenames, user decisions or per-actor match results go on disk.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import stat
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from server.media import cloud_guard

VERSION = 1
BUDGET = 48 * 1024 * 1024
DISK_RESERVE = 256 * 1024 * 1024
RETENTION = 14 * 86400
_MAX = 24 * 1024
_LOCK = threading.RLock()
_SLOTS = tuple(threading.Lock() for _ in range(103))


class Interrupted(Exception):
    """The requester has yielded, not a negative finding about a frame."""


class Denied(Exception):
    """A requester's current scope no longer covers this local actor."""


class Changed(Exception):
    """The local source, its ownership, or access changed while reading."""


def digest(parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError("unexpected observation store object")
    return info


def safe_path(path):
    """Check one component at a time before resolving potentially remote symlinks."""
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        return False
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            return False
    return True


def unambiguous_file(path, root):
    """A second directory entry can belong to an invisible library."""
    if not root or not path.is_relative_to(root) or not safe_path(path):
        return False
    info = path.lstat()
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_dev == Path(root).stat().st_dev)


def _local_directory(path):
    return (path.is_absolute() and not path.is_symlink() and
            not getattr(path, "is_junction", lambda: False)() and
            path.is_dir() and path.resolve(strict=True) == path)


def _secret(folder):
    target = folder / ".key"
    if not target.exists():
        key = secrets.token_bytes(32)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(target, flags, 0o600), "wb") as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
    info = regular(target)
    if info.st_size != 32 or (os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise OSError("private analysis key unavailable")
    secret = target.read_bytes()
    return AESGCM(secret), hmac.digest(secret, b"portrait:retention", "sha256")


@lru_cache(maxsize=12)
def _fingerprint(path, version):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _model(path):
    try:
        s = path.stat()
        return _fingerprint(path, (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
    except OSError:
        return ""


def model_revision(assets_dir):
    from server.media import portrait_verify
    import cv2
    return digest([VERSION, cv2.__version__, _model(Path(portrait_verify.YUNET_MODEL_PATH)),
                   _model(assets_dir / "models" / portrait_verify._MODEL)])


@dataclass(frozen=True)
class Source:
    file_id: int
    item_id: int
    library: str
    path: Path
    revision: str

    @classmethod
    def bind(cls, fid, iid, library, path):
        from server.domains.local_samples import local_revision
        return cls(fid, iid, library, path, local_revision(fid, path))

    def verify(self, db, actor_id):
        from server.domains.local_samples import local_revision
        try:
            keys, roots = cloud_guard.get_cloud_mount_scope(db)
            if (self.library in keys or cloud_guard.is_path_on_cloud_mount(self.path, roots)
                    or self.path.suffix.lower() == ".strm"):
                raise Changed
            with db.catalog_db() as c:
                row = c.execute(
                    "SELECT s.file_path,l.root_path FROM catalog_sources s "
                    "JOIN libraries l ON s.library_key=l.library_key "
                    "JOIN item_actors a ON s.item_id=a.item_id "
                    "WHERE s.id=? AND s.item_id=? AND s.library_key=? AND a.actor_id=? "
                    "AND s.is_online=1 AND s.is_strm=0 AND s.provider IN ('local','legacy_amane') "
                    "AND l.provider IN ('local','legacy_amane')",
                    (self.file_id, self.item_id, self.library, actor_id)).fetchone()
            if not row or Path(row[0]) != self.path:
                raise Changed
            if (not unambiguous_file(self.path, row[1]) or self.path.resolve(strict=True) != self.path or
                    local_revision(self.file_id, self.path) != self.revision):
                raise Changed
        except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error) as exc:
            raise Changed from exc

    def token(self, model, ms, kind):
        return digest([VERSION, self.file_id, self.item_id, self.library, self.revision, model, ms, kind])


class Store:
    """One short transaction per completed observation. Never hold a DB lock across a decode."""
    def __init__(self, assets, db, requester=None, *, existing=False):
        self.requester = requester
        self.path = None
        self.roots = ()
        self.counter = Counter()
        try:
            with _LOCK:
                _, clouds = cloud_guard.get_cloud_mount_scope(db)
                self.roots = tuple(clouds)
                root = assets / "portrait_analysis"
                if (cloud_guard.is_path_on_cloud_mount(root, clouds) or
                        any(cloud_guard.is_path_on_cloud_mount(p, [root]) for p in clouds) or
                        not safe_path(assets) or not _local_directory(assets)):
                    return
                if not existing:
                    if shutil.disk_usage(assets).free < DISK_RESERVE:
                        return
                    root.mkdir(mode=0o700, exist_ok=True)
                if not _local_directory(root):
                    return
                if os.name != "nt" and (root.stat().st_mode & 0o077 or root.stat().st_uid != os.geteuid()):
                    return
                if existing and not ((root / "evidence.sqlite3").is_file() and (root / ".key").is_file()):
                    return
                self.path = root / "evidence.sqlite3"
                self.cipher, self.retention = _secret(root)
                with self._open() as c:
                    c.execute("PRAGMA secure_delete=ON")
                    c.execute("CREATE TABLE IF NOT EXISTS observation("
                              "id TEXT PRIMARY KEY, created INTEGER NOT NULL, payload BLOB NOT NULL, "
                              "lib BLOB NOT NULL, owner BLOB NOT NULL)")
                    c.execute("CREATE INDEX IF NOT EXISTS age ON observation(created)")
                    c.execute("DELETE FROM observation WHERE created<? OR created>?",
                              (int(time.time()) - RETENTION, int(time.time()) + 60))
                if not existing:
                    self.model = model_revision(assets)
        except (OSError, ImportError, AttributeError, sqlite3.Error, ValueError):
            self.path = None

    @contextmanager
    def _open(self):
        if not self.path or not _local_directory(self.path.parent):
            raise OSError("store unavailable")
        for name in ("", "-wal", "-shm", "-journal"):
            p = Path(str(self.path)+name)
            if p.is_symlink() or (p.exists() and regular(p).st_size > BUDGET):
                raise OSError("unsafe observation store")
        with closing(sqlite3.connect(self.path, timeout=.18)) as c, c:
            c.execute("PRAGMA trusted_schema=OFF")
            pages = BUDGET // c.execute("PRAGMA page_size").fetchone()[0]
            c.execute(f"PRAGMA max_page_count={pages}")
            yield c

    def _get(self, token):
        with _LOCK, self._open() as c:
            row = c.execute("SELECT payload FROM observation WHERE id=? AND created>=?",
                            (token, int(time.time()) - RETENTION)).fetchone()
        if row:
            data = row[0]
            if not isinstance(data, bytes) or not 28 < len(data) <= _MAX:
                return
            return json.loads(self.cipher.decrypt(data[:12], data[12:], token.encode()))

    def _tag(self, purpose, value):
        return hmac.digest(self.retention, f"{purpose}/{value}".encode(), "sha256")[:16]

    def _put(self, token, entry, source):
        raw = json.dumps(entry, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > _MAX-28:
            return
        nonce = secrets.token_bytes(12)
        body = nonce + self.cipher.encrypt(nonce, raw, token.encode())
        with _LOCK, self._open() as c:
            c.execute("BEGIN IMMEDIATE")
            page = c.execute("PRAGMA page_size").fetchone()[0]
            used = c.execute("PRAGMA page_count").fetchone()[0] - c.execute("PRAGMA freelist_count").fetchone()[0]
            if (used + 12) * page >= BUDGET:
                c.execute("DELETE FROM observation WHERE rowid IN (SELECT rowid FROM observation "
                          "ORDER BY created,rowid LIMIT 512)")
            c.execute("INSERT OR REPLACE INTO observation VALUES(?,?,?,?,?)",
                      (token, int(time.time()), body, self._tag("lib", source.library),
                       self._tag("owner", self.requester)))

    def obtain(self, source, ms, kind, compute, *, cancelled, verify):
        metric = "preview" if kind.startswith("preview-") else kind
        if not self.path:
            if cancelled():
                raise Interrupted
            verify()
            self.counter[metric + "_new"] += 1
            value = compute()
            verify()
            return value
        token = source.token(self.model, ms, kind)
        lock = _SLOTS[int(token[:8], 16) % len(_SLOTS)]
        while not lock.acquire(timeout=.08):
            if cancelled():
                raise Interrupted
        try:
            if cancelled():
                raise Interrupted
            verify()
            try:
                record = self._get(token)
            except (InvalidTag, OSError, ValueError, TypeError, sqlite3.Error):
                record = None
            if isinstance(record, dict) and record.get("format") == VERSION:
                self.counter[metric + "_reused"] += 1
                return record
            self.counter[metric + "_new"] += 1
            result = compute()
            # Authorization and a concurrent administrative purge share this gate.
            with _LOCK:
                verify()
                if isinstance(result, dict) and result.get("format") == VERSION:
                    try:
                        self._put(token, result, source)
                    except (ValueError, OSError, sqlite3.Error):
                        self.counter["uncached"] += 1
            return result
        finally:
            lock.release()


def purge(assets, db, *, owner=None, library=None):
    """Forget just the removed library or observations initiated by a revoked account."""
    import logging
    if (owner is None) == (library is None):
        raise ValueError("exactly one scope is required")
    try:
        with _LOCK:
            store = Store(assets, db, existing=True)
            if store.path:
                with store._open() as c:
                    c.execute("PRAGMA secure_delete=ON")
                    if owner is not None:
                        c.execute("DELETE FROM observation WHERE owner=?", (store._tag("owner", owner),))
                    else:
                        c.execute("DELETE FROM observation WHERE lib=?", (store._tag("lib", library),))
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logging.getLogger(__name__).warning("暂时无法清理本地肖像分析缓存。请检查缓存目录的可用空间与权限。")


def summarize(info, assets, rectangle, detail):
    """Drop pixels immediately after quality measures and generic extraction.

    Store at most four unlabeled boxes and the observations needed by the
    existing matcher. A missing model or failed decode is never cached.
    """
    import base64
    import numpy as np
    from .portrait_verify import extract_face_features

    reason = info.get("reject_reason")
    if reason in ("invalid_image", "detector_unavailable"):
        return
    if reason in ("no_face", "flat_graphic"):
        return {"format": VERSION, "reject_reason": reason, "ok": False}
    faces = info.get("all_faces")
    bgr = info.get("best_bgr")
    if not faces or bgr is None or len(faces) != info.get("face_count"):
        return
    if len(faces) > 4:
        return {"format": VERSION, "reject_reason": "excess_faces", "ok": False}
    size = bgr.shape[:2]
    face_data, sharpness = [], []
    for f in faces:
        if len(f) != 15 or not np.isfinite(f).all():
            return
        face_data.append([float(x) for x in f])
        box = tuple(round(float(v)) for v in f[:4])
        sharpness.append(detail(bgr, rectangle(f, size[1], size[0]), box))
    features = extract_face_features(bgr, faces, assets, allow_download=False)
    if len(features) != len(faces):
        return
    matrix = np.asarray(features, dtype="<f4").reshape(len(faces), -1)
    if matrix.shape[1] != 128 or not np.isfinite(matrix).all():
        return
    return {"format": VERSION, "reject_reason": reason, "ok": bool(info["ok"]),
            "face_count": len(faces), "max_face_score": float(info["max_face_score"]),
            "shape": list(size), "all_faces": face_data, "sharpness": sharpness,
            "best": max(range(len(faces)), key=lambda i: face_data[i][2]*face_data[i][3]),
            "observations": base64.b64encode(matrix.tobytes()).decode("ascii")}


def restore(record):
    """Each caller gets its own arrays. OpenCV mutates some match arguments."""
    import base64
    import numpy as np
    info = dict(record)
    if info.get("reject_reason") in ("no_face", "flat_graphic", "excess_faces"):
        return info
    count = info["face_count"]
    matrix = np.frombuffer(base64.b64decode(info.pop("observations"), validate=True), dtype="<f4")
    values = matrix.reshape(count, 1, 128)
    faces = [np.array(f, dtype=np.float32) for f in info["all_faces"]]
    if (not 1 <= count <= 4 or count != len(faces) or len(info["sharpness"]) != count
            or not np.isfinite(values).all() or not np.isfinite(faces).all()):
        raise ValueError
    return {**info, "all_faces": faces, "best_face": faces[info["best"]],
            "best_bgr": None, "measurements": values.copy()}


def read_moment(store, source, ts, capture, *, inspect, rectangle, detail, assets, cancelled, verify):
    """A cancelled reader cannot discard a completed measurement for other actors."""
    captured = None

    def measure():
        nonlocal captured
        jpeg = capture()
        if not jpeg:
            return
        observation = inspect(jpeg, video_frame=True)
        captured = jpeg, observation
        try:
            return summarize(observation, assets, rectangle, detail)
        except (ImportError, ValueError, TypeError, OSError, KeyError, IndexError, ArithmeticError):
            return

    result = store.obtain(source, round(ts * 1000), "frame", measure,
                          cancelled=cancelled, verify=verify)
    if cancelled():
        raise Interrupted
    if result:
        try:
            return b"", restore(result)
        except (ImportError, ValueError, TypeError, KeyError, IndexError):
            # Never call a corrupt entry a failed identity check.
            if not captured:
                raise Changed from None
    return captured or (None, None)
