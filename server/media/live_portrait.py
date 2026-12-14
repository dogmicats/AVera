"""Small, on-demand animated portraits from strictly local library files."""

from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import (
    FFmpegBusyError,
    is_heavy_ffmpeg_busy,
    limit_cv2_threads,
    run_ffmpeg_guarded,
)
from server.media.portrait_verify import inspect_portrait_bytes, verify_actor_identity
from server.providers.local_dir import VIDEO_EXTS

LIVE_PORTRAIT_VERSION = 1
LIVE_PORTRAIT_MAX_FILES = 400
LIVE_PORTRAIT_MAX_BYTES = 200 * 1024 * 1024
LIVE_COVER_VERSION = 1
LIVE_COVER_MAX_FILES = 600
LIVE_COVER_MAX_BYTES = 220 * 1024 * 1024
LIVE_HIGHLIGHT_VERSION = 1
LIVE_HIGHLIGHT_MAX_FILES = 300
LIVE_HIGHLIGHT_MAX_BYTES = 150 * 1024 * 1024
_cache_lock = threading.RLock()
_inflight_lock = threading.Lock()
_inflight_keys: set[str] = set()
_ffmpeg = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "file"]


def live_portrait_dir(assets_dir: Path) -> Path:
    return assets_dir / "live_portraits"


def _destination(assets_dir: Path, actor_id: int) -> Path:
    return live_portrait_dir(assets_dir) / f"actor_{int(actor_id)}_v{LIVE_PORTRAIT_VERSION}.webp"


def get_live_portrait_path(assets_dir: Path, actor_id: int) -> Path | None:
    path = _destination(assets_dir, actor_id)
    try:
        if path.is_file() and path.stat().st_size > 4096:
            return path
    except OSError:
        pass
    return None


def enforce_live_portrait_budget(lp_dir: Path) -> int:
    with _cache_lock:
        files = []
        for path in lp_dir.glob("*.webp"):
            if path.name.startswith("."):
                continue  # In-progress encodes.
            try:
                stat = path.stat()
                files.append((stat.st_mtime_ns, path, stat.st_size))
            except OSError:
                continue
        total = sum(size for _, _, size in files)
        removed = 0
        for _, path, size in sorted(files):
            if len(files) - removed <= LIVE_PORTRAIT_MAX_FILES and total <= LIVE_PORTRAIT_MAX_BYTES:
                break
            try:
                path.unlink()
            except OSError:
                continue
            removed += 1
            total -= size
        return removed


def delete_actor_live_portrait(assets_dir: Path, actor_id: int) -> bool:
    with _cache_lock:
        try:
            _destination(assets_dir, actor_id).unlink()
            return True
        except FileNotFoundError:
            return False


def local_actor_films(db, actor_id: int, limit: int = 1) -> list[tuple[int, Path, int]]:
    """Check library metadata and overlapping cloud roots before touching any file."""
    try:
        cloud_keys, cloud_roots = get_cloud_mount_scope(db)
    except (ValueError, TypeError, AttributeError):
        return []  # Ambiguous cloud configuration must fail closed.
    with db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT ia.item_id, s.file_path, s.duration_sec, l.library_key, l.root_path "
            "FROM item_actors ia JOIN catalog_sources s ON s.item_id=ia.item_id "
            "JOIN libraries l ON l.library_key=s.library_key "
            "WHERE ia.actor_id=? AND s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
            "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
            "ORDER BY (SELECT COUNT(*) FROM item_actors ia2 WHERE ia2.item_id=ia.item_id), "
            "s.duration_sec DESC, s.id", (actor_id,),
        ).fetchall()
    films = []
    seen = set()
    for iid, raw, duration, key, root in rows:
        if len(films) >= limit:
            break
        if key in cloud_keys or iid in seen or raw.startswith(("//", "\\\\")):
            continue
        path = Path(raw)
        if not path.is_absolute() or path.suffix.lower() not in VIDEO_EXTS - {".strm"}:
            continue
        if ".." in path.parts or is_path_on_cloud_mount(path, cloud_roots):
            continue
        try:
            path = path.resolve()
            if root and not path.is_relative_to(Path(root).resolve()):
                continue
            if (path.suffix.lower() not in VIDEO_EXTS - {".strm"} or
                    is_path_on_cloud_mount(path, cloud_roots) or not path.is_file()):
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        films.append((iid, path, int(duration or 0)))
        seen.add(iid)
    return films


