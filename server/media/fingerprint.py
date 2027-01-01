"""Stash-grade content-addressed video fingerprinting, lightweight local probe, and smart frame poster extraction.

Design invariants:
  - OSHash (OpenSubtitles 64-bit fast hash: size + first 64KB + last 64KB) computes in ~0.3ms on local
    SSD/HDD and survives arbitrary directory moves, flattens, and file renames with ZERO duplicate cards.
  - Cloud-mount safety (HARD RULE): callers MUST NEVER invoke `compute_oshash`, `probe_video_meta`, or
    `extract_smart_frame_poster` on `is_cloud_mount=True` or `.strm` sources (zero remote byte reads).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import struct
import tempfile
import subprocess
from pathlib import Path
from typing import Any

_OSHASH_CHUNK = 65536
_OSHASH_MASK = 0xFFFFFFFFFFFFFFFF


def compute_oshash(path: Path) -> str:
    """Compute a 16-hex-char content fingerprint (OpenSubtitles hash for >=128KB, SHA256+size for tiny files).

    Returns '' if the file cannot be read or is empty.
    """
    try:
        p = Path(path)
        size = p.stat().st_size
        if size <= 0:
            return ""
        if size < _OSHASH_CHUNK * 2:
            # Tiny files (<128KB): reject all-zero dummy/sparse stubs, hash real non-zero media bytes cleanly
            with p.open("rb") as f:
                data = f.read()
            if not any(data):
                return ""
            h = hashlib.sha256()
            h.update(struct.pack("<Q", size))
            h.update(data)
            return h.hexdigest()[:16]

        val = size & _OSHASH_MASK
        fmt = f"<{_OSHASH_CHUNK // 8}Q"
        with p.open("rb") as f:
            head = f.read(_OSHASH_CHUNK)
            f.seek(max(0, size - _OSHASH_CHUNK))
            tail = f.read(_OSHASH_CHUNK)
        if not any(head) and not any(tail):
            return ""
        if len(head) == _OSHASH_CHUNK:
            for q in struct.unpack(fmt, head):
                val = (val + q) & _OSHASH_MASK
        if len(tail) == _OSHASH_CHUNK:
            for q in struct.unpack(fmt, tail):
                val = (val + q) & _OSHASH_MASK
        return f"{val:016x}"
    except OSError:
        return ""


def compute_rel_path(file_path: str | Path, library_root: str | Path) -> str:
    """Compute normalized forward-slash relative path of `file_path` under `library_root`.

    Enables folder-based Smart Groups to store `(library_key, rel_prefix)` instead of brittle absolute paths:
    if a drive later moves from `/media` to `/vol2/media`, updating the root keeps 100% of groups alive.
    """
    fp = str(file_path or "").strip().replace("\\", "/")
    root = str(library_root or "").strip().replace("\\", "/").rstrip("/")
    while "//" in fp:
        fp = fp.replace("//", "/")
    while "//" in root:
        root = root.replace("//", "/")
    if not fp or not root:
        return ""
    fp_l = fp.lower()
    root_l = root.lower()
    if fp_l == root_l:
        return ""
    if fp_l.startswith(root_l + "/"):
        return fp[len(root) + 1 :].lstrip("/")
    return ""


def classify_orientation(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return ""
    if height > width * 1.08:
        return "portrait"
    if width > height * 1.08:
        return "landscape"
    return "square"


def probe_video_meta(path: Path, *, timeout: float = 3.0, timeout_sec: float | None = None, file_only: bool = False) -> dict[str, Any]:
    """Lightweight local `ffprobe` read of duration, resolution, fps, bitrate, codec, orientation, and embedded title.

    Gracefully returns `{}` when `ffprobe` is missing or the file is not a valid media container.
    """
    eff_timeout = float(timeout_sec if timeout_sec is not None else timeout)
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {}
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        from server.media import isolated_run
        proc = isolated_run.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                *(["-protocol_whitelist", "file", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,flv,asf,rm"] if file_only else []),
                "-show_format",
                "-show_streams",
                "-select_streams",
                "v:0",
                str(p),
            ],
            capture_output=True,
            text=True,
            timeout=eff_timeout,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
    except Exception:
        return {}

    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    dur = 0
    try:
        dur = int(round(float(fmt.get("duration") or 0.0)))
    except (TypeError, ValueError):
        dur = 0
    width = 0
    height = 0
    if streams and isinstance(streams[0], dict):
        s0 = streams[0]
        try:
            width = int(s0.get("width") or 0)
            height = int(s0.get("height") or 0)
        except (TypeError, ValueError):
            width, height = 0, 0
        # Handle smartphone vertical videos stored with 90/270 rotation metadata!
        rot = 0
        try:
            rot = int((s0.get("tags") or {}).get("rotate") or 0)
        except (TypeError, ValueError):
            rot = 0
        for sd in s0.get("side_data_list") or []:
            if isinstance(sd, dict) and "rotation" in sd:
                try:
                    rot = int(sd["rotation"])
                except (TypeError, ValueError):
                    pass
        if abs(rot) in (90, 270) and width > 0 and height > 0:
            width, height = height, width
        if dur <= 0:
            try:
                dur = int(round(float(s0.get("duration") or 0.0)))
            except (TypeError, ValueError):
                pass
    fps = 0.0
    bitrate_kbps = 0
    codec = ""
    if streams and isinstance(streams[0], dict):
        s0 = streams[0]
        codec = str(s0.get("codec_name") or "").lower()
        r_rate = str(s0.get("avg_frame_rate") or s0.get("r_frame_rate") or "")
        if "/" in r_rate:
            try:
                num_s, den_s = r_rate.split("/", 1)
                if float(den_s) > 0:
                    fps = round(float(num_s) / float(den_s), 2)
            except (TypeError, ValueError):
                fps = 0.0
        try:
            br_raw = int(s0.get("bit_rate") or fmt.get("bit_rate") or 0)
            bitrate_kbps = max(0, br_raw // 1000)
        except (TypeError, ValueError):
            bitrate_kbps = 0
    if bitrate_kbps <= 0 and dur > 0:
        try:
            bitrate_kbps = max(0, int((p.stat().st_size * 8) / (dur * 1000)))
        except OSError:
            bitrate_kbps = 0
    title = str((fmt.get("tags") or {}).get("title") or "").strip()
    return {
        "duration_sec": max(0, dur),
        "width": max(0, width),
        "height": max(0, height),
        "fps": fps,
        "bitrate_kbps": bitrate_kbps,
        "codec": codec,
        "orientation": classify_orientation(width, height),
        "embedded_title": title,
    }


def _frame_source(path: Path) -> os.stat_result | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def _same_frame_source(path: Path, before: os.stat_result) -> bool:
    """An opened file can outlive its directory entry. Don't publish its old frames."""
    now = _frame_source(path)
    return (now is not None and os.path.samestat(now, before) and now.st_size == before.st_size
            and now.st_mtime_ns == before.st_mtime_ns)


