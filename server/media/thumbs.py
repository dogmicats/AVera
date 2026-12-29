"""Multi-level WebP thumbnail pipeline (thumb_sm / thumb_md / orig) with strong ETag & LRU cleanup."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from server.media.disk_headroom import has_headroom

TIER_SPECS: dict[str, tuple[int, int]] = {
    "thumb_sm": (240, 78),
    "thumb_md": (560, 82),
}
# Derived asset version contract (AGENTS.md §4.5): bump to invalidate all cached thumbs
THUMB_ASSET_VERSION = 1


@dataclass
class RenderedImage:
    path: Path
    media_type: str
    etag: str
    size_bytes: int


class ThumbnailPipeline:
    def __init__(self, thumbs_dir: Path, max_cache_mb: int = 2048) -> None:
        self.thumbs_dir = Path(thumbs_dir)
        # Bound the lock count independently of library size. A cold image may
        # be requested by the list, the detail page and the player at once.
        self._writers = tuple(threading.Lock() for _ in range(64))
        self.max_cache_bytes = max(1, max_cache_mb) * 1024 * 1024
        for tier in TIER_SPECS:
            (self.thumbs_dir / tier).mkdir(parents=True, exist_ok=True)

    def _source_signature(self, src: Path) -> str:
        st = src.stat()
        key = f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")
        return hashlib.sha256(key).hexdigest()[:24]

    def get_or_create(self, src_path: Path, tier: str = "thumb_md") -> RenderedImage:
        src = Path(src_path)
        if not src.is_file():
            raise FileNotFoundError(f"Image not found: {src}")

        sig = self._source_signature(src)
        if tier == "orig" or tier not in TIER_SPECS:
            ctype = mimetypes.guess_type(str(src))[0] or "application/octet-stream"
            return RenderedImage(
                path=src,
                media_type=ctype,
                etag=f'"{sig}-orig-v{THUMB_ASSET_VERSION}"',
                size_bytes=src.stat().st_size,
            )

        max_w, quality = TIER_SPECS[tier]
        out_path = self.thumbs_dir / tier / f"v{THUMB_ASSET_VERSION}_{sig}.webp"
        if not out_path.is_file():
            with self._writers[hash(out_path) % len(self._writers)]:
                if not out_path.is_file():
                    if not has_headroom(out_path.parent, src.stat().st_size):
                        ctype = mimetypes.guess_type(str(src))[0] or "application/octet-stream"
                        return RenderedImage(src, ctype, f'"{sig}-orig-v{THUMB_ASSET_VERSION}"', src.stat().st_size)
                    self._render(src, out_path, max_w, quality)
        else:
            # Touch mtime for LRU tracking
            try:
                os.utime(out_path, None)
            except OSError:
                pass

        return RenderedImage(
            path=out_path,
            media_type="image/webp",
            etag=f'"{sig}-{tier}-v{THUMB_ASSET_VERSION}"',
            size_bytes=out_path.stat().st_size,
        )

    @staticmethod
    def _render(src: Path, out_path: Path, max_w: int, quality: int) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # A second process can build the same key. Only publish a closed,
        # complete file. Active writes are never considered LRU candidates.
        with Image.open(src) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            if img.width > max_w:
                new_h = max(1, int(round(img.height * (max_w / float(img.width)))))
                img = img.resize((max_w, new_h), Image.Resampling.LANCZOS)
            handle = tempfile.NamedTemporaryFile(
                dir=out_path.parent, prefix=out_path.stem + ".", suffix=".part", delete=False,
            )
            try:
                with handle:
                    img.save(handle, format="WEBP", quality=quality, method=4)
                if not out_path.is_file():
                    try:
                        os.replace(handle.name, out_path)
                    except PermissionError:
                        # Windows won't replace the other process's open result.
                        if not out_path.is_file():
                            raise
            finally:
                Path(handle.name).unlink(missing_ok=True)

    def purge_stale_versions(self) -> int:
        """Delete cached thumbnails belonging to older THUMB_ASSET_VERSION generations."""
        prefix = f"v{THUMB_ASSET_VERSION}_"
        removed = 0
        cutoff = time.time() - 3600
        for p in self.thumbs_dir.rglob("*"):
            if p.suffix not in {".webp", ".part"} or p.is_symlink():
                continue
            staging = re.fullmatch(r"v\d+_[a-f0-9]{24}\.(?:tmp\.webp|[a-z0-9_]+\.part)", p.name)
            try:
                if staging:
                    if p.stat().st_mtime >= cutoff:
                        continue
                elif p.suffix != ".webp" or p.name.startswith(prefix):
                    continue
                if p.is_file():
                    p.unlink(missing_ok=True)
                    removed += 1
            except (FileNotFoundError, PermissionError):
                # The writer or a concurrent cleanup may already own this file.
                continue
        return removed

    def enforce_lru_quota(self) -> dict[str, int]:
        """Evict oldest cached thumbnails if total size exceeds max_cache_bytes."""
        files: list[tuple[float, int, Path]] = []
        total = 0
        for p in self.thumbs_dir.rglob("*.webp"):
            if p.name.endswith(".tmp.webp") or not p.is_file():
                continue
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            total += st.st_size
            files.append((st.st_mtime, st.st_size, p))

        evicted = 0
        freed_bytes = 0
        if total > self.max_cache_bytes:
            files.sort(key=lambda x: x[0])  # oldest first
            for _mtime, sz, p in files:
                if total <= self.max_cache_bytes:
                    break
                p.unlink(missing_ok=True)
                total -= sz
                evicted += 1
                freed_bytes += sz

        return {"total_bytes_after": total, "evicted_files": evicted, "freed_bytes": freed_bytes}


def revised_urls(urls, row):
    """Change the browser cache key only. The signed tier and asset version remain intact."""
    import hashlib
    token = hashlib.sha256(str((row["poster_path"], row["fanart_path"])).encode()).hexdigest()[:16]
    return {k: (v + "&rev=" + token if k.startswith("thumb_") and v and "?" in v else v)
            for k, v in urls.items()}