def _timestamps(duration: int, seed: int) -> list[float]:
    if duration and duration < 28:
        return []
    times = [45, 110, 180, 260, 360]
    if duration:
        times = [min(900, duration - 8, max(20, round(duration * f, 2)))
                 for f in (.04, .08, .13, .19, .26)]
    times = list(dict.fromkeys(times))
    offset = seed % len(times)
    return times[offset:] + times[:offset]


def _crop(face, w: int, h: int) -> str:
    # Multiples of 6x8 preserve 3:4 with even dimensions for chroma subsampling.
    unit = min(w // 6, h // 8, max(1, round(float(face[3]) * 2.9 / 8)))
    cw, ch = 6 * unit, 8 * unit
    eye_y = float(face[5] + face[7]) / 2
    x = max(0, min(w - cw, round(float(face[0] + face[2] / 2) - cw / 2)))
    y = max(0, min(h - ch, round(eye_y - .32 * ch)))
    return f"crop={cw}:{ch}:{x // 2 * 2}:{y // 2 * 2}"


def _evaluate(jpg: bytes, ref_features, assets_dir):
    limit_cv2_threads()
    info = inspect_portrait_bytes(jpg)
    if (not info["ok"] or info["face_count"] != 1 or
            info["max_face_score"] < .70 or info["max_face_ratio"] < .022):
        return None
    import cv2

    bgr = info["best_bgr"]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if cv2.Laplacian(gray, cv2.CV_64F).var() < 30:
        return None
    match, sim = verify_actor_identity(ref_features or [], bgr, info["all_faces"], assets_dir, min_cos=.28)
    if not match:
        return None
    score = info["max_face_score"] * min(info["max_face_ratio"], .25) * (1 + max(0., sim))
    return score, _crop(info["best_face"], bgr.shape[1], bgr.shape[0])


def generate_actor_live_portrait(db, assets_dir: Path, actor_id: int, *,
                                 ref_features: list[Any] | None = None, seed_offset: int = 0,
                                 max_films: int = 3) -> dict[str, Any]:
    films = local_actor_films(db, actor_id, max_films)
    if not films:
        return {"ok": False, "error": "没有可用的本地影片，请添加已在线的本地视频后再试。"}
    candidates = []
    for iid, path, duration in films:
        if len(candidates) >= 3:
            break
        for ts in _timestamps(duration, seed_offset):
            try:
                jpg = run_ffmpeg_guarded(
                    [*_ffmpeg, "-ss", str(ts), "-i", str(path), "-frames:v", "1", "-q:v", "4",
                     "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                    mode="snap",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=6,
                    wait_timeout=4.0,
                    check=True,
                ).stdout
            except FileNotFoundError:
                return {"ok": False, "error": "服务器未安装 FFmpeg，请安装后重试。"}
            except (FFmpegBusyError, OSError, subprocess.SubprocessError):
                continue
            result = _evaluate(jpg, ref_features, assets_dir)
            if result:
                score, crop = result
                candidates.append((score, iid, path, ts, crop))
                if len(candidates) >= 3:
                    break
    if not candidates:
        return {"ok": False, "error": "没找到清晰的单人正脸，请补充本地单人作品后再试。"}

    # Rotating the probe order alone would always select the same highest score.
    candidates.sort(key=lambda c: c[0], reverse=True)
    _, iid, path, ts, crop = candidates[seed_offset % len(candidates)]
    dest = _destination(assets_dir, actor_id)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".encode-", suffix=".webp", delete=False) as f:
            tmp = Path(f.name)
        try:
            run_ffmpeg_guarded(
                [*_ffmpeg, "-ss", str(ts), "-t", "2.4", "-i", str(path), "-vf",
                 f"{crop},scale=300:400:flags=lanczos,fps=12", "-an", "-c:v", "libwebp_anim",
                 "-loop", "0", "-lossless", "0", "-q:v", "68", "-compression_level", "4", "-y", str(tmp)],
                mode="heavy",
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=25,
                wait_timeout=3.0,
                check=True,
            )
            size = tmp.stat().st_size
            if not 4096 < size <= LIVE_PORTRAIT_MAX_BYTES:
                return {"ok": False, "error": "肖像片段不可用，请换一帧再试。"}
            with _cache_lock:
                if dest.exists() and int(tmp.stat().st_mtime) <= int(dest.stat().st_mtime):
                    stamp = int(dest.stat().st_mtime) + 1
                    os.utime(tmp, (stamp, stamp))
                tmp.replace(dest)
                enforce_live_portrait_budget(dest.parent)
        finally:
            tmp.unlink(missing_ok=True)
    except FFmpegBusyError:
        return {"ok": False, "busy": True, "error": "当前视频编码正忙，请稍后重试。"}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "动态肖像保存失败，请检查磁盘空间和 FFmpeg 的 WebP 编码支持。"}
    return dict(ok=True, path=str(dest), size_bytes=size, timestamp_sec=ts, film_id=iid, source="local_video")


