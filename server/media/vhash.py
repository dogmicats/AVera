"""Local Perceptual Video Fingerprinting (vHash) & 3-Mode Anti-Reencode Deduplication Engine (Knife 2).

Solves chaotic UGC / Twitter 网黄 / 国产自拍 / OnlyFans / 3D deduplication where filenames AND video
encodings are completely altered across uploaders:
  - Mode 1 (`exact_reencode`): Multi-point 64-bit border-trimmed perceptual dHash across 8 proportional frames
    (skipping opening 15% intros). Immune to re-encoding, container/codec swaps, bitrate/resolution scaling,
    and small corner watermarks.
  - Mode 2 (`intro_shifted`): Sliding-window keyframe sequence alignment detecting 3s-45s prepended
    gambling/ad intros or trimmed endings.
  - Mode 3 (`subclip_in_compilation`): Subsequence alignment detecting when a standalone clip is embedded
    inside a longer compilation video (reporting exact `offset_sec`).

HARD GUARDRAILS:
  - STRICTLY local physical drives ONLY (`is_cloud_mount=False` and `is_strm=False`). Zero cloud reads!
  - Medium-confidence, intro-shifted, and subclip-in-compilation matches ALWAYS go to side-by-side review
    (`duplicate_candidates`) — NEVER silently delete files!
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from itertools import combinations
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple

from PIL import Image

from server.db.canonical_merge import migrate_user_canonical_key
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creators import detect_watermark_penalty
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.fingerprint import extract_skip_intro_previews, probe_video_meta

_PROPORTIONAL_POINTS: tuple[float, ...] = (0.18, 0.28, 0.38, 0.48, 0.58, 0.68, 0.78, 0.88)
_DEFAULT_DEDUP_CTYPES: tuple[str, ...] = ("cn_selfie", "cn", "cn_studio", "clip", "comic_3d", "anime", "western")


def compute_frame_dhash(img: Image.Image) -> int:
    """Compute a 64-bit border-trimmed perceptual dHash (9x8 grayscale horizontal gradient).

    Trimming the outer 6% margin makes the hash strongly resilient to corner watermarks & minor cropping.
    """
    w, h = img.size
    if w >= 32 and h >= 32:
        mx = max(1, int(w * 0.06))
        my = max(1, int(h * 0.06))
        img = img.crop((mx, my, w - mx, h - my))
    gray = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    px = gray.tobytes()
    bits = 0
    bit_idx = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            if px[base + col] > px[base + col + 1]:
                bits |= 1 << bit_idx
            bit_idx += 1
    return bits


def hamming_distance_64(a: int, b: int) -> int:
    return (int(a) ^ int(b)).bit_count()


def _is_trivial_hash(h: int) -> bool:
    """Reject solid black/white/flat frames (0 or 64 ones, or < 4 transitions) so flat scenes never false-match."""
    pc = int(h).bit_count()
    return pc <= 3 or pc >= 61


def _grab_frame_image(ffmpeg: str, video_path: Path, seek_sec: float, timeout: float = 6.0) -> Image.Image | None:
    try:
        from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

        proc = run_ffmpeg_guarded(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-ss",
                f"{max(0.0, seek_sec):.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                # The shared guard limits input decoding. Bound the separate
                # filter and PNG worker pools for background fingerprinting too.
                "-filter_threads", "1",
                "-threads:v", "1",
                "-vf",
                "scale=160:-2",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "pipe:1",
            ],
            mode="snap",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            wait_timeout=3.0,
            check=False,
        )
        if proc.returncode == 0 and len(proc.stdout) > 64:
            with Image.open(io.BytesIO(proc.stdout)) as im:
                return im.convert("RGB")
    except (FFmpegBusyError, Exception):
        return None
    return None


def compute_video_vhash(
    video_path: Path,
    *,
    preview_dir: Path | None = None,
    key_prefix: str = "",
) -> dict[str, Any]:
    """Compute proportional 8-point vHash + sliding-window keyframe sequence + metadata for a local video."""
    ffmpeg = shutil.which("ffmpeg")
    src = Path(video_path)
    if not ffmpeg or not src.is_file():
        return {"ok": False, "reason": "ffmpeg_or_file_unavailable"}

    meta = probe_video_meta(src, timeout=5.0)
    dur = int(meta.get("duration_sec") or 0)
    if dur <= 0:
        return {"ok": False, "reason": "invalid_duration"}

    # 1. Proportional 8-point dHash (skips opening 15% intros!)
    prop_hashes: list[str] = []
    for frac in _PROPORTIONAL_POINTS:
        t = min(max(0.0, dur * frac), max(0.0, dur - 0.2))
        im = _grab_frame_image(ffmpeg, src, t)
        if im is not None:
            prop_hashes.append(f"{compute_frame_dhash(im):016x}")
        else:
            prop_hashes.append("0" * 16)
    vhash_hex = "".join(prop_hashes)

    # 2. Regular time-stepped keyframe sequence for intro-shift & subclip-in-compilation matching
    # Adaptive step: 1s for very short clips (<30s), 3s for <3m, 10s for longer videos (capped at 48 points)
    if dur <= 30:
        step = max(1, dur // 12 or 1)
    elif dur <= 180:
        step = 3
    else:
        step = max(10, dur // 48)

    kf_seq: list[list[Any]] = []
    t_cur = 0
    while t_cur < dur and len(kf_seq) < 48:
        im = _grab_frame_image(ffmpeg, src, float(t_cur))
        if im is not None:
            h = compute_frame_dhash(im)
            kf_seq.append([int(t_cur), f"{h:016x}"])
        t_cur += step

    # 3. Optional 4 skip-intro WebP previews for side-by-side comparison UI
    previews: list[str] = []
    if preview_dir is not None:
        previews = extract_skip_intro_previews(
            src,
            preview_dir,
            key_prefix=key_prefix or src.stem[:16],
            duration_sec=dur,
            count=4,
        )

    return {
        "ok": True,
        "duration_sec": dur,
        "width": int(meta.get("width") or 0),
        "height": int(meta.get("height") or 0),
        "fps": float(meta.get("fps") or 0.0),
        "bitrate_kbps": int(meta.get("bitrate_kbps") or 0),
        "codec": str(meta.get("codec") or ""),
        "vhash_hex": vhash_hex,
        "keyframe_seq": kf_seq,
        "preview_frames": previews,
        "watermark_penalty": detect_watermark_penalty(src.name),
    }


def _parse_vhash_blocks(vhash_hex: str) -> list[int]:
    s = (vhash_hex or "").strip()
    if len(s) < 16 or len(s) % 16 != 0:
        return []
    out = []
    for i in range(0, len(s), 16):
        try:
            out.append(int(s[i : i + 16], 16))
        except ValueError:
            return []
    return out


def _parse_kf_seq(raw_json: str) -> list[tuple[int, int]]:
    try:
        arr = json.loads(raw_json or "[]")
    except Exception:
        return []
    out: list[tuple[int, int]] = []
    for pair in arr:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            try:
                out.append((int(pair[0]), int(str(pair[1]), 16)))
            except (TypeError, ValueError):
                continue
    return out


def _sliding_window_match(
    short_seq: list[tuple[int, int]],
    long_seq: list[tuple[int, int]],
    *,
    max_avg_hamming: float = 11.5,
    min_aligned_frames: int = 4,
    valid_short: list[tuple[int, int]] | None = None,
) -> tuple[float, float, int] | None:
    """Find best alignment of `short_seq` inside `long_seq`.

    Returns `(best_avg_hamming, offset_sec_in_long, matched_non_trivial_count)` or None.
    """
    if len(short_seq) < min_aligned_frames or len(long_seq) < min_aligned_frames:
        return None
    # Filter trivial solid frames out of query points
    if valid_short is None:
        valid_short = [(t, h) for t, h in short_seq if not _is_trivial_hash(h)]
    if len(valid_short) < min_aligned_frames:
        return None

    # Candidate lags: align first few valid short frames against each frame in long_seq
    cand_offsets: set[int] = set()
    for s_t, _s_h in valid_short[: min(4, len(valid_short))]:
        for l_t, _l_h in long_seq:
            cand_offsets.add(int(l_t - s_t))

    long_map = {t: h for t, h in long_seq}
    long_times = [t for t, _ in long_seq]
    tol = 2 if (len(long_times) >= 2 and (long_times[1] - long_times[0]) <= 3) else 6

    best: tuple[float, float, int] | None = None
    for off in cand_offsets:
        dists: list[int] = []
        for s_t, s_h in valid_short:
            target_t = s_t + off
            # Find nearest timestamp in long_seq within tolerance
            if target_t in long_map:
                l_h = long_map[target_t]
            else:
                nearest_t = min(long_times, key=lambda lt: abs(lt - target_t))
                if abs(nearest_t - target_t) > tol:
                    continue
                l_h = long_map[nearest_t]
            if _is_trivial_hash(l_h):
                continue
            dists.append(hamming_distance_64(s_h, l_h))
        if len(dists) < min_aligned_frames:
            continue
        # Require at least 60% of valid short frames to have an aligned match
        if len(dists) < max(min_aligned_frames, int(len(valid_short) * 0.60)):
            continue
        avg_h = sum(dists) / float(len(dists))
        if avg_h <= max_avg_hamming:
            if best is None or avg_h < best[0]:
                best = (avg_h, float(off), len(dists))
    return best


class _DecodedFingerprint(NamedTuple):
    source_id: int
    item_id: int
    duration_sec: int
    blocks: list[int]
    non_trivial_blocks: dict[int, int]
    kf_seq: list[tuple[int, int]]
    non_trivial_kf: list[tuple[int, int]]
    raw: dict[str, Any]


def _decode_fingerprint(fp: dict[str, Any]) -> _DecodedFingerprint:
    blocks = _parse_vhash_blocks(str(fp.get("vhash_hex") or ""))
    seq = _parse_kf_seq(str(fp.get("keyframe_seq_json") or "[]"))
    return _DecodedFingerprint(
        int(fp.get("source_id") or 0), int(fp.get("item_id") or 0), int(fp.get("duration_sec") or 0),
        blocks, {i: h for i, h in enumerate(blocks) if not _is_trivial_hash(h)},
        seq, [(t, h) for t, h in seq if not _is_trivial_hash(h)], fp,
    )


def _candidate_pairs(fps: list[_DecodedFingerprint]) -> Iterator[tuple[int, int]]:
    if len(fps) <= 250:
        yield from combinations(range(len(fps)), 2)
        return

    # Duration order bounds exact matches. Keep only one source's candidate set at a time.
    order = sorted((fp.duration_sec, i) for i, fp in enumerate(fps) if fp.duration_sec > 0)
    bands: dict[tuple[int, int], list[tuple[int, int]]] = {}
    left = 0
    for pos, (dur, i) in enumerate(order):
        fp = fps[i]
        candidates = set()
        if len(fp.non_trivial_blocks) >= 4:
            while left < pos:
                start = order[left][0]
                if dur <= start + max(3, int(start * 0.06 / 0.94)) + 1:
                    break
                left += 1
            for jpos in range(left, pos):
                j = order[jpos][1]
                if len(fps[j].blocks) == len(fp.blocks) and len(fps[j].non_trivial_blocks) >= 4:
                    candidates.add(j)
        if fp.non_trivial_kf:
            # Six disjoint bands plus a whole-frame key for common partial bands.
            for h in {h for _, h in fp.non_trivial_kf}:
                keys = [(shift, (h >> shift) & 0x7ff) for shift in range(0, 64, 11)]
                keys.append((-1, h))
                for key in keys:
                    bucket = bands.setdefault(key, [])
                    if len(bucket) >= 64:
                        continue
                    # A matching alignment averaging <=11.5 must contain a pair
                    # at distance <=11. Discard unrelated partial-band collisions.
                    for j, other in bucket:
                        if j != i and (other ^ h).bit_count() <= 11:
                            candidates.add(j)
                    bucket.append((i, h))
        for j in sorted(candidates):
            yield (j, i) if j < i else (i, j)


def compare_video_fingerprints(fp_a: dict[str, Any], fp_b: dict[str, Any]) -> dict[str, Any] | None:
    """Compare two local video fingerprints across all 3 dedup modes.

    Returns match dict `{match_kind, confidence, hamming_avg, offset_sec}` or None.
    """
    return _compare_decoded_fingerprints(_decode_fingerprint(fp_a), _decode_fingerprint(fp_b))


def _compare_decoded_fingerprints(a: _DecodedFingerprint, b: _DecodedFingerprint) -> dict[str, Any] | None:
    dur_a, dur_b = a.duration_sec, b.duration_sec
    if dur_a <= 0 or dur_b <= 0:
        return None
    blocks_a, blocks_b = a.blocks, b.blocks

    # Mode 1: Exact re-encode / resize / watermark (same duration within max(3s, 6%))
    dur_diff = abs(dur_a - dur_b)
    max_dur = max(dur_a, dur_b)
    min_dur = min(dur_a, dur_b)
    if blocks_a and len(blocks_a) == len(blocks_b) and dur_diff <= max(3, int(max_dur * 0.06)):
        valid_dists = [
            hamming_distance_64(ha, b.non_trivial_blocks[i])
            for i, ha in a.non_trivial_blocks.items() if i in b.non_trivial_blocks
        ]
        if len(valid_dists) >= 4:
            avg_h = sum(valid_dists) / float(len(valid_dists))
            if avg_h <= 12.0:
                conf = round(max(0.0, min(100.0, 100.0 * (1.0 - avg_h / 64.0))), 1)
                return {
                    "match_kind": "exact_reencode",
                    "confidence": conf,
                    "hamming_avg": round(avg_h, 2),
                    "offset_sec": 0.0,
                    "frames_compared": len(valid_dists),
                }

    # Mode 2 & 3: Sliding-window keyframe alignment (intro shift OR subclip inside compilation)
    swapped = dur_a > dur_b
    short, long = (b, a) if swapped else (a, b)
    win = _sliding_window_match(short.kf_seq, long.kf_seq, valid_short=short.non_trivial_kf)
    if win is None:
        return None
    avg_h, off_sec, matched_n = win
    conf = round(max(0.0, min(99.0, 100.0 * (1.0 - avg_h / 64.0))), 1)

    # Distinguish `subclip_in_compilation` (long >= short * 1.4) vs `intro_shifted` (similar duration + offset)
    if max_dur >= min_dur * 1.4 and min_dur >= 4:
        return {
            "match_kind": "subclip_in_compilation",
            "confidence": conf,
            "hamming_avg": round(avg_h, 2),
            "offset_sec": round(max(0.0, off_sec), 1),
            "compilation_side": "a" if swapped else "b",
            "frames_compared": matched_n,
        }
    return {
        "match_kind": "intro_shifted",
        "confidence": conf,
        "hamming_avg": round(avg_h, 2),
        "offset_sec": round(off_sec, 1),
        "frames_compared": matched_n,
    }


def score_selfie_quality(fp: dict[str, Any], file_size: int = 0) -> tuple[float, str]:
    """CN/Selfie/UGC quality ladder: Resolution x Bitrate x FPS x Completeness - Watermark Penalty."""
    w = int(fp.get("width") or 0)
    h = int(fp.get("height") or 0)
    br = int(fp.get("bitrate_kbps") or 0)
    fps = float(fp.get("fps") or 0.0)
    dur = int(fp.get("duration_sec") or 0)
    wm_pen = int(fp.get("watermark_penalty") or 0)

    pixels = w * h
    score = 0.0
    # Resolution tier
    if pixels >= 3840 * 2000:
        score += 450.0
        res_lbl = "4K"
    elif pixels >= 1900 * 1000 or max(w, h) >= 1900:
        score += 320.0
        res_lbl = "1080p"
    elif pixels >= 1200 * 680 or max(w, h) >= 1200:
        score += 200.0
        res_lbl = "720p"
    elif pixels > 0:
        score += 90.0
        res_lbl = f"{min(w, h)}p"
    else:
        res_lbl = "未知分辨率"

    # Bitrate (capped to avoid absurd uncompressed bias)
    score += min(200.0, br / 30.0)
    # High framerate bonus (60fps)
    if fps >= 50:
        score += 45.0
    # Longer uncut duration slight bonus
    score += min(40.0, dur / 60.0)
    # File size tie-breaker
    score += min(25.0, (file_size / float(1024 * 1024)) * 0.05)
    # Watermark / gambling re-upload penalty
    if wm_pen > 0:
        score -= 220.0

    parts = [res_lbl]
    if br > 0:
        parts.append(f"{br}kbps")
    if fps >= 45:
        parts.append(f"{int(round(fps))}fps")
    if wm_pen > 0:
        parts.append("疑似含水印/广告")
    return round(score, 1), " · ".join(parts)


class PerceptualDedupService:
    """Indexes local non-cloud videos with perceptual vHash and manages side-by-side duplicate review."""

    def __init__(self, db: DatabaseManager, assets_dir: Path, quality_mgr: Any = None) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.quality_mgr = quality_mgr
        self.image_url_fn: Callable[[str], str] | None = None

    def _pub_url(self, raw: str) -> str:
        s = str(raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def index_single_item(self, canonical_key: str) -> dict[str, Any]:
        """Compute perceptual vHash for one newly ingested LOCAL non-cloud non-JAV item (zero cloud reads)."""
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, content_type FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
            if not row:
                return {"ok": False, "skipped": True, "reason": "not_found"}
            ct = str(row["content_type"] or "jav").lower()
            if ct not in _DEFAULT_DEDUP_CTYPES:
                return {"ok": True, "skipped": True, "reason": "content_type_not_dedup"}
            iid = int(row["id"])
            srcs = [
                dict(r)
                for r in cconn.execute(
                    "SELECT id AS source_id, library_key, file_path, oshash, is_strm, file_size "
                    "FROM catalog_sources WHERE item_id = ? AND is_online = 1 AND provider = 'local'",
                    (iid,),
                ).fetchall()
            ]
            existing = {
                int(r["source_id"])
                for r in cconn.execute("SELECT source_id FROM video_fingerprints WHERE item_id = ?", (iid,)).fetchall()
            }

        indexed = 0
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)
        preview_dir = self.assets_dir / "vhash_previews"
        for r in srcs:
            sid = int(r["source_id"])
            if sid in existing or int(r["is_strm"] or 0) == 1:
                continue
            lk = str(r["library_key"] or "")
            if lk in cloud_keys or is_path_on_cloud_mount(r["file_path"], cloud_roots):
                continue
            fp_path = Path(str(r["file_path"] or ""))
            if not fp_path.is_file():
                continue
            vres = compute_video_vhash(fp_path, preview_dir=preview_dir, key_prefix=f"src_{sid}")
            if not vres.get("ok"):
                continue
            now = utc_now_iso()
            with self.db.catalog_db() as cconn:
                cconn.execute(
                    "INSERT INTO video_fingerprints("
                    "source_id, item_id, library_key, oshash, duration_sec, width, height, fps, bitrate_kbps, "
                    "codec, vhash_hex, keyframe_seq_json, preview_frames_json, watermark_penalty, computed_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(source_id) DO UPDATE SET "
                    "oshash=excluded.oshash, duration_sec=excluded.duration_sec, width=excluded.width, "
                    "height=excluded.height, fps=excluded.fps, bitrate_kbps=excluded.bitrate_kbps, "
                    "codec=excluded.codec, vhash_hex=excluded.vhash_hex, keyframe_seq_json=excluded.keyframe_seq_json, "
                    "preview_frames_json=excluded.preview_frames_json, watermark_penalty=excluded.watermark_penalty, "
                    "computed_at=excluded.computed_at",
                    (
                        sid, iid, lk, str(r["oshash"] or ""),
                        int(vres["duration_sec"]), int(vres["width"]), int(vres["height"]),
                        float(vres["fps"]), int(vres["bitrate_kbps"]), str(vres["codec"]),
                        str(vres["vhash_hex"]), json.dumps(vres["keyframes"], ensure_ascii=False),
                        json.dumps(vres["preview_frames"], ensure_ascii=False),
                        detect_watermark_penalty(fp_path.stem), now,
                    ),
                )
            indexed += 1
        return {"ok": True, "indexed": indexed}

    def index_local_fingerprints(
        self,
        *,
        content_types: list[str] | None = None,
        creator_id: int | None = None,
        limit: int = 100,
        force: bool = False,
    ) -> dict[str, Any]:
        """Compute & persist perceptual vHash for unindexed LOCAL non-cloud sources (NEVER touches cloud/strm!)."""
        ct_list = [c.strip().lower() for c in (content_types or list(_DEFAULT_DEDUP_CTYPES)) if c.strip()]
        lim = max(1, min(500, int(limit or 100)))
        preview_dir = self.assets_dir / "vhash_previews"

        with self.db.catalog_db() as cconn:
            allowed_item_ids: set[int] | None = None
            if creator_id is not None and int(creator_id) > 0:
                allowed_item_ids = {
                    int(r["item_id"])
                    for r in cconn.execute(
                        "SELECT item_id FROM item_actors WHERE actor_id = ?", (int(creator_id),)
                    ).fetchall()
                }
                if not allowed_item_ids:
                    return {"ok": True, "indexed": 0, "skipped_cloud": 0, "skipped_existing": 0, "failed": 0}

            existing_fps = {
                int(r["source_id"]): str(r["oshash"] or "")
                for r in cconn.execute("SELECT source_id, oshash FROM video_fingerprints").fetchall()
            }
            ph = ",".join("?" * len(ct_list))
            rows = [
                dict(r)
                for r in cconn.execute(
                    f"SELECT cs.id AS source_id, cs.item_id, cs.library_key, cs.file_path, cs.oshash, "
                    f"cs.is_strm, cs.file_size, ci.content_type "
                    f"FROM catalog_sources cs JOIN catalog_items ci ON ci.id = cs.item_id "
                    f"WHERE cs.is_online = 1 AND cs.provider = 'local' AND LOWER(COALESCE(ci.content_type,'')) IN ({ph}) "
                    f"ORDER BY cs.id DESC",
                    tuple(ct_list),
                ).fetchall()
            ]

        indexed = 0
        skipped_cloud = 0
        skipped_existing = 0
        failed = 0
        cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)

        for r in rows:
            if indexed >= lim:
                break
            sid = int(r["source_id"])
            iid = int(r["item_id"])
            if allowed_item_ids is not None and iid not in allowed_item_ids:
                continue
            if int(r["is_strm"] or 0) == 1:
                skipped_cloud += 1
                continue
            lk = str(r["library_key"] or "")
            if lk in cloud_keys or is_path_on_cloud_mount(r["file_path"], cloud_roots):
                skipped_cloud += 1
                continue
            if not force and sid in existing_fps:
                skipped_existing += 1
                continue
            fp_path = Path(str(r["file_path"] or ""))
            if not fp_path.is_file():
                failed += 1
                continue

            vres = compute_video_vhash(fp_path, preview_dir=preview_dir, key_prefix=f"src_{sid}")
            if not vres.get("ok"):
                failed += 1
                continue

            now = utc_now_iso()
            with self.db.catalog_db() as cconn:
                cconn.execute(
                    "INSERT INTO video_fingerprints("
                    "source_id, item_id, library_key, oshash, duration_sec, width, height, fps, bitrate_kbps, "
                    "codec, vhash_hex, keyframe_seq_json, preview_frames_json, watermark_penalty, computed_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(source_id) DO UPDATE SET "
                    "oshash=excluded.oshash, duration_sec=excluded.duration_sec, width=excluded.width, "
                    "height=excluded.height, fps=excluded.fps, bitrate_kbps=excluded.bitrate_kbps, "
                    "codec=excluded.codec, vhash_hex=excluded.vhash_hex, keyframe_seq_json=excluded.keyframe_seq_json, "
                    "preview_frames_json=excluded.preview_frames_json, watermark_penalty=excluded.watermark_penalty, "
                    "computed_at=excluded.computed_at",
                    (
                        sid,
                        iid,
                        lk,
                        str(r["oshash"] or ""),
                        int(vres["duration_sec"]),
                        int(vres["width"]),
                        int(vres["height"]),
                        float(vres["fps"]),
                        int(vres["bitrate_kbps"]),
                        str(vres["codec"]),
                        str(vres["vhash_hex"]),
                        json.dumps(vres["keyframe_seq"]),
                        json.dumps(vres["preview_frames"], ensure_ascii=False),
                        int(vres["watermark_penalty"]),
                        now,
                    ),
                )
                # Also backfill poster_path / runtime_sec on item if missing
                if vres["preview_frames"]:
                    cconn.execute(
                        "UPDATE catalog_items SET "
                        "poster_path = CASE WHEN poster_path = '' THEN ? ELSE poster_path END, "
                        "runtime_sec = CASE WHEN runtime_sec = 0 THEN ? ELSE runtime_sec END, "
                        "updated_at = ? WHERE id = ?",
                        (vres["preview_frames"][0], int(vres["duration_sec"]), now, iid),
                    )
            indexed += 1

        return {
            "ok": True,
            "indexed": indexed,
            "skipped_cloud": skipped_cloud,
            "skipped_existing": skipped_existing,
            "failed": failed,
        }

    def scan_duplicates(
        self,
        *,
        content_types: list[str] | None = None,
        creator_id: int | None = None,
    ) -> dict[str, Any]:
        """Compare indexed local fingerprints and populate `duplicate_candidates` (respecting dismissed pairs)."""
        ct_list = [c.strip().lower() for c in (content_types or list(_DEFAULT_DEDUP_CTYPES)) if c.strip()]
        now = utc_now_iso()

        with self.db.catalog_db() as cconn:
            allowed_item_ids: set[int] | None = None
            if creator_id is not None and int(creator_id) > 0:
                allowed_item_ids = {
                    int(r["item_id"])
                    for r in cconn.execute(
                        "SELECT item_id FROM item_actors WHERE actor_id = ?", (int(creator_id),)
                    ).fetchall()
                }
                if not allowed_item_ids:
                    return {"ok": True, "compared_sources": 0, "new_candidates": 0, "open_candidates": 0}

            ph = ",".join("?" * len(ct_list))
            fps = [
                dict(r)
                for r in cconn.execute(
                    f"SELECT vf.*, cs.file_path, cs.file_size, ci.canonical_key, ci.title, ci.content_type "
                    f"FROM video_fingerprints vf "
                    f"JOIN catalog_sources cs ON cs.id = vf.source_id "
                    f"JOIN catalog_items ci ON ci.id = vf.item_id "
                    f"WHERE cs.is_online = 1 AND LOWER(COALESCE(ci.content_type,'')) IN ({ph}) "
                    f"ORDER BY vf.source_id ASC",
                    tuple(ct_list),
                ).fetchall()
                if allowed_item_ids is None or int(r["item_id"]) in allowed_item_ids
            ]

            existing_status: dict[tuple[int, int], str] = {
                (int(r["source_a_id"]), int(r["source_b_id"])): str(r["status"])
                for r in cconn.execute("SELECT source_a_id, source_b_id, status FROM duplicate_candidates").fetchall()
            }

        decoded = [_decode_fingerprint(fp) for fp in fps]
        new_found = 0
        pending = []

        def flush() -> None:
            nonlocal new_found
            with self.db.catalog_db() as cconn:
                for params in pending:
                    cursor = cconn.execute(
                        "INSERT INTO duplicate_candidates("
                        "source_a_id, source_b_id, item_a_id, item_b_id, match_kind, confidence, hamming_avg, "
                        "offset_sec, recommended_keep, status, detail_json, created_at, updated_at"
                        ") SELECT ?,?,?,?,?,?,?,?,?,'open',?,?,? "
                        "WHERE EXISTS (SELECT 1 FROM catalog_sources WHERE id=? AND item_id=? AND is_online=1) "
                        "AND EXISTS (SELECT 1 FROM catalog_sources WHERE id=? AND item_id=? AND is_online=1) "
                        "ON CONFLICT(source_a_id, source_b_id) DO UPDATE SET "
                        "match_kind=excluded.match_kind, confidence=excluded.confidence, hamming_avg=excluded.hamming_avg, "
                        "offset_sec=excluded.offset_sec, recommended_keep=excluded.recommended_keep, "
                        "detail_json=excluded.detail_json, updated_at=excluded.updated_at WHERE duplicate_candidates.status='open'",
                        params,
                    )
                    if cursor.rowcount and params[:2] not in existing_status:
                        new_found += 1
            pending.clear()

        for i, j in _candidate_pairs(decoded):
            a, b = decoded[i], decoded[j]
            pair = (a.source_id, b.source_id)
            if a.item_id == b.item_id or existing_status.get(pair) in ("dismissed", "merged"):
                continue
            m = _compare_decoded_fingerprints(a, b)
            if not m:
                continue
            qa, qa_lbl = score_selfie_quality(a.raw, int(a.raw.get("file_size") or 0))
            qb, qb_lbl = score_selfie_quality(b.raw, int(b.raw.get("file_size") or 0))
            detail = {
                "quality_a": qa, "quality_a_label": qa_lbl,
                "quality_b": qb, "quality_b_label": qb_lbl,
                "frames_compared": m.get("frames_compared", 0),
                "compilation_side": m.get("compilation_side", ""),
            }
            pending.append((
                *pair, a.item_id, b.item_id, m["match_kind"], m["confidence"], m["hamming_avg"],
                m["offset_sec"], "a" if qa >= qb else "b", json.dumps(detail, ensure_ascii=False), now, now,
                a.source_id, a.item_id, b.source_id, b.item_id,
            ))
            if len(pending) == 200:
                flush()
        if pending:
            flush()

        with self.db.catalog_db() as cconn:
            open_cnt = int(
                cconn.execute("SELECT COUNT(*) FROM duplicate_candidates WHERE status = 'open'").fetchone()[0]
            )

        return {
            "ok": True,
            "compared_sources": len(decoded),
            "new_candidates": new_found,
            "open_candidates": open_cnt,
        }

    def list_candidates(self, *, status: str = "open", limit: int = 50) -> list[dict[str, Any]]:
        with self.db.catalog_db() as cconn:
            if status == "all":
                rows = cconn.execute(
                    "SELECT * FROM duplicate_candidates ORDER BY confidence DESC, id DESC LIMIT ?",
                    (max(1, min(200, int(limit or 50))),),
                ).fetchall()
            else:
                rows = cconn.execute(
                    "SELECT * FROM duplicate_candidates WHERE status = ? ORDER BY confidence DESC, id DESC LIMIT ?",
                    (status, max(1, min(200, int(limit or 50)))),
                ).fetchall()

            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                detail = json.loads(d.pop("detail_json", "{}") or "{}")

                def _load_side(sid: int, iid: int) -> dict[str, Any]:
                    srow = cconn.execute(
                        "SELECT cs.id, cs.file_path, cs.file_size, cs.library_key, "
                        "ci.canonical_key, ci.title, ci.content_type, ci.actors_json, "
                        "vf.duration_sec, vf.width, vf.height, vf.fps, vf.bitrate_kbps, vf.codec, "
                        "vf.preview_frames_json, vf.watermark_penalty "
                        "FROM catalog_sources cs "
                        "JOIN catalog_items ci ON ci.id = cs.item_id "
                        "LEFT JOIN video_fingerprints vf ON vf.source_id = cs.id "
                        "WHERE cs.id = ?",
                        (sid,),
                    ).fetchone()
                    if not srow:
                        return {"source_id": sid, "item_id": iid, "missing": True}
                    prevs = [self._pub_url(u) for u in json.loads(srow["preview_frames_json"] or "[]") if u]
                    dur_s = int(srow["duration_sec"] or 0)
                    n_prev = len(prevs)
                    if dur_s <= 0 or n_prev == 0:
                        prev_ts: list[int] = []
                    elif dur_s <= 2 or n_prev == 1:
                        prev_ts = [int(round(dur_s * 0.2))]
                    else:
                        prev_ts = [int(round(dur_s * (0.18 + 0.67 * idx / max(1, n_prev - 1)))) for idx in range(n_prev)]
                    return {
                        "source_id": int(srow["id"]),
                        "item_id": iid,
                        "canonical_key": str(srow["canonical_key"]),
                        "title": str(srow["title"]),
                        "content_type": str(srow["content_type"] or ""),
                        "creators": json.loads(srow["actors_json"] or "[]"),
                        "library_key": str(srow["library_key"] or ""),
                        "file_name": Path(str(srow["file_path"] or "")).name,
                        "file_path": str(srow["file_path"] or ""),
                        "file_size": int(srow["file_size"] or 0),
                        "duration_sec": dur_s,
                        "width": int(srow["width"] or 0),
                        "height": int(srow["height"] or 0),
                        "fps": float(srow["fps"] or 0.0),
                        "bitrate_kbps": int(srow["bitrate_kbps"] or 0),
                        "codec": str(srow["codec"] or ""),
                        "watermark_penalty": int(srow["watermark_penalty"] or 0),
                        "preview_frames": prevs,
                        "preview_timestamps": prev_ts,
                    }

                side_a = _load_side(int(d["source_a_id"]), int(d["item_a_id"]))
                side_b = _load_side(int(d["source_b_id"]), int(d["item_b_id"]))
                side_a["quality_label"] = detail.get("quality_a_label", "")
                side_b["quality_label"] = detail.get("quality_b_label", "")
                dur_a = int(side_a.get("duration_sec") or 0)
                dur_b = int(side_b.get("duration_sec") or 0)
                dur_diff = abs(dur_a - dur_b) if (dur_a > 0 and dur_b > 0) else None
                mkind = str(d["match_kind"])
                off_s = float(d.get("offset_sec") or 0.0)
                frames_cmp = int(detail.get("frames_compared") or 0)
                match_labels = {
                    "exact_reencode": "重编码同片",
                    "intro_shifted": f"片头偏移 {off_s:+.0f}s",
                    "subclip_in_compilation": f"单集位于合集 {int(abs(off_s)) // 60:02d}:{int(abs(off_s)) % 60:02d}",
                }
                evidence_parts: list[str] = []
                if mkind == "exact_reencode":
                    evidence_parts.append(f"{frames_cmp or 8} 个时间点画面高度吻合")
                elif mkind == "intro_shifted":
                    evidence_parts.append(f"对齐偏移 {off_s:+.0f} 秒后连续 {frames_cmp or 4} 帧一致")
                elif mkind == "subclip_in_compilation":
                    evidence_parts.append(
                        f"短片画面出现在长合集 {int(abs(off_s)) // 60:02d}:{int(abs(off_s)) % 60:02d} 处"
                    )
                if dur_diff is not None and mkind != "subclip_in_compilation":
                    evidence_parts.append("时长完全一致" if dur_diff == 0 else f"时长相差 {dur_diff} 秒")
                keep_hint = "左版" if str(d.get("recommended_keep") or "a") == "a" else "右版"
                keep_lbl = (side_a if keep_hint == "左版" else side_b).get("quality_label") or ""
                evidence_parts.append(f"推荐保留{keep_hint}" + (f"（{keep_lbl}）" if keep_lbl else ""))
                out.append({
                    **d,
                    "match_label": match_labels.get(mkind, mkind),
                    "duration_diff_sec": dur_diff,
                    "evidence_summary": " · ".join(evidence_parts),
                    "detail": detail,
                    "side_a": side_a,
                    "side_b": side_b,
                })
        return out

    def resolve_candidate(
        self,
        cand_id: int,
        *,
        action: str,  # "merge_fold" | "dismiss"
        keep_side: str = "",  # "a" | "b" (defaults to recommended_keep)
        recycle_loser: bool = False,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Resolve a duplicate candidate: fold loser onto winner (zero data loss) or dismiss permanently."""
        act = (action or "").strip().lower()
        if act not in ("merge_fold", "dismiss"):
            raise ValueError(f"不支持的去重动作：{action}")
        now = utc_now_iso()

        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT * FROM duplicate_candidates WHERE id = ?", (cand_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"重复候选 #{cand_id} 不存在")
            if act == "dismiss":
                cconn.execute(
                    "UPDATE duplicate_candidates SET status = 'dismissed', updated_at = ? WHERE id = ?",
                    (now, cand_id),
                )
                return {"ok": True, "id": cand_id, "status": "dismissed"}

            keep = (keep_side or str(row["recommended_keep"] or "a")).strip().lower()
            if keep not in ("a", "b"):
                keep = "a"
            win_iid = int(row["item_a_id"] if keep == "a" else row["item_b_id"])
            lose_iid = int(row["item_b_id"] if keep == "a" else row["item_a_id"])
            lose_sid = int(row["source_b_id"] if keep == "a" else row["source_a_id"])

            win_row = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (win_iid,)).fetchone()
            lose_row = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (lose_iid,)).fetchone()
            win_ck = str(win_row["canonical_key"]) if win_row else ""
            lose_ck = str(lose_row["canonical_key"]) if lose_row else ""

            if win_iid != lose_iid and win_ck and lose_ck:
                migrate_user_canonical_key(self.db, lose_ck, win_ck)
                # Fold all sources & fingerprints of loser cleanly onto winner Work!
                cconn.execute("UPDATE catalog_sources SET item_id = ?, updated_at = ? WHERE item_id = ?", (win_iid, now, lose_iid))
                cconn.execute("UPDATE video_fingerprints SET item_id = ? WHERE item_id = ?", (win_iid, lose_iid))
                # Preserve creator links
                for ar in cconn.execute("SELECT actor_id FROM item_actors WHERE item_id = ?", (lose_iid,)).fetchall():
                    cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?, ?)", (win_iid, int(ar["actor_id"])))
                cconn.execute("DELETE FROM group_members WHERE item_id = ?", (lose_iid,))
                cconn.execute("DELETE FROM item_actors WHERE item_id = ?", (lose_iid,))
                cconn.execute("DELETE FROM item_completeness WHERE item_id = ?", (lose_iid,))
                cconn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (lose_iid,))
                cconn.execute("DELETE FROM catalog_items WHERE id = ?", (lose_iid,))

            cconn.execute(
                "UPDATE duplicate_candidates SET status = 'merged', updated_at = ? WHERE id = ?",
                (now, cand_id),
            )

        recycle_result = None
        if recycle_loser and confirmed and self.quality_mgr is not None:
            recycle_result = self.quality_mgr.move_to_recycle_bin(
                lose_sid, confirmed=True, reason="perceptual_dedup"
            )

        return {
            "ok": True,
            "id": cand_id,
            "status": "merged",
            "kept_side": keep,
            "winner_canonical_key": win_ck,
            "merged_from_canonical_key": lose_ck,
            "recycle_result": recycle_result,
        }
