"""Multi-level WebP thumbnail pipeline (thumb_sm / thumb_md / orig) with strong ETag & LRU cleanup."""

from __future__ import annotations

import hashlib
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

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
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_suffix(".tmp.webp")
            with Image.open(src) as img:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGB")
                if img.width > max_w:
                    ratio = max_w / float(img.width)
                    new_h = max(1, int(round(img.height * ratio)))
                    img = img.resize((max_w, new_h), Image.Resampling.LANCZOS)
                img.save(tmp_path, format="WEBP", quality=quality, method=4)
            os.replace(tmp_path, out_path)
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

    def purge_stale_versions(self) -> int:
        """Delete cached thumbnails belonging to older THUMB_ASSET_VERSION generations."""
        prefix = f"v{THUMB_ASSET_VERSION}_"
        removed = 0
        for p in self.thumbs_dir.rglob("*.webp"):
            if p.is_file() and not p.name.startswith(prefix):
                p.unlink(missing_ok=True)
                removed += 1
        return removed

    def enforce_lru_quota(self) -> dict[str, int]:
        """Evict oldest cached thumbnails if total size exceeds max_cache_bytes."""
        files: list[tuple[float, int, Path]] = []
        total = 0
        for p in self.thumbs_dir.rglob("*.webp"):
            if not p.is_file():
                continue
            st = p.stat()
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