def _has_frame(path: Path, threshold: int) -> bool:
    try:
        return path.is_file() and path.stat().st_size > threshold
    except OSError:
        return False


def _capture_local_frame(
    exe: str, src: Path, output: Path, at: float, *, width: int, quality: int, timeout: float,
) -> bool:
    from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

    try:
        result = run_ffmpeg_guarded(
            [
                exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", str(at), "-i", str(src),
                # The shared guard caps the decoder. Scaling and the WebP encoder
                # have separate pools and would otherwise see every host CPU.
                "-frames:v", "1", "-filter_threads", "1", "-threads:v", "1",
                "-vf", f"scale='min({width},iw)':-2", "-c:v", "libwebp",
                "-quality", str(quality), "-y", str(output),
            ],
            mode="snap", movable_input=str(src), timeout=timeout, wait_timeout=3.0, check=False,
        )
        return result.returncode == 0
    except (FFmpegBusyError, OSError, subprocess.SubprocessError, ValueError):
        return False


def extract_smart_frame_poster(
    video_path: Path,
    dst_dir: Path,
    *,
    oshash: str = "",
    duration_sec: int = 0,
    timeout: float = 8.0,
) -> str:
    """Extract a crisp non-black representative WebP thumbnail from a local video (e.g. unscraped clip/anime).

    Preserves native aspect ratio (supports 9:16 vertical clips and 16:9 clips cleanly without DVD cropping).
    Returns the output path string on success, or '' on failure/unavailable ffmpeg.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return ""
    src = Path(video_path)
    original = _frame_source(src)
    if original is None:
        return ""
    dst_dir.mkdir(parents=True, exist_ok=True)
    key = (oshash or "").strip() or hashlib.sha256(f"{src.resolve()}|{original.st_size}".encode("utf-8")).hexdigest()[:16]
    out_path = dst_dir / f"v3_frame_{key}.webp"
    if _has_frame(out_path, 200):
        return str(out_path).replace("\\", "/")

    # Seek past black intro frames (~20% of duration, clamped 1..120s)
    seek_sec = 2
    if duration_sec >= 15:
        seek_sec = min(120, max(3, int(duration_sec * 0.20)))
    elif duration_sec >= 4:
        seek_sec = max(1, int(duration_sec * 0.30))

    try:
        with tempfile.TemporaryDirectory(dir=dst_dir, prefix=".avera-poster-") as staging:
            tmp_path = Path(staging) / out_path.name
            if (_capture_local_frame(ffmpeg, src, tmp_path, seek_sec, width=960, quality=82, timeout=timeout)
                    and _has_frame(tmp_path, 200) and _same_frame_source(src, original)):
                os.replace(tmp_path, out_path)
                return out_path.as_posix()
    except OSError:
        pass
    return ""


def extract_skip_intro_previews(
    video_path: Path,
    dst_dir: Path,
    *,
    key_prefix: str = "",
    duration_sec: int = 0,
    count: int = 4,
    timeout: float = 12.0,
) -> list[str]:
    """Extract 4 crisp WebP preview frames skipping the first 15% (avoids casino/gambling intros & black frames).

    STRICTLY for local physical drives only (NEVER call on cloud mounts or `.strm`).
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    src = Path(video_path)
    original = _frame_source(src)
    if original is None:
        return []
    dst_dir.mkdir(parents=True, exist_ok=True)
    key = (key_prefix or "").strip() or hashlib.sha256(f"{src.resolve()}|{original.st_size}".encode("utf-8")).hexdigest()[:14]

    n = max(1, min(6, int(count or 4)))
    dur = max(1, int(duration_sec or 0))
    if dur <= 2:
        ratios = [0.2]
    else:
        # Spread cleanly across 18% .. 85% (skips opening 15% ad intros & closing credits!)
        ratios = [0.18 + (0.67 * i / max(1, n - 1)) for i in range(n)]

    frames = [dst_dir / f"v4_prev_{key}_{idx}.webp" for idx in range(len(ratios))]
    missing = [(path, frac) for path, frac in zip(frames, ratios) if not _has_frame(path, 150)]
    if not missing:
        return [path.as_posix() for path in frames]

    # Don't publish half a set from a moved or replaced video. Keep concurrent
    # attempts separate and never remove images already present in the cache.
    try:
        with tempfile.TemporaryDirectory(dir=dst_dir, prefix=".avera-frames-") as staging:
            ready = []
            for path, frac in missing:
                seek = round(max(0.0, dur * frac), 2)
                tmp = Path(staging) / path.name
                if (_capture_local_frame(ffmpeg, src, tmp, seek, width=480, quality=76, timeout=timeout)
                        and _has_frame(tmp, 150)):
                    ready.append((tmp, path))
                if not _same_frame_source(src, original):
                    return []
            for tmp, path in ready:
                os.replace(tmp, path)
    except OSError:
        pass
    return [path.as_posix() for path in frames if _has_frame(path, 150)]
