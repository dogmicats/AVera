"""Small, on-demand animated portraits from strictly local library files."""

from __future__ import annotations

from contextlib import nullcontext
from io import BytesIO
import json
import math
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
from collections import Counter, OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import Any

from server.media import cover_focus, portrait_evidence, portrait_hints, portrait_motion, portrait_storage
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import (
    FFmpegBusyError,
    is_heavy_ffmpeg_busy,
    limit_cv2_threads,
    run_ffmpeg_guarded,
)
from server.media.portrait_verify import inspect_portrait_bytes, verify_actor_identity, verify_vectors
from server.providers.local_dir import VIDEO_EXTS

LIVE_PORTRAIT_VERSION = 1
PORTRAIT_STILL_VERSION = 1
LIVE_PORTRAIT_MAX_BYTES = portrait_storage.DEFAULT_LIMIT
LIVE_COVER_VERSION = 2
LIVE_WIDE_VERSION = 2
WIDE_PREVIEW_SECONDS = 8.0
LIVE_COVER_MAX_FILES = 600
LIVE_COVER_MAX_BYTES = 220 * 1024 * 1024
LIVE_HIGHLIGHT_VERSION = 1
LIVE_HIGHLIGHT_MAX_FILES = 300
LIVE_HIGHLIGHT_MAX_BYTES = 150 * 1024 * 1024
STORY_CLIP_VERSION = 4
STORY_CLIP_MAX_FILES = 2500
STORY_CLIP_MAX_BYTES = 1024 * 1024 * 1024
STORY_CLIP_DURATION_SEC = 2.6
_cache_lock = portrait_storage.LOCK
_inflight_lock = threading.Lock()
_inflight_keys: set[str] = set()
_ffmpeg = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "file"]


def live_portrait_dir(assets_dir: Path) -> Path:
    return assets_dir / "live_portraits"


def story_clip_dir(assets_dir: Path) -> Path:
    return assets_dir / "story_clips"


def cleanup_interrupted_encodes(assets_dir: Path, *, age: float = 3600.) -> int:
    """Only abandoned tempfile output under the private animated-WebP encoder directories."""
    cutoff = time.time() - max(300., age)
    removed = 0
    for root in (
        live_portrait_dir(assets_dir),
        live_cover_dir(assets_dir),
        live_highlight_dir(assets_dir),
        story_clip_dir(assets_dir),
    ):
        try:
            if root.is_symlink() or not root.is_dir() or root.resolve().parent != assets_dir.resolve():
                continue
            for pat in (".encode-*.webp", ".encode-*.mp4"):
                for p in root.glob(pat):
                    if not re.fullmatch(r"\.encode-[a-z0-9_]{8}\.(?:webp|mp4)", p.name):
                        continue
                    try:
                        if p.is_symlink() or not p.is_file() or p.stat().st_mtime >= cutoff:
                            continue
                        p.unlink()
                        removed += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return removed


def _destination(assets_dir: Path, actor_id: int) -> Path:
    return live_portrait_dir(assets_dir) / f"actor_{int(actor_id)}_v{LIVE_PORTRAIT_VERSION}.webp"


def get_live_portrait_path(assets_dir: Path, actor_id: int) -> Path | None:
    path = _destination(assets_dir, actor_id)
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return None
        if path.is_file() and path.stat().st_size > 4096:
            return path
    except OSError:
        pass
    return None


def _playable_portrait(path: Path) -> bool:
    """An encoder may collapse a still shot into one large, valid but static WebP."""
    from PIL import Image

    try:
        with Image.open(path, formats=["WEBP"]) as src:
            if src.size != (300, 400) or src.n_frames < 2:
                return False
            src.seek(1)
            src.load()
            return True
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return False


def static_portrait(path: Path) -> bytes | None:
    """Read one frame of the user's current portrait. No new files or photo records."""
    from PIL import Image

    try:
        with Image.open(path, formats=["WEBP"]) as src:
            if src.width * src.height > 1920 * 1080:
                return None
            out = BytesIO()
            src.convert("RGB").save(out, "WEBP", quality=86, method=2)
            return out.getvalue()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None


def portrait_image_ids(assets_dir: Path) -> list[int]:
    """Use only the bounded local cache. Never stat every actor's hypothetical file."""
    ids: list[int] = []
    if live_portrait_dir(assets_dir).is_symlink():
        return ids
    suffix = f"_v{LIVE_PORTRAIT_VERSION}.webp"
    try:
        with os.scandir(live_portrait_dir(assets_dir)) as entries:
            for entry in entries:
                if not entry.name.startswith("actor_") or not entry.name.endswith(suffix):
                    continue
                digits = entry.name[6:-len(suffix)]
                if not (digits.isascii() and digits.isdecimal() and 0 < len(digits) <= 18):
                    continue
                if digits.startswith("0"):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_size > 4096:
                        ids.append(int(digits))
                except OSError:
                    continue  # Concurrent eviction.
    except OSError:
        pass
    return ids


def allowed_portrait_ids(db, actor_ids: list[int], libraries: set[str] | None) -> set[int]:
    """The shared file predates per-clip provenance. Don't mix partially visible libraries."""
    if libraries is None:
        return set(actor_ids)
    if not libraries or not actor_ids:
        return set()
    allowed, hidden = set(), set()
    with db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ia.actor_id, s.library_key FROM item_actors ia "
            "LEFT JOIN catalog_sources s ON s.item_id=ia.item_id "
            "WHERE ia.actor_id IN (SELECT value FROM json_each(?))",
            (json.dumps(actor_ids),),
        )
        for aid, key in rows:
            (allowed if key in libraries else hidden).add(aid)
    return allowed - hidden


def requester_allowed(db, aid, requester):
    """Re-resolve a person's scope on resume and before using any shared observation."""
    if requester is None:
        return True  # scheduled system job
    from server.auth import parse_allowed_library_ids
    from server.rbac import library_keys_for_ids

    if type(requester) is not int or requester < 1:
        return False
    with db.user_db() as c:
        user = c.execute("SELECT role,allowed_library_ids_json,is_disabled FROM users WHERE id=?",
                         (requester,)).fetchone()
    if not user or user["is_disabled"]:
        return False
    ids = parse_allowed_library_ids(user["allowed_library_ids_json"])
    if user["role"] == "admin" or ids is None:
        return True
    return aid in allowed_portrait_ids(db, [aid], library_keys_for_ids(db, ids))


def enforce_live_portrait_budget(lp_dir: Path, *, keep: set[Path] | None = None, db=None) -> int:
    # Without the user database an old clip could be a manual selection.
    if db is None:
        return 0
    return portrait_storage.trim(db, lp_dir, LIVE_PORTRAIT_VERSION, LIVE_PORTRAIT_MAX_BYTES, keep or set())


def delete_actor_live_portrait(assets_dir: Path, actor_id: int, *, db=None) -> bool:
    if db is not None:
        return portrait_storage.forget(db, _destination(assets_dir, actor_id))
    with _cache_lock:
        try:
            _destination(assets_dir, actor_id).unlink()
            return True
        except FileNotFoundError:
            return False


class _LocalFilms(list):
    """Keep the public (work, path, duration) tuples, plus their checked source IDs."""
    def __init__(self):
        super().__init__()
        self.sources = {}


