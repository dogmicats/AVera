"""M3.5b Playback Experience, Highlights, Preview Sprites, Temp Covers, Annotations, Comments, Stills, Covers & Streams.

Inherits real legacy algorithms from `amane-user/api/{cover,stream,play,item}.py` and
`extensions/public/{highlights,stills}/server_ext.py` while respecting AVera's cloud-mount anti-ban
guard (`is_cloud_mount`) and short-lived HMAC signed URLs (NEVER query `?token=`).
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from typing import Any, Callable

from PIL import Image, ImageFilter, ImageStat

from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.discovery import ConcurrentMemoryEdit, decode_base64_image
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media import scene_art
from server.media.streaming import CloudBlockCache
from server.domains.source_parts import order_parts, part_fields
from server.providers.base import source_filename
from server.providers.fs_probe import PathState, probe_path

PREVIEW_VERSION = 4
SCAN_VERSION = 2
COVER_KINDS = ("series", "tag", "studio", "actor", "library")
_SAFE_PHOTO_RE = re.compile(r"^[0-9a-f]{8,64}\.(?:jpg|png|webp|gif)$")


def still_url_identity(url: str) -> str:
    """Ignore only expiring AVera signature parameters when identifying a still."""
    parts = urlsplit(url)
    if not parts.netloc and parts.path.startswith(("/api/", "/img")):
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("sig", "exp")]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return url


def score_image_frame(img_path: Path) -> dict[str, float]:
    """Inherited legacy `highlights/server_ext.py` frame quality scorer (`SCAN_VERSION = 2`):
    `0.45*skin_r + 0.25*sharp + 0.20*light + 0.10*busy` on 160x90 RGB.
    """
    with Image.open(img_path) as im:
        rgb = im.convert("RGB").resize((160, 90))
        raw_bytes = rgb.tobytes()
        n = max(1, len(raw_bytes) // 3)
        skin = 0
        lum_sum = 0
        for idx in range(0, len(raw_bytes), 3):
            r, g, b = raw_bytes[idx], raw_bytes[idx + 1], raw_bytes[idx + 2]
            mx = max(r, g, b)
            mn = min(r, g, b)
            if r > 95 and g > 40 and b > 20 and (mx - mn) > 15 and r > g and r > b and abs(r - g) > 12:
                skin += 1
            lum_sum += (r * 299 + g * 587 + b * 114) // 1000
        skin_r = skin / n
        mean_lum = lum_sum / n
        light = 1.0 - min(1.0, abs(mean_lum - 120.0) / 120.0)

        gray = rgb.convert("L")
        edges = gray.filter(ImageFilter.FIND_EDGES)
        sharp = min(1.0, (ImageStat.Stat(edges).stddev[0] if edges else 0.0) / 40.0)

        hist = gray.histogram()
        total_h = sum(hist) or 1
        ent = 0.0
        for c in hist:
            if c > 0:
                p = c / total_h
                ent -= p * math.log2(p)
        busy = min(1.0, ent / 7.5)
        score = round(0.45 * skin_r + 0.25 * sharp + 0.20 * light + 0.10 * busy, 4)
        return {
            "score": score,
            "skin": round(skin_r, 4),
            "sharp": round(sharp, 4),
            "light": round(light, 4),
            "busy": round(busy, 4),
            "luma": round(mean_lum, 1),
        }


def build_wide_jpeg(img: Image.Image, *, width: int = 720) -> bytes:
    """Inherited 16:9 blurred backdrop + centered sharp foreground wide companion image."""
    tw = max(320, min(1280, int(width)))
    th = int(tw * 9 / 16)
    rgb = img.convert("RGB")
    bg = rgb.resize((tw, th), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=20))
    w, h = rgb.size
    scale = th / float(max(1, h))
    fw = max(1, int(w * scale))
    if fw > tw:
        scale = tw / float(max(1, w))
        fw = tw
        fh = max(1, int(h * scale))
    else:
        fh = th
    fg = rgb.resize((fw, fh), Image.Resampling.LANCZOS)
    bg.paste(fg, ((tw - fw) // 2, (th - fh) // 2))
    buf = io.BytesIO()
    bg.save(buf, format="JPEG", quality=82, optimize=True)
    return buf.getvalue()


def _cover_frame(img: Image.Image, width: int) -> Image.Image:
    """Center-crop cover fit to 2:3 vertical aspect `(width, int(width * 3 / 2))`."""
    tw = max(200, min(600, int(width)))
    th = int(tw * 3 / 2)
    rgb = img.convert("RGB")
    w, h = rgb.size
    target_ar = tw / float(th)
    src_ar = w / float(max(1, h))
    if src_ar > target_ar:
        new_w = max(1, int(h * target_ar))
        left = (w - new_w) // 2
        cropped = rgb.crop((left, 0, left + new_w, h))
    else:
        new_h = max(1, int(w / target_ar))
        top = (h - new_h) // 2
        cropped = rgb.crop((0, top, w, top + new_h))
    return cropped.resize((tw, th), Image.Resampling.LANCZOS)


def build_animated_gif(images: list[Image.Image], *, duration: int = 700, width: int = 320, max_frames: int = 6) -> tuple[bytes, Image.Image]:
    """Inherited animated GIF cover builder (crossfade + Ken Burns 2-frame fallback + 96-color adaptive palette)."""
    frames = [_cover_frame(im, width) for im in images[:max_frames]]
    if not frames:
        raise ValueError("没有可用于生成动图的源图片")
    if len(frames) == 1:
        f0 = frames[0]
        w, h = f0.size
        zw, zh = int(w * 1.08), int(h * 1.08)
        zoomed = f0.resize((zw, zh), Image.Resampling.LANCZOS)
        left, top = (zw - w) // 2, (zh - h) // 2
        frames.append(zoomed.crop((left, top, left + w, top + h)))

    seq: list[Image.Image] = []
    for i, fr in enumerate(frames):
        seq.append(fr)
        if i % 2 == 0 and len(seq) < max_frames + 2:
            nxt = frames[(i + 1) % len(frames)]
            seq.append(Image.blend(fr, nxt, 0.5))

    pal_frames = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=96) for f in seq]
    buf = io.BytesIO()
    pal_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=pal_frames[1:],
        duration=max(200, min(2000, int(duration))),
        loop=0,
        optimize=True,
        disposal=2,
    )
    return buf.getvalue(), frames[0]


STILLS_BROWSE_FILTER_KEYS = frozenset({
    "group_key", "group_id", "content_type", "content_types", "ctype",
    "library_id", "library_key", "libs", "folder_scopes", "collection",
    "stock", "mosaic", "sub", "has_subtitle", "multi", "min_score",
    "year_from", "year_to", "cast_age_min", "cast_age_max", "cast_age_gender",
    "state", "watchlater", "myrating", "q", "search", "qmode",
    "female_n", "male_n", "female_min", "female_max", "male_min", "male_max",
    "cast_min", "cast_max", "exclude_director", "exclude_director_id",
    "marks", "prefix", "online_only", "orientation", "duration_bucket",
    "has_metadata", "non_standard", "episode_group_key",
    "actor", "actor_id", "tag", "tag_names", "series", "studio", "publisher", "director",
})


def resolve_stills_filter_scope(
    ctx: Any,
    principal: Any,
    raw_qp: dict[str, Any],
    *,
    scope: str = "all",
    scope_id: int = 0,
    scope_name: str = "",
) -> tuple[set[int] | None, set[int] | None]:
    """Reuse QueryBuilder's exact browse predicate so group/category/filtered gacha never leaks out-of-scope items."""
    from server.rbac import resolve_allowed_library_keys

    filter_qp: dict[str, str] = {}
    for k, v in (raw_qp or {}).items():
        if k in STILLS_BROWSE_FILTER_KEYS and str(v or "").strip():
            filter_qp[k] = str(v).strip()

    # Translate numeric exclude_director_id (sent by CastFinder) to director name(s)
    if "exclude_director_id" in filter_qp and "exclude_director" not in filter_qp:
        names: list[str] = []
        for part in filter_qp.pop("exclude_director_id").split(","):
            p = part.strip()
            if p.isdigit() and int(p) > 0:
                nm = ctx.discovery.resolve_facet_name("director", int(p))
                if nm and nm not in names:
                    names.append(nm)
        if names:
            filter_qp["exclude_director"] = ",".join(names)

    # Resolve numeric group_id or scope="group" to group_key (fail closed if missing)
    raw_gid = filter_qp.pop("group_id", "")
    if "group_key" not in filter_qp and (scope == "group" or raw_gid):
        target_key = scope_name.strip() if scope == "group" else ""
        if not target_key:
            gid = int(raw_gid) if raw_gid.isdigit() else (int(scope_id) if scope == "group" and scope_id > 0 else 0)
            if gid > 0:
                with ctx.db.catalog_db() as cconn:
                    row = cconn.execute("SELECT group_key FROM smart_groups WHERE id = ?", (gid,)).fetchone()
                    if row:
                        target_key = str(row["group_key"])
        if not target_key:
            return set(), None
        filter_qp["group_key"] = target_key

    if scope in ("category", "content_type") and scope_name.strip() and "content_type" not in filter_qp:
        filter_qp["content_type"] = scope_name.strip()

    if not filter_qp:
        hidden: set[int] | None = None
        if getattr(ctx, "smart_groups", None) is not None:
            hidden = ctx.smart_groups.get_hidden_item_ids(
                scope="catalog", active_group_key="", user_id=principal.user_id,
            )
        return None, hidden

    allowed_keys = resolve_allowed_library_keys(ctx, principal)
    res = ctx.query_builder.query_items(
        filter_qp,
        user_id=principal.user_id,
        card_style="membership",
        allowed_library_keys=allowed_keys,
    )
    return {int(iid) for iid in (res.get("items") or [])}, None