# ==================================================================
# Living Covers (Poster 3:4 Face-Centered + Widescreen 16:9),
# Player-Picked Actor Live Portrait, and Live Highlight Clips
# ==================================================================


def live_cover_dir(assets_dir: Path) -> Path:
    return assets_dir / "live_covers"


def live_highlight_dir(assets_dir: Path) -> Path:
    return assets_dir / "live_highlights"


def _live_cover_dest(assets_dir: Path, item_id: int, *, wide: bool = False) -> Path:
    suffix = "_wide" if wide else ""
    return live_cover_dir(assets_dir) / f"item_{int(item_id)}{suffix}_v{LIVE_COVER_VERSION}.webp"


def get_live_cover_path(assets_dir: Path, item_id: int, *, wide: bool = False) -> Path | None:
    path = _live_cover_dest(assets_dir, item_id, wide=wide)
    try:
        if path.is_file() and path.stat().st_size > 4096:
            return path
    except OSError:
        pass
    return None


def delete_item_live_cover(assets_dir: Path, item_id: int) -> bool:
    removed = False
    with _cache_lock:
        for wide in (False, True):
            try:
                _live_cover_dest(assets_dir, item_id, wide=wide).unlink()
                removed = True
            except FileNotFoundError:
                pass
    return removed


def _live_highlight_dest(assets_dir: Path, fid: int, ms: int) -> Path:
    return live_highlight_dir(assets_dir) / f"hl_{int(fid)}_{int(ms)}_v{LIVE_HIGHLIGHT_VERSION}.webp"


def get_live_highlight_path(assets_dir: Path, fid: int, ms: int) -> Path | None:
    path = _live_highlight_dest(assets_dir, fid, ms)
    try:
        if path.is_file() and path.stat().st_size > 4096:
            return path
    except OSError:
        pass
    return None


def delete_live_highlight_clip(assets_dir: Path, fid: int, ms: int) -> bool:
    with _cache_lock:
        try:
            _live_highlight_dest(assets_dir, fid, ms).unlink()
            return True
        except FileNotFoundError:
            return False


def _enforce_dir_budget(target_dir: Path, *, max_files: int, max_bytes: int) -> int:
    with _cache_lock:
        files = []
        for path in target_dir.glob("*.webp"):
            if path.name.startswith("."):
                continue
            try:
                stat = path.stat()
                files.append((stat.st_mtime_ns, path, stat.st_size))
            except OSError:
                continue
        total = sum(size for _, _, size in files)
        removed = 0
        for _, path, size in sorted(files):
            if len(files) - removed <= max_files and total <= max_bytes:
                break
            try:
                path.unlink()
            except OSError:
                continue
            removed += 1
            total -= size
        return removed


