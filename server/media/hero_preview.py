"""Silent, one-shot home previews. Files are derived only from a verified local source."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded
from server.media.live_portrait import (
    WIDE_PREVIEW_SECONDS, _enforce_dir_budget, _ffmpeg, _local_duration, _pick_best_cover_moment,
    resolve_local_item_video,
)

VERSION = 1
MAX_FILES = 280
MAX_BYTES = 360 * 1024 * 1024
_processing = threading.BoundedSemaphore(1)


def _revision(source: int, path: Path) -> str:
    st = path.stat()
    identity = f"{VERSION}:{source}:{path}:{st.st_size}:{st.st_mtime_ns}"
    return hashlib.sha256(identity.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def preview_path(assets: Path, iid: int, revision: str) -> Path:
    return assets / "home-previews" / f"{iid}_v{VERSION}_{revision}.mp4"


def prepare_preview(db, assets: Path, iid: int, allowed: set[str] | None) -> dict:
    """Use the same highlight selection as the portrait pipeline. Never queue a full shelf."""
    try:
        source = resolve_local_item_video(db, iid, allowed_keys=allowed)
        if not source:
            return {"ok": False, "reason": "no_local"}
        sid, video, duration = source
        rev = _revision(sid, video)
        dest = preview_path(assets, iid, rev)
        if dest.is_file() and dest.stat().st_size > 512:
            return {"ok": True, "revision": rev, "cached": True}
        if not _processing.acquire(blocking=False):
            return {"ok": False, "reason": "busy"}
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            for old in dest.parent.glob("*.tmp"):
                try:
                    if old.stat().st_mtime < time.time() - 3600:
                        old.unlink()
                except OSError:
                    continue
            duration = _local_duration(video, duration)
            start, _ = _pick_best_cover_moment(video, duration)
            start = min(start, max(0, duration - WIDE_PREVIEW_SECONDS)) if duration else 0
            with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".tmp", delete=False) as tmp:
                output = Path(tmp.name)
            try:
                # Frame rate and H.264 are for this silent derivative only. Avoid
                # re-encoding a 2-hour movie, and cap both decode and encode threads.
                run_ffmpeg_guarded(
                    [*_ffmpeg, "-y", "-threads", "2", "-ss", f"{start:.2f}", "-i", str(video),
                     "-t", str(WIDE_PREVIEW_SECONDS), "-map", "0:v:0", "-an", "-sn", "-dn",
                     "-map_metadata", "-1", "-map_chapters", "-1", "-vf",
                     "fps=24,scale=960:600:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
                     "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                     "-crf", "21", "-maxrate", "2400k", "-bufsize", "3600k",
                     "-movflags", "+faststart", "-f", "mp4", str(output)],
                    mode="heavy", wait_timeout=0.5, timeout=22, check=True,
                )
                if output.stat().st_size <= 512 or _revision(sid, video) != rev:
                    return {"ok": False, "reason": "changed"}
                os.replace(output, dest)
                _enforce_dir_budget(dest.parent, max_files=MAX_FILES, max_bytes=MAX_BYTES, pattern="*.mp4")
            finally:
                output.unlink(missing_ok=True)
            return {"ok": True, "revision": rev, "cached": False}
        finally:
            _processing.release()
    except FFmpegBusyError:
        return {"ok": False, "reason": "busy"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "reason": "unavailable"}