class MediaExperienceDomainService:
    """Unified M3.5b domain service for highlights, preview sprites, temp covers, annotations, comments, stills, covers & streams."""

    def __init__(
        self,
        db: DatabaseManager,
        assets_dir: Path,
        vision: VisionIntelligenceService,
        play_cache: CloudBlockCache,
        *,
        local_resolver: Callable[[str], Path] | None = None,
    ) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.photos_dir = self.assets_dir / "photos"
        self.frames_dir = self.assets_dir / "frames"
        self.picks_dir = self.frames_dir / "picks"
        self.preview_dir = self.frames_dir / "preview"
        for d in (self.photos_dir, self.frames_dir, self.picks_dir, self.preview_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.vision = vision
        self.play_cache = play_cache
        self.local_resolver = local_resolver
        self.image_url_fn: Callable[[str], str] | None = None
        self._sprite_lock = threading.Lock()
        self._frame_locks = [threading.Lock() for _ in range(32)]
        self._pick_locks = [threading.Lock() for _ in range(32)]
        self._sprite_inflight: set[int] = set()
        self._sprite_failure: dict[int, float] = {}
        self._sprite_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="avera-sprite")

    def _resolve_local(self, raw: str) -> Path:
        s = str(raw or "").strip()
        if callable(self.local_resolver):
            try:
                return Path(self.local_resolver(s))
            except Exception:
                pass
        return Path(s)

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def _save_photo(self, blob: bytes, ext: str) -> str:
        digest = hashlib.sha1(blob).hexdigest()
        fname = f"{digest}.{ext}"
        dst = self.photos_dir / fname
        if not dst.is_file():
            tmp = dst.with_suffix(".tmp")
            tmp.write_bytes(blob)
            tmp.replace(dst)
        return fname

    def resolve_photo_path(self, filename: str) -> Path | None:
        if not _SAFE_PHOTO_RE.match(filename or ""):
            return None
        # Self stored user covers and actor pictures together in photos/.
        # Older AVera migrations copied that tree to actors/. Accept only
        # the original content-addressed filename, never an arbitrary subpath.
        for parent in (self.photos_dir, self.assets_dir / "actors"):
            p = (parent / filename).resolve()
            if p.parent == parent.resolve() and p.is_file():
                return p
        return None

    # ------------------------------------------------------------------
    # 1. Highlights, Frame Picks, Preview Sprite Sheet & Temp Cover
    # ------------------------------------------------------------------

    def _pick_source_for_item(self, canonical_key: str, source_id: int = 0, *, user_id: int = 1) -> dict[str, Any] | None:
        """Select a visible edition. Never silently substitute a different requested cut."""
        from server.ingest.inventory import inventory_scope
        allowed = inventory_scope(self.db, user_id)
        clouds, roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT cs.*,ci.runtime_sec,ci.id AS cid FROM catalog_sources cs "
                "JOIN catalog_items ci ON ci.id=cs.item_id WHERE ci.canonical_key=? "
                "AND cs.is_online=1 AND (?=0 OR cs.id=?) ORDER BY cs.is_strm ASC, cs.file_size DESC, cs.id",
                (canonical_key, source_id, source_id),
            ).fetchall()
        fallback = None
        for row in rows:
            if allowed is not None and row["library_key"] not in allowed:
                continue
            guarded = bool(row["is_strm"] or row["library_key"] in clouds
                           or is_path_on_cloud_mount(row["file_path"], roots)
                           or row["provider"] not in ("local", "legacy_amane")
                           or str(row["file_path"]).lower().endswith(".strm"))
            entry = dict(row, guarded=guarded)
            if not guarded:
                return entry
            fallback = fallback or entry
        return fallback

    @staticmethod
    def _positions(duration: float, count: int, seed: int) -> list[int]:
        lo = duration * 0.05
        hi = duration * 0.93
        if hi - lo < count:
            lo, hi = 0.0, max(duration, float(count))
        step = (hi - lo) / max(1, count)
        rnd = random.Random(seed & 0x7FFFFFFF)
        out = [int(round((lo + step * i + rnd.random() * step) * 1000)) for i in range(count)]
        out.sort()
        return out

    def _extract_frame(self, src_path: Path | bytes, ms: int, dst: Path, *, width: int = 320, timeout: float = 25.0) -> bool:
        if isinstance(src_path, bytes):
            from server.media.preview_frames import decode
            dst.write_bytes(decode(src_path))
            return True
        if dst.is_file() and dst.stat().st_size > 500:
            return True
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return False
        if probe_path(src_path).state != PathState.PRESENT_FILE:
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".part.jpg")
        cmd = [
            ffmpeg, "-nostdin", "-loglevel", "error",
            "-probesize", "1048576", "-analyzeduration", "500000",
            "-ss", f"{max(0.0, ms / 1000.0):.3f}",
            "-i", str(src_path),
            "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn",
            "-vf", f"scale={width}:-2", "-q:v", "3", "-y", str(tmp),
        ]
        try:
            from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

            proc = run_ffmpeg_guarded(cmd, mode="snap", timeout=timeout, wait_timeout=1.5)
            if proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 200:
                os.replace(tmp, dst)
                return True
        except (FFmpegBusyError, Exception):
            pass
        tmp.unlink(missing_ok=True)
        return False

    def preview_source(self, fid: int, *, iid: int = 0):
        """Bind existing preview assets to a current local file, without probing remote media."""
        from server.media.live_portrait import resolve_local_item_video
        from server.domains.local_samples import local_revision
        if not iid:
            with self.db.catalog_db() as conn:
                row = conn.execute("SELECT item_id FROM catalog_sources WHERE id=?", (fid,)).fetchone()
            if not row:
                return None
            iid = row["item_id"]
        resolved = resolve_local_item_video(self.db, iid, source_id=fid, exact=True)
        try:
            if resolved and resolved[0] == fid:
                return resolved[1], local_revision(fid, resolved[1])
        except OSError:
            pass
        return None

    def preview_asset(self, fid: int, ms: int | None, version: int, revision: str):
        """A stale address cannot display a new cut, even when its source ID is reused."""
        selected = self.preview_source(fid)
        if not selected or (version and version != PREVIEW_VERSION) or (revision and revision != selected[1]):
            return None
        if ms is not None:
            path = self.frames_dir / str(fid) / f"{ms}.v{PREVIEW_VERSION}.{selected[1]}.jpg"
        else:
            folder = self.preview_dir / str(fid)
            try:
                data = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
                if data.get("v") != PREVIEW_VERSION or data.get("revision") != selected[1]:
                    return None
            except (OSError, ValueError, AttributeError):
                return None
            path = folder / "sprite.jpg"
        return path if path.is_file() else None

    def _sample_highlights(self, src, positions):
        from server.domains.local_samples import local_revision
        fid = int(src["id"])
        selected = None if src["guarded"] else self.preview_source(fid, iid=src["cid"])
        if not selected:
            return []
        path, revision = selected
        folder = self.frames_dir / str(fid)
        samples = []
        with self._frame_locks[fid % len(self._frame_locks)]:
            try:
                for ms in positions:
                    fp = folder / f"{ms}.v{PREVIEW_VERSION}.{revision}.jpg"
                    if not fp.is_file() and not self._extract_frame(path, ms, fp, width=320):
                        continue
                    if fp.is_file():
                        url = f"/api/user/highlights/{fid}/{ms}.jpg?v={PREVIEW_VERSION}&rev={revision}"
                        samples.append({"t": round(ms / 1000, 3), "ms": ms, "url": self._pub_url(url),
                                        "picked": False, "file_id": fid, "file_key": f"f{fid}", "revision": revision})
                if revision != local_revision(fid, path):
                    return []
                # Restrict rotation to generated previews. Never reclaim picks or custom covers.
                files = sorted(folder.glob("*.v*.*.jpg"), key=lambda f: f.stat().st_mtime_ns, reverse=True)
                keep = {f"{ms}.v{PREVIEW_VERSION}.{revision}.jpg" for ms in positions}
                for old in [p for p in files if p.name not in keep][max(0, 96-len(keep)):]:
                    old.unlink(missing_ok=True)
            except OSError:
                return []
        return samples

    def get_highlights(
        self,
        canonical_key: str,
        *,
        n: int = 6,
        source_id: int = 0,
        seed: int | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        count = max(1, min(16, int(n or 6)))
        src = self._pick_source_for_item(canonical_key, source_id=source_id, user_id=user_id)
        if not src:
            return {"ok": False, "canonical_key": canonical_key, "items": [], "pending": 0, "reason": "未找到可用本地片源"}
        fid = int(src["id"])
        dur = float(src.get("duration_sec") or src.get("runtime_sec") or 0)
        eff_seed = fid if seed is None else int(seed)
        is_cloud = src["guarded"]

        from server.domains import playback_history
        from server.domains.personal_memory import locate, pick_url
        from server.ingest.inventory import inventory_scope
        allowed = inventory_scope(self.db, user_id)
        versions = playback_history.sources_for(self.db, [canonical_key], allowed)[canonical_key]
        positions = self._positions(dur, count, eff_seed) if dur > 0 else []
        items = self._sample_highlights(src, positions) if positions else []
        pending = len(positions) - len(items)

        # Merge user picks
        with self.db.user_db() as uconn:
            picks = uconn.execute(
                "SELECT file_id, ms, strong, source_stamp, file_revision FROM frame_picks WHERE user_id = ? AND canonical_key = ? ORDER BY ms ASC",
                (user_id, canonical_key),
            ).fetchall()
        from server.media.live_portrait import get_live_highlight_path

        by_time = {(it["file_id"], it["ms"]): it for it in items}
        for pk in picks:
            pms, pfid = int(pk["ms"]), int(pk["file_id"])
            if pfid <= 0 or (source_id and pfid != fid):
                continue
            fk = f"f{pfid}" if pfid else ""
            if allowed is not None and fk not in versions:
                continue
            sid, state, label = locate({"fk": fk, "stamp": pk["source_stamp"], "revision": pk["file_revision"]}, versions)
            exact = bool(sid == pfid and state == "matched")
            entry = by_time.get((pfid, pms))
            if entry is None:
                entry = {"t": round(pms / 1000.0, 3), "ms": pms, "url": ""}
                items.append(entry)
            entry.pop("revision", None)
            entry.update(picked=True, file_id=pfid, file_key=fk, file_label=label,
                         version_status="matched" if exact else "unmatched")
            entry["url"] = ""
            if pfid > 0 and (self.picks_dir / str(pfid) / f"{pms}.jpg").is_file():
                entry["url"] = pick_url(pfid, pms)
            if pfid > 0 and get_live_highlight_path(self.assets_dir, pfid, pms):
                entry["live_clip"] = pick_url(pfid, pms, live=True)
        items.sort(key=lambda x: x["ms"])
        return {
            "ok": True,
            "id": int(src["cid"]),
            "canonical_key": canonical_key,
            "file_id": fid,
            "file_key": f"f{fid}",
            "duration": round(dur, 1),
            "count": count,
            "seed": eff_seed,
            "items": items,
            # Local extraction above is synchronous. A skipped frame is not a live
            # job, and advertising one would keep an open detail page polling forever.
            "pending": 0,
            "reason": "网盘片源没有自动截帧，已有画面仍可查看。" if (is_cloud and pending > 0) else "",
        }

    def snap_highlight(
        self,
        canonical_key: str,
        *,
        t_sec: float = 0.0,
        duration_sec: float = 2.5,
        source_id: int = 0,
        user_id: int = 1,
    ) -> dict[str, Any]:
        from server.media.live_portrait import generate_live_highlight_clip, resolve_local_item_video

        src = self._pick_source_for_item(canonical_key, source_id=source_id, user_id=user_id)
        if not src:
            return {"ok": False, "reason": "未找到可用片源"}
        fid = int(src["id"])
        # NFO runtime may refer to a shorter edit than the one playing.
        dur = float(src.get("duration_sec") or 0)
        t_clamped = max(0.0, min(float(t_sec), max(0.0, dur - 0.5))) if dur > 0 else max(0.0, float(t_sec))
        ms = int(round(t_clamped * 1000))
        with self._pick_locks[hash((canonical_key, ms)) % len(self._pick_locks)]:
            dst = self.picks_dir / str(fid) / f"{ms}.jpg"
            if src["is_strm"] or src["provider"] not in ("local", "legacy_amane"):
                return {"ok": False, "reason": "此链接不支持直接截帧。可以从本地文件截取画面。"}
            from server.domains import playback_history
            from server.domains.local_samples import local_revision
            from server.domains.personal_memory import pick_url
            from server.ingest.inventory import inventory_scope
            from server.media.fingerprint import compute_oshash

            _, stamp = playback_history.check_source(self.db, canonical_key, f"f{fid}", inventory_scope(self.db, user_id))
            revision = ""
            resolved_local = resolve_local_item_video(self.db, int(src["cid"]), source_id=fid, exact=True)
            path = self._resolve_local(src["file_path"])
            if resolved_local:
                path = resolved_local[1]
                try:
                    revision = local_revision(fid, path)
                    digest = compute_oshash(path)
                    if digest:
                        measured = f"{digest}:{path.stat().st_size}"
                        if stamp and stamp != measured:
                            return {"ok": False, "reason": "片源已变化，请重新扫描，再从新版本截取画面。"}
                        stamp = measured
                except OSError:
                    return {"ok": False, "reason": "文件暂时离线，请重新连接后再试。"}
            elif source_id and not src["guarded"]:
                return {"ok": False, "reason": "当前版本暂时无法截帧，请检查片源后重试。"}
            with self.db.user_db() as conn:
                older = conn.execute(
                    "SELECT file_revision,source_stamp FROM frame_picks WHERE file_id=? AND ms=?", (fid, ms),
                ).fetchall()
            if not older and dst.is_file():
                # Never adopt a frame left by an uncommitted extraction.
                from server.media.live_portrait import delete_live_highlight_clip
                dst.unlink(missing_ok=True)
                delete_live_highlight_clip(self.assets_dir, fid, ms)
            if any((r["file_revision"] and r["file_revision"] != revision)
                   or (r["source_stamp"] and stamp and r["source_stamp"] != stamp) for r in older):
                return {"ok": False, "reason": "这一秒已有旧版画面。已为你保留，请换个位置截取。"}
            extracted = self._extract_frame(path, ms, dst, width=1280)
            if source_id and (not extracted or not dst.is_file()):
                return {"ok": False, "reason": "当前版本暂时无法截帧，请检查片源后重试。"}
            luma = 120.0
            strong = 0
            if extracted and dst.is_file():
                sc = score_image_frame(dst)
                luma = sc["luma"]
                strong = 1 if (25.0 <= luma <= 240.0 and dst.stat().st_size >= 40000) else 0
            live_clip_url = ""
            if resolved_local and resolved_local[0] == fid:
                _sid, local_path, _ldur = resolved_local
                lc_res = generate_live_highlight_clip(
                    local_path,
                    self.assets_dir,
                    fid,
                    ms,
                    duration_sec=max(1.5, min(5.0, float(duration_sec or 2.5))),
                )
                if lc_res.get("ok"):
                    live_clip_url = pick_url(fid, ms, live=True)
            if revision:
                try:
                    if local_revision(fid, path) != revision:
                        return {"ok": False, "reason": "截帧期间源文件变了。请重新打开影片，再试一次。"}
                except OSError:
                    return {"ok": False, "reason": "文件已离线，请重新连接后再截帧。"}
            url = f"/api/user/highlights/pick/{fid}/{ms}.jpg"
            now = utc_now_iso()
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO frame_picks(user_id,canonical_key,file_id,ms,strong,created_at,source_stamp,file_revision) "
                    "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,file_id,ms) DO UPDATE SET "
                    "strong=excluded.strong,source_stamp=excluded.source_stamp,file_revision=excluded.file_revision",
                    (user_id, canonical_key, fid, ms, strong, now, stamp, revision),
                )
                if strong == 1:
                    uconn.execute(
                        "INSERT OR IGNORE INTO still_likes(user_id, canonical_key, url, ratio, created_at) VALUES(?,?,?,0.0,?)",
                        (user_id, canonical_key, url, now),
                    )
            out = {
                "ok": True,
                "id": int(src["cid"]),
                "canonical_key": canonical_key,
                "file_key": f"f{fid}",
                "t": round(ms / 1000.0, 1),
                "ms": ms,
                "url": pick_url(fid, ms) if extracted else "",
                "file_id": fid,
                "picked": True,
                "still": bool(strong),
                "luma": luma,
            }
            if live_clip_url:
                out["live_clip"] = live_clip_url
            return out

    @staticmethod
    def _picked_edition(conn, uid, ck, ms, sid):
        matches = conn.execute(
            "SELECT file_id FROM frame_picks WHERE user_id=? AND canonical_key=? AND ms=? AND (?=0 OR file_id=?)",
            (uid, ck, int(ms), sid, sid),
        ).fetchall()
        if not matches:
            raise FileNotFoundError("未找到对应截帧记录")
        if len(matches) > 1:
            raise ValueError("同一时刻留有多个版本的画面，请只选择其中一张。")
        return int(matches[0]["file_id"])

    def set_snap_still(self, canonical_key: str, ms: int, still: bool, *, user_id: int = 1,
                       source_id: int = 0) -> dict[str, Any]:
        strong = int(still is True)
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            fid = self._picked_edition(uconn, user_id, canonical_key, ms, source_id)
            uconn.execute(
                "UPDATE frame_picks SET strong=? WHERE user_id=? AND canonical_key=? AND ms=? AND file_id=?",
                (strong, user_id, canonical_key, int(ms), fid),
            )
            url = f"/api/user/highlights/pick/{fid}/{int(ms)}.jpg"
            if strong:
                uconn.execute(
                    "INSERT OR IGNORE INTO still_likes(user_id, canonical_key, url, ratio, created_at) VALUES(?,?,?,0.0,?)",
                    (user_id, canonical_key, url, utc_now_iso()),
                )
            else:
                uconn.execute("DELETE FROM still_likes WHERE user_id=? AND canonical_key=? AND url=?",
                              (user_id, canonical_key, url))
        return {"ok": True, "still": bool(strong)}

    def delete_snap(self, canonical_key: str, ms: int, *, user_id: int = 1, source_id: int = 0) -> dict[str, Any]:
        with self._pick_locks[hash((canonical_key, ms)) % len(self._pick_locks)]:
            from server.media.live_portrait import delete_live_highlight_clip

            with self.db.user_db() as uconn:
                uconn.execute("BEGIN IMMEDIATE")
                try:
                    fid = self._picked_edition(uconn, user_id, canonical_key, ms, source_id)
                except FileNotFoundError:
                    return {"ok": True}
                uconn.execute(
                    "DELETE FROM frame_picks WHERE user_id=? AND canonical_key=? AND ms=? AND file_id=?",
                    (user_id, canonical_key, int(ms), fid),
                )
                url = f"/api/user/highlights/pick/{fid}/{int(ms)}.jpg"
                uconn.execute("DELETE FROM still_likes WHERE user_id=? AND canonical_key=? AND url=?",
                              (user_id, canonical_key, url))
                if not uconn.execute("SELECT 1 FROM frame_picks WHERE file_id=? AND ms=? LIMIT 1", (fid, int(ms))).fetchone():
                    delete_live_highlight_clip(self.assets_dir, fid, int(ms))
                    try:
                        (self.picks_dir / str(fid) / f"{int(ms)}.jpg").unlink(missing_ok=True)
                    except OSError:
                        # The private image route no longer permits reading a removed pick.
                        pass
            return {"ok": True}

    def list_picks(self, *, limit: int = 200, user_id: int = 1, sign_fn: Callable[[int], dict[str, Any]] | None = None) -> dict[str, Any]:
        from server.domains import playback_history
        from server.domains.personal_memory import locate, pick_url
        from server.ingest.inventory import inventory_scope

        lim = max(1, min(500, int(limit or 200)))
        allowed = inventory_scope(self.db, user_id)
        where, args = "user_id=?", (user_id,)
        if allowed is not None:
            with self.db.catalog_db() as catalog:
                visible = [r[0] for r in catalog.execute(
                    "SELECT id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed)),),
                )]
            where += " AND file_id IN (SELECT value FROM json_each(?))"
            args += (json.dumps(visible),)
        with self.db.user_db() as uconn:
            total = int(uconn.execute("SELECT COUNT(*) FROM frame_picks WHERE " + where, args).fetchone()[0])
            rows = uconn.execute(
                "SELECT canonical_key,file_id,ms,strong,created_at,source_stamp,file_revision FROM frame_picks WHERE " + where +
                " ORDER BY created_at DESC, ms DESC LIMIT ?", (*args, lim),
            ).fetchall()
        cks = list({str(r["canonical_key"]) for r in rows})
        meta: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for cr in cconn.execute(
                        f"SELECT id, canonical_key, number, title, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        meta[str(cr["canonical_key"])] = dict(cr)
        from server.media.live_portrait import get_live_highlight_path

        versions = playback_history.sources_for(self.db, cks, allowed)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            m = meta.get(ck) or {}
            iid = int(m.get("id") or 0)
            fid = int(r["file_id"])
            pms = int(r["ms"])
            lc_path = get_live_highlight_path(self.assets_dir, fid, pms) if fid > 0 else None
            target, status, label = locate({
                "fk": f"f{fid}" if fid > 0 else "", "stamp": r["source_stamp"], "revision": r["file_revision"],
            }, versions[ck])
            fk = f"f{target}" if target else ""
            entry: dict[str, Any] = {
                "file_key": fk, "file_label": label, "version_status": status,
                "metadata_id": iid,
                "canonical_key": ck,
                "file_id": fid,
                "ms": pms,
                "t": round(pms / 1000.0, 1),
                "still": bool(r["strong"]),
                "created_at": str(r["created_at"]),
                "url": pick_url(fid, pms) if fid > 0 and (self.picks_dir / str(fid) / f"{pms}.jpg").is_file() else "",
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "poster": sign_fn(iid).get("thumb_md", "") if (sign_fn and iid and m.get("poster_path")) else "",
            }
            if lc_path:
                entry["live_clip"] = pick_url(fid, pms, live=True)
            items.append(entry)
        return {"items": items, "total": total}

    def get_preview_meta(self, canonical_key: str, *, source_id: int = 0, user_id: int = 1) -> dict[str, Any]:
        src = self._pick_source_for_item(canonical_key, source_id=source_id, user_id=user_id)
        if not src:
            return {"ok": False, "pending": False, "file_id": 0, "reason": "无可用片源"}
        fid = int(src["id"])
        if src["guarded"]:
            return {"ok": False, "pending": False, "file_id": fid, "reason": "网盘片源不自动生成预览，可以直接播放。"}
        selected = self.preview_source(fid, iid=src["cid"])
        if not selected:
            return {"ok": False, "pending": False, "file_id": fid, "reason": "这版影片暂时无法生成本地预览"}
        path, revision = selected
        meta_p = self.preview_dir / str(fid) / "meta.json"
        sprite_p = self.preview_dir / str(fid) / "sprite.jpg"
        if meta_p.is_file() and sprite_p.is_file():
            try:
                cached = json.loads(meta_p.read_text(encoding="utf-8"))
                if cached.get("v") == PREVIEW_VERSION and cached.get("revision") == revision:
                    cached["url"] = self._pub_url(f"/api/user/preview/{fid}/sprite.jpg?v={PREVIEW_VERSION}&rev={revision}")
                    return {"ok": True, **cached}
            except Exception:
                pass
        if not self._kick_preview_sprite(fid, path, float(src.get("duration_sec") or 0)):
            return {"ok": False, "pending": False, "file_id": fid, "reason": "这版影片的预览暂不可用，可稍后再试。"}
        return {"ok": False, "pending": True, "file_id": fid, "reason": "预览图生成中"}

    def _kick_preview_sprite(self, fid: int, src_path: Path, dur_sec: float) -> bool:
        with self._sprite_lock:
            if fid in self._sprite_inflight:
                return True
            if len(self._sprite_inflight) >= 16 or time.monotonic() < self._sprite_failure.get(fid, 0):
                return False
            self._sprite_inflight.add(fid)

        def _worker() -> None:
            completed = False
            try:
                measured = dur_sec
                if measured <= 0:
                    # NFO runtime describes the work, not necessarily this cut. Probe only
                    # the selected local file, outside the request and outside SQL locks.
                    from server.media.fingerprint import probe_video_meta
                    before = src_path.stat()
                    meta = probe_video_meta(src_path)
                    after = src_path.stat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        return
                    measured = int(meta.get("duration_sec", 0))
                    if measured > 0:
                        with self.db.catalog_db() as conn:
                            conn.execute(
                                "UPDATE catalog_sources SET duration_sec=?,video_width=?,video_height=? "
                                "WHERE id=? AND duration_sec<=0 AND is_strm=0 AND is_online=1 AND file_size=?",
                                (measured, int(meta.get("width", 0)), int(meta.get("height", 0)), fid, after.st_size),
                            )
                completed = self._build_preview_sprite(fid, src_path, measured)
            except Exception:
                pass
            finally:
                with self._sprite_lock:
                    self._sprite_inflight.discard(fid)
                    self._sprite_failure.pop(fid, None)
                    if not completed:
                        if len(self._sprite_failure) >= 256:
                            self._sprite_failure.pop(next(iter(self._sprite_failure)))
                        self._sprite_failure[fid] = time.monotonic() + 90

        try:
            self._sprite_pool.submit(_worker)
            return True
        except RuntimeError:
            with self._sprite_lock:
                self._sprite_inflight.discard(fid)
            return False

    def _build_preview_sprite(self, fid: int, src_path: Path, dur_sec: float) -> bool:
        if not shutil.which("ffmpeg") or not src_path.is_file() or dur_sec <= 5:
            return False
        from server.domains.local_samples import local_revision
        revision = local_revision(fid, src_path)
        tile_w, tile_h = 160, 90
        interval = max(10, min(120, int(round(dur_sec / 60.0))))
        count = max(1, min(100, int(dur_sec // interval)))
        cols = 10
        rows = max(1, math.ceil(count / cols))
        out_dir = self.preview_dir / str(fid)
        out_dir.mkdir(parents=True, exist_ok=True)
        sprite_tmp = out_dir / "sprite.tmp.jpg"
        sprite_dst = out_dir / "sprite.jpg"
        meta_dst = out_dir / "meta.json"
        vf = (
            f"fps=1/{interval},"
            f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
            f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:black,"
            f"tile={cols}x{rows}"
        )
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(src_path),
            "-vf", vf,
            "-frames:v", "1",
            "-q:v", "6",
            str(sprite_tmp),
        ]
        try:
            from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

            proc = run_ffmpeg_guarded(cmd, mode="heavy", timeout=90, wait_timeout=1.0)
            if proc.returncode == 0 and sprite_tmp.is_file() and sprite_tmp.stat().st_size > 1000:
                if revision != local_revision(fid, src_path):
                    sprite_tmp.unlink(missing_ok=True)
                    return False
                meta_dst.unlink(missing_ok=True)
                os.replace(sprite_tmp, sprite_dst)
                meta = {
                    "v": PREVIEW_VERSION,
                    "revision": revision,
                    "file_id": fid,
                    "duration": round(dur_sec, 1),
                    "interval": interval,
                    "count": count,
                    "cols": cols,
                    "rows": rows,
                    "w": tile_w,
                    "h": tile_h,
                    "updated_at": utc_now_iso(),
                }
                meta_tmp = out_dir / "meta.tmp.json"
                meta_tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
                os.replace(meta_tmp, meta_dst)
                return True
        except Exception:
            pass
        sprite_tmp.unlink(missing_ok=True)
        return False

    def get_preview_settings(self) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'preview_settings'").fetchone()
        saved = json.loads(row["value_json"] or "{}") if row else {}
        sprite_bytes, sprite_n = self._dir_usage(self.preview_dir)
        frames_bytes, frames_n = self._dir_usage(self.frames_dir)
        return {
            "ok": True,
            "enabled": True,
            "warm": bool(saved.get("warm", True)),
            "shorts_warm": bool(saved.get("shorts_warm", False)),
            "budget_mb": int(saved.get("budget_mb", 2048)),
            "interval": 120,
            "used_mb": round(sprite_bytes / 1048576.0, 2),
            "count": sprite_n,
            "frames_mb": round(frames_bytes / 1048576.0, 2),
            "frames_count": frames_n,
            "frames_scored": 0,
            "total_mb": round((sprite_bytes + frames_bytes) / 1048576.0, 2),
            "tile_w": 128,
            "cache_dir": str(self.frames_dir),
            "cache_dir_set": str(saved.get("cache_dir") or ""),
            "cache_ok": self.frames_dir.is_dir(),
            "writable": os.access(self.frames_dir, os.W_OK),
        }

    def update_preview_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_preview_settings()
        cfg = {
            "warm": bool(body.get("warm", cur["warm"])),
            "budget_mb": max(0, int(body.get("budget_mb", cur["budget_mb"]))),
            "cache_dir": str(body.get("cache_dir", cur["cache_dir_set"]) or ""),
        }
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES('preview_settings', ?, 0, ?)",
                (json.dumps(cfg, ensure_ascii=False), utc_now_iso()),
            )
        return {"ok": True}

    def purge_preview_cache(self, what: str = "sprite") -> dict[str, Any]:
        removed = 0
        targets: list[Path] = []
        if what in ("sprite", "all"):
            targets.append(self.preview_dir)
        if what in ("frames", "all"):
            targets.append(self.frames_dir)
        for root in targets:
            if not root.is_dir():
                continue
            for p in list(root.rglob("*")):
                if p.is_file():
                    if self.picks_dir in p.parents or p.name.endswith(".cover.jpg"):
                        continue
                    if root == self.frames_dir and self.preview_dir in p.parents:
                        continue
                    try:
                        p.unlink(missing_ok=True)
                        removed += 1
                    except OSError:
                        pass
        return {"ok": True, "removed": removed, "what": what}

    def get_temp_cover_path(self, canonical_key: str, *, user_id: int = 1) -> Path | None:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT user_id, file_id, ms, ready FROM temp_cover "
                "WHERE user_id IN (?, 1) AND canonical_key = ? "
                "ORDER BY CASE WHEN user_id = ? THEN 0 ELSE 1 END ASC LIMIT 1",
                (user_id, canonical_key, user_id),
            ).fetchone()
        if not row or not int(row["ready"]):
            return None
        p = self.frames_dir / str(row["file_id"]) / f"{row['ms']}.cover.jpg"
        if p.is_file():
            return p
        with self.db.user_db() as uconn:
            uconn.execute(
                "UPDATE temp_cover SET ready = 0 WHERE user_id = ? AND canonical_key = ?",
                (int(row["user_id"]), canonical_key),
            )
        return None

    @staticmethod
    def _score_cover_frame(img_path: Path) -> float:
        """Score a candidate video frame for fallback cover quality (brightness/contrast + sharpness + face bonus)."""
        if not img_path.is_file():
            return -1e9
        try:
            from PIL import Image, ImageFilter, ImageStat

            with Image.open(img_path) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                if w < 64 or h < 64:
                    return -1e9
                gray = rgb.convert("L")
                stat = ImageStat.Stat(gray)
                mean_luma = float(stat.mean[0])
                std_luma = float(stat.stddev[0])
                # Strongly penalize black fades, overexposed white frames, or flat title cards
                if mean_luma < 18.0 or mean_luma > 240.0 or std_luma < 12.0:
                    return -100.0 + std_luma
                edges = gray.filter(ImageFilter.FIND_EDGES)
                sharpness = float(ImageStat.Stat(edges).mean[0])
                luma_bonus = max(0.0, 1.0 - abs(mean_luma - 125.0) / 115.0) * 15.0
                score = sharpness * 1.2 + std_luma * 0.4 + luma_bonus

                # Face bonus via existing YuNet detector (zero external network, gracefully skipped if unavailable)
                try:
                    import numpy as np  # type: ignore
                    from server.scraper.cropper import _get_yunet_detector

                    det = _get_yunet_detector()
                    if det is not None:
                        arr = np.asarray(rgb)
                        bgr = arr[:, :, ::-1]
                        det.setInputSize((w, h))
                        _, faces = det.detect(bgr)
                        if faces is not None and len(faces) > 0:
                            best_f = max(
                                float(f[-1]) if len(f) >= 15 else 0.7
                                for f in faces
                            )
                            score += 45.0 * max(0.3, min(1.0, best_f))
                except Exception:
                    pass
                return score
        except Exception:
            return -1e9

    def ensure_temp_cover(
        self, canonical_key: str, *, user_id: int = 1, force: bool = False
    ) -> Path | None:
        if not force:
            ex = self.get_temp_cover_path(canonical_key, user_id=user_id)
            if ex:
                return ex
        src = self._pick_source_for_item(canonical_key, user_id=user_id)
        if not src or src["guarded"]:
            return None
        fid = int(src["id"])
        video_p = Path(src["file_path"])
        if not video_p.is_file():
            return None
        dur = float(src.get("duration_sec") or src.get("runtime_sec") or 60)
        # Sample up to 4 well-spaced candidate frames (15%/30%/50%/70%) and pick the clearest/face-bearing frame
        fracs = (0.15, 0.30, 0.50, 0.70) if dur >= 12 else (0.25, 0.55)
        candidates: list[tuple[float, int, Path]] = []
        for idx, frac in enumerate(fracs):
            ms = max(1000, int(dur * 1000.0 * frac))
            cand_p = self.frames_dir / str(fid) / f"{ms}.cand{idx}.cover.jpg"
            if self._extract_frame(video_p, ms, cand_p, width=720):
                sc = self._score_cover_frame(cand_p)
                candidates.append((sc, ms, cand_p))

        best_ms = self._positions(dur, 6, fid)[2]
        dst = self.frames_dir / str(fid) / f"{best_ms}.cover.jpg"
        ok = False
        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            _best_sc, best_ms, winner_p = candidates[0]
            dst = self.frames_dir / str(fid) / f"{best_ms}.cover.jpg"
            try:
                winner_p.replace(dst)
                ok = dst.is_file()
            except OSError:
                ok = False
            for _sc, _ms, lose_p in candidates[1:]:
                try:
                    lose_p.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            ok = self._extract_frame(video_p, best_ms, dst, width=720)

        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET file_id=excluded.file_id, ms=excluded.ms, "
                "ready=excluded.ready, updated_at=excluded.updated_at",
                (user_id, canonical_key, fid, best_ms, 1 if ok else 0, utc_now_iso()),
            )
        return dst if ok else None

    def save_captured_temp_cover(
        self, canonical_key: str, raw_bytes: bytes, *, user_id: int = 1, overwrite: bool = False
    ) -> dict[str, Any]:
        """Persist a zero-extra-cloud-cost video frame captured client-side during playback."""
        import io
        from PIL import Image, ImageStat

        ck = str(canonical_key or "").strip()
        if not ck:
            return {"ok": False, "reason": "invalid_key"}
        if not raw_bytes or len(raw_bytes) < 512 or len(raw_bytes) > 600 * 1024:
            return {"ok": False, "reason": "invalid_size"}
        if not overwrite:
            if self.get_temp_cover_path(ck, user_id=1) is not None:
                return {"ok": True, "skipped": True, "reason": "already_ready"}
            with self.db.catalog_db() as cconn:
                row = cconn.execute(
                    "SELECT id, poster_path, fanart_path FROM catalog_items WHERE canonical_key = ?", (ck,)
                ).fetchone()
                if not row:
                    return {"ok": False, "reason": "not_found"}
                if str(row["poster_path"] or "").strip() or str(row["fanart_path"] or "").strip():
                    return {"ok": True, "skipped": True, "reason": "has_poster"}
                srow = cconn.execute(
                    "SELECT id FROM catalog_sources WHERE item_id = ? ORDER BY id ASC LIMIT 1",
                    (int(row["id"]),),
                ).fetchone()
                fid = int(srow["id"]) if srow else int(row["id"])
        else:
            with self.db.catalog_db() as cconn:
                row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()
                if not row:
                    return {"ok": False, "reason": "not_found"}
                srow = cconn.execute(
                    "SELECT id FROM catalog_sources WHERE item_id = ? ORDER BY id ASC LIMIT 1",
                    (int(row["id"]),),
                ).fetchone()
                fid = int(srow["id"]) if srow else int(row["id"])

        try:
            with Image.open(io.BytesIO(raw_bytes)) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                if w < 120 or h < 80:
                    return {"ok": False, "reason": "too_small"}
                gray = rgb.convert("L")
                stat = ImageStat.Stat(gray)
                if float(stat.mean[0]) < 16.0 or float(stat.stddev[0]) < 10.0:
                    return {"ok": False, "reason": "blank_frame"}
                if w > 720:
                    nh = max(80, int(round(h * (720.0 / w))))
                    rgb = rgb.resize((720, nh), Image.Resampling.LANCZOS)
                dst = self.frames_dir / str(fid) / "0.cover.jpg"
                dst.parent.mkdir(parents=True, exist_ok=True)
                rgb.save(dst, format="JPEG", quality=84, optimize=True)
        except Exception:
            return {"ok": False, "reason": "invalid_image"}

        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) VALUES(1,?,?,0,1,?) "
                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET file_id=excluded.file_id, ms=0, "
                "ready=1, updated_at=excluded.updated_at",
                (ck, fid, now),
            )
        return {"ok": True, "saved": True, "url": f"/api/v1/media/tempcover/{ck}.jpg"}

    @staticmethod
    def _dir_usage(root: Path) -> tuple[int, int]:
        total_b = 0
        cnt = 0
        if root.is_dir():
            for p in root.rglob("*"):
                if p.is_file():
                    try:
                        total_b += p.stat().st_size
                        cnt += 1
                    except OSError:
                        pass
        return total_b, cnt

    # ------------------------------------------------------------------
    # 2. Annotations & User Comments CRUD
    # ------------------------------------------------------------------

    @staticmethod
    def _is_follow_attribution(conn, user_id: int, key: str, channel: str, body: str) -> bool:
        # Only discard a duplicate of the source line from this view. A matching
        # phrase alone must not hide a review or borrow another user's evidence.
        if channel not in ("actor_radar", "western_radar"):
            return False
        from server.ai.radar_sources import LABELS, follow_attribution
        from server.ingest.source_clues import public_notes
        from server.ingest.work_records import text

        for kind, target, raw in conn.execute(
            "SELECT kind,actor_key,meta_json FROM radar_items WHERE user_id=? AND canonical_key=?",
            (user_id, key),
        ):
            if not target or kind not in LABELS:
                continue
            try:
                meta = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(meta, dict):
                continue
            query = str(meta.get("search_query") or "").strip()
            origin, note = follow_attribution(kind, channel, target, query)
            if body != note[:400] or not text(origin, 80):
                continue
            record = conn.execute(
                "SELECT notes_json FROM work_origins WHERE user_id=? AND canonical_key=? "
                "AND channel=? AND origin=?", (user_id, key, channel, text(origin, 80)),
            ).fetchone()
            if not record:
                continue
            try:
                notes = json.loads(record[0])
            except (ValueError, TypeError):
                continue
            if isinstance(notes, list) and any(value in notes for value in public_notes({}, note)):
                return True
        return False

    def list_catalog_comments(self, canonical_key: str, *, user_id: int) -> list[dict[str, Any]]:
        # Old releases copied subscription notes into a shared table. Read only
        # ordinary shared comments there. Reconstruct private notes exclusively
        # from the caller's own fulfilled records, including their own timestamp.
        from server.ingest.work_records import text
        with self.db.user_db() as conn:
            notes = {}
            for item_id, body, updated, channel in conn.execute(
                "SELECT id,ingest_note,updated_at,channel FROM subscription_pool_items "
                "WHERE user_id=? AND canonical_key=? AND decision='fulfilled' AND ingest_note!='' "
                "ORDER BY updated_at DESC,id DESC", (user_id, canonical_key),
            ):
                clean = text(body, 4000)
                if clean and not self._is_follow_attribution(conn, user_id, canonical_key, channel, body):
                    notes.setdefault(clean, dict(id=-item_id, source="subscription_pool",
                                                 body=clean, created_at=updated))
                if len(notes) >= 40:
                    break
        with self.db.catalog_db() as conn:
            shared = [dict(r) for r in conn.execute(
                "SELECT id,source,body,created_at FROM catalog_comments WHERE canonical_key=? "
                "AND source!='subscription_pool' ORDER BY created_at DESC,id DESC LIMIT 40", (canonical_key,),
            )]
        return sorted([*notes.values(), *shared], key=lambda row: row["created_at"] or "", reverse=True)[:40]

    def list_item_comments(self, canonical_key: str, *, user_id: int = 1) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            mine = [
                {
                    "id": int(r["id"]),
                    "body": str(r["body"]),
                    "created_at": str(r["created_at"]),
                    "updated_at": str(r["updated_at"]),
                    "mine": True,
                }
                for r in uconn.execute(
                    "SELECT id, body, created_at, updated_at FROM user_comments "
                    "WHERE user_id = ? AND canonical_key = ? ORDER BY id DESC",
                    (user_id, canonical_key),
                )
            ]
        ext = [dict(r, mine=False) for r in self.list_catalog_comments(canonical_key, user_id=user_id)]
        return mine + ext

    def add_comment(self, canonical_key: str, body: str, *, user_id: int = 1, client_id: str = "") -> dict[str, Any]:
        text = (body or "").strip()
        if not text or len(text) > 4000:
            raise ValueError("影评内容需为 1–4000 字")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            # A browser may lose the reply after the note was committed. A
            # retry can refer only to that user's submission for this work.
            if client_id and not re.fullmatch("[0-9a-f]{32}", client_id):
                raise ValueError("请重新打开笔记后再试")
            cur = uconn.execute(
                "INSERT INTO user_comments(user_id,canonical_key,body,created_at,updated_at,client_id) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,client_id) WHERE client_id != '' DO NOTHING",
                (user_id, canonical_key, text, now, now, client_id),
            )
            if not cur.rowcount:
                original = uconn.execute(
                    "SELECT id,body,created_at FROM user_comments WHERE user_id=? AND canonical_key=? AND client_id=?",
                    (user_id, canonical_key, client_id),
                ).fetchone()
                if original["body"] != text:
                    raise ConcurrentMemoryEdit("这条笔记已经保存，之后又有改动。请先查看现在的内容。")
                return {"ok": True, **dict(original)}
            cid = int(cur.lastrowid)
        return {"ok": True, "id": cid, "body": text, "created_at": now}

    def update_comment(self, canonical_key: str, comment_id: int, body: str, *, user_id: int = 1,
                       previous_body: str | None = None) -> dict[str, Any]:
        text = (body or "").strip()
        if not text or len(text) > 4000:
            raise ValueError("影评内容需为 1–4000 字")
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "UPDATE user_comments SET body = ?, updated_at = ? WHERE id = ? AND user_id = ? AND canonical_key = ? "
                "AND (? IS NULL OR body = ? OR body = ?)",
                (text, utc_now_iso(), comment_id, user_id, canonical_key, previous_body, previous_body, text),
            )
            if cur.rowcount == 0:
                if previous_body is not None:
                    raise ConcurrentMemoryEdit("原笔记已经变更或被删除。你可以另存为新笔记。")
                raise FileNotFoundError("影评不存在")
        return {"ok": True, "id": comment_id, "body": text}

    def delete_comment(self, canonical_key: str, comment_id: int | None = None, *, user_id: int = 1,
                       previous_body: str | None = None) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if comment_id is None:
                uconn.execute("DELETE FROM user_comments WHERE user_id = ? AND canonical_key = ?", (user_id, canonical_key))
            else:
                cur = uconn.execute(
                    "DELETE FROM user_comments WHERE id = ? AND user_id = ? AND canonical_key = ? "
                    "AND (? IS NULL OR body = ?)",
                    (comment_id, user_id, canonical_key, previous_body, previous_body),
                )
                if cur.rowcount == 0 and previous_body is not None:
                    raise ConcurrentMemoryEdit("原笔记已经变更或被删除，请核对最新内容。")
        return {"ok": True}

    def list_my_comments(
        self,
        *,
        limit: int = 200,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(500, int(limit or 200)))
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, canonical_key, body, created_at, updated_at FROM user_comments "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, lim),
            ).fetchall()
        cks = list({str(r["canonical_key"]) for r in rows})
        meta: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for cr in cconn.execute(
                        f"SELECT id, canonical_key, number, title, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        meta[str(cr["canonical_key"])] = dict(cr)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            m = meta.get(ck) or {}
            iid = int(m.get("id") or 0)
            items.append({
                "id": int(r["id"]),
                "metadata_id": iid,
                "canonical_key": ck,
                "body": str(r["body"]),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "poster": sign_fn(iid).get("thumb_md", "") if (sign_fn and iid and m.get("poster_path")) else "",
            })
        return {"items": items}

    def _annotation_sources(
        self, cks: list[str], allowed_library_keys: set[str] | None,
    ) -> dict[str, dict[str, dict[str, Any]]]:
        sources: dict[str, dict[str, dict[str, Any]]] = {ck: {} for ck in cks}
        if not cks:
            return sources
        placeholders = ",".join("?" for _ in cks)
        with self.db.catalog_db() as catalog:
            visible = {key: [] for key in sources}
            for row in catalog.execute(
                "SELECT ci.canonical_key, cs.id, cs.file_path, cs.library_key, cs.version_tags_json FROM catalog_sources cs "
                "JOIN catalog_items ci ON ci.id = cs.item_id "
                f"WHERE ci.canonical_key IN ({placeholders}) ORDER BY cs.is_online DESC, cs.id ASC", cks,
            ):
                versions = sources[row["canonical_key"]]
                sid = int(row["id"])
                if allowed_library_keys is not None and row["library_key"] not in allowed_library_keys:
                    # Distinguish an inaccessible version from a missing legacy one.
                    versions[f"f{sid}"] = {"hidden": True}
                    continue
                visible[row["canonical_key"]].append(row)
        for ck, rows in visible.items():
            versions = sources[ck]
            parts = part_fields(rows)
            for idx, row in enumerate(rows, 1):
                sid = int(row["id"])
                try:
                    tags = json.loads(row["version_tags_json"] or "[]")
                except ValueError:
                    tags = []
                tags = [str(tag) for tag in tags if tag] if isinstance(tags, list) else []
                label = parts.get(sid, {}).get("source_title", f"版本 {idx}")
                if tags:
                    label += " · " + "/".join(tags[:2])
                versions[f"f{sid}"] = {
                    "source_id": sid, "label": label, "file_name": source_filename(row["file_path"]),
                }
        return sources

    def _item_sources_map(self, canonical_key: str, allowed_library_keys: set[str] | None) -> dict[str, dict[str, Any]]:
        return self._annotation_sources([canonical_key], allowed_library_keys)[canonical_key]

    @staticmethod
    def _classify_annotation_version(fk: str, pending: bool, sources_map: dict) -> tuple[str, str]:
        if not pending and fk in sources_map:
            return "matched", sources_map[fk]["label"]
        if not fk:
            return "unassigned", "历史未分版本"
        return "unmatched", f"历史版本 ({fk}) · 未匹配当前片源"

    def _annotation_item(self, row: Any, sources_map: dict) -> dict[str, Any]:
        item = dict(row)
        status, label = self._classify_annotation_version(item["file_key"], bool(item.pop("needs_version_match", 0)), sources_map)
        item.update(file_label=label, version_status=status, time_sec=round(item["t_ms"] / 1000.0, 3), text=item["body"])
        return item

    def list_annotations(
        self, canonical_key: str, *, file_key: str = "", user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        sources = self._item_sources_map(canonical_key, allowed_library_keys)
        fk = self._annotation_file_key(file_key, sources)
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, canonical_key, file_key, legacy_file_key, needs_version_match, t_ms, body, created_at FROM annotations "
                "WHERE user_id = ? AND canonical_key = ? ORDER BY t_ms ASC, id ASC",
                (user_id, canonical_key),
            ).fetchall()
        items, unassigned = [], []
        files = {}
        for row in rows:
            if sources.get(row["file_key"], {}).get("hidden"):
                continue
            item = self._annotation_item(row, sources)
            key, status = item["file_key"], item["version_status"]
            if status != "matched":
                unassigned.append(item)
            if not fk or (status == "matched" and key == fk):
                items.append(item)
            group = files.setdefault((key, status), {
                "file_key": key, "name": item["file_label"], "version_status": status, "count": 0,
            })
            group["count"] += 1
        return {"items": items, "unassigned_items": unassigned, "files": list(files.values()), "requested_file_key": fk}

    def list_all_annotations(
        self,
        *,
        limit: int = 300,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(1000, int(limit or 300)))
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, canonical_key, file_key, legacy_file_key, needs_version_match, t_ms, body, created_at FROM annotations "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, lim),
            ).fetchall()
        cks = list({str(r["canonical_key"]) for r in rows})
        sources = self._annotation_sources(cks, allowed_library_keys)
        meta: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for cr in cconn.execute(
                        f"SELECT id, canonical_key, number, title, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        meta[str(cr["canonical_key"])] = dict(cr)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            if allowed_library_keys is not None and (
                not any(not src.get("hidden") for src in sources[ck].values())
                or sources[ck].get(r["file_key"], {}).get("hidden")
            ):
                continue
            m = meta.get(ck) or {}
            iid = int(m.get("id") or 0)
            item = self._annotation_item(r, sources[ck])
            source = sources[ck].get(r["file_key"]) if item["version_status"] == "matched" else None
            items.append({
                **item,
                "metadata_id": iid,
                "file_name": source["file_name"] if source else r["file_key"],
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "poster": sign_fn(iid).get("thumb_md", "") if (sign_fn and iid and m.get("poster_path")) else "",
            })
        return {"items": items}

    @staticmethod
    def _annotation_file_key(file_key: str, sources: dict, *, assigning: bool = False) -> str:
        if isinstance(file_key, bool) or not isinstance(file_key, (str, int)):
            raise ValueError("片源版本格式无效")
        fk = str(file_key).strip()
        if fk.startswith("legacy:"):
            raise ValueError("历史隔离版本标识不允许新增弹幕")
        if fk.isdigit() and f"f{fk}" in sources:
            fk = f"f{fk}"
        if (assigning or fk) and (fk not in sources or sources[fk].get("hidden")):
            raise ValueError("片源版本不属于当前影片或已失效，请重新选择版本")
        return fk

    def add_annotation(
        self,
        canonical_key: str,
        *,
        body: str | None = None,
        text: str | None = None,
        t_ms: int | None = None,
        t: float | None = None,
        time_sec: float | None = None,
        t_sec: float | None = None,
        file_key: str = "",
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        if any(value is not None and not isinstance(value, str) for value in (body, text)):
            raise ValueError("时间轴批注需为 1–200 字")
        if body is not None and text is not None and body.strip() != text.strip():
            raise ValueError("弹幕正文参数冲突")
        clean_text = (body or text or "").strip()
        if not clean_text or len(clean_text) > 200:
            raise ValueError("时间轴批注需为 1–200 字")
        if any(isinstance(value, bool) for value in (t_ms, t, time_sec, t_sec)):
            raise ValueError("弹幕时间格式无效")
        try:
            times = [round(float(value) * scale) for value, scale in (
                (t_ms, 1), (t, 1000), (time_sec, 1000), (t_sec, 1000),
            ) if value is not None]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("弹幕时间格式无效") from exc
        if times and max(times) - min(times) > 1:
            raise ValueError("弹幕时间参数冲突")
        final_t_ms = max(0, min(86400000, times[0] if times else 0))
        sources = self._item_sources_map(canonical_key, allowed_library_keys)
        fk = self._annotation_file_key(file_key, sources)
        from server.domains import playback_history
        _, stamp = playback_history.check_source(self.db, canonical_key, fk, allowed_library_keys)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "INSERT INTO annotations(user_id, canonical_key, file_key, t_ms, body, created_at, source_uid,source_stamp) VALUES(?,?,?,?,?,?,?,?)",
                (user_id, canonical_key, fk, final_t_ms, clean_text, now, f"local:{uuid4().hex}", stamp),
            )
            aid = int(cur.lastrowid)
        return self._annotation_item({
            "ok": True, "id": aid, "canonical_key": canonical_key, "file_key": fk, "legacy_file_key": "",
            "t_ms": final_t_ms, "body": clean_text, "created_at": now,
        }, sources)

    def assign_annotation_version(
        self, canonical_key: str, annotation_id: int, *, file_key: str, user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        sources = self._item_sources_map(canonical_key, allowed_library_keys)
        fk = self._annotation_file_key(file_key, sources, assigning=True)
        from server.domains import playback_history
        _, stamp = playback_history.check_source(self.db, canonical_key, fk, allowed_library_keys)
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "UPDATE annotations SET file_key=?, source_stamp=?, needs_version_match=0 WHERE id=? AND user_id=? AND canonical_key=? "
                "RETURNING id, canonical_key, file_key, legacy_file_key, needs_version_match, t_ms, body, created_at",
                (fk, stamp, annotation_id, user_id, canonical_key),
            ).fetchone()
            if row is None:
                raise ValueError("弹幕不存在或不属于当前影片")
        return {"ok": True, **self._annotation_item(row, sources)}

    def delete_annotation(self, canonical_key: str, annotation_id: int, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute(
                "DELETE FROM annotations WHERE id = ? AND user_id = ? AND canonical_key = ?",
                (annotation_id, user_id, canonical_key),
            )
        return {"ok": True}

    # ------------------------------------------------------------------
    # 3. Stills Gacha Wall & Liked Stills
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_extrafanart_urls(raw_json: str) -> list[str]:
        try:
            parsed = json.loads(raw_json or "[]")
        except Exception:
            return []
        urls: list[str] = []
        if isinstance(parsed, list):
            for u in parsed:
                if isinstance(u, str) and u.strip():
                    urls.append(u.strip())
                elif isinstance(u, dict) and u.get("url"):
                    urls.append(str(u["url"]).strip())
        elif isinstance(parsed, dict):
            for v in parsed.values():
                if isinstance(v, list):
                    for u in v:
                        if isinstance(u, str) and u.strip():
                            urls.append(u.strip())
                elif isinstance(v, str) and v.strip():
                    urls.append(v.strip())
        return urls

    @staticmethod
    def _sample_still_ids(conn, joins, where, params, count, *, broad):
        query = f"SELECT DISTINCT ci.id FROM catalog_items ci{joins} WHERE {' AND '.join(where)}"
        draw = " ORDER BY RANDOM() LIMIT ?"
        if broad:
            # Draw uniformly from the narrow content_type index. Only this
            # sample needs to read the potentially large artwork column.
            # The same visibility and artwork predicates apply in both paths.
            sample = (" AND ci.id IN (SELECT id FROM catalog_items "
                      "WHERE coalesce(content_type, '') != 'clip'" + draw + ")")
            ids = [row[0] for row in conn.execute(query + sample + draw, (*params, count * 4, count))]
            if len(ids) == count:
                return ids
            # Success is symmetric in all eligible IDs. On a sparse draw,
            # discard it entirely and redraw from the original population.
        return [row[0] for row in conn.execute(query + draw, (*params, count))]

    def get_stills_gacha(
        self,
        *,
        scope: str = "all",
        scope_id: int = 0,
        scope_name: str = "",
        limit: int = 10,
        user_id: int = 1,
        allowed_item_ids: set[int] | None = None,
        exclude_item_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(36, int(limit or 10)))
        want = min(96, max(lim * 3, 24))
        if allowed_item_ids is not None and len(allowed_item_ids) == 0:
            return {"scope": scope, "id": scope_id, "items": [], "candidates": 0}
        allowed_cks: set[str] | None = None
        if scope == "favorite":
            with self.db.user_db() as uconn:
                allowed_cks = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))}
        elif scope == "watchlater":
            with self.db.user_db() as uconn:
                allowed_cks = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM watch_later WHERE user_id = ?", (user_id,))}
        elif scope == "collection" and scope_id > 0:
            with self.db.user_db() as uconn:
                allowed_cks = {
                    str(r[0])
                    for r in uconn.execute(
                        "SELECT canonical_key FROM collection_items WHERE user_id = ? AND collection_id = ?",
                        (user_id, int(scope_id)),
                    )
                }

        where = ["ci.extrafanart_json != ''", "ci.extrafanart_json != '[]'", "ci.extrafanart_json != '{}'",
                 "COALESCE(ci.content_type, '') != 'clip'"]
        params: list[Any] = []
        joins = ""
        from server.ingest.inventory import inventory_scope
        allowed = inventory_scope(self.db, user_id)
        if scope == "group" and allowed_item_ids is None:
            gid = int(scope_id or 0)
            if gid <= 0 and scope_name.strip():
                with self.db.catalog_db() as cconn:
                    gr = cconn.execute("SELECT id FROM smart_groups WHERE group_key = ?", (scope_name.strip(),)).fetchone()
                    if gr:
                        gid = int(gr["id"])
            if gid <= 0:
                return {"scope": scope, "id": scope_id, "items": [], "candidates": 0}
            joins = " JOIN group_members gm ON gm.item_id = ci.id AND gm.group_id = ?"
            params.append(gid)
        elif scope == "library":
            lib_key = scope_name.strip()
            if not lib_key and scope_id > 0:
                with self.db.catalog_db() as cconn:
                    lr = cconn.execute("SELECT library_key FROM libraries WHERE id = ?", (int(scope_id),)).fetchone()
                    if lr:
                        lib_key = str(lr["library_key"])
                if not lib_key:
                    return {"scope": scope, "id": scope_id, "items": [], "candidates": 0}
            if lib_key:
                if allowed is not None and lib_key not in allowed:
                    return {"scope": scope, "id": scope_id, "items": [], "candidates": 0}
                joins = " JOIN catalog_sources cs ON cs.item_id = ci.id AND cs.library_key = ?"
                params.append(lib_key)
        elif scope == "actor":
            if scope_id > 0:
                joins = " JOIN item_actors ia ON ia.item_id = ci.id AND ia.actor_id = ?"
                params.append(int(scope_id))
            elif scope_name:
                where.append("ci.actors_json LIKE ?")
                params.append(f'%"{scope_name}"%')
        elif scope == "tag" and scope_name:
            where.append("ci.tags_json LIKE ?")
            params.append(f'%"{scope_name}"%')
        elif scope in ("series", "studio", "publisher", "director") and scope_name:
            where.append(f"ci.{scope} = ?")
            params.append(scope_name)

        if allowed_item_ids is not None:
            where.append("ci.id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(sorted(int(x) for x in allowed_item_ids)))
        if exclude_item_ids:
            where.append("ci.id NOT IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(sorted(int(x) for x in exclude_item_ids)))

        # Scope the sample before randomisation. As in the catalog, any granted
        # copy permits the title, but a named library must itself be granted.
        if allowed is not None:
            where.append(
                "EXISTS (SELECT 1 FROM catalog_sources visible WHERE visible.item_id=ci.id "
                "AND visible.library_key IN (SELECT value FROM json_each(?)))"
            )
            params.append(json.dumps(sorted(allowed)))

        if allowed_cks is not None:
            if not allowed_cks:
                return {"scope": scope, "id": scope_id, "items": [], "candidates": 0}
            ck_list = list(allowed_cks)
            if len(ck_list) > 500:
                random.shuffle(ck_list)
                ck_list = ck_list[:500]
            ph = ",".join("?" * len(ck_list))
            where.append(f"ci.canonical_key IN ({ph})")
            params.extend(ck_list)

        with self.db.catalog_db() as cconn:
            cconn.execute("BEGIN")
            ids = self._sample_still_ids(
                cconn, joins, where, params, max(lim * 2, 48),
                broad=scope == "all" and allowed_item_ids is None and allowed is None,
            )
            rows = list(cconn.execute(
                "SELECT id,canonical_key,number,actors_json,tags_json,extrafanart_json FROM catalog_items "
                "WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))) if ids else []
        random.shuffle(rows)

        lanes: list[tuple[int, str, str, list[str]]] = []
        for r in rows:
            ck = str(r["canonical_key"])
            if scope == "tag" and scope_name and scope_name not in json.loads(r["tags_json"] or "[]"):
                continue
            if scope == "actor" and not scope_id and scope_name and scope_name not in json.loads(r["actors_json"] or "[]"):
                continue
            urls = [u for u in self._extract_extrafanart_urls(str(r["extrafanart_json"] or "[]"))
                    if scene_art.valid_ref(u)]
            if urls:
                random.shuffle(urls)
                lanes.append((int(r["id"]), ck, str(r["number"] or ck), urls))
            if len(lanes) >= want:
                break

        rounds = 4
        dimensions = {}
        # At most 72 lanes x 4 rounds. Fetch just those exact compound keys,
        # not every still and its attributes for every sampled title.
        pairs = {(ck, ref) for _, ck, _, urls in lanes for ref in urls[:rounds]}
        if pairs:
            values = ",".join("(?,?)" for _ in pairs)
            with self.db.user_db() as uconn:
                for ck, ref, raw in uconn.execute(
                    "SELECT canonical_key,still_ref,attrs_json FROM still_attrs "
                    f"WHERE (canonical_key,still_ref) IN (VALUES {values})",
                    tuple(value for pair in pairs for value in pair),
                ):
                    try:
                        attrs = json.loads(raw or "{}")
                        w, h = int(attrs.get("w") or 0), int(attrs.get("h") or 0)
                        if w > 0 and h > 0:
                            dimensions[(ck, ref)] = (w, h)
                    except (ValueError, TypeError, AttributeError):
                        continue
        preferred: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        fallback: list[dict[str, Any]] = []
        for round_no in range(rounds):
            for iid, ck, num, urls in lanes:
                if round_no < len(urls):
                    u = urls[round_no]
                    dims = dimensions.get((ck, u))
                    known = bool(dims and dims[0] > 0 and dims[1] > 0)
                    ratio = round(dims[0] / float(dims[1]), 3) if known else 0.0
                    bucket = (unknown if not known else fallback if
                              dims[1] > dims[0] * 1.05 or dims[0] < 320 or dims[1] < 180 else preferred)
                    bucket.append({
                        "id": iid, "canonical_key": ck, "number": num,
                        "url": u, "ratio": ratio,
                    })
                    if len(preferred) >= lim:
                        break
            if len(preferred) >= lim:
                break
        items = (preferred + unknown + fallback)[:lim]
        # Signing a local still may resolve and stat the image and its WebP
        # sibling. Only the final selection needs that work.
        for item in items:
            item["url"] = self._pub_url(item["url"])
        return {"scope": scope, "id": scope_id, "items": items, "candidates": len(lanes)}

    def list_liked_stills(
        self,
        *,
        limit: int = 200,
        offset: int = 0,
        order: str = "recent",
        user_id: int = 1,
        hidden_items=(),
    ) -> dict[str, Any]:
        lim = max(1, min(200, int(limit or 200)))
        off = max(0, int(offset or 0))
        ord_sql = "RANDOM()" if order == "random" else "created_at DESC, rowid DESC"
        from server.ingest.inventory import inventory_scope, owned_condition
        from server.domains.personal_memory import pick_url
        allowed = inventory_scope(self.db, user_id)
        filters = "user_id=? AND url NOT LIKE 'legacy:pick:%'"
        args = (user_id,)
        if hidden_items:
            with self.db.catalog_for_user(user_id) as conn:
                hidden_keys = [row[0] for row in conn.execute(
                    "SELECT canonical_key FROM catalog_items WHERE id IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(hidden_items)),),
                )]
            filters += " AND canonical_key NOT IN (SELECT value FROM json_each(?))"
            args += (json.dumps(hidden_keys),)
        if allowed is not None:
            where, params = owned_condition(allowed)
            with self.db.catalog_db() as conn:
                keys = [row[0] for row in conn.execute(
                    "SELECT ci.canonical_key FROM catalog_items ci WHERE " + where, params,
                )]
            filters += " AND canonical_key IN (SELECT value FROM json_each(?))"
            args += (json.dumps(keys),)
        with self.db.user_db() as uconn:
            total = int(uconn.execute("SELECT COUNT(*) FROM still_likes WHERE " + filters, args).fetchone()[0])
            rows = uconn.execute(
                f"SELECT canonical_key, url, ratio, created_at FROM still_likes "
                f"WHERE {filters} ORDER BY {ord_sql} LIMIT ? OFFSET ?",
                (*args, lim, off),
            ).fetchall()
        cks = list({str(r["canonical_key"]) for r in rows})
        meta: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for cr in cconn.execute(
                        f"SELECT id, canonical_key, number, title FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        meta[str(cr["canonical_key"])] = dict(cr)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            m = meta.get(ck) or {}
            raw = str(r["url"])
            frame = re.fullmatch(r"/api/user/highlights/pick/(\d+)/(\d+)\.jpg(?:\?.*)?", raw)
            items.append({
                "id": int(m.get("id") or 0),
                "canonical_key": ck,
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "url": pick_url(int(frame[1]), int(frame[2])) if frame else self._pub_url(raw),
                "ratio": round(float(r["ratio"] or 0.0), 3),
                "created_at": str(r["created_at"]),
            })
        return {"items": items, "total": total, "offset": off, "limit": lim, "order": order}

    def set_still_like(
        self,
        canonical_key: str,
        url: str,
        *,
        ratio: float = 0.0,
        liked: bool = True,
        user_id: int = 1,
    ) -> dict[str, Any]:
        u = (url or "").strip()
        if not u or len(u) > 2048:
            raise ValueError("剧照地址无效")
        r_val = float(ratio) if (0.1 <= float(ratio or 0.0) <= 10.0) else 0.0
        with self.db.user_db() as uconn:
            identity = still_url_identity(self._pub_url(u))
            existing = [str(row[0]) for row in uconn.execute(
                "SELECT url FROM still_likes WHERE user_id = ? AND canonical_key = ?", (user_id, canonical_key)
            ) if still_url_identity(self._pub_url(str(row[0]))) == identity]
            if liked and existing:
                uconn.execute("UPDATE still_likes SET ratio=? WHERE user_id=? AND canonical_key=? AND url=?",
                              (r_val, user_id, canonical_key, existing[0]))
                duplicates = existing[1:]
            else:
                duplicates = existing
                if liked:
                    uconn.execute(
                        "INSERT INTO still_likes(user_id, canonical_key, url, ratio, created_at) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(user_id, canonical_key, url) DO UPDATE SET ratio=excluded.ratio",
                        (user_id, canonical_key, u, r_val, utc_now_iso()),
                    )
            if duplicates:
                uconn.executemany("DELETE FROM still_likes WHERE user_id=? AND canonical_key=? AND url=?",
                                  [(user_id, canonical_key, old) for old in duplicates])
            total = int(uconn.execute("SELECT COUNT(*) FROM still_likes WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "liked": liked, "total": total}

    # ------------------------------------------------------------------
    # 4. Covers (`cover`, `cover-any`, 16:9 wide companion, animated GIF)
    # ------------------------------------------------------------------

    def upload_item_cover(self, canonical_key: str, data: str, ext: str = "", *, user_id: int = 1,
                          selected_frame: bool = False) -> dict[str, Any]:
        if selected_frame and len(data) > 3_000_000:
            raise ValueError("这张画面太大，请换一帧。")
        blob, real_ext = decode_base64_image(data, ext)
        if selected_frame:
            # Explicit player pick. Use the displayed frame only, never read a
            # movie and never lock scraping or replace an existing personal cover.
            with Image.open(io.BytesIO(blob)) as frame:
                if frame.format != "JPEG" or max(frame.size) > 1600 or min(frame.size) < 2:
                    raise ValueError("请使用播放器中的有效画面。")
                frame.load()
                wide = build_wide_jpeg(frame)
            with self.db.user_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("SELECT 1 FROM meta_override WHERE user_id=? AND canonical_key=? AND cover!='' "
                                "UNION ALL SELECT 1 FROM cover_override WHERE user_id=? AND kind IN ('film','item') "
                                "AND key=? AND url!=''", (user_id, canonical_key, user_id, canonical_key)).fetchone():
                    raise FileExistsError
                url = "/api/user/photo/" + self._save_photo(blob, real_ext)
                wide_url = "/api/user/photo/" + self._save_photo(wide, "jpg")
                conn.execute(
                    "INSERT INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) "
                    "VALUES(?, ?, '{}', ?, ?, ?) ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                    "cover=excluded.cover, wide=excluded.wide, updated_at=excluded.updated_at",
                    (user_id, canonical_key, url, wide_url, utc_now_iso()),
                )
            return {"canonical_key": canonical_key, "url": self._pub_url(url), "wide": self._pub_url(wide_url)}
        fname = self._save_photo(blob, real_ext)
        url = f"/api/user/photo/{fname}"
        wide_url = ""
        try:
            with Image.open(io.BytesIO(blob)) as im:
                w_bytes = build_wide_jpeg(im)
            w_name = self._save_photo(w_bytes, "jpg")
            wide_url = f"/api/user/photo/{w_name}"
        except Exception:
            wide_url = url
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) "
                "VALUES(?, ?, '{}', ?, ?, ?) ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                "cover=excluded.cover, wide=excluded.wide, updated_at=excluded.updated_at",
                (user_id, canonical_key, url, wide_url, now),
            )
        # Lock poster in catalog_items so re-scraping never overwrites user cover
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if row:
                locks = set(json.loads(row["locked_fields_json"] or "[]")) | {"poster"}
                cconn.execute(
                    "UPDATE catalog_items SET locked_fields_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(sorted(locks)), now, row["id"]),
                )
        return {"canonical_key": canonical_key, "url": self._pub_url(url), "wide": self._pub_url(wide_url)}

    def delete_item_cover(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT fields_json FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
            if row:
                fields = json.loads(row["fields_json"] or "{}")
                if fields:
                    uconn.execute(
                        "UPDATE meta_override SET cover = '', wide = '', updated_at = ? WHERE user_id = ? AND canonical_key = ?",
                        (utc_now_iso(), user_id, canonical_key),
                    )
                else:
                    uconn.execute(
                        "DELETE FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                        (user_id, canonical_key),
                    )
        return {"canonical_key": canonical_key, "cover": ""}

    def get_cover_any(self, kind: str, key: str, *, user_id: int = 1) -> dict[str, Any]:
        if kind not in COVER_KINDS:
            raise ValueError(f"不支持的封面类别：{kind}")
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT url, wide FROM cover_override WHERE user_id = ? AND kind = ? AND key = ?",
                (user_id, kind, key),
            ).fetchone()
        return {
            "kind": kind,
            "key": key,
            "url": self._pub_url(str(row["url"])) if row else "",
            "wide": self._pub_url(str(row["wide"])) if row else "",
        }

    def upload_cover_any(self, kind: str, key: str, data: str, ext: str = "", *, user_id: int = 1) -> dict[str, Any]:
        if kind not in COVER_KINDS:
            raise ValueError(f"不支持的封面类别：{kind}")
        blob, real_ext = decode_base64_image(data, ext)
        fname = self._save_photo(blob, real_ext)
        url = f"/api/user/photo/{fname}"
        wide_url = ""
        try:
            with Image.open(io.BytesIO(blob)) as im:
                w_bytes = build_wide_jpeg(im)
            wide_url = f"/api/user/photo/{self._save_photo(w_bytes, 'jpg')}"
        except Exception:
            wide_url = url
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO cover_override(user_id, kind, key, url, wide, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(user_id, kind, key) DO UPDATE SET url=excluded.url, wide=excluded.wide, updated_at=excluded.updated_at",
                (user_id, kind, key, url, wide_url, utc_now_iso()),
            )
        return {"kind": kind, "key": key, "url": self._pub_url(url), "wide": self._pub_url(wide_url)}

    def delete_cover_any(self, kind: str, key: str, *, user_id: int = 1) -> dict[str, Any]:
        if kind not in COVER_KINDS:
            raise ValueError(f"不支持的封面类别：{kind}")
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "DELETE FROM cover_override WHERE user_id = ? AND kind = ? AND key = ?",
                (user_id, kind, key),
            )
        return {"kind": kind, "key": key, "removed": cur.rowcount}

    def _load_local_images(self, paths: list[str], limit: int) -> list[Image.Image]:
        out: list[Image.Image] = []
        for raw in paths:
            if not raw or raw.startswith(("http://", "https://")):
                continue
            p = Path(raw)
            if p.is_file():
                try:
                    with Image.open(p) as im:
                        out.append(im.convert("RGB"))
                except Exception:
                    continue
            if len(out) >= limit:
                break
        return out

    def build_item_cover_gif(
        self,
        canonical_key: str,
        *,
        count: int = 6,
        duration: int = 700,
        width: int = 320,
        user_id: int = 1,
    ) -> dict[str, Any]:
        cnt = max(2, min(8, int(count or 6)))
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, poster_path, fanart_path, extrafanart_json FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        if not row:
            raise FileNotFoundError(f"影片 {canonical_key} 不存在")
        cands = [str(u) for u in json.loads(row["extrafanart_json"] or "[]")]
        if row["poster_path"]:
            cands.append(str(row["poster_path"]))
        if row["fanart_path"]:
            cands.append(str(row["fanart_path"]))
        imgs = self._load_local_images(cands, cnt)
        if not imgs:
            raise ValueError("该影片暂无可用于合成动态封面的本地图片")
        gif_bytes, first_frame = build_animated_gif(imgs, duration=duration, width=width, max_frames=cnt)
        fname = self._save_photo(gif_bytes, "gif")
        url = f"/api/user/photo/{fname}"
        wide_url = f"/api/user/photo/{self._save_photo(build_wide_jpeg(first_frame), 'jpg')}"
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) "
                "VALUES(?, ?, '{}', ?, ?, ?) ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                "cover=excluded.cover, wide=excluded.wide, updated_at=excluded.updated_at",
                (user_id, canonical_key, url, wide_url, utc_now_iso()),
            )
        return {"id": int(row["id"]), "url": url, "wide": wide_url, "frames": len(imgs), "bytes": len(gif_bytes)}

    def build_facet_cover_gif(
        self,
        kind: str,
        key: str,
        *,
        count: int = 6,
        duration: int = 900,
        width: int = 320,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        if kind not in COVER_KINDS:
            raise ValueError(f"不支持的封面类别：{kind}")
        cnt = max(2, min(8, int(count or 6)))
        cands: list[str] = []
        with self.db.catalog_db() as cconn:
            if kind == "library":
                lib_key = key
                if key.startswith("lib-") and key[4:].isdigit():
                    lr = cconn.execute("SELECT library_key FROM libraries WHERE id = ?", (int(key[4:]),)).fetchone()
                    if lr:
                        lib_key = str(lr["library_key"])
                if allowed_library_keys is not None and lib_key not in allowed_library_keys:
                    raise ValueError("当前账号未被授权访问该媒体库")
                for r in cconn.execute(
                    "SELECT DISTINCT ci.poster_path FROM catalog_items ci "
                    "JOIN catalog_sources cs ON cs.item_id = ci.id "
                    "WHERE cs.library_key = ? AND ci.poster_path != '' "
                    "ORDER BY ci.release_date DESC, ci.id DESC LIMIT ?",
                    (lib_key, cnt + 8),
                ):
                    cands.append(str(r["poster_path"]))
            else:
                for r in cconn.execute(
                    "SELECT poster_path, actors_json, tags_json, series, studio FROM catalog_items "
                    + ("WHERE EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?))) " if allowed_library_keys is not None else "")
                    + "ORDER BY release_date DESC, id DESC", (json.dumps(sorted(allowed_library_keys)),) if allowed_library_keys is not None else ()
                ):
                    hit = (
                        (kind == "series" and str(r["series"] or "") == key)
                        or (kind == "studio" and str(r["studio"] or "") == key)
                        or (kind == "tag" and key in json.loads(r["tags_json"] or "[]"))
                        or (kind == "actor" and any(key in str(a) for a in json.loads(r["actors_json"] or "[]")))
                    )
                    if hit and r["poster_path"]:
                        cands.append(str(r["poster_path"]))
                    if len(cands) >= cnt + 4:
                        break
        imgs = self._load_local_images(cands, cnt)
        if not imgs:
            raise ValueError(f"分类 {kind}:{key} 暂无可用于合成动态封面的本地封面")
        gif_bytes, first_frame = build_animated_gif(imgs, duration=duration, width=width, max_frames=cnt)
        url = f"/api/user/photo/{self._save_photo(gif_bytes, 'gif')}"
        wide_url = f"/api/user/photo/{self._save_photo(build_wide_jpeg(first_frame), 'jpg')}"
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO cover_override(user_id, kind, key, url, wide, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(user_id, kind, key) DO UPDATE SET url=excluded.url, wide=excluded.wide, updated_at=excluded.updated_at",
                (user_id, kind, key, url, wide_url, utc_now_iso()),
            )
        return {"kind": kind, "key": key, "url": url, "wide": wide_url, "frames": len(imgs), "bytes": len(gif_bytes)}

    # ------------------------------------------------------------------
    # 5. Multi-Version Signed Streams, Stream Choice & PlayCache
    # ------------------------------------------------------------------

    def list_streams(
        self,
        canonical_key: str,
        *,
        source_label: str = "avera.local",
        sign_play_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Return multi-version streams with short-lived HMAC-signed playback URLs (NEVER query ?token=)."""
        with self.db.catalog_db() as cconn:
            item = cconn.execute(
                "SELECT id FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
            if not item:
                return {"items": [], "source": source_label, "metadata_id": 0}
            iid = int(item["id"])
            lib_names = {str(r["library_key"]): str(r["name"]) for r in cconn.execute("SELECT library_key, name FROM libraries")}
            srcs = cconn.execute(
                "SELECT * FROM catalog_sources WHERE item_id = ? ORDER BY id ASC",
                (iid,),
            ).fetchall()

            from server.scraper.recycle_state import visible_sources
            srcs = visible_sources(cconn, canonical_key, srcs)
            visible = [s for s in srcs if allowed_library_keys is None or str(s["library_key"] or "") in allowed_library_keys]
            facts = {}
            if any(s["duration_sec"] <= 0 and not s["is_strm"] for s in visible):
                from server.domains.file_facts import details
                facts = details(cconn, iid, visible, allowed_library_keys, db=self.db)

        out: list[dict[str, Any]] = []
        parts = part_fields(visible)
        for s in visible:
            sid = int(s["id"])
            fp = str(s["file_path"] or "")
            name = source_filename(fp) or f"source-{sid}"
            vtags = json.loads(s["version_tags_json"] or "[]")
            mi = json.loads(s["media_info_json"] or "{}")
            urls = sign_play_fn(sid) if sign_play_fn else {}
            avail = bool(s["is_online"])
            duration = s["duration_sec"]
            if duration <= 0 and not s["is_strm"]:
                duration = facts[sid]["seconds"] or 0
            out.append({
                "key": f"f{sid}",
                "file_id": sid,
                **parts.get(sid, {}),
                "name": name,
                "size": int(s["file_size"] or 0),
                "duration": round(float(duration or 0), 1),
                "definition": str(mi.get("definition") or ("4K" if "4K" in vtags else "")),
                "has_subtitle": bool(s["has_external_sub"]) or ("中字" in vtags),
                "library": lib_names.get(str(s["library_key"]), str(s["library_key"] or "")),
                "content_type": "video/mp4",
                "available": avail,
                "detail": (("云端来源 · 可尝试播放" if avail else "云端来源待更新") if s["is_strm"] else
                           ("在线可播" if avail else "离线（冷盘未挂载）")),
                "url": urls.get("play_direct", ""),
                "remux_url": urls.get("play_remux", ""),
            })
        out.sort(key=lambda x: (0 if x["available"] else 1, -x["size"]))
        order_parts(out, online="available")
        return {"items": out, "source": source_label, "metadata_id": iid,
                "canonical_key": canonical_key, "parts_resolved": True}

    def get_stream_choice(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            r = uconn.execute(
                "SELECT file_key, updated_at FROM stream_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        return {
            "canonical_key": canonical_key,
            "file_key": str(r["file_key"]) if r else "",
            "updated_at": str(r["updated_at"]) if r else "",
        }

    def set_stream_choice(self, canonical_key: str, file_key: str, *, user_id: int = 1) -> dict[str, Any]:
        fk = (file_key or "").strip()[:64]
        with self.db.user_db() as uconn:
            if not fk:
                uconn.execute(
                    "DELETE FROM stream_choice WHERE user_id = ? AND canonical_key = ?",
                    (user_id, canonical_key),
                )
            else:
                uconn.execute(
                    "INSERT INTO stream_choice(user_id, canonical_key, file_key, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET file_key=excluded.file_key, updated_at=excluded.updated_at",
                    (user_id, canonical_key, fk, utc_now_iso()),
                )
        return {"ok": True, "canonical_key": canonical_key, "file_key": fk}

    def get_playcache_status(self) -> dict[str, Any]:
        used_b, files_n = self._dir_usage(self.play_cache.cache_dir)
        budget_mb = int(self.play_cache.max_bytes // 1048576)
        return {
            "enabled": budget_mb > 0,
            "used_mb": round(used_b / 1048576.0, 1),
            "budget_mb": budget_mb,
            "files": files_n,
            "dir": str(self.play_cache.cache_dir),
            "remote_used_mb": round(used_b / 1048576.0, 1),
            "remote_budget_mb": budget_mb,
            "local_used_mb": 0.0,
            "local_budget_mb": 128,
        }

    def update_playcache_settings(self, remote_mb: int) -> dict[str, Any]:
        mb = int(remote_mb)
        if mb < 0 or mb > 65536:
            raise ValueError("remote_mb 必须在 0–65536 之间")
        self.play_cache.max_bytes = max(16, mb) * 1048576 if mb > 0 else 0
        if mb > 0:
            self.play_cache.prune()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES('playcache_mb', ?, 0, ?)",
                (json.dumps({"remote_mb": mb}), utc_now_iso()),
            )
        return {"ok": True, "remote_mb": mb}

    def clear_playcache(self) -> dict[str, Any]:
        removed = 0
        if self.play_cache.cache_dir.is_dir():
            for p in list(self.play_cache.cache_dir.rglob("*.bin")):
                try:
                    p.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return {"ok": True, "remote_removed": removed, "local_removed": 0}
