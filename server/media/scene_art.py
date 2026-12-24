"""Visible scene stills. Work-level chapter times never pick between different edits."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import threading
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from PIL import Image, ImageStat

from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded
from server.media.image_proxy import fetch_remote_image_cached, is_allowed_local_image, media_type_for_path
from server.media.live_portrait import _enforce_dir_budget, get_live_cover_path, poster_revision, resolve_local_item_video

SCENE_VERSION = 4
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
            gray = reduced.convert("L")
            st = ImageStat.Stat(gray)
            if st.mean[0] < 18.0 or st.stddev[0] < 11.0:
                return None
            sat = ImageStat.Stat(reduced.convert("HSV")).mean[1]
            if sat < 10:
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


def motion_works(assets_dir: Path) -> list[int]:
    """Only the bounded, managed preview directory. Never probe a library on actor browse."""
    import os
    from server.media.live_portrait import LIVE_COVER_MAX_FILES, LIVE_COVER_VERSION, LIVE_WIDE_VERSION, live_cover_dir

    keys: set[int] = set()
    pattern = re.compile(rf"item_([1-9][0-9]{{0,17}})(?:_wide_v(?:1|{LIVE_WIDE_VERSION})|_v(?:1|{LIVE_COVER_VERSION}))\.webp")
    try:
        with os.scandir(live_cover_dir(assets_dir)) as paths:
            for path in paths:
                match = pattern.fullmatch(path.name)
                if match and path.is_file(follow_symlinks=False):
                    keys.add(int(match[1]))
                    if len(keys) >= LIVE_COVER_MAX_FILES:
                        break
    except OSError:
        pass
    return sorted(keys)


def spread_motion(lanes, cached: set[int]):
    """Start near the top, then stagger previews between regular photos."""
    animated = [lane for lane in lanes if lane[0] in cached]
    if not animated:
        return lanes
    result = [lane for lane in lanes if lane[0] not in cached]
    for i, lane in enumerate(animated):
        result.insert(min(1 + i * 3, len(result)), lane)
    return result


def actor_motion(assets_dir: Path, iid: int, sign) -> dict[str, str]:
    """Offer an existing preview only. Browsing an actor must not encode the filmography."""
    for wide in (True, False):
        clip = get_live_cover_path(assets_dir, iid, wide=wide)
        if not clip:
            continue
        try:
            stamp = clip.stat().st_mtime_ns if wide else poster_revision(clip)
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


def _scene_stills(extra: str, fan: str, poster: str) -> tuple[list[str], str]:
    # Some scrapers repeat the poster as both fan art and an extra still.
    poster = (poster or "").strip()
    fan = (fan or "").strip()
    refs = [ref for ref in still_refs(extra) if ref != poster]
    return refs, fan if fan != poster and valid_ref(fan) else ""


def scene_options(db, item_ids: Iterable[int]) -> dict[int, bool]:
    """Possible artwork for this page only. Values say whether a still fallback is available.

    No files are opened here. The image request still validates the file,
    image dimensions and the exact source before returning any bytes.
    """
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        return {}
    cloud, roots = get_cloud_mount_scope(db)
    possible = {}
    with db.catalog_db() as conn:
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            marks = ",".join("?" * len(batch))
            for iid, extra, fan, poster, count, key, path, local in conn.execute(
                "SELECT i.id,i.extrafanart_json,i.fanart_path,i.poster_path,count(s.id),s.library_key,s.file_path,"
                "s.is_online=1 AND s.is_strm=0 AND s.provider IN ('local','legacy_amane') "
                "FROM catalog_items i LEFT JOIN catalog_sources s ON s.item_id=i.id "
                f"WHERE i.id IN ({marks}) GROUP BY i.id", batch,
            ):
                if any(_scene_stills(extra, fan, poster)):
                    possible[iid] = True
                elif (count == 1 and local and path and key not in cloud
                      and not path.startswith(("//", "\\\\")) and not is_path_on_cloud_mount(path, roots)):
                    possible[iid] = False
    return possible


def _frame_path(ctx, iid: int, at_ms: int, revision: str) -> Path:
    key = still_id(f"{revision}-{at_ms}")
    return ctx.media_exp.frames_dir / "scenes" / f"v{SCENE_VERSION}-{iid}-{key}.jpg"


def cached_frame(ctx, iid: int, at_ms: int, revision: str) -> Path | None:
    dest = _frame_path(ctx, iid, at_ms, revision)
    return dest if not dest.is_symlink() and inspect_file(dest) else None


def snap_local_frame(ctx, iid: int, at_ms: int, *, edition=None) -> Path | None:
    from server.domains.local_samples import local_revision

    if at_ms < 0 or (at_ms == 0 and not edition):
        return None
    if edition is None:
        with ctx.db.catalog_db() as conn:
            sources = conn.execute("SELECT id FROM catalog_sources WHERE item_id=? LIMIT 2", (iid,)).fetchall()
        if len(sources) != 1:
            return None
        resolved = resolve_local_item_video(ctx.db, iid, source_id=sources[0][0], exact=True)
        if not resolved:
            return None
        sid, path, duration = resolved
    else:
        sid, path, duration = edition.sid, edition.path, edition.duration
    if duration and at_ms >= duration * 1000:
        return None
    try:
        revision = local_revision(sid, path)
        if edition and edition.revision != revision:
            return None
        if cached := cached_frame(ctx, iid, at_ms, revision):
            return cached
        dest = _frame_path(ctx, iid, at_ms, revision)
        folder = dest.parent
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".scene-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
        # Active reader opening a single local book fires multiple chapter <img> requests at once:
        # allow queued frames to wait cleanly behind the 2-slot snap semaphore instead of timing out at 0.7s
        # and falsely falling back to scraped promotional stills.
        snap_wait = 8.0 if edition is not None else 0.7
        snap_timeout = 8.0 if edition is not None else 5.0
        try:
            for timestamp in (at_ms, at_ms + 4000):
                if timestamp != at_ms and (not duration or timestamp >= duration * 1000):
                    return None
                run_ffmpeg_guarded([
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "file",
                    "-ss", f"{timestamp / 1000:.3f}", "-i", str(path), "-frames:v", "1", "-an", "-sn", "-dn",
                    "-vf", "scale=960:540:force_original_aspect_ratio=decrease", "-q:v", "3",
                    "-f", "image2", "-vcodec", "mjpeg", "-y", str(tmp),
                ], mode="snap", timeout=snap_timeout, wait_timeout=snap_wait, check=True, stderr=subprocess.DEVNULL)
                if local_revision(sid, path) != revision:
                    return None
                if inspect_file(tmp):
                    break
            else:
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
    snap = snap_local_frame(ctx, iid, at_ms)
    if snap:
        return snap, "image/jpeg"
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT extrafanart_json,fanart_path,poster_path FROM catalog_items WHERE id=?", (iid,)).fetchone()
    if not row:
        return None
    refs, fan = _scene_stills(*row)
    offset = (max(1, idx) - 1) % max(1, len(refs))
    candidates = (refs[offset:] + refs[:offset])[:12]
    if fan and fan not in candidates:
        candidates.append(fan)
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