def local_actor_films(db, actor_id: int, limit: int = 1, batch: int = 0,
                      *, exclude: set[int] | None = None, solo_only: bool = False,
                      cast_sizes: dict[int, int] | None = None) -> list[tuple[int, Path, int]]:
    """Check library metadata and overlapping cloud roots before touching any file."""
    try:
        cloud_keys, cloud_roots = get_cloud_mount_scope(db)
    except (ValueError, TypeError, AttributeError):
        return []  # Ambiguous cloud configuration must fail closed.
    with db.catalog_db() as conn:
        rows = conn.execute(
            "SELECT ia.item_id, s.file_path, s.duration_sec, l.library_key, l.root_path, "
            "(SELECT COUNT(*) FROM item_actors ia2 WHERE ia2.item_id=ia.item_id) AS cast_size,s.id "
            "FROM item_actors ia JOIN catalog_sources s ON s.item_id=ia.item_id "
            "JOIN libraries l ON l.library_key=s.library_key "
            "WHERE ia.actor_id=? AND s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
            "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
            "AND (?=0 OR NOT EXISTS (SELECT 1 FROM item_actors co WHERE co.item_id=ia.item_id "
            "AND co.actor_id!=ia.actor_id)) "
            "ORDER BY cast_size, "
            "s.duration_sec DESC, s.id", (actor_id, int(solo_only)),
        ).fetchall()
    if exclude:
        rows = [r for r in rows if r[0] not in exclude]
    if batch and limit > 0 and len(rows) > limit:
        # Rotate by work, not by file. One work can have several versions and
        # cloud-only titles must not consume slots or cause any filesystem I/O.
        works: dict[int, list] = {}
        for row in rows:
            if row[3] not in cloud_keys and not row[1].startswith(("//", "\\\\")):
                works.setdefault(row[0], []).append(row)
        if len(works) > limit:
            grouped = list(works.values())
            start = batch * limit % len(grouped)
            rows = [r for group in grouped[start:] + grouped[:start] for r in group]
    films = _LocalFilms()
    seen = set()
    for iid, raw, duration, key, root, size, fid in rows:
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
            if not portrait_evidence.unambiguous_file(path, root):
                continue
            path = path.resolve()
            if root and not path.is_relative_to(Path(root).resolve()):
                continue
            if (path.suffix.lower() not in VIDEO_EXTS - {".strm"} or
                    is_path_on_cloud_mount(path, cloud_roots) or not path.is_file()):
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        if cast_sizes is not None:
            cast_sizes[iid] = size
        try:
            films.sources[iid] = portrait_evidence.Source.bind(fid, iid, key, path)
        except OSError:
            continue
        films.append((iid, path, int(duration or 0)))
        seen.add(iid)
    return films


def _timestamps(duration: int, seed: int) -> list[float]:
    """Interleave distant scenes, including the second half. Never seek past a short film."""
    if duration <= 0:
        times = [3., 45., 180., 600., 1200., 2100., 3000., 4200.]
    elif duration <= 3:
        times = [0.]
    else:
        times = [max(0., min(duration - 3., round(duration * f, 2)))
                 for f in (.13, .56, .32, .77, .07, .44, .66, .89, .20, .37, .50, .82)]
    if seed > 0 and duration > 3:
        # With only one or two works a mere rotation revisits the whole first
        # set every time. Between retries sample a different part of each gap.
        phase = (seed % 997) * .61803398875 % 1.
        width = duration - 3.
        times = [round(((ts / width + phase) % 1.) * width, 2) for ts in times]
    times = list(dict.fromkeys(times))
    offset = (seed * 3) % len(times)
    return times[offset:] + times[:offset]


def _local_duration(path: Path, duration: int) -> int:
    if duration > 0:
        return duration
    from server.media.fingerprint import probe_video_meta
    # Only called for files already validated by local_actor_films / resolve_local_item_video.
    return int(probe_video_meta(path, timeout=1.5, file_only=True).get("duration_sec") or 0)


@lru_cache(maxsize=256)
def _portrait_length(path: Path, size: int, mtime_ns: int, identity=None) -> int:
    # Called only after local_actor_films checked library and mount boundaries.
    # Revalidate the file signature on each visit. Never cache a probe timeout.
    length = _local_duration(path, 0)
    if not length:
        raise ValueError("unknown duration")
    return length


def _sample_length(path: Path, known: int) -> int:
    if known > 0:
        return known
    try:
        stat = path.stat()
        return _portrait_length(path, stat.st_size, stat.st_mtime_ns,
                                (stat.st_dev, stat.st_ino, stat.st_ctime_ns))
    except (OSError, ValueError):
        return 0


