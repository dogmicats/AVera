"""Visible scene stills. Work-level chapter times never pick between different edits."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from PIL import Image, ImageStat

from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded
from server.media.image_proxy import fetch_remote_image_cached, is_allowed_local_image, media_type_for_path
from server.media.live_portrait import _enforce_dir_budget, get_live_cover_path, resolve_local_item_video

SCENE_VERSION = 2
_MAX_FRAMES = 1600
_MAX_BYTES = 256 * 1024 * 1024
_CLEAN_LOCK = threading.Lock()
_PLACEHOLDER = re.compile(r"(?:^|[/._?&=\s-])(?:now[\s._-]*printing|no[\s._-]*image|image[\s._-]*pending)(?:[/._?&=\s-]|$)", re.I)


def valid_ref(ref: str) -> bool:
    return bool(ref.strip()) and not _PLACEHOLDER.search(unquote(ref.replace("\\", "/")))


def still_refs(raw: str) -> list[str]:
    try:
        refs = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(refs, list):
        return []
    return list(dict.fromkeys(u.strip() for u in refs if isinstance(u, str)
                              and valid_ref(u)))


def still_id(ref: str) -> str:
    return hashlib.sha256(ref.encode("utf-8")).hexdigest()[:20]


@lru_cache(maxsize=4096)
def _inspect(path: Path, stamp_ns: int, size: int) -> tuple[int, int] | None:
    """Apply the Amane placeholder dimensions even when a CDN rewrites the URL.
    Use actual pixels for resized/recompressed placeholders, not file size alone.
    """
    if not 1 <= size <= 32 * 1024 * 1024:
        return None
    try:
        with Image.open(path) as image:
            w, h = image.size
            if w * h > 32_000_000 or w < 148 or h < 100 or (h > w and w <= 180 and h <= 246):
                return None
            image.draft("RGB", (160, 120))
            reduced = image.convert("RGB").resize((64, 48), Image.Resampling.BILINEAR)
            sat = ImageStat.Stat(reduced.convert("HSV")).mean[1]
            if sat < 10:
                gray = reduced.convert("L")
                hist = gray.histogram()
                # Text on a light card or a mostly solid grey card; preserve monochrome stills.
                if sum(hist[221:]) > 64 * 48 * .65 and ImageStat.Stat(gray).stddev[0] < 44:
                    return None
                if h > w and max(sum(hist[i:i + 8]) for i in range(249)) > 64 * 48 * .82:
                    return None
            return w, h
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def inspect_file(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return _inspect(path, st.st_mtime_ns, st.st_size) if path.is_file() else None
    except (OSError, ValueError):
        return None


def local_still(ctx, raw: str, roots: list[str]) -> Path | None:
    if not raw or raw.startswith(("//", "\\", "http:", "https:", "/api/")) or is_path_on_cloud_mount(raw, roots):
        return None
    try:
        path = ctx.resolve_local_media_path(raw)
        if is_path_on_cloud_mount(path, roots) or is_path_on_cloud_mount(path.resolve(), roots):
            return None
        if not path.is_file() and path.suffix.lower() in (".jpg", ".png", ".jpeg", ".bmp"):
            path = path.with_suffix(".webp")
        if not is_allowed_local_image(path, ctx) or not inspect_file(path):
            return None
        return path
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def still_art(ctx, raw: str, roots: list[str]) -> tuple[tuple[int, int] | None, str] | None:
    """Screen local stills before ranking. Remote files are screened once requested."""
    if not valid_ref(raw):
        return None
    if ctx is None or raw.lower().startswith(("http://", "https://")):
        return None, str(SCENE_VERSION)
    path = local_still(ctx, raw, roots)
    if not path or not (dims := inspect_file(path)):
        return None
    try:
        return dims, f"{SCENE_VERSION}-{path.stat().st_mtime_ns}"
    except OSError:
        return None


def still_route(iid: int, raw: str, revision: str) -> str:
    return f"/api/user/items/{iid}/still/{still_id(raw)}?v={revision}"


def actor_motion(assets_dir: Path, iid: int, sign) -> dict[str, str]:
    """Offer an existing preview only. Browsing an actor must not encode the filmography."""
    for wide in (True, False):
        clip = get_live_cover_path(assets_dir, iid, wide=wide)
        if not clip:
            continue
        try:
            stamp = clip.stat().st_mtime_ns
        except OSError:
            continue
        variant = "variant=wide&" if wide else ""
        url = f"/api/user/items/{iid}/live-cover?{variant}once=1&v={stamp}"
        return {"live_cover_wide" if wide else "live_cover": sign(url)}
    return {}


def actor_image(ctx, ref: str, roots: list[str]) -> tuple[Path, str] | None:
    if ref.lower().startswith(("http://", "https://")):
        try:
            cached = fetch_remote_image_cached(ref, ctx)
        except (OSError, ValueError, RuntimeError):
            return None
        return cached if cached and inspect_file(cached[0]) else None
    path = local_still(ctx, ref, roots)
    return (path, media_type_for_path(path)) if path else None


def _snap(ctx, iid: int, at_ms: int) -> Path | None:
    if at_ms <= 0:
        return None
    with ctx.db.catalog_db() as conn:
        sources = conn.execute("SELECT id FROM catalog_sources WHERE item_id=? LIMIT 2", (iid,)).fetchall()
    if len(sources) != 1:
        return None
    resolved = resolve_local_item_video(ctx.db, iid, source_id=sources[0][0], exact=True)
    if not resolved:
        return None
    sid, path, duration = resolved
    if duration and at_ms >= duration * 1000:
        return None
    folder = ctx.media_exp.frames_dir / "scenes"
    try:
        st = path.stat()
        key = f"{sid}-{st.st_mtime_ns}-{st.st_size}-{at_ms}"
        dest = folder / f"v{SCENE_VERSION}-{iid}-{still_id(key)}.jpg"
        if inspect_file(dest):
            return dest
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".scene-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
        try:
            run_ffmpeg_guarded([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "file",
                "-ss", f"{at_ms / 1000:.3f}", "-i", str(path), "-frames:v", "1", "-an", "-sn", "-dn",
                "-vf", "scale=640:480:force_original_aspect_ratio=decrease", "-q:v", "4",
                "-f", "image2", "-vcodec", "mjpeg", "-y", str(tmp),
            ], mode="snap", timeout=5, wait_timeout=.7, check=True, stderr=subprocess.DEVNULL)
            if not inspect_file(tmp):
                return None
            with _CLEAN_LOCK:
                tmp.replace(dest)
                _enforce_dir_budget(folder, max_files=_MAX_FRAMES, max_bytes=_MAX_BYTES, pattern="*.jpg")
            return dest
        finally:
            tmp.unlink(missing_ok=True)
    except (FFmpegBusyError, OSError, ValueError, subprocess.SubprocessError):
        return None


def scene_image(ctx, iid: int, idx: int, at_ms: int) -> tuple[Path, str] | None:
    snap = _snap(ctx, iid, at_ms)
    if snap:
        return snap, "image/jpeg"
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT extrafanart_json,fanart_path FROM catalog_items WHERE id=?", (iid,)).fetchone()
    if not row:
        return None
    refs = still_refs(row[0])
    offset = (max(1, idx) - 1) % max(1, len(refs))
    candidates = (refs[offset:] + refs[:offset])[:12]
    if row[1] and not _PLACEHOLDER.search(unquote(row[1])):
        candidates.append(row[1])
    _, roots = get_cloud_mount_scope(ctx.db)
    remote = []
    for raw in candidates:
        if raw.startswith(("http://", "https://")):
            remote.append(raw)
        else:
            hit = actor_image(ctx, raw, roots)
            if hit:
                w, h = inspect_file(hit[0]) or (0, 0)
                if w > h:
                    return hit
    # Do not fan out through every upstream image when one host is down.
    for raw in remote[:1]:
        hit = actor_image(ctx, raw, roots)
        if hit:
            w, h = inspect_file(hit[0]) or (0, 0)
            if w > h:
                return hit
    return None
