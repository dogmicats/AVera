"""Small, on-demand animated portraits from strictly local library files."""

from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.portrait_verify import inspect_portrait_bytes, verify_actor_identity
from server.providers.local_dir import VIDEO_EXTS

LIVE_PORTRAIT_VERSION = 1
LIVE_PORTRAIT_MAX_FILES = 400
LIVE_PORTRAIT_MAX_BYTES = 200 * 1024 * 1024
_cache_lock = threading.RLock()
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
                                 max_films: int = 5) -> dict[str, Any]:
    films = local_actor_films(db, actor_id, max_films)
    if not films:
        return {"ok": False, "error": "没有可用的本地影片，请添加已在线的本地视频后再试。"}
    candidates = []
    for iid, path, duration in films:
        for ts in _timestamps(duration, seed_offset):
            try:
                jpg = subprocess.run(
                    [*_ffmpeg, "-ss", str(ts), "-i", str(path), "-frames:v", "1", "-q:v", "4",
                     "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, check=True,
                ).stdout
            except FileNotFoundError:
                return {"ok": False, "error": "服务器未安装 FFmpeg，请安装后重试。"}
            except (OSError, subprocess.SubprocessError):
                continue
            result = _evaluate(jpg, ref_features, assets_dir)
            if result:
                score, crop = result
                candidates.append((score, iid, path, ts, crop))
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
            subprocess.run(
                [*_ffmpeg, "-ss", str(ts), "-t", "2.4", "-i", str(path), "-vf",
                 f"{crop},scale=300:400:flags=lanczos,fps=12", "-an", "-c:v", "libwebp_anim",
                 "-loop", "0", "-lossless", "0", "-q:v", "68", "-compression_level", "4", "-y", str(tmp)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25, check=True,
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
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "动态肖像保存失败，请检查磁盘空间和 FFmpeg 的 WebP 编码支持。"}
    return dict(ok=True, path=str(dest), size_bytes=size, timestamp_sec=ts, film_id=iid, source="local_video")
