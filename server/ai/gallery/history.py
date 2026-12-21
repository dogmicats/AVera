"""A bounded, read-only adapter for the original local semantic archive."""
from __future__ import annotations

from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
import sqlite3
import stat
import struct
import math

from PIL import Image, ImageOps
from server.ai.siglip_engine import MODEL_256
from server.ai.siglip_models import LEGACY_FP16
from server.media.cloud_guard import is_path_on_cloud_mount

LIMIT = 4 << 20
_RESOURCE = re.compile(r"([a-f0-9]{2})/([a-f0-9]{16})\.(webp|jpg|jpeg|png)")


def _safe(path, clouds):
    if not path.is_absolute() or is_path_on_cloud_mount(path, clouds):
        return False
    for part in [*reversed(path.parents), path]:
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            return False
    return path.resolve(strict=True) == path


def _read(path, clouds):
    if not _safe(path, clouds) or not path.is_file():
        return None
    with path.open("rb") as src:
        before = os.fstat(src.fileno())
        if not 0 < before.st_size <= LIMIT:
            return None
        data = src.read(LIMIT+1)
        after = path.stat()
        if (len(data) == after.st_size == before.st_size and os.path.samestat(before, after)
                and before.st_mtime_ns == after.st_mtime_ns):
            return data


def _same(source, target):
    """Replay the original smart_webp recipe in memory, never compare by likeness."""
    if source == target:
        return "original"
    if not (target[:4] == b"RIFF" and target[8:12] == b"WEBP"):
        return ""
    with Image.open(BytesIO(source)) as im:
        if (im.format not in ("JPEG", "PNG") or im.width*im.height > 8_000_000
                or getattr(im, "is_animated", False)):
            return ""
        if im.getexif().get(274, 1) != 1:
            im = ImageOps.exif_transpose(im)
        if max(im.size) > 1280:
            scale = 1280 / max(im.size)
            im = im.resize(tuple(max(1, round(n * scale)) for n in im.size), Image.Resampling.BILINEAR)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        out = BytesIO()
        im.save(out, format="WEBP", quality=80, method=1)
        return "smart_webp_1280_80_1" if target == out.getvalue() else ""


class History(ExitStack):
    def __init__(self, settings, clouds, engine):
        super().__init__()
        self.clouds = clouds
        self.ready = False
        self._sources = {}
        self.root = settings.assets_dir.absolute() / "resources"
        self.assets = Path(settings.legacy_resources_dir or "")
        base = Path(settings.legacy_amane_dir or "")
        if not (self.assets.is_absolute() and base.is_absolute()):
            return
        try:
            if not _safe(base, clouds) or not _safe(self.assets, clouds):
                return
            store = getattr(engine, "store", None)
            info = store.locate(verify=True) if store else None
            if not info or info[2] != "fp16" or engine.model_id != MODEL_256:
                return
            # This particular source must also own the pinned weight set.
            if tuple(info[0]) != tuple(base/"models/siglip2-base/v1"/n for n, *_ in LEGACY_FP16):
                return
            self.vectors = self._open(base/"embeddings.db")
            self.originals = self._open(base/"amane.db")
            rows = self.vectors.execute(
                "SELECT id,name,version,dim FROM semantic_models WHERE name=? AND version=? LIMIT 2",
                ("siglip2-base", "v1")).fetchall()
            if len(rows) == 1 and rows[0][3] == 768:
                self.model = rows[0][0]
                self.ready = True
        except (OSError, sqlite3.Error, ValueError):
            self.close()

    @staticmethod
    def _snapshot(path):
        def marker(suffix):
            try:
                info = Path(str(path) + suffix).lstat()
            except FileNotFoundError:
                return None
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unexpected archive file")
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

        return tuple(marker(s) for s in ("", "-wal", "-shm", "-journal"))

    def __exit__(self, *exc):
        result = super().__exit__(*exc)
        if self.ready and not exc[0] and any(self._snapshot(p) != before for p, before in self._sources.items()):
            raise ValueError("Archive changed while checking the slice")
        return result

    def _open(self, path):
        if not _safe(path, self.clouds) or not path.is_file():
            raise ValueError("Invalid archive")
        snapshot = self._snapshot(path)
        _, wal, shm, journal = snapshot
        if journal and journal[2]:
            raise ValueError("Archive needs recovery")
        # Even mode=ro can create SQLite sidecars. A settled archive can be
        # opened without them. Never ignore committed pages in an existing WAL.
        uri = path.as_uri() + "?mode=ro"
        if wal and wal[2]:
            if (not shm or not shm[2] or any(os.access(str(path) + s, os.W_OK)
                                            for s in ("-wal", "-shm"))):
                raise ValueError("A live archive requires read-only WAL and shared memory")
        else:
            uri += "&immutable=1"
        self._sources[path] = snapshot
        db = sqlite3.connect(uri, uri=True, timeout=.08)
        self.callback(db.close)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-1024")
        return db

    def candidates(self, mid):
        if not self.ready or type(mid) is not int or mid <= 0:
            return {}
        if getattr(self, "_mid", None) == mid:
            return self._refs
        rows = self.vectors.execute(
            "SELECT resource_url,content_hash,id FROM media_embeddings "
            "WHERE metadata_id=? AND model_id=? AND kind='still' AND length(vector)=3072 "
            "AND length(resource_url) BETWEEN 1 AND 8192 LIMIT 129", (mid, self.model)).fetchall()
        self._mid, self._refs = mid, {}
        if len(rows) <= 128:
            for url, digest, rid in rows:
                if isinstance(url, str):
                    key = sha256(url.encode()).hexdigest()[:16]
                    self._refs.setdefault(key, []).append((url, digest, rid))
        return self._refs

    def find(self, mid, path, target):
        if not self.ready or not mid or not path.is_relative_to(self.root):
            return
        match = _RESOURCE.fullmatch(path.relative_to(self.root).as_posix())
        if not match or match[1] != match[2][:2]:
            return
        # Addresses only narrow the search. The archive never chooses a file path.
        hits = self.candidates(mid).get(match[2], ())
        if len(hits) != 1:
            return
        url, digest, rid = hits[0]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            return
        records = self.originals.execute(
            "SELECT file_path FROM resources WHERE url=? AND content_hash=? LIMIT 2", (url, digest)).fetchall()
        if len(records) != 1:
            return
        rel = records[0][0]
        old = _RESOURCE.fullmatch(rel) if isinstance(rel, str) else None
        if not old or old.groups()[:2] != match.groups()[:2]:
            return
        src = _read(self.assets/rel, self.clouds)
        if not src or sha256(src).hexdigest() != digest:
            return
        recipe = _same(src, target)
        if not recipe:
            return
        row = self.vectors.execute(
            "SELECT vector FROM media_embeddings WHERE id=? AND metadata_id=? AND model_id=? "
            "AND resource_url=? AND content_hash=? AND kind='still' AND length(vector)=3072",
            (rid, mid, self.model, url, digest)).fetchone()
        if not row or not isinstance(row[0], bytes):
            return
        vector = struct.unpack("<768f", row[0])
        if not .95 <= math.fsum(v*v for v in vector) <= 1.05:
            return
        return struct.pack("<768e", *vector), dict(original=digest, recipe=recipe,
            weights=LEGACY_FP16[1][2], original_vector=sha256(row[0]).hexdigest(), metadata=mid)