def resolve_local_item_video(db: Any, item_id: int, source_id: int = 0, *, exact: bool = False) -> tuple[int, Path, int] | None:
    """Resolve a strictly local, online, non-cloud, non-strm video file for an item (fails closed on cloud)."""
    try:
        cloud_keys, cloud_roots = get_cloud_mount_scope(db)
    except (ValueError, TypeError, AttributeError):
        return None
    with db.catalog_db() as conn:
        if source_id > 0:
            rows = conn.execute(
                "SELECT s.id, s.file_path, s.duration_sec, l.library_key, l.root_path "
                "FROM catalog_sources s JOIN libraries l ON l.library_key=s.library_key "
                "WHERE s.item_id=? AND s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
                "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
                "AND (?=0 OR s.id=?) ORDER BY (s.id=?) DESC, s.duration_sec DESC, s.id ASC",
                (int(item_id), int(exact), int(source_id), int(source_id)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT s.id, s.file_path, s.duration_sec, l.library_key, l.root_path "
                "FROM catalog_sources s JOIN libraries l ON l.library_key=s.library_key "
                "WHERE s.item_id=? AND s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
                "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
                "ORDER BY s.duration_sec DESC, s.id ASC",
                (int(item_id),),
            ).fetchall()
    for sid, raw, duration, key, root in rows:
        if key in cloud_keys or str(raw).startswith(("//", "\\\\")):
            continue
        path = Path(str(raw))
        if not path.is_absolute() or path.suffix.lower() not in VIDEO_EXTS - {".strm"}:
            continue
        if ".." in path.parts or is_path_on_cloud_mount(path, cloud_roots):
            continue
        try:
            path = path.resolve()
            if root and not path.is_relative_to(Path(root).resolve()):
                continue
            if (
                path.suffix.lower() not in VIDEO_EXTS - {".strm"}
                or is_path_on_cloud_mount(path, cloud_roots)
                or not path.is_file()
            ):
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        return int(sid), path, int(duration or 0)
    return None


def _portrait_crop_for_frame(jpg: bytes | None, *, ratio_w: int = 3, ratio_h: int = 4) -> tuple[float, str | None]:
    """Compute a head-safe portrait crop filter string & quality score from a JPEG frame."""
    if not jpg:
        return 0.0, None
    try:
        limit_cv2_threads()
        import cv2
        import numpy as np

        arr = np.frombuffer(jpg, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None or bgr.size == 0:
            return 0.0, None
        h, w = bgr.shape[:2]
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        mean_luma = float(gray.mean())
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if mean_luma < 22.0 or mean_luma > 242.0 or sharp < 18.0:
            return 0.05, None
        info = inspect_portrait_bytes(jpg)
        if info.get("ok") and info.get("best_face") is not None and float(info.get("max_face_score") or 0) >= 0.62:
            crop = _crop(info["best_face"], w, h)
            score = 1.0 + float(info["max_face_score"]) * min(float(info.get("max_face_ratio") or 0.05), 0.30) * 4.0
            return score, crop
        # Head-safe fallback: center horizontally, bias upward (y = 6%) so upper bodies/heads are never chopped.
        unit = min(w // (ratio_w * 2), h // (ratio_h * 2))
        if unit >= 16:
            cw, ch = ratio_w * 2 * unit, ratio_h * 2 * unit
            cx = max(0, (w - cw) // 2) // 2 * 2
            cy = max(0, min(h - ch, int((h - ch) * 0.12))) // 2 * 2
            return 0.4 + min(0.4, sharp / 400.0), f"crop={cw}:{ch}:{cx}:{cy}"
    except Exception:
        pass
    return 0.2, None


def _encode_webp_atomic(
    video_path: Path,
    dest: Path,
    *,
    start_sec: float,
    duration_sec: float,
    vf: str,
    max_files: int,
    max_bytes: int,
    quality: int = 66,
    timeout_sec: int = 25,
    wait_timeout: float = 1.5,
) -> tuple[bool, int, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".encode-", suffix=".webp", delete=False) as f:
            tmp = Path(f.name)
        run_ffmpeg_guarded(
            [
                *_ffmpeg,
                "-ss",
                f"{max(0.0, float(start_sec)):.2f}",
                "-t",
                f"{max(1.2, min(6.0, float(duration_sec))):.2f}",
                "-i",
                str(video_path),
                "-vf",
                vf,
                "-an",
                "-c:v",
                "libwebp_anim",
                "-loop",
                "0",
                "-lossless",
                "0",
                "-q:v",
                str(int(quality)),
                "-compression_level",
                "4",
                "-y",
                str(tmp),
            ],
            mode="heavy",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_sec,
            wait_timeout=wait_timeout,
            check=True,
        )
        size = tmp.stat().st_size
        if not 4096 < size <= max_bytes:
            return False, 0, "生成的动图片段过小或超限"
        with _cache_lock:
            if dest.exists() and int(tmp.stat().st_mtime) <= int(dest.stat().st_mtime):
                stamp = int(dest.stat().st_mtime) + 1
                os.utime(tmp, (stamp, stamp))
            tmp.replace(dest)
            _enforce_dir_budget(dest.parent, max_files=max_files, max_bytes=max_bytes)
        return True, size, ""
    except FFmpegBusyError:
        return False, 0, "busy"
    except FileNotFoundError:
        return False, 0, "服务器未安装 FFmpeg"
    except (OSError, subprocess.SubprocessError):
        return False, 0, "FFmpeg 动图编码失败"
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _pick_best_cover_moment(video_path: Path, duration: int, *, seed_offset: int = 0) -> tuple[float, str | None]:
    """Probe a few local frames to pick a bright, sharp, head-safe moment (preferring clear faces)."""
    if duration and duration >= 60:
        probes = [
            min(duration - 8, max(20, round(duration * f, 1)))
            for f in (0.12, 0.24, 0.38, 0.54)
        ]
    elif duration and duration >= 12:
        probes = [max(2.0, round(duration * 0.25, 1)), max(4.0, round(duration * 0.55, 1))]
    else:
        probes = [25.0, 90.0, 210.0]
    probes = list(dict.fromkeys(probes))
    if seed_offset and probes:
        off = seed_offset % len(probes)
        probes = probes[off:] + probes[:off]

    best_score = -1.0
    best_ts = probes[0] if probes else 20.0
    best_crop: str | None = None
    for ts in probes:
        try:
            jpg = run_ffmpeg_guarded(
                [
                    *_ffmpeg,
                    "-ss",
                    str(ts),
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "5",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-",
                ],
                mode="snap",
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=6,
                wait_timeout=2.0,
                check=True,
            ).stdout
        except (FFmpegBusyError, OSError, subprocess.SubprocessError):
            continue
        sc, crop = _portrait_crop_for_frame(jpg)
        if sc > best_score:
            best_score, best_ts, best_crop = sc, float(ts), crop
        if best_score >= 1.35:
            break
    return best_ts, best_crop


def generate_item_live_cover(
    db: Any,
    assets_dir: Path,
    item_id: int,
    *,
    start_sec: float | None = None,
    duration_sec: float = 2.8,
    wide: bool = False,
    both: bool = False,
    source_id: int = 0,
    regenerate: bool = False,
    seed_offset: int = 0,
) -> dict[str, Any]:
    """Generate a head-safe portrait (3:4) and/or widescreen (16:9) animated WebP living cover for a local item."""
    if not regenerate and start_sec is None and not both:
        existing = get_live_cover_path(assets_dir, item_id, wide=wide)
        if existing:
            return {
                "ok": True,
                "cached": True,
                "item_id": int(item_id),
                "wide": wide,
                "path": str(existing),
                "size_bytes": existing.stat().st_size,
            }

    lock_key = f"lc:{int(item_id)}:{'b' if both else ('w' if wide else 'p')}"
    with _inflight_lock:
        if lock_key in _inflight_keys:
            return {"ok": False, "busy": True, "reason": "generating"}
        _inflight_keys.add(lock_key)

    try:
        resolved = resolve_local_item_video(db, item_id, source_id=source_id)
        if not resolved:
            return {"ok": False, "reason": "cloud_skip", "error": "仅支持在线本地影片生成动态封面（网盘片源已自动跳过防风控）。"}
        sid, video_path, duration = resolved

        if start_sec is not None:
            ts = max(0.0, float(start_sec))
            if duration > 6:
                ts = min(ts, float(duration - 4))
            crop: str | None = None
            if not wide or both:
                try:
                    jpg = run_ffmpeg_guarded(
                        [*_ffmpeg, "-ss", f"{ts:.2f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "4",
                         "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                        mode="snap",
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, wait_timeout=2.0, check=True,
                    ).stdout
                    _, crop = _portrait_crop_for_frame(jpg)
                except (FFmpegBusyError, OSError, subprocess.SubprocessError):
                    crop = None
        else:
            ts, crop = _pick_best_cover_moment(video_path, duration, seed_offset=seed_offset)

        targets = [False, True] if both else [wide]
        results: dict[str, Any] = {"ok": True, "item_id": int(item_id), "source_id": sid, "timestamp_sec": round(ts, 2)}
        for is_w in targets:
            dest = _live_cover_dest(assets_dir, item_id, wide=is_w)
            if is_w:
                vf = "scale=640:-2:flags=lanczos,fps=12"
            else:
                if crop:
                    vf = f"{crop},scale=300:420:flags=lanczos,fps=12"
                else:
                    vf = "scale=300:420:force_original_aspect_ratio=increase:flags=lanczos,crop=300:420:(in_w-300)/2:min(in_h-420\\,in_h*0.08),fps=12"
            ok, size, err = _encode_webp_atomic(
                video_path,
                dest,
                start_sec=ts,
                duration_sec=duration_sec,
                vf=vf,
                max_files=LIVE_COVER_MAX_FILES,
                max_bytes=LIVE_COVER_MAX_BYTES,
                quality=66,
            )
            if not ok:
                if err == "busy":
                    return {"ok": False, "busy": True, "reason": "encoding_busy"}
                return {"ok": False, "error": err}
            if is_w:
                results["wide_path"] = str(dest)
                results["wide_size_bytes"] = size
            else:
                results["path"] = str(dest)
                results["size_bytes"] = size
        return results
    finally:
        with _inflight_lock:
            _inflight_keys.discard(lock_key)


def generate_actor_live_portrait_at(
    db: Any,
    assets_dir: Path,
    item_id: int,
    actor_id: int,
    *,
    start_sec: float,
    duration_sec: float = 2.6,
    source_id: int = 0,
) -> dict[str, Any]:
    """Create an actor's 3:4 Living Portrait directly from a user-selected playback moment."""
    resolved = resolve_local_item_video(db, item_id, source_id=source_id)
    if not resolved:
        return {"ok": False, "error": "仅支持在线本地影片设为演员动态肖像（网盘片源已自动跳过）。"}
    _sid, video_path, duration = resolved
    ts = max(0.0, float(start_sec))
    if duration > 5:
        ts = min(ts, float(duration - 3.5))
    crop: str | None = None
    try:
        jpg = run_ffmpeg_guarded(
            [*_ffmpeg, "-ss", f"{ts:.2f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "4",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            mode="snap",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, wait_timeout=2.5, check=True,
        ).stdout
        _, crop = _portrait_crop_for_frame(jpg, ratio_w=3, ratio_h=4)
    except (FFmpegBusyError, OSError, subprocess.SubprocessError):
        crop = None

    if crop:
        vf = f"{crop},scale=300:400:flags=lanczos,fps=12"
    else:
        vf = "scale=300:400:force_original_aspect_ratio=increase:flags=lanczos,crop=300:400:(in_w-300)/2:min(in_h-400\\,in_h*0.08),fps=12"
    dest = _destination(assets_dir, actor_id)
    ok, size, err = _encode_webp_atomic(
        video_path,
        dest,
        start_sec=ts,
        duration_sec=duration_sec,
        vf=vf,
        max_files=LIVE_PORTRAIT_MAX_FILES,
        max_bytes=LIVE_PORTRAIT_MAX_BYTES,
        quality=68,
    )
    if not ok:
        return {"ok": False, "error": err}
    return {
        "ok": True,
        "actor_id": int(actor_id),
        "item_id": int(item_id),
        "path": str(dest),
        "size_bytes": size,
        "timestamp_sec": round(ts, 2),
    }


def generate_live_highlight_clip(
    video_path: Path,
    assets_dir: Path,
    fid: int,
    ms: int,
    *,
    duration_sec: float = 2.5,
) -> dict[str, Any]:
    """Generate a lightweight 16:9 silent animated WebP for a snapped local highlight."""
    if not video_path or not video_path.is_file():
        return {"ok": False, "error": "本地视频不可访问"}
    start_sec = max(0.0, float(ms) / 1000.0)
    dest = _live_highlight_dest(assets_dir, fid, ms)
    ok, size, err = _encode_webp_atomic(
        video_path,
        dest,
        start_sec=start_sec,
        duration_sec=duration_sec,
        vf="scale=480:-2:flags=lanczos,fps=12",
        max_files=LIVE_HIGHLIGHT_MAX_FILES,
        max_bytes=LIVE_HIGHLIGHT_MAX_BYTES,
        quality=64,
        timeout_sec=20,
    )
    if not ok:
        return {"ok": False, "error": err}
    return {"ok": True, "path": str(dest), "size_bytes": size}


def prewarm_local_live_covers(
    db: Any,
    assets_dir: Path,
    *,
    limit: int = 6,
    include_wide_top: int = 3,
    stop_event: threading.Event | None = None,
    cooldown_sec: float = 3.0,
) -> dict[str, Any]:
    """Background pre-warmer: generates head-safe Living Covers for top priority local films (never touches cloud)."""
    try:
        cloud_keys, _cloud_roots = get_cloud_mount_scope(db)
    except Exception:
        return {"ok": True, "generated": 0, "skipped": 0, "reason": "cloud_scope_unavailable"}

    prioritized_ids: list[int] = []
    seen: set[int] = set()
    # 1. Favorites & recent history first (what user sees on Home / My)
    try:
        with db.user_db() as uconn:
            fav_cks = [
                str(r["canonical_key"])
                for r in uconn.execute(
                    "SELECT canonical_key FROM favorites ORDER BY created_at DESC LIMIT 40"
                ).fetchall()
            ]
            hist_cks = [
                str(r["canonical_key"])
                for r in uconn.execute(
                    "SELECT canonical_key FROM history ORDER BY updated_at DESC LIMIT 40"
                ).fetchall()
            ]
        hot_cks = list(dict.fromkeys(hist_cks + fav_cks))
        if hot_cks:
            with db.catalog_db() as cconn:
                ph = ",".join("?" * len(hot_cks))
                for r in cconn.execute(
                    f"SELECT id FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(hot_cks),
                ).fetchall():
                    iid = int(r["id"])
                    if iid not in seen:
                        seen.add(iid)
                        prioritized_ids.append(iid)
    except Exception:
        pass

    # 2. Latest updated local films (Home latest + top of Library)
    with db.catalog_db() as cconn:
        rows = cconn.execute(
            "SELECT DISTINCT ci.id FROM catalog_items ci "
            "JOIN catalog_sources s ON s.item_id=ci.id "
            "JOIN libraries l ON l.library_key=s.library_key "
            "WHERE s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
            "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
            "ORDER BY ci.updated_at DESC, ci.id DESC LIMIT ?",
            (max(40, int(limit) * 3),),
        ).fetchall()
        for r in rows:
            iid = int(r["id"])
            if iid not in seen:
                seen.add(iid)
                prioritized_ids.append(iid)

    generated = 0
    skipped = 0
    errors = 0
    for iid in prioritized_ids:
        if generated >= max(1, int(limit)):
            break
        if stop_event is not None and stop_event.is_set():
            break
        if is_heavy_ffmpeg_busy():
            break
        want_wide = generated < max(0, int(include_wide_top))
        has_p = get_live_cover_path(assets_dir, iid, wide=False) is not None
        has_w = (not want_wide) or (get_live_cover_path(assets_dir, iid, wide=True) is not None)
        if has_p and has_w:
            skipped += 1
            continue
        res = generate_item_live_cover(
            db,
            assets_dir,
            iid,
            wide=False if not has_p else True,
            both=(not has_p and not has_w),
        )
        if res.get("ok"):
            if res.get("cached"):
                skipped += 1
            else:
                generated += 1
                if cooldown_sec > 0:
                    if stop_event is not None:
                        if stop_event.wait(cooldown_sec):
                            break
                    else:
                        time.sleep(cooldown_sec)
        else:
            if res.get("reason") in ("cloud_skip", "encoding_busy"):
                skipped += 1
            else:
                errors += 1
    return {
        "ok": True,
        "generated": generated,
        "skipped": skipped,
        "errors": errors,
        "summary": f"预热动态封面完成：新生成 {generated} 部（跳过已缓存/网盘 {skipped} 部）",
        "affected": generated,
    }