def _portrait_rect(face, w: int, h: int) -> tuple[int, int, int, int]:
    # Multiples of 6x8 preserve 3:4 with even dimensions for chroma subsampling.
    unit = min(w // 6, h // 8, max(1, round(float(face[3]) * 2.9 / 8)))
    cw, ch = 6 * unit, 8 * unit
    eye_y = float(face[5] + face[7]) / 2
    x = max(0, min(w - cw, round(float(face[0] + face[2] / 2) - cw / 2)))
    y = max(0, min(h - ch, round(eye_y - .32 * ch)))
    return cw, ch, x // 2 * 2, y // 2 * 2


def _crop(face, w: int, h: int) -> str:
    return "crop=" + ":".join(map(str, _portrait_rect(face, w, h)))


def _portrait_detail(bgr, rect, bounds) -> float:
    """Assess the face in the actual 300x400 crop. Neither subtitles nor a 4K background count."""
    import cv2

    cw, ch, left, top = rect
    x, y, width, height = bounds
    if not cw or not ch or min(width, height) < 1:
        return 0.
    if x < left or y < top or x + width > left + cw or y + height > top + ch:
        return 0.
    gray = cv2.cvtColor(bgr[top:top + ch, left:left + cw], cv2.COLOR_BGR2GRAY)
    preview = cv2.resize(gray, (300, 400), interpolation=cv2.INTER_AREA)
    face = preview[round((y-top)*400/ch):round((y-top+height)*400/ch),
                   round((x-left)*300/cw):round((x-left+width)*300/cw)]
    if face.size < 64:
        return 0.
    return float(cv2.Laplacian(face, cv2.CV_64F).var())


def _group_target(refs, bgr, faces, assets_dir, *, observations=None, shape=None):
    """Verify each box independently. The most prominent person can be somebody else."""
    if not refs or not 2 <= len(faces) <= 4:
        return None
    scores = []
    for i, face in enumerate(faces):
        if observations is None:
            ok, sim = verify_actor_identity(refs, bgr, [face], assets_dir, min_cos=.30)
        else:
            ok, sim = verify_vectors(refs, [observations[i]], assets_dir, min_cos=.30)
        if (ok and sim < 0) or not -1 <= sim <= 1.00001:
            return None  # identity model unavailable or invalid observation
        scores.append((sim, i, ok))
    scores.sort(reverse=True)
    best, idx, matched = scores[0]
    if not matched or best < .30 or best - scores[1][0] < .045:
        return None
    height, width = shape if shape is not None else bgr.shape[:2]
    cw, ch, left, top = _portrait_rect(faces[idx], width, height)
    for i, other in enumerate(faces):
        x, y, w, h = other[:4]
        if (i != idx and x < left + cw and x + w > left and y < top + ch and y + h > top):
            return None
    return faces[idx], best


def _evaluate(jpg: bytes, ref_features, assets_dir, *, info=None, solo_credit: bool = False):
    limit_cv2_threads()
    info = info if info is not None else inspect_portrait_bytes(jpg, video_frame=True)
    if info.get("reject_reason") == "excess_faces":
        info["skip"] = "group"
        return None
    if not info["ok"] and info.get("reject_reason") not in ("face_too_small", "too_many_faces"):
        return None
    count = info["face_count"]
    faces = info["all_faces"]
    if not count or len(faces) != count or info["max_face_score"] < .70:
        info["skip"] = "unclear"
        return None
    bgr = info["best_bgr"]
    measurements = info.get("measurements")
    h, w = info["shape"] if measurements is not None else bgr.shape[:2]
    if count > 1:
        target = _group_target(ref_features, bgr, faces, assets_dir,
                               observations=measurements, shape=(h, w))
        if target is None:
            info["skip"] = "group"
            return None
        face, sim = target
    else:
        face = info["best_face"]
    confidence = min(float(face[-1]), info["max_face_score"])
    area = float(face[2] * face[3]) / (w * h)
    bounds = tuple(round(float(v)) for v in face[:4])
    if (confidence < .70 or (area < .022 and
            (confidence < .80 or bounds[2] < 105 or bounds[3] < 144))):
        info["skip"] = "unclear"
        return None
    if measurements is not None:
        detail = info["sharpness"][next(i for i, f in enumerate(faces) if f is face)]
    else:
        detail = _portrait_detail(bgr, _portrait_rect(face, w, h), bounds)
    if not math.isfinite(detail) or detail < 18:
        info["skip"] = "unclear"
        return None
    if count == 1:
        min_cos = .23 if solo_credit else .25
        if measurements is None:
            match, sim = verify_actor_identity(ref_features or [], bgr, faces, assets_dir, min_cos=min_cos)
        else:
            match, sim = verify_vectors(ref_features or [], list(measurements), assets_dir, min_cos=min_cos)
        info["similarity"] = sim
        if not match or (ref_features and not min_cos <= sim <= 1.00001):
            info["skip"] = "identity"
            return None
    score = confidence * min(area, .25) * (1 + max(0., sim))
    if not math.isfinite(score):
        return None
    if ref_features:
        info["pose"] = portrait_motion.pose(info, face, (w, h), score, detail)
    return score, _crop(face, w, h)


def _moment(store, source, ts, assets, cancelled, verify, deadline):
    """One bounded read shared by first pass, neighbor checks and framing."""
    def capture():
        left = deadline - time.monotonic()
        if left < .2 or cancelled():
            raise portrait_evidence.Interrupted
        return run_ffmpeg_guarded(
            [*_ffmpeg, "-ss", str(ts), "-i", str(source.path), "-frames:v", "1", "-q:v", "4",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            mode="snap", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=min(left, 4.), wait_timeout=min(left, .65), check=True,
        ).stdout

    return portrait_evidence.read_moment(
        store, source, ts, capture, inspect=inspect_portrait_bytes, rectangle=_portrait_rect,
        detail=_portrait_detail, assets=assets, cancelled=cancelled, verify=verify)


def _lead(info):
    """Blur or a short turn is a reason to inspect nearby, never a positive match."""
    if not info or info.get("face_count") != 1 or info.get("max_face_score", 0.) < .70:
        return False
    area = info.get("max_face_ratio")
    if area is None and info.get("shape") and info.get("best_face") is not None:
        face = info["best_face"]
        area = float(face[2]*face[3]) / math.prod(info["shape"])
    return (info.get("skip") == "unclear" and (area or 0.) >= .022
            or info.get("skip") == "identity" and .20 <= info.get("similarity", -1.) < .28)


def _motion_plan(evidence, source, refs, assets, ts, duration, pose, verify, cancelled, deadline, *, solo_credit=False):
    def observe(at):
        if round(at*1000) == round(ts*1000):
            return pose
        evidence.counter["tracking"] += 1
        jpg, info = _moment(evidence, source, at, assets, cancelled, verify, deadline)
        if not info:
            return None
        if info.get("reject_reason") == "detector_unavailable":
            raise portrait_motion.Unavailable
        if _evaluate(jpg, refs, assets, info=info, solo_credit=solo_credit):
            return info["pose"]
        return None

    return portrait_motion.choose(ts, duration, observe, remaining=lambda: deadline-time.monotonic()-.2)


def _portrait_order(ids: list[int], cast_sizes: dict[int, int]) -> list[tuple[int, int]]:
    """One look at every work first. Then favor less crowded credits, never extra reads."""
    costs = [max(1, min(12, cast_sizes.get(iid, 1))) for iid in ids]
    visits = [0] * len(ids)
    order = []
    for _ in range(min(24, 12 * len(ids))):
        i = min((k for k in range(len(ids)) if visits[k] < 12), key=lambda k: visits[k] * costs[k])
        order.append((visits[i], i))
        visits[i] += 1
    return order


def _clip_matches(path: Path, refs, assets_dir: Path) -> bool:
    """A safe first frame does not guarantee the other face stays outside the crop."""
    from PIL import Image
    from server.media.portrait_verify import _detect
    import cv2
    import numpy as np

    matches = 0
    try:
        with Image.open(path, formats=["WEBP"]) as src:
            for frame in sorted({src.n_frames // 3, 2 * src.n_frames // 3, src.n_frames - 1}):
                src.seek(frame)
                bgr = cv2.cvtColor(np.asarray(src.convert("RGB")), cv2.COLOR_RGB2BGR)
                faces = _detect(bgr)
                if not faces:
                    continue  # a blink or a profile
                if len(faces) != 1:
                    return False
                ok, sim = verify_actor_identity(refs, bgr, faces, assets_dir, min_cos=.28)
                if ok and sim >= .28:
                    matches += 1
                elif not .12 <= sim <= 1.00001:
                    return False  # different person, or no reliable identity model
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError, cv2.error):
        return False
    return matches >= 2


def generate_actor_live_portrait(db, assets_dir: Path, actor_id: int, *,
                                 ref_features: list[Any] | None = None, seed_offset: int = 0,
                                 max_films: int = 12, exclude: set[int] | None = None,
                                 sampled=None, stop: threading.Event | None = None,
                                 expected: int | None = None, yielding=None,
                                 sample_window: dict | None = None, checkpoint=None, automatic=False,
                                 analysis=None, requester=None, reference_check=None, reference_revision="") -> dict[str, Any]:
    denied = {"ok": False, "reason": "permission", "error": "片库权限有变化，已停止制作并保留原头像。"}
    if not requester_allowed(db, actor_id, requester):
        return denied
    cast_sizes: dict[int, int] = {}
    options = {"cast_sizes": cast_sizes} if ref_features else {}
    films = (local_actor_films(db, actor_id, max_films, 0, exclude=exclude,
                               solo_only=not ref_features, **options) if exclude is not None
             else local_actor_films(db, actor_id, max_films, seed_offset, **options))
    if not films and exclude:
        return {"ok": False, "reason": "exhausted"}
    if not films and sampled is not None and not ref_features:
        return {"ok": False, "reason": "no_reference"}
    if not films:
        return {"ok": False, "reason": "no_files", "error": "没有可用的本地影片，请添加已在线的本地视频后再试。"}
    # A retry should sample other moments, not re-sort the same first five shots.
    # Bound the read budget independently of the number of local works.
    deadline = time.monotonic() + 14
    sources = getattr(films, "sources", {})
    if sources and not ref_features:
        return {"ok": False, "reason": "no_reference",
                "error": "缺少可靠的本人照片，先保留原头像。也可以在播放时手选。"}
    evidence = portrait_evidence.Store(assets_dir, db, requester) if sources else None
    if evidence and analysis is not None:
        evidence.counter = analysis

    def cancelled():
        return bool((stop is not None and stop.is_set()) or (yielding is not None and yielding())
                    or time.monotonic() >= deadline)

    def interrupted():
        return ({"ok": False, "reason": "stopped"} if stop is not None and stop.is_set()
                else {"ok": False, "busy": True, "reason": "busy"})

    # Open the next title only when we actually need a frame. In particular, never
    # spend the whole deadline probing unknown durations before looking at film one.
    # Keep the 24-shot budget across short queue slices. A slow source can use
    # the next idle turn without marking all its remaining moments as visited.
    ids = [iid for iid, _, _ in films]
    order = _portrait_order(ids, cast_sizes)
    basis = portrait_evidence.digest([
        seed_offset, [(iid, source.revision, source.library) for iid, source in sources.items()],
        getattr(evidence, "model", ""), order, reference_revision,
    ]) if sources else None
    resumed = (sample_window and sample_window["ids"] == ids
               and sample_window.get("basis") == basis)
    start = sample_window["offset"] if resumed else 0
    turns = sample_window["turns"] if resumed else 0
    encoded = sample_window.get("encoded", 0) if resumed else 0
    slot = start
    moments: dict[int, list[float]] = {}
    durations: dict[int, int] = {iid: length for iid, _, length in films if length > 0}
    probed: dict[int, set[int]] = {}
    nearby_budget = 6
    if resumed and basis:
        for iid, offsets in zip(ids, sample_window.get("points", [])):
            if offsets:
                moments[iid] = [v / 1000 for v in offsets]

    def cursor(at, pass_number):
        window = {"ids": ids, "offset": at, "turns": pass_number, "encoded": encoded}
        if basis:
            window.update(basis=basis, points=[
                [round(t*1000) for t in moments.get(iid, [])] for iid in ids])
        return window

    def authorized():
        if not requester_allowed(db, actor_id, requester):
            raise portrait_evidence.Denied
        if reference_check and not reference_check():
            raise portrait_evidence.Changed

    candidates = []
    skips = Counter()
    attempted = decoded = busy = 0
    visited: set[int] = set()
    limit_cv2_threads()
    while slot < len(order) and len(candidates) + encoded < 3 and busy < 2:
        if yielding is not None and yielding():
            return {"ok": False, "busy": True, "reason": "busy"}
        if stop is not None and stop.is_set():
            return {"ok": False, "reason": "stopped"}
        remaining = deadline - time.monotonic()
        if remaining < .2:
            break
        if checkpoint is not None and not candidates and not busy:
            # Keep the first unencoded candidate eligible if the queue is
            # paused between finding a face and validating the whole clip.
            checkpoint(cursor(slot, turns))
        nth, index = order[slot]
        iid, path, length = films[index]
        source = sources.get(iid)

        def verify():
            if source:
                authorized()
                source.verify(db, actor_id)

        if iid not in moments:
            if length <= 0 and remaining < 1.7:
                break
            try:
                verify()
                duration = _sample_length(path, length)
                if length <= 0 and duration > 0 and getattr(source, "file_id", 0) > 0:
                    try:
                        with db.catalog_db() as conn:
                            conn.execute("UPDATE catalog_sources SET duration_sec=? WHERE id=? AND duration_sec<=0", (duration, source.file_id))
                    except Exception:
                        pass
                durations[iid] = duration
                points = _timestamps(duration, seed_offset)
                if source and not seed_offset:
                    points = portrait_hints.priorities(
                        evidence, assets_dir, source, duration, points, cancelled=cancelled, verify=verify)
                moments[iid] = points
                if checkpoint is not None and not candidates and not busy and basis:
                    checkpoint(cursor(slot, turns))
            except portrait_evidence.Denied:
                return denied
            except portrait_evidence.Interrupted:
                return interrupted()
            except portrait_evidence.Changed:
                return {"ok": False, "reason": "changed"}
            remaining = deadline - time.monotonic()
            if remaining < .2:
                break
        slot += 1
        if nth >= len(moments[iid]):
            continue
        ts = moments[iid][nth]
        attempted += 1
        probed.setdefault(iid, set()).add(round(ts * 1000))

        def capture():
            left = deadline - time.monotonic()
            if left < .2 or cancelled():
                raise portrait_evidence.Interrupted
            return run_ffmpeg_guarded(
                [*_ffmpeg, "-ss", str(ts), "-i", str(path), "-frames:v", "1", "-q:v", "4",
                 "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                mode="snap", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=min(left, 4.), wait_timeout=min(left, .65), check=True,
            ).stdout

        info = None
        try:
            if source:
                jpg, info = _moment(evidence, source, ts, assets_dir, cancelled, verify, deadline)
            else:
                jpg = capture()
        except portrait_evidence.Denied:
            return denied
        except portrait_evidence.Interrupted:
            if ((stop is None or not stop.is_set()) and not (yielding and yielding())
                    and time.monotonic() >= deadline - .2 and decoded):
                slot -= 1
                break
            return interrupted()
        except portrait_evidence.Changed:
            return {"ok": False, "reason": "changed"}
        except FileNotFoundError:
            return {"ok": False, "reason": "ffmpeg_missing", "error": "服务器未安装 FFmpeg，请安装后重试。"}
        except FFmpegBusyError:
            busy += 1
            continue
        except (OSError, subprocess.SubprocessError):
            if sampled:
                sampled(iid, False)
            continue
        if info is None:
            if not jpg:
                if sampled:
                    sampled(iid, False)
                continue
            info = inspect_portrait_bytes(jpg, video_frame=True)
        if info["reject_reason"] == "detector_unavailable":
            return {"ok": False, "reason": "detector_unavailable",
                    "error": "本地人脸检测组件暂不可用。请检查安装文件后重试，原头像已保留。"}
        if sampled:
            sampled(iid, info["reject_reason"] != "invalid_image")
        if info["reject_reason"] == "invalid_image":
            continue
        visited.add(iid)
        decoded += 1
        result = _evaluate(jpg, ref_features, assets_dir, info=info, solo_credit=(cast_sizes.get(iid, 2) == 1))
        if (result is None and source and ref_features and nearby_budget > 0 and _lead(info)):
            dur = durations.get(iid, 0)
            if dur <= 0 or dur > 3:
                for delta in (-1.2, 1.2, -2.8, 2.8):
                    near_ts = round(ts + delta, 2)
                    if near_ts < 0 or (dur > 0 and near_ts + 2.4 > dur):
                        continue
                    ms_key = round(near_ts * 1000)
                    if ms_key in probed.setdefault(iid, set()):
                        continue
                    if nearby_budget <= 0 or deadline - time.monotonic() < .4 or cancelled():
                        break
                    probed[iid].add(ms_key)
                    nearby_budget -= 1
                    evidence.counter["nearby"] += 1
                    try:
                        n_jpg, n_info = _moment(evidence, source, near_ts, assets_dir,
                                                cancelled, verify, deadline)
                    except portrait_evidence.Denied:
                        return denied
                    except portrait_evidence.Interrupted:
                        if ((stop is None or not stop.is_set()) and not (yielding and yielding())
                                and time.monotonic() >= deadline - .2 and decoded):
                            break
                        return interrupted()
                    except portrait_evidence.Changed:
                        return {"ok": False, "reason": "changed"}
                    except FileNotFoundError:
                        return {"ok": False, "reason": "ffmpeg_missing", "error": "服务器未安装 FFmpeg，请安装后重试。"}
                    except FFmpegBusyError:
                        busy += 1
                        break
                    except (OSError, subprocess.SubprocessError):
                        continue
                    if n_info and n_info.get("reject_reason") == "detector_unavailable":
                        return {"ok": False, "reason": "detector_unavailable",
                                "error": "本地人脸检测组件暂不可用。请检查安装文件后重试，原头像已保留。"}
                    if not n_info or n_info.get("reject_reason") == "invalid_image":
                        continue
                    n_res = _evaluate(n_jpg, ref_features, assets_dir, info=n_info, solo_credit=(cast_sizes.get(iid, 2) == 1))
                    if n_res:
                        result = n_res
                        ts = near_ts
                        info = n_info
                        break
        if result:
            score, crop = result
            candidates.append((score, iid, path, ts, crop, info.get("pose")))
        else:
            key = "absent" if info.get("reject_reason") == "no_face" else info.get("skip", "unclear")
            skips[key] += 1
    def next_window():
        if (sampled is None or slot >= len(order) or slot <= start or not decoded
                or turns >= 2 or encoded >= 3):
            return None
        return {"ok": False, "reason": "more_samples", "skips": dict(skips),
                "window": cursor(slot, turns + 1)}

    if not candidates:
        if busy:
            return {"ok": False, "busy": True, "reason": "busy", "error": "正在处理其他视频，请稍后重试。"}
        if more := next_window():
            return more
        if not attempted and slot < len(order) and sampled is not None:
            return {"ok": False, "busy": True, "reason": "busy"}
        if not decoded:
            return {"ok": False, "reason": "no_frames", "error": "未能读取本地画面。请确认影片能正常播放，再试一次。"}
        return {"ok": False, "reason": "no_match", "sampled_films": len(visited), "sampled_frames": decoded,
                "skips": dict(skips),
                "error": f"这次抽看了 {len(visited)} 部作品的 {decoded} 个画面，暂时没选到合适的肖像。可以换一批画面重试，或从播放器手选。"}

    # Rotating the probe order alone would always select the same highest score.
    candidates.sort(key=lambda c: c[0], reverse=True)
    first = seed_offset % len(candidates)
    encode_deadline = time.monotonic() + 25
    dest = _destination(assets_dir, actor_id)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with portrait_storage.encoding(dest.parent):
            with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".encode-", suffix=".webp", delete=False) as f:
                tmp = Path(f.name)
            try:
                for score, iid, path, ts, crop, pose in candidates[first:] + candidates[:first]:
                    encode_cancelled = lambda: bool(
                        (stop is not None and stop.is_set())
                        or (yielding is not None and yielding())
                        or time.monotonic() >= encode_deadline)
                    if iid in sources and ref_features and pose is not None:
                        verify_enc = lambda _iid=iid: (authorized(), sources[_iid].verify(db, actor_id))
                        try:
                            plan = _motion_plan(
                                evidence, sources[iid], ref_features, assets_dir, ts,
                                durations.get(iid, 0), pose, verify_enc, encode_cancelled, encode_deadline, solo_credit=(cast_sizes.get(iid, 2) == 1))
                        except portrait_motion.Unavailable:
                            return {"ok": False, "reason": "detector_unavailable",
                                    "error": "本地人脸检测组件暂不可用。请检查安装文件后重试，原头像已保留。"}
                        except portrait_evidence.Interrupted:
                            if (stop is not None and stop.is_set()) or (yielding is not None and yielding()):
                                return interrupted()
                            return {"ok": False, "busy": True,
                                    "error": "动态肖像制作较慢，原图已保留。请稍后重试。"}
                        if plan is None:
                            continue
                        score, _, ts, crop = plan
                    if yielding is not None and yielding():
                        return {"ok": False, "busy": True, "reason": "busy"}
                    if stop is not None and stop.is_set():
                        return {"ok": False, "reason": "stopped"}
                    remaining = encode_deadline - time.monotonic()
                    if remaining < .2:
                        return {"ok": False, "busy": True, "error": "动态肖像制作较慢，原图已保留。请稍后重试。"}
                    if iid in sources:
                        authorized()
                        sources[iid].verify(db, actor_id)
                    run_ffmpeg_guarded(
                        [*_ffmpeg, "-ss", str(ts), "-t", "2.4", "-i", str(path), "-vf",
                         f"{crop},scale=300:400:flags=lanczos,fps=12", "-an", "-c:v", "libwebp_anim",
                         "-loop", "0", "-lossless", "0", "-q:v", "68", "-compression_level", "4", "-y", str(tmp)],
                        mode="heavy",
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=remaining,
                        wait_timeout=min(remaining, 3.0),
                        check=True,
                    )
                    if evidence is not None:
                        evidence.counter["encoded"] += 1
                    size = tmp.stat().st_size
                    if (4096 < size <= LIVE_PORTRAIT_MAX_BYTES and _playable_portrait(tmp)
                            and (portrait_motion.review(
                                tmp, ref_features, assets_dir, match=verify_actor_identity,
                                cancelled=encode_cancelled, measure=_portrait_detail)
                                 if iid in sources and ref_features
                                 else (not ref_features or _clip_matches(tmp, ref_features, assets_dir)))):
                        break
                else:
                    encoded += len(candidates)
                    skips["unstable"] += len(candidates)
                    if more := next_window():
                        return more
                    return {"ok": False, "reason": "no_motion", "skips": dict(skips),
                            "error": "这次没选到能稳定看清本人的片段，原图已保留。可以换一批画面再试。"}
                with _cache_lock:
                    if yielding is not None and yielding():
                        return {"ok": False, "busy": True, "reason": "busy"}
                    if stop is not None and stop.is_set():
                        return {"ok": False, "reason": "stopped"}
                    if expected is not None:
                        old = get_live_portrait_path(assets_dir, actor_id)
                        if (old.stat().st_mtime_ns if old else 0) != expected:
                            return {"ok": False, "reason": "changed"}
                    if dest.exists() and int(tmp.stat().st_mtime) <= int(dest.stat().st_mtime):
                        stamp = int(dest.stat().st_mtime) + 1
                        os.utime(tmp, (stamp, stamp))
                    if iid in sources:
                        authorized()
                        sources[iid].verify(db, actor_id)
                    portrait_storage.publish(
                        db, tmp, dest, quality=score, expected=expected, automatic=automatic,
                        stopped=lambda: (stop is not None and stop.is_set()) or (yielding is not None and yielding()),
                    )
            finally:
                tmp.unlink(missing_ok=True)
    except portrait_storage.NoSpace:
        return {"ok": False, "reason": "storage", "error": "肖像空间不足，原头像已保留。可在图片与章节查看容量。"}
    except portrait_evidence.Denied:
        return denied
    except (portrait_storage.Conflict, portrait_evidence.Changed):
        if stop is not None and stop.is_set():
            return {"ok": False, "reason": "stopped"}
        if yielding is not None and yielding():
            return {"ok": False, "busy": True, "reason": "busy"}
        return {"ok": False, "reason": "changed"}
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
    version = LIVE_WIDE_VERSION if wide else LIVE_COVER_VERSION
    return live_cover_dir(assets_dir) / f"item_{int(item_id)}{suffix}_v{version}.webp"


def single_play_bytes(path: Path) -> bytes | None:
    """Emit a one-play view of legacy artwork; never replace a user's chosen frames.

    Animated WebP stores the repeat count in the six-byte ANIM chunk, after its
    four-byte background. Do not decode or recompress frames, or look for a byte
    sequence inside an image payload. Today's one-play wide files stay on sendfile.
    """
    try:
        with path.open("rb") as f:
            head = f.read(512)
            if head[:4] != b"RIFF" or head[8:12] != b"WEBP":
                return None
            off = 12
            while off + 14 <= len(head):
                length = int.from_bytes(head[off+4:off+8], "little")
                if head[off:off+4] == b"ANIM" and length == 6:
                    count = off + 12
                    if head[count:count+2] == b"\x01\x00":
                        return None
                    rest = f.read((16 << 20) + 1)
                    if len(rest) > 16 << 20:
                        return None
                    return head[:count] + b"\x01\x00" + head[count+2:] + rest
                off += 8 + length + (length & 1)
    except OSError:
        pass
    return None


def poster_revision(path: Path) -> str:
    version = 1 if path.stem.endswith("_v1") else LIVE_COVER_VERSION
    return f"{version}-{path.stat().st_mtime_ns}"


_live_cover_index_lock = threading.Lock()
_live_cover_indexes = OrderedDict()


def invalidate_live_cover_cache(assets_dir: Path) -> None:
    with _live_cover_index_lock:
        _live_cover_indexes.pop(str(Path(assets_dir).absolute()), None)


def live_cover_names(assets_dir: Path) -> dict[str, bool]:
    """Read-only name index shared with actor stills. The flag excludes links from promotion."""
    root = live_cover_dir(Path(assets_dir))
    key = str(Path(assets_dir).absolute())
    try:
        info = root.stat()
        stamp = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
    except OSError:
        return {}
    now = time.monotonic()
    with _live_cover_index_lock:
        entry = _live_cover_indexes.get(key)
        if entry is None or entry[0] != stamp or now - entry[1] >= 5:
            files, partial = {}, False
            try:
                with os.scandir(root) as scan:
                    for item in scan:
                        if item.name.startswith("item_") and item.name.endswith(".webp"):
                            try:
                                files[item.name] = item.is_file(follow_symlinks=False)
                            except OSError:
                                partial = True
            except OSError:
                partial = True
            if partial:
                return files  # A partial read cannot certify a subsequent miss.
            entry = (stamp, now, files)
            _live_cover_indexes[key] = entry
            _live_cover_indexes.move_to_end(key)
            while len(_live_cover_indexes) > 16:
                _live_cover_indexes.popitem(last=False)
        else:
            _live_cover_indexes.move_to_end(key)
    return entry[2]


def get_live_cover_path(assets_dir: Path, item_id: int, *, wide: bool = False) -> Path | None:
    names = live_cover_names(assets_dir)
    for path in _cover_paths(Path(assets_dir), item_id, wide):
        if path.name in names:
            # An in-place rewrite need not change the parent directory.
            try:
                info = path.stat()
                if stat.S_ISREG(info.st_mode) and info.st_size > 4096:
                    return path
            except OSError:
                continue
    return None


def _cover_paths(assets_dir: Path, item_id: int, wide: bool):
    yield _live_cover_dest(assets_dir, item_id, wide=wide)
    if wide:
        # v1 included hand-picked covers with no provenance marker. Preserve them.
        yield live_cover_dir(assets_dir) / f"item_{int(item_id)}_wide_v1.webp"
    else:
        yield live_cover_dir(assets_dir) / f"item_{int(item_id)}_v1.webp"


def delete_item_live_cover(assets_dir: Path, item_id: int) -> bool:
    removed = False
    with _cache_lock:
        for wide in (False, True):
            for path in _cover_paths(assets_dir, item_id, wide):
                try:
                    path.unlink()
                    removed = True
                except FileNotFoundError:
                    pass
    if removed:
        invalidate_live_cover_cache(assets_dir)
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


def _enforce_dir_budget(target_dir: Path, *, max_files: int, max_bytes: int, pattern: str | tuple[str, ...] = "*.webp") -> int:
    patterns = (pattern,) if isinstance(pattern, str) else tuple(pattern)
    with _cache_lock:
        files = []
        seen_paths: set[Path] = set()
        for pat in patterns:
            for path in target_dir.glob(pat):
                if path.name.startswith(".") or path in seen_paths:
                    continue
                seen_paths.add(path)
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


def resolve_local_item_video(db: Any, item_id: int, source_id: int = 0, *, exact: bool = False,
                             allowed_keys: set[str] | None = None) -> tuple[int, Path, int] | None:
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
        if allowed_keys is not None and key not in allowed_keys:
            continue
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


def _portrait_crop_for_frame(jpg: bytes | None, *, ratio_w: int = 3, ratio_h: int = 4, observe=None) -> tuple[float, str | None]:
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
        info = inspect_portrait_bytes(jpg, video_frame=True)
        if observe is not None:
            observe(info)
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
    max_files: int | None,
    max_bytes: int,
    quality: int = 66,
    single_play: bool = False,
    timeout_sec: int = 25,
    wait_timeout: float = 1.5,
    portrait_db=None,
    expected_portrait: int | None = None,
) -> tuple[bool, int, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with portrait_storage.encoding(dest.parent) if portrait_db is not None else nullcontext():
            with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".encode-", suffix=".webp", delete=False) as f:
                tmp = Path(f.name)
            run_ffmpeg_guarded(
                [
                    *_ffmpeg,
                    "-ss",
                    f"{max(0.0, float(start_sec)):.2f}",
                    "-t",
                    f"{max(1.2, min(WIDE_PREVIEW_SECONDS if single_play else 6.0, float(duration_sec))):.2f}",
                    "-i",
                    str(video_path),
                    "-vf",
                    vf,
                    "-an",
                    "-c:v",
                    "libwebp_anim",
                    "-loop",
                    "1" if single_play else "0",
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
                if portrait_db is not None:
                    if not _playable_portrait(tmp):
                        return False, 0, "选中的片段没有可播放的动作，原头像已保留。"
                    portrait_storage.publish(portrait_db, tmp, dest, manual=True, expected=expected_portrait)
                else:
                    if max_files is None:
                        raise ValueError("missing cache policy")
                    tmp.replace(dest)
                    _enforce_dir_budget(dest.parent, max_files=max_files, max_bytes=max_bytes)
            return True, size, ""
    except portrait_storage.NoSpace:
        return False, 0, "肖像空间不足，原头像已保留。可在图片与章节查看容量。"
    except portrait_storage.Conflict:
        return False, 0, "生成期间肖像已变化。请刷新后再选。"
    except FFmpegBusyError:
        return False, 0, "busy"
    except FileNotFoundError:
        return False, 0, "服务器未安装 FFmpeg"
    except (OSError, subprocess.SubprocessError):
        return False, 0, "FFmpeg 动图编码失败"
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _encode_mp4_atomic(
    video_path: Path,
    dest: Path,
    *,
    start_sec: float,
    duration_sec: float,
    vf: str,
    max_files: int,
    max_bytes: int,
    crf: int = 25,
    timeout_sec: int = 18,
    wait_timeout: float = 1.0,
) -> tuple[bool, int, str]:
    """Encode a compact silent H.264 MP4 clip with faststart for smooth hardware-decoded playback."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".encode-", suffix=".mp4", delete=False) as f:
            tmp = Path(f.name)
        run_ffmpeg_guarded(
            [
                *_ffmpeg,
                "-ss",
                f"{max(0.0, float(start_sec)):.2f}",
                "-t",
                f"{max(1.2, min(4.5, float(duration_sec))):.2f}",
                "-i",
                str(video_path),
                "-vf",
                vf,
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                str(int(crf)),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-f",
                "mp4",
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
            return False, 0, "生成的 MP4 片段过小或超限"
        with _cache_lock:
            if dest.exists() and int(tmp.stat().st_mtime) <= int(dest.stat().st_mtime):
                stamp = int(dest.stat().st_mtime) + 1
                os.utime(tmp, (stamp, stamp))
            tmp.replace(dest)
            _enforce_dir_budget(dest.parent, max_files=max_files, max_bytes=max_bytes, pattern=("*.mp4", "*.webp"))
        return True, size, ""
    except FFmpegBusyError:
        return False, 0, "busy"
    except FileNotFoundError:
        return False, 0, "服务器未安装 FFmpeg"
    except (OSError, subprocess.SubprocessError):
        return False, 0, "FFmpeg MP4 编码失败"
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _pick_best_cover_moment(video_path: Path, duration: int, *, seed_offset: int = 0,
                            prefer_face=None) -> tuple[float, str | None]:
    """Probe a few local frames to pick a bright, sharp, head-safe moment (preferring clear faces)."""
    if duration and duration >= 60:
        probes = [
            min(duration - 8, max(20, round(duration * f, 1)))
            for f in (0.12, 0.24, 0.38, 0.54)
        ]
    elif duration and duration >= 12:
        probes = [max(2.0, round(duration * 0.25, 1)), max(4.0, round(duration * 0.55, 1))]
    else:
        probes = [0., max(.1, duration / 4)] if duration else [3., 25., 90., 210.]
    probes = list(dict.fromkeys(probes))
    if seed_offset and probes:
        off = seed_offset % len(probes)
        probes = probes[off:] + probes[:off]

    wide_ready = False
    matches = 0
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
        observed = []
        sc, crop = _portrait_crop_for_frame(jpg, observe=observed.append if prefer_face else None)
        if prefer_face and observed and prefer_face(float(ts), observed[0]):
            matches += 1
        if not wide_ready and sc > best_score:
            best_score, best_ts, best_crop = sc, float(ts), crop
        wide_ready = best_score >= 1.35
        if wide_ready and (not prefer_face or matches >= 2):
            break
    return best_ts, best_crop


def _follow_cover(video_path, ts, seconds, refs, assets):
    """One bounded decode for the whole interval, never one seek per frame."""
    length = max(1.2, min(6., float(seconds)))
    count = min(12, max(6, round(length * 2.5)))
    interval = length / count
    try:
        frames = run_ffmpeg_guarded(
            [*_ffmpeg, "-ss", f"{ts:.2f}", "-t", f"{length:.3f}", "-i", str(video_path),
             "-vf", f"fps={count}/{length:.3f}:round=up,scale=768:768:force_original_aspect_ratio=decrease:force_divisible_by=2",
             "-frames:v", str(count), "-an", "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            mode="snap", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=9,
            wait_timeout=1.5, check=True,
        ).stdout
        samples = []
        aspect = None
        for data in frames.split(b"\xff\xd9")[:-1][:count]:
            info = inspect_portrait_bytes(data + b"\xff\xd9", video_frame=True)
            if info.get("best_bgr") is not None:
                h, w = info["best_bgr"].shape[:2]
                aspect = w / h
            samples.append(cover_focus.locate(info, refs, assets))
        if aspect and len(samples) >= count - 1:
            return cover_focus.framing(samples, interval, aspect)
    except (FFmpegBusyError, OSError, ValueError, subprocess.SubprocessError, ImportError):
        pass
    return None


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
    allowed_keys: set[str] | None = None,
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
        resolved = resolve_local_item_video(db, item_id, source_id=source_id, exact=bool(source_id > 0), allowed_keys=allowed_keys)
        if not resolved:
            return {"ok": False, "reason": "cloud_skip", "error": "仅支持在线本地影片生成动态封面（网盘片源已自动跳过防风控）。"}
        sid, video_path, duration = resolved
        duration = _local_duration(video_path, duration)

        refs = cover_focus.cast_references(db, assets_dir, item_id) if not wide or both else {}
        candidates = []

        def consider(at, info):
            if cover_focus.locate(info, refs, assets_dir):
                candidates.append(at)
                return True
            return False

        if start_sec is not None:
            ts = max(0.0, float(start_sec))
            if duration > 6:
                ts = min(ts, float(duration - 4))
        else:
            ts, _ = _pick_best_cover_moment(video_path, duration, seed_offset=seed_offset,
                                             prefer_face=consider if refs else None)

        poster_ts = ts
        poster_filter = cover_focus.FULL_FRAME
        if refs:
            for at in (candidates or [ts])[:2]:
                focus = _follow_cover(video_path, at, duration_sec, refs, assets_dir)
                if focus:
                    poster_ts, poster_filter = at, focus
                    break
            else:
                # Even an uncertain shot with an initial match beats a stranger's close-up.
                if candidates:
                    poster_ts = candidates[0]

        targets = [False, True] if both else [wide]
        results: dict[str, Any] = {"ok": True, "item_id": int(item_id), "source_id": sid, "timestamp_sec": round(ts, 2)}
        for is_w in targets:
            dest = _live_cover_dest(assets_dir, item_id, wide=is_w)
            if is_w:
                vf = "fps=12,scale=768:480:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos"
            else:
                vf = poster_filter
                results["timestamp_sec"] = round(poster_ts, 2)
            ok, size, err = _encode_webp_atomic(
                video_path,
                dest,
                start_sec=min(ts, max(0., duration - WIDE_PREVIEW_SECONDS))
                if is_w and start_sec is None and duration else (ts if is_w else poster_ts),
                duration_sec=WIDE_PREVIEW_SECONDS if is_w and start_sec is None else duration_sec,
                single_play=is_w,
                vf=vf,
                max_files=LIVE_COVER_MAX_FILES,
                max_bytes=LIVE_COVER_MAX_BYTES,
                quality=71 if is_w else 66,
            )
            if not ok:
                if err == "busy":
                    return {"ok": False, "busy": True, "reason": "encoding_busy"}
                return {"ok": False, "error": err}
            invalidate_live_cover_cache(assets_dir)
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
    allowed_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Create an actor's 3:4 Living Portrait directly from a user-selected playback moment."""
    resolved = resolve_local_item_video(db, item_id, source_id=source_id, exact=bool(source_id > 0), allowed_keys=allowed_keys)
    if not resolved:
        return {"ok": False, "error": "仅支持在线本地影片设为演员动态肖像（网盘片源已自动跳过）。"}
    _sid, video_path, duration = resolved
    current = get_live_portrait_path(assets_dir, actor_id)
    expected = current.stat().st_mtime_ns if current else 0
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
        max_files=None,
        expected_portrait=expected,
        max_bytes=LIVE_PORTRAIT_MAX_BYTES,
        portrait_db=db,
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


def _story_clip_dest(assets_dir: Path, item_id: int, ms: int, revision: str = "", *, ext: str = "mp4") -> Path:
    suffix = f"_{revision}" if revision else ""
    return story_clip_dir(assets_dir) / f"sc_{int(item_id)}_{max(0, int(ms))}{suffix}_v{STORY_CLIP_VERSION}.{ext}"


def get_story_clip_path(assets_dir: Path, item_id: int, ms: int, revision: str = "") -> Path | None:
    for ext in ("mp4", "webp"):
        path = _story_clip_dest(assets_dir, item_id, ms, revision, ext=ext)
        try:
            if not path.is_symlink() and path.is_file() and path.stat().st_size > 4096:
                return path
        except OSError:
            pass
    return None


def _story_clip_range(pg: dict[str, Any]) -> tuple[int, int, int]:
    from server.media.story_art import chapter_range

    start, end = chapter_range(pg)
    try:
        quote = int(pg.get("quote_ms") or 0)
    except (ValueError, TypeError, OverflowError):
        quote = 0
    return start, end, quote if start <= quote < end else 0


def select_story_clip_positions(pages: list[dict[str, Any]], *, max_clips: int = 8) -> set[int]:
    """Choose spaced chapter positions (0-based) for auto-playing living story illustrations.

    Scales dynamically with chapter count (~half of chapters, capped by max_clips) while
    guaranteeing adjacent chapters never both auto-animate when len >= 4.
    """
    n = len(pages)
    if n <= 0 or max_clips <= 0:
        return set()
    if n <= 2:
        budget = 1
    elif n <= 4:
        budget = min(2, int(max_clips))
    elif n <= 6:
        budget = min(3, int(max_clips))
    else:
        budget = min(int(max_clips), max(3, (n + 1) // 2))
    picked: list[int] = []

    def _can_pick(i: int) -> bool:
        if i < 0 or i >= n or i in picked:
            return False
        if n >= 4 and any(abs(i - p) <= 1 for p in picked):
            return False
        return True

    def _score(i: int, *, prefer_climax: bool) -> tuple[int, int, int]:
        pg = pages[i]
        tone = str(pg.get("tone") or "").lower()
        kind = str(pg.get("kind") or "plot").lower()
        start, end, quote = _story_clip_range(pg)
        dur = max(0, end - start)
        has_quote = int(quote > 0)
        if prefer_climax:
            tier = 4 if tone == "climax" else (3 if (kind == "nsfw" or tone == "escalation") else 1)
        else:
            tier = 2 if kind == "plot" else 1
        return (tier, has_quote, min(dur, 900_000))

    # 1. Opening atmosphere anchor (chapter 0, or 1 if 0 is very brief)
    first_cand = 0
    if n >= 3:
        start, end, _ = _story_clip_range(pages[0])
        dur0 = max(0, end - start)
        if 0 < dur0 < 25_000:
            first_cand = 1
    picked.append(first_cand)

    # 2. Lock high-intensity peaks (climax / nsfw / escalation) first so adjacent quiet chapters
    #    can never steal their spacing slots.
    if len(picked) < budget and n > 2:
        peaks = [i for i in range(1, n) if _score(i, prefer_climax=True)[0] >= 3]
        peaks.sort(key=lambda i: (_score(i, prefer_climax=True), i), reverse=True)
        for i in peaks:
            if len(picked) >= budget:
                break
            if _can_pick(i):
                picked.append(i)

    # 3. Spread remaining slots evenly across narrative segments for balanced breathing pacing
    remaining = budget - len(picked)
    if remaining > 0 and n > 2:
        start_idx = first_cand + 1
        span = max(1, n - start_idx)
        for seg in range(remaining):
            lo = start_idx + (seg * span) // remaining
            hi = start_idx + ((seg + 1) * span + remaining - 1) // remaining
            seg_cands = [i for i in range(lo, min(n, max(lo + 1, hi))) if _can_pick(i)]
            if seg_cands:
                picked.append(max(seg_cands, key=lambda i: _score(i, prefer_climax=True)))

        while len(picked) < budget:
            rest = [i for i in range(1, n) if _can_pick(i)]
            if not rest:
                break
            picked.append(max(rest, key=lambda i: _score(i, prefer_climax=True)))

    return set(picked[:budget])


def pick_story_clip_ms(
    pg: dict[str, Any],
    times: tuple[int, ...] | list[int],
    duration_sec: float = 0.0,
) -> int:
    """Prefer the chapter's dialogue/expression moment (quote_ms - 500ms) over a cold chapter start."""
    start, end, quote = _story_clip_range(pg)
    if quote > 0:
        candidate = max(start, quote - 500)
        limit = min(end, duration_sec * 1000) if duration_sec > 0 else end
        if candidate + STORY_CLIP_DURATION_SEC * 1000 <= limit:
            return candidate
    return max(0, int(times[0])) if times else start


def generate_story_clip(
    db: Any,
    assets_dir: Path,
    item_id: int,
    ms: int,
    *,
    duration_sec: float = STORY_CLIP_DURATION_SEC,
    allowed_keys: set[str] | None = None,
    source_id: int = 0,
    expected_revision: str = "",
) -> dict[str, Any]:
    """Generate a compact, bounded 16:9 animated WebP clip for a Visual Novel hero frame (local files only)."""
    from server.domains.local_samples import local_revision

    safe_ms = max(0, int(ms))
    if db is None and allowed_keys is None and not source_id and not expected_revision:
        # Offline utility lookup only. Every request through the API has a database.
        existing = get_story_clip_path(assets_dir, item_id, safe_ms)
        if existing is not None:
            return {"ok": True, "path": str(existing), "size_bytes": existing.stat().st_size, "cached": True}
        return {"ok": False, "reason": "unavailable"}

    resolved = resolve_local_item_video(db, item_id, source_id, exact=True, allowed_keys=allowed_keys)
    if not resolved:
        return {"ok": False, "reason": "cloud_skip", "error": "仅本地在线影片支持小说动图插画（网盘片源已自动跳过）。"}
    sid, video_path, duration = resolved
    changed = {"ok": False, "reason": "changed", "error": "片源已变化，请刷新后重新打开这一章。"}
    try:
        revision = local_revision(sid, video_path)
    except OSError:
        return changed
    if (expected_revision and revision != expected_revision) or (duration and safe_ms >= duration * 1000):
        return changed
    existing = get_story_clip_path(assets_dir, item_id, safe_ms, revision)
    if existing is not None:
        return {"ok": True, "path": str(existing), "size_bytes": existing.stat().st_size, "cached": True}

    if is_heavy_ffmpeg_busy():
        return {"ok": False, "reason": "busy", "error": "busy"}

    key = f"story_clip:{int(item_id)}:{safe_ms}:{revision}"
    with _inflight_lock:
        if key in _inflight_keys:
            return {"ok": False, "reason": "busy", "error": "busy"}
        _inflight_keys.add(key)

    try:
        existing = get_story_clip_path(assets_dir, item_id, safe_ms, revision)
        if existing is not None:
            return {"ok": True, "path": str(existing), "size_bytes": existing.stat().st_size, "cached": True}
        start_sec = float(safe_ms) / 1000.0
        clip_len = max(1.5, min(3.2, float(duration_sec)))
        if duration > 5:
            start_sec = min(start_sec, max(0.0, float(duration) - clip_len - 0.5))
        dest = _story_clip_dest(assets_dir, item_id, safe_ms, revision, ext="mp4")
        ok, size, err = _encode_mp4_atomic(
            video_path,
            dest,
            start_sec=start_sec,
            duration_sec=clip_len,
            vf="scale='min(720,iw)':-2:flags=lanczos,fps=16",
            max_files=STORY_CLIP_MAX_FILES,
            max_bytes=STORY_CLIP_MAX_BYTES,
            crf=25,
            timeout_sec=18,
            wait_timeout=1.0,
        )
        if not ok and err != "busy":
            # Graceful fallback to compact animated WebP if libx264 is unavailable on host
            dest = _story_clip_dest(assets_dir, item_id, safe_ms, revision, ext="webp")
            ok, size, err = _encode_webp_atomic(
                video_path,
                dest,
                start_sec=start_sec,
                duration_sec=clip_len,
                vf="scale=512:-2:flags=lanczos,fps=10",
                max_files=STORY_CLIP_MAX_FILES,
                max_bytes=STORY_CLIP_MAX_BYTES,
                quality=62,
                timeout_sec=18,
                wait_timeout=1.0,
            )
        if not ok:
            return {"ok": False, "reason": "busy" if err == "busy" else "encode_error", "error": err}
        if local_revision(sid, video_path) != revision:
            return changed
        return {
            "ok": True,
            "path": str(dest),
            "size_bytes": size,
            "cached": False,
            "media_type": "video/mp4" if dest.suffix.lower() == ".mp4" else "image/webp",
        }
    except OSError:
        return changed
    finally:
        with _inflight_lock:
            _inflight_keys.discard(key)


def prewarm_local_live_covers(
    db: Any,
    assets_dir: Path,
    *,
    limit: int = 6,
    include_wide_top: int = 3,
    stop_event: threading.Event | None = None,
    cooldown_sec: float = 3.0,
    pause_event: threading.Event | None = None,
    yielding=None,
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
        if (stop_event and stop_event.is_set()) or (pause_event and pause_event.is_set()):
            break
        if is_heavy_ffmpeg_busy() or (yielding is not None and yielding()):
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
