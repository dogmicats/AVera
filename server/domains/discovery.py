"""M3.5a Discovery, Facets, Virtual Facets, Actors, Item Relations, Curation & Home Pool Domain Service.

All data operations center on `canonical_key` across AVera's dual SQLite databases (`catalog.db` + `user.db`).
Inherits real legacy formulas from `amane-user/api/{home,item,meta,virtual}.py` and
`extensions/public/{facets,actors,collections,watch_later,ratings}/server_ext.py` while fixing known legacy bugs.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import random
import re
import zlib
import os
import io
import time
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import cached_property, lru_cache
from itertools import chain, islice

import httpx

from server.plugins.site_adapters import sites
from PIL import Image
from server.domains import playback_history
from server.cache import TTLCache
from server.ai.vision import _is_placeholder_bytes, public_fetch, wiki_image
from server.media.image_proxy import ALLOWED_IMAGE_EXTS
from server.domains.actor_warmup import ActorWarmup
from server.media.live_portrait import (
    LIVE_PORTRAIT_VERSION, PORTRAIT_STILL_VERSION, allowed_portrait_ids, portrait_image_ids,
    delete_actor_live_portrait, generate_actor_live_portrait,
    get_live_portrait_path, local_actor_films,
)
from server.media.portrait_verify import extract_face_features, inspect_portrait_bytes, verify_actor_identity
from collections import Counter
from pathlib import Path
from typing import Any, Callable, NamedTuple

from server.ai.search_and_curate import SearchAndCurateService
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.personal_catalog import FIRST_PERSONAL_ID
from server.db.text_norm import norm_query
from server.db.packed_rows import packed_rows
from server.domains.query_builder import UnifiedQueryBuilder, _age_at_release, _best_score_of, _parse_str_csv
from server.media.classifier import catalog_content_type, content_type_filter
from server.providers.base import compute_marks

# Match Python str.strip() including non-ASCII whitespace.
_STRIP_CHARS = '\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
FACET_KINDS = ("tag", "series", "studio", "publisher", "director", "user_tag")
RATING_KINDS = {"tag", "series", "studio", "publisher", "director", "actor"}
MAX_COLLECTIONS = 60
MAX_COLLECTION_NAME = 24
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
_PREFIX_EXTRACT_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9]{1,11})[\s_-]")
_ALLOWED_IMG_EXTS = {"jpg", "png", "webp", "gif"}
_POOL_ART = re.compile(r"/api/v1/pool/art/[0-9]{1,19}/[0-9a-f]{32}")


def _sample_art(iid: int, poster: str, fanart: str = "") -> bool | str:
    """Keep only the presence of shared art or an account-checked relative URL."""
    if isinstance(poster, str) and poster.startswith("/api/v1/pool/art/"):
        # A merged work may have a shared ID and a different personal artwork ID.
        if _POOL_ART.fullmatch(poster):
            return poster
        return False
    return iid < FIRST_PERSONAL_ID and bool(poster or fanart)


def _sample_url(sign_fn, iid: int, art: bool | str) -> str:
    if not sign_fn or not art:
        return ""
    # Never make a private picture accessible through a shareable signature.
    return art if isinstance(art, str) else sign_fn(iid).get("thumb_md", "")


class _FacetMembers(list):
    """Built once in release order. Signatures stay outside this snapshot."""

    @cached_property
    def summary(self):
        # Keep an extra related tag so the tag page can omit its own label.
        # Iteration order breaks ties in both counters.
        tags = Counter(chain.from_iterable(member[3] for member in self))
        prefixes = Counter(member[2] for member in self if member[2])
        return tuple(tags.most_common(6)), tuple(p for p, _ in prefixes.most_common(3))


class _FacetWork(NamedTuple):
    member: tuple[int, bool | str, str, tuple[str, ...]]
    release: str
    ingest: str
    series: str
    studio: str
    publisher: str
    director: str
    user_tags: tuple[str, ...]


def stable_facet_id(kind: str, name: str) -> int:
    """Deterministic positive 31-bit integer ID for a `(kind, name)` facet (0 reserved for virtual)."""
    val = zlib.crc32(f"{kind}:{name}".encode("utf-8")) & 0x7FFFFFFF
    return val or 1


def sniff_image_ext(blob: bytes, hint_ext: str = "") -> str:
    ext = (hint_ext or "").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    if ext in _ALLOWED_IMG_EXTS:
        return ext
    if blob.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "webp"
    if blob.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return ""


def decode_base64_image(data: str, ext_hint: str = "") -> tuple[bytes, str]:
    raw = (data or "").strip()
    if not raw:
        raise ValueError("图片数据不能为空")
    if raw.startswith("data:") and "," in raw:
        header, raw = raw.split(",", 1)
        if not ext_hint:
            if "png" in header:
                ext_hint = "png"
            elif "webp" in header:
                ext_hint = "webp"
            elif "gif" in header:
                ext_hint = "gif"
            elif "jpeg" in header or "jpg" in header:
                ext_hint = "jpg"
    try:
        blob = base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise ValueError("Base64 图片解码失败") from exc
    if not blob:
        raise ValueError("解码后图片为空")
    if len(blob) > MAX_UPLOAD_BYTES:
        raise ValueError("图片大小超过 12 MiB 上限")
    ext = sniff_image_ext(blob, ext_hint)
    if not ext:
        raise ValueError("不支持的图片格式（仅支持 jpg/png/webp/gif）")
    return blob, ext


GF_INDEX_URL = "https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Filetree.json"
GF_CDN = "https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Content"
GF_TTL = 24 * 3600


def _parse_gf_raw(raw: str) -> tuple[dict, dict]:
    data = json.loads(raw)
    by_name: dict = {}
    by_compact: dict = {}
    for company, files in (data.get("Content") or {}).items():
        if not isinstance(files, dict):
            continue
        for key, real in files.items():
            if not isinstance(real, str):
                continue
            stem = os.path.splitext(str(key))[0]
            name = stem
            tail = stem.rsplit("-", 1)
            if len(tail) == 2 and tail[1].isdigit():
                name = tail[0]
            url = f"{GF_CDN}/{urllib.parse.quote(company)}/{urllib.parse.quote(real.split('?')[0])}"
            by_name.setdefault(name, []).append(url)
            ck = name.replace(" ", "")
            if ck != name:
                by_compact.setdefault(ck, []).append(url)
            else:
                by_compact.setdefault(ck, []).append(url)
    return by_name, by_compact


def _calc_dhash_img(im: Image.Image) -> int:
    g = im.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = list(g.tobytes())
    h = 0
    bit = 0
    for row in range(8):
        off = row * 9
        for col in range(8):
            if px[off + col] > px[off + col + 1]:
                h |= (1 << bit)
            bit += 1
    return h


def _calc_color_sig(im: Image.Image) -> tuple[float, ...]:
    small = im.convert("HSV").resize((32, 32), Image.Resampling.BILINEAR)
    raw = small.tobytes()
    h_bins = [0.0] * 12
    s_bins = [0.0] * 4
    v_bins = [0.0] * 4
    for i in range(0, len(raw), 3):
        h_bins[min(11, raw[i] * 12 // 256)] += 1.0
        s_bins[min(3, raw[i + 1] * 4 // 256)] += 1.0
        v_bins[min(3, raw[i + 2] * 4 // 256)] += 1.0
    vec = h_bins + s_bins + v_bins
    norm = sum(x * x for x in vec) ** 0.5
    if norm <= 1e-6:
        return tuple(0.0 for _ in vec)
    return tuple(round(x / norm, 4) for x in vec)


def _calc_photo_fp_bytes(blob: bytes) -> dict[str, Any] | None:
    try:
        with Image.open(io.BytesIO(blob)) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            if w < 16 or h < 16:
                return None
            full_dh = _calc_dhash_img(rgb)
            mx = max(1, int(round(w * 0.12)))
            my = max(1, int(round(h * 0.12)))
            if w - 2 * mx >= 16 and h - 2 * my >= 16:
                center = rgb.crop((mx, my, w - mx, h - my))
            else:
                center = rgb
            center_dh = _calc_dhash_img(center)
            color = _calc_color_sig(rgb)
        return {
            "full": full_dh,
            "center": center_dh,
            "color": color,
            "w": w,
            "h": h,
        }
    except Exception:
        return None


def _calc_dhash_bytes(blob: bytes) -> int | None:
    fp = _calc_photo_fp_bytes(blob)
    return fp["full"] if fp else None


def _dhash_hamming(a: int | None, b: int | None) -> int:
    if a is None or b is None:
        return 64
    return (int(a) ^ int(b)).bit_count()


def _color_cos(a: tuple[float, ...] | list[float], b: tuple[float, ...] | list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(float(x) * float(y) for x, y in zip(a, b))


def _is_visual_dup(fp_a: dict[str, Any] | None, fp_b: dict[str, Any] | None) -> bool:
    if not fp_a or not fp_b:
        return False
    d_full = _dhash_hamming(fp_a.get("full"), fp_b.get("full"))
    d_center = _dhash_hamming(fp_a.get("center"), fp_b.get("center"))
    if d_full > 13 and d_center > 10:
        return False  # No colour score can pass any of the four rules below.
    ccos = _color_cos(fp_a.get("color") or (), fp_b.get("color") or ())
    # 1. Exact / near-exact full-frame match (same image or light JPEG recompress)
    if d_full <= 6 and ccos >= 0.80:
        return True
    # 2. Both full & center closely match with strong color consistency
    if d_full <= 10 and d_center <= 10 and ccos >= 0.88:
        return True
    # 3. Border-cropped / slightly resized copy of the SAME photo
    if d_center <= 6 and ccos >= 0.93:
        return True
    if (d_full <= 13 or d_center <= 10) and ccos >= 0.96:
        return True
    return False


# One optional parallel read across all actor requests. Busy callers run
# inline rather than joining a queue behind unrelated images.
_image_slot = threading.BoundedSemaphore(1)
_image_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="actor-image")


def _read_pair(read, pair):
    if len(pair) != 2 or not _image_slot.acquire(blocking=False):
        return list(map(read, pair))
    try:
        second = _image_worker.submit(copy_context().run, read, pair[1])
    except RuntimeError:
        _image_slot.release()
        return list(map(read, pair))
    second.add_done_callback(lambda _: _image_slot.release())
    return read(pair[0]), second.result()


# Same size and lifetime as the original LRU, but simultaneous profile
# and photo-tab requests decode each version only once.
_photo_fingerprints = TTLCache(float("inf"), 6000)


def _photo_stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _file_photo_fp(path: Path, stamp: tuple) -> dict[str, Any] | None:
    with path.open("rb") as fh:
        data = fh.read(12 << 20)
        if _photo_stamp(path.stat()) != stamp:
            raise OSError("Photo changed during fingerprinting")
    return _calc_photo_fp_bytes(data)


def _photo_fp(path: Path | None) -> dict[str, Any] | None:
    if not path:
        return None
    try:
        stamp = _photo_stamp(path.stat())
        return _photo_fingerprints.get_or_create(
            (path,), lambda: _file_photo_fp(path, stamp), version=stamp, shared=True)
    except OSError:
        return None


def _photo_hash(path: Path | None) -> int | None:
    fp = _photo_fp(path)
    return fp["full"] if fp else None


_GALLERY_REJECT_URL_RE = re.compile(
    r"(pics\.dmm\.co\.jp/(?:mono/movie|digital/video|digital/amateur)|"
    r"/(?:pl|ps|pt)\.jpg(?:$|\?)|javbus\.|javdb\.|dmm\.co\.jp/mono/movie|"
    r"newsweek\.com|techcrunch\.com|ndtvimg\.com|brightspotcdn\.com|reuters\.com|"
    r"gettyimages|shutterstock|istockphoto|alamy\.com|apnews\.com|bbc\.co|cnn\.com|"
    r"nytimes\.com|theguardian\.com|forbes\.com|yahoo\.com/news|news\.yahoo\.|"
    r"bookoff\.co\.jp|auctions\.c\.yimg\.jp|auctions\.afimg\.jp|img\.fril\.jp|"
    r"mercari|m\.media-amazon\.com|ssl-images-amazon\.com|baseec-img-mng\.akamaized\.net|"
    r"rakuten\.co\.jp|shopping\.c\.yimg\.jp|item\.shopping\.c\.yimg\.jp|"
    r"summary_product_image|rss_news|bakusai\.com|sexy-tour\.jp|/tour/|oricon\.co\.jp/upimg/news|prtimes\.jp|"
    r"trump|biden|harris|election|politics|app-store|"
    r"logo|favicon|sprite|banner|placeholder|now_printing|default_avatar|icon[_-])",
    re.I,
)


def _is_clean_lifestyle_url(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")) or len(u) > 700:
        return False
    if _GALLERY_REJECT_URL_RE.search(u):
        return False
    return True


def _build_actor_match_tokens(name: str, aliases: list[str], handles: list[str] | None = None) -> tuple[list[str], list[tuple[str, str]]]:
    """构建严格演员名/别名/官号匹配词表（防新闻侧边栏/无关人物/同名噪声混入写真墙）。"""
    exact_tokens: list[str] = []
    word_pairs: list[tuple[str, str]] = []
    raw_names = [name] + list(aliases or []) + list(handles or [])
    seen: set[str] = set()
    for raw in raw_names:
        s = (raw or "").strip().lstrip("@")
        if not s:
            continue
        low = s.lower()
        compact = re.sub(r"[\s_\-・·　]+", "", low)
        # Skip overly short ambiguous 1-char names
        if len(compact) >= 2 and compact not in seen:
            seen.add(compact)
            exact_tokens.append(compact)
        if low != compact and len(low) >= 2 and low not in seen:
            seen.add(low)
            exact_tokens.append(low)
        # Split ASCII romaji names (e.g. "Miu Shiromine" -> ("miu", "shiromine"))
        parts = [p for p in re.split(r"[\s_\-]+", low) if re.fullmatch(r"[a-z]{2,20}", p)]
        if len(parts) == 2:
            pair = (parts[0], parts[1])
            if pair not in word_pairs:
                word_pairs.append(pair)
    return exact_tokens, word_pairs


def _result_matches_actor(text_blob: str, exact_tokens: list[str], word_pairs: list[tuple[str, str]]) -> bool:
    if not text_blob or not exact_tokens:
        return False
    low = urllib.parse.unquote(text_blob).lower()
    compact = re.sub(r"[\s_\-・·　]+", "", low)
    for tok in exact_tokens:
        if tok in low or tok in compact:
            return True
    for a, b in word_pairs:
        if a in low and b in low:
            return True
    return False


def _is_gif(url: str) -> bool:
    return url.partition("?")[0].lower().endswith(".gif")


@lru_cache(maxsize=1024)
def _has_motion(path: Path, mtime_ns: int) -> bool:
    try:
        with Image.open(path) as img:
            if img.format != "GIF":
                return False
            img.seek(5)
            return True
    except (EOFError, OSError, ValueError, Image.DecompressionBombError):
        return False


def _portrait_rejection(blob: bytes, gif: bool, refs: list[Any], assets_dir: Path) -> str:
    info = inspect_portrait_bytes(blob)
    if not info["ok"]:
        return info["reject_reason"]
    if gif and not info["is_animated"]:
        return "static_gif"
    matches, _ = verify_actor_identity(refs, info["best_bgr"], info["all_faces"], assets_dir)
    return "" if matches else "identity_mismatch"


def _sns_link(platform, url, handle="", label="", verified=1):
    platform = platform.strip().lower()
    platform = "x" if platform == "twitter" else platform
    labels = {"x": "X / Twitter", "minnano": "公式百科", "instagram": "Instagram",
              "wiki": "Wiki", "homepage": "官网"}
    if not platform:
        raise ValueError("请填写平台名称")
    if platform in ("x", "instagram") and verified:
        if url.startswith(("https://", "http://")):
            parts = urllib.parse.urlsplit(url)
            allowed = ("twitter.com", "x.com") if platform == "x" else ("instagram.com",)
            if (parts.hostname or "").removeprefix("www.").removeprefix("mobile.") not in allowed:
                raise ValueError("账号链接与平台不匹配")
            value = parts.path.strip("/")
        else:
            value = url or handle
        value = value.lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_.]{1,60}", value):
            raise ValueError("请填写有效的官方账号")
        handle = handle or "@" + value
        url = f"https://x.com/{value}" if platform == "x" else f"https://www.instagram.com/{value}/"
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
        raise ValueError("请填写有效的公开链接")
    label = label or labels.get(platform, platform)
    return dict(platform=platform, url=url, handle=handle or label, label=label, verified=verified)


class ConcurrentMemoryEdit(RuntimeError):
    """A user is editing an old snapshot. Never include their notes in the error."""


class DiscoveryDomainService:
    """Unified M3.5a service for facets, virtual facets, actors, relations, collections, watch-later, ratings & banners."""

    def __init__(
        self,
        db: DatabaseManager,
        assets_dir: Path,
        query_builder: UnifiedQueryBuilder,
        search_curate: SearchAndCurateService,
        vision: VisionIntelligenceService,
        discovery_enabled: bool = True,
    ) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self._actors_base = TTLCache(60, 1)
        self._similar_index_cache = TTLCache(300, 1)
        self._facet_rows = TTLCache(300, 4)
        self._facet_catalog = TTLCache(300, 1)
        self._actors_gallery = TTLCache(60, 16)
        self._actors_pages = TTLCache(60, 128)
        self._photo_folders = TTLCache(60, 256)
        self.photos_dir = self.assets_dir / "photos"
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        self.qb = query_builder
        self.search_curate = search_curate
        self.vision = vision
        self.discovery_enabled = discovery_enabled
        self._gf = {"at": 0, "by_name": {}, "by_compact": {}, "retry": 0}
        self._gf_lock = threading.Lock()
        self._gf_probe_cache = {}
        self._gf_probe_inflight = set()
        self._gallery_bg_inflight: set[int] = set()
        self._gallery_bg_at: dict[int, float] = {}
        self._gallery_autofill_lock = threading.Lock()
        self._gallery_autofill_inflight: set[int] = set()
        self._gallery_autofill_at: dict[int, float] = {}
        self._gallery_autofill_sem = threading.Semaphore(2)
        self._prewarm_stop = threading.Event()
        self._prewarm_thread: threading.Thread | None = None
        self._sns_probe_at: dict[int, float] = {}
        self._save_lock = threading.Lock()
        self._ref_cache: dict[int, tuple[tuple, float, list[Any]]] = {}
        self._ref_lock = threading.Lock()
        self._live_seeds: Counter[int] = Counter()
        self._live_lock = threading.Lock()
        self._rotation_lock = threading.RLock()
        self.warmup = ActorWarmup(self.db, self.assets_dir, self.generate_live_portrait)
        self.image_url_fn: Callable[[str], str] | None = None
        self._ensure_photo_fp_table()

    def _ensure_photo_fp_table(self) -> None:
        try:
            with self.db.user_db() as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS actor_photo_fingerprints ("
                    "url_key TEXT PRIMARY KEY, "
                    "local_url TEXT NOT NULL DEFAULT '', "
                    "full_dhash TEXT NOT NULL DEFAULT '', "
                    "center_dhash TEXT NOT NULL DEFAULT '', "
                    "color_json TEXT NOT NULL DEFAULT '[]', "
                    "width INTEGER NOT NULL DEFAULT 0, "
                    "height INTEGER NOT NULL DEFAULT 0, "
                    "bad INTEGER NOT NULL DEFAULT 0, "
                    "updated_at TEXT NOT NULL)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS actor_photo_prewarm ("
                    "actor_id INTEGER PRIMARY KEY, "
                    "photo_count INTEGER NOT NULL DEFAULT 0, "
                    "last_attempt_at TEXT NOT NULL)"
                )
        except Exception:
            pass

    @staticmethod
    def _canonical_photo_key(raw: str) -> str:
        match = re.search(r"/Content/(.+?)(?:\?.*)?$", raw)
        if match:
            return "gf:" + urllib.parse.unquote(match[1]).lower()
        return raw.strip()

    def _load_photo_fps(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        if not keys:
            return {}
        out: dict[str, dict[str, Any]] = {}
        try:
            with self.db.user_db() as conn:
                for start in range(0, len(keys), 500):
                    batch = keys[start:start + 500]
                    ph = ",".join("?" * len(batch))
                    for r in conn.execute(
                        f"SELECT url_key, local_url, full_dhash, center_dhash, color_json, width, height, bad "
                        f"FROM actor_photo_fingerprints WHERE url_key IN ({ph})",
                        tuple(batch),
                    ):
                        fp = None
                        if r["full_dhash"]:
                            try:
                                fp = {
                                    "full": int(r["full_dhash"], 16),
                                    "center": int(r["center_dhash"] or r["full_dhash"], 16),
                                    "color": tuple(json.loads(r["color_json"] or "[]")),
                                    "w": int(r["width"] or 0),
                                    "h": int(r["height"] or 0),
                                }
                            except Exception:
                                fp = None
                        out[str(r["url_key"])] = {
                            "local_url": str(r["local_url"] or ""),
                            "fp": fp,
                            "bad": bool(r["bad"]),
                        }
        except Exception:
            pass
        return out

    def _save_photo_fp(self, url_key: str, fp: dict[str, Any] | None = None, *, local_url: str = "", bad: bool = False) -> None:
        try:
            with self.db.user_db() as conn:
                conn.execute(
                    "INSERT INTO actor_photo_fingerprints("
                    "url_key, local_url, full_dhash, center_dhash, color_json, width, height, bad, updated_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(url_key) DO UPDATE SET "
                    "local_url=CASE WHEN excluded.local_url != '' THEN excluded.local_url ELSE actor_photo_fingerprints.local_url END, "
                    "full_dhash=CASE WHEN excluded.full_dhash != '' THEN excluded.full_dhash ELSE actor_photo_fingerprints.full_dhash END, "
                    "center_dhash=CASE WHEN excluded.center_dhash != '' THEN excluded.center_dhash ELSE actor_photo_fingerprints.center_dhash END, "
                    "color_json=CASE WHEN excluded.color_json != '[]' THEN excluded.color_json ELSE actor_photo_fingerprints.color_json END, "
                    "width=CASE WHEN excluded.width > 0 THEN excluded.width ELSE actor_photo_fingerprints.width END, "
                    "height=CASE WHEN excluded.height > 0 THEN excluded.height ELSE actor_photo_fingerprints.height END, "
                    "bad=MAX(actor_photo_fingerprints.bad, excluded.bad), updated_at=excluded.updated_at",
                    (
                        url_key,
                        local_url,
                        f"{int(fp['full']):016x}" if fp else "",
                        f"{int(fp['center']):016x}" if fp else "",
                        json.dumps(list(fp.get("color") or [])) if fp else "[]",
                        int(fp.get("w") or 0) if fp else 0,
                        int(fp.get("h") or 0) if fp else 0,
                        1 if bad else 0,
                        utc_now_iso(),
                    ),
                )
        except Exception:
            pass

    def _pub_url(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        return str(self.image_url_fn(s)) if callable(self.image_url_fn) else s

    def save_photo_bytes(self, blob: bytes, ext: str) -> tuple[str, Path]:
        digest = hashlib.sha1(blob).hexdigest()
        fname = f"{digest}.{ext}"
        dst = self.photos_dir / fname
        with self._save_lock:
            if not dst.is_file():
                tmp = dst.with_suffix(".tmp")
                tmp.write_bytes(blob)
                tmp.replace(dst)
        return fname, dst

    # ------------------------------------------------------------------
    # 1. Facets & Virtual Facets
    # ------------------------------------------------------------------

    def _collect_native_facets(
        self,
        kind: str,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
        user_id: int = 1,
        group_item_ids: set[int] | None = None,
        requested: frozenset[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        # Store only membership facts. Never share signed artwork or personal
        # ratings. A visibility or group change must not reuse previous members.
        scope = None if allowed_library_keys is None else frozenset(allowed_library_keys)
        group = None if group_item_ids is None else frozenset(group_item_ids)
        version = self.db.version("catalog_items", "catalog_sources", "libraries", "users",
                                  "personal_works", "personal_tags", "personal_hidden_metadata")
        if requested is not None and not requested:
            return {}
        return self._facet_rows.get_or_create(
            (user_id, kind, scope, group, requested),
            lambda: self._facet_members(kind, user_id, scope, group, requested, version),
            version=version, shared=True,
        )

    def _facet_members(self, kind, user_id, allowed_library_keys, group_item_ids, requested, version):
        """Aggregate catalog_items into facet buckets keyed by canonical facet name."""
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return {}

        # Only numeric selectors need legacy ID matching. Preserve literal
        # names too, including numeric names or multiple names with the same ID.
        numeric = any(isinstance(v, str) and v.isdecimal() for v in requested or ())

        @lru_cache(maxsize=1024)
        def wanted(name):
            return name in requested or (numeric and str(stable_facet_id(kind, name)) in requested)

        def load():
            personal_filter = wanted if requested is not None and kind == "user_tag" else None
            return self._facet_catalog_rows(kind, user_id, allowed_library_keys, group_item_ids, personal_filter)

        # The category tabs and concurrent favorites requests use the same
        # ordered, visibility-scoped works. Personal tags have their own lookup.
        if kind != "user_tag":
            facts = self._facet_catalog.get_or_create(
                (user_id, allowed_library_keys, group_item_ids), load, version=version, shared=True,
            )
        else:
            facts = load()
        buckets: dict[str, dict[str, Any]] = {}
        for fact in facts:
            if kind == "user_tag":
                names = fact.user_tags
            elif kind == "tag":
                names = fact.member[3]
            elif kind in ("series", "studio", "publisher", "director"):
                value = str(getattr(fact, kind) or "").strip()
                names = (value,) if value else ()
            else:
                continue
            for nm in names:
                if requested is not None and not wanted(nm):
                    continue
                slot = buckets.get(nm)
                if slot is None:
                    slot = {
                        "id": stable_facet_id(kind, nm),
                        "name": nm,
                        "count": 0,
                        "members": _FacetMembers(),
                        "lastRelease": "",
                        "lastIngest": "",
                        "virtual": False,
                    }
                    buckets[nm] = slot
                slot["count"] += 1
                slot["members"].append(fact.member)
                if fact.release > slot["lastRelease"]:
                    slot["lastRelease"] = fact.release
                if fact.ingest > slot["lastIngest"]:
                    slot["lastIngest"] = fact.ingest
        return buckets

    def _facet_catalog_rows(self, kind, user_id, allowed_library_keys, group_item_ids, personal_filter):
        def tags_for(raw):
            try:
                values = json.loads(raw or "[]")
            except (TypeError, ValueError):
                return ()
            return tuple(name for t in values if (name := str(t).strip())) if isinstance(values, list) else ()

        personal: dict[str, list[str]] = {}
        if kind == "user_tag":
            with self.db.user_db() as conn:
                for ck, name in conn.execute(
                    "SELECT canonical_key,name FROM personal_tags WHERE user_id=? AND removed=0", (user_id,),
                ):
                    if personal_filter is None or personal_filter(name):
                        personal.setdefault(ck, []).append(name)
            if not personal:
                return []
        with self.db.catalog_for_user(user_id, item_ids=group_item_ids) as cconn:
            allowed_ids: set[int] | None = None
            if allowed_library_keys is not None:
                lkeys = sorted(allowed_library_keys)
                ph = ",".join("?" * len(lkeys))
                allowed_ids = {
                    int(r["item_id"])
                    for r in cconn.execute(
                        f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})",
                        tuple(lkeys),
                    ).fetchall()
                }
                if not allowed_ids:
                    return []
            where, args = "", ()
            if personal:
                where, args = "WHERE canonical_key IN (SELECT value FROM json_each(?)) ", (json.dumps(list(personal)),)
            key = "canonical_key" if personal else "NULL"
            rows = cconn.execute(
                f"SELECT id, {key}, number, tags_json, series, studio, publisher, director, "
                "release_date, updated_at, poster_path FROM catalog_items "
                + where + "ORDER BY release_date DESC, id DESC", args,
            ).fetchall()

        facts = []
        for iid, ck, number, raw_tags, series, studio, publisher, director, release, updated, poster in rows:
            iid = int(iid)
            if group_item_ids is not None and iid not in group_item_ids:
                continue
            if allowed_ids is not None and iid not in allowed_ids:
                continue
            tags = tags_for(raw_tags)
            m_pref = _PREFIX_EXTRACT_RE.match(str(number or ""))
            pref = m_pref.group(1).upper() if m_pref else ""

            member = (iid, _sample_art(iid, poster), pref, tags)
            facts.append(_FacetWork(member, str(release or "")[:10], str(updated or "")[:10],
                                    series, studio, publisher, director, tuple(personal.get(ck, ()))))
        return facts

    def _plot_facet_name(self, facet_id, explicit_name, user_id, allowed_library_keys):
        """A plot favorite must identify a visible shelf tag, not a movie genre."""
        from server.ai.chapter_scope import CHOICE_TABLES, chapter_ids
        from server.ai.plot_read import current_libraries, tag_names

        tables = (*CHOICE_TABLES, "catalog_items", "catalog_sources", "source_observations",
                  "media_plot_tags", "media_chapters", "smart_groups", "group_members",
                  "personal_hidden_metadata", "personal_works", "removed_review_sources")
        version = self.db.version(*tables)
        allowed = current_libraries(self.db, user_id, allowed_library_keys)
        if allowed == set():
            return ""
        hidden = self.qb.smart_groups.get_hidden_item_ids(
            scope="catalog", user_id=user_id) if self.qb.smart_groups is not None else set()
        with self.db.user_db() as conn:
            names = (explicit_name,) if explicit_name else tag_names(conn)
            matches = [name for name in names if name and stable_facet_id("plot_tag", name) == facet_id]
            if len(matches) != 1:
                # A colliding numeric ID requires the client's exact label.
                return ""
            name = matches[0]
            keys = conn.execute(
                "SELECT t.canonical_key,EXISTS (SELECT 1 FROM media_chapters m "
                "WHERE m.canonical_key=t.canonical_key AND m.status='ok') "
                "FROM media_plot_tags t WHERE t.tag_name=?", (name,))
            predicate, args = "", ()
            if allowed is not None:
                predicate = (" AND EXISTS (SELECT 1 FROM catalog_sources s WHERE s.item_id=i.id "
                             "AND s.library_key IN (SELECT value FROM json_each(?)))")
                args = (json.dumps(sorted(allowed)),)
            with self.db.catalog_db() as catalog:
                while batch := keys.fetchmany(128):
                    visible = {ck for iid, ck in catalog.execute(
                        "SELECT id,canonical_key FROM catalog_items i "
                        "WHERE i.canonical_key IN (SELECT value FROM json_each(?))" + predicate,
                        (json.dumps([r[0] for r in batch]), *args)) if iid not in hidden}
                    if not visible:
                        continue
                    # Mirror the shelf's exclusion of unresolved editions.
                    analyzed = {ck for ck, yes in batch if yes and ck in visible}
                    _, ambiguous = chapter_ids(self.db, conn, analyzed, user_id, allowed=allowed)
                    if visible - ambiguous:
                        return name if self.db.version(*tables) == version else ""
        return ""

    def resolve_facet_name(self, kind: str, facet_id: int, explicit_name: str = "", *, user_id: int = 1, allowed_library_keys: set[str] | None = None) -> str:
        if kind == "plot":
            return self._plot_facet_name(facet_id, explicit_name, user_id, allowed_library_keys)
        buckets = self._collect_native_facets(kind, user_id=user_id, allowed_library_keys=allowed_library_keys)
        names = set(buckets)
        if kind in ("series", "tag"):
            names.update(v["name"] for v in self.list_virtual_facets(user_id=user_id, allowed_library_keys=allowed_library_keys)["items"] if v["kind"] == kind and (v["films"] or v["owned"]))
        if explicit_name.strip():
            return explicit_name.strip() if explicit_name.strip() in names else ""
        for nm, b in buckets.items():
            if int(b["id"]) == int(facet_id):
                return nm
        for nm in names:
            if stable_facet_id(kind, nm) == int(facet_id):
                return nm
        return ""

    def list_facets(
        self,
        kind: str,
        *,
        sort_by: str = "count",
        order: str = "desc",
        search: str = "",
        favorite: bool | None = None,
        include_hidden: bool = False,
        rating: str = "",
        offset: int = 0,
        limit: int = 40,
        seed: int = 0,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
        group_item_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        if kind not in FACET_KINDS:
            raise ValueError(f"不支持的分类类型：{kind}")
        lim = max(1, min(int(limit or 40), 500))
        off = max(0, int(offset or 0))

        with self.db.user_db() as uconn:
            hidden_keys = {
                str(r["facet_key"])
                for r in uconn.execute(
                    "SELECT facet_key FROM facet_hidden WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                )
            }
            rating_map = {
                str(r["facet_key"]): int(r["stars"])
                for r in uconn.execute(
                    "SELECT facet_key, stars FROM facet_rating WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                )
            }
            fav_row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (f"facet_favorites:{user_id}:{kind}",),
            ).fetchone()
            fav_keys = set(json.loads(fav_row["value_json"] or "[]")) if fav_row else set()
            cover_map = {
                str(r["key"]): str(r["url"] or "")
                for r in uconn.execute(
                    "SELECT key, url FROM cover_override WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                )
            }

        # hiddenCount covers all hidden native names in scope, even if they
        # are not favorites. Do not estimate it from stale preferences.
        requested = frozenset(fav_keys | hidden_keys) if favorite is True else None
        buckets = {} if requested == frozenset() else self._collect_native_facets(
            kind, sign_fn=sign_fn, allowed_library_keys=allowed_library_keys, user_id=user_id,
            group_item_ids=group_item_ids, requested=requested,
        )
        hidden_count = 0
        q_low = norm_query(search).lower() if search else ""
        entries: list[dict[str, Any]] = []

        for nm, b in buckets.items():
            fid = int(b["id"])
            is_hidden = nm in hidden_keys or str(fid) in hidden_keys
            if is_hidden:
                hidden_count += 1
                if not include_hidden:
                    continue
            is_fav = nm in fav_keys or str(fid) in fav_keys
            my_rating = rating_map.get(nm, rating_map.get(str(fid), 0))
            if favorite is True and not is_fav:
                continue
            if favorite is False and is_fav:
                continue
            if rating:
                if rating == "none" and my_rating > 0:
                    continue
                elif rating.strip().rstrip("+").isdigit() and my_rating < int(rating.strip().rstrip("+")):
                    continue
            if q_low and q_low not in norm_query(nm).lower() and q_low not in nm.lower():
                continue

            entries.append({
                "id": fid,
                "name": nm,
                "count": int(b["count"]),
                "favorite": is_fav,
                "is_favorite": is_fav,
                "isFavorite": is_fav,
                "myRating": my_rating,
                "last_release": b["lastRelease"],
                "lastRelease": b["lastRelease"],
                "lastIngest": b["lastIngest"],
                "isHidden": is_hidden,
                "logo": "",
            })

        # Sort entries
        rev = order.lower() != "asc"
        if sort_by == "random":
            random.Random(seed or 42).shuffle(entries)
        elif sort_by == "name":
            entries.sort(key=lambda x: x["name"].lower(), reverse=rev)
        elif sort_by == "recent_update":
            entries.sort(key=lambda x: (x["lastIngest"], x["count"]), reverse=rev)
        elif sort_by == "recent_release":
            entries.sort(key=lambda x: (x["lastRelease"], x["count"]), reverse=rev)
        elif sort_by == "my_rating":
            entries.sort(key=lambda x: (x["myRating"], x["count"]), reverse=rev)
        else:
            entries.sort(key=lambda x: (x["count"], x["name"]), reverse=rev)

        total = len(entries)
        page = entries[off : off + lim]

        # Secondary tags, prefixes, logos and signed posters are display data.
        # Preserve release-order tie breaking while limiting work to this page.
        # A full Web page previously issued up to 480 negative file stats.
        # Check only exact candidates from this page, never cache logo state.
        logo_names = None
        logo_types = (".png", ".jpg", ".gif", ".svg")
        if kind == "studio" and len(page) >= 32:
            wanted = {f"studio-{entry['id']}{ext}" for entry in page for ext in logo_types}
            try:
                with os.scandir(self.photos_dir) as photos:
                    logo_names = wanted.intersection(os.path.normcase(p.name) for p in photos)
            except OSError:
                pass  # Keep the direct checks for paths that cannot be listed.
        signed = {}
        for entry in page:
            nm = entry["name"]
            posters, poster_items = [], []
            members = buckets[nm]["members"]
            related, prefixes = members.summary
            for iid, art, _, _ in members:
                if not sign_fn or len(posters) == 4:
                    break
                if art:
                    if iid not in signed:
                        signed[iid] = _sample_url(sign_fn, iid, art)
                    url = signed[iid]
                    if url and url not in posters:
                        posters.append(url)
                        poster_items.append({"id": iid, "url": url})
            entry.update(
                posters=posters, posterItems=poster_items,
                topTags=[{"id": stable_facet_id("tag", tn), "name": tn,
                          "ratio": round(tc / max(1, entry["count"]), 3)}
                         for tn, tc in related if kind != "tag" or tn != nm][:5],
                prefixes=list(prefixes),
                cover=self._pub_url(cover_map.get(nm, "")),
            )
            if kind == "studio":
                fid = entry["id"]
                paths = (f"studio-{fid}{ext}" for ext in logo_types)
                if any((self.photos_dir / path).is_file() for path in paths
                       if logo_names is None or path in logo_names):
                    entry["logo"] = self._pub_url(f"/api/user/studio-logo/{fid}")

        # Inject virtual facets on offset == 0 for series/tag (max 20)
        if off == 0 and kind in ("series", "tag") and (favorite is not True or fav_keys):
            vf = self.list_virtual_facets(
                user_id=user_id, sign_fn=sign_fn, allowed_library_keys=allowed_library_keys,
                selected=(kind, requested) if requested is not None else None,
            )["items"]
            native_names = set(buckets.keys())
            injected: list[dict[str, Any]] = []
            for v in vf:
                if v["kind"] != kind or v["name"] in native_names:
                    continue
                if allowed_library_keys is not None and not v["films"] and not v["owned"]:
                    continue
                is_fav = v["name"] in fav_keys
                if favorite is not None and favorite != is_fav:
                    continue
                if q_low and q_low not in norm_query(v["name"]).lower() and q_low not in v["name"].lower():
                    continue
                injected.append({
                    "id": stable_facet_id(kind, v["name"]),
                    "name": v["name"],
                    "count": v["films"],
                    "isFavorite": is_fav,
                    "favorite": is_fav,
                    "is_favorite": is_fav,
                    "myRating": 0,
                    "posters": v["posters"],
                    "posterItems": [],
                    "topTags": [],
                    "prefixes": [],
                    "lastRelease": "",
                    "lastIngest": "",
                    "isHidden": False,
                    "logo": "",
                    "cover": v["cover"],
                    "virtual": True,
                })
                if len(injected) >= 20:
                    break
            if injected:
                page = page + injected
                total += len(injected)

        return {
            "kind": kind,
            "items": page,
            "total": total,
            "offset": off,
            "limit": lim,
            "sort_by": sort_by,
            "seed": seed,
            "includeHidden": include_hidden,
            "hiddenCount": hidden_count,
            "order": "desc" if rev else "asc",
        }

    def get_facet_media(
        self,
        kind: str,
        facet_id: int,
        *,
        name: str = "",
        params: dict[str, Any] | None = None,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        p = dict(params or {})
        resolved_name = self.resolve_facet_name(kind, facet_id, explicit_name=name, user_id=user_id, allowed_library_keys=allowed_library_keys)
        is_virtual = bool(resolved_name and resolved_name not in self._collect_native_facets(kind, user_id=user_id, allowed_library_keys=allowed_library_keys))
        if not resolved_name:
            return {
                "kind": kind,
                "id": facet_id,
                "facet": {"id": facet_id, "name": "", "virtual": is_virtual},
                "items": [],
                "total": 0,
                "offset": int(p.get("offset") or 0),
                "limit": int(p.get("limit") or 30),
                "sort_by": str(p.get("sort_by") or "release"),
            }

        qparams = dict(p)
        qparams.setdefault("sort_by", "release")
        qparams.setdefault("limit", 30)
        if kind in ("series", "tag", "studio", "actor", "user_tag"):
            qparams["facet_kind"] = kind
            qparams["facet_name"] = resolved_name
        elif kind == "publisher":
            qparams["publisher_name"] = resolved_name
        elif kind == "director":
            qparams["director_name"] = resolved_name

        res = self.qb.query_items(
            qparams,
            user_id=user_id,
            sign_fn=sign_fn,
            card_style="compat",
            allowed_library_keys=allowed_library_keys,
        )
        with self.db.user_db() as uconn:
            r_row = uconn.execute(
                "SELECT stars FROM facet_rating WHERE user_id = ? AND kind = ? AND facet_key IN (?, ?)",
                (user_id, kind, resolved_name, str(facet_id)),
            ).fetchone()
            h_row = uconn.execute(
                "SELECT 1 FROM facet_hidden WHERE user_id = ? AND kind = ? AND facet_key IN (?, ?)",
                (user_id, kind, resolved_name, str(facet_id)),
            ).fetchone()
            c_row = uconn.execute(
                "SELECT url FROM cover_override WHERE user_id = ? AND kind = ? AND key = ?",
                (user_id, kind, resolved_name),
            ).fetchone()
            fav_row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (f"facet_favorites:{user_id}:{kind}",),
            ).fetchone()
            fav_keys = set(json.loads(fav_row["value_json"] or "[]")) if fav_row else set()

        facet_meta: dict[str, Any] = {
            "id": facet_id,
            "name": resolved_name,
            "isFavorite": resolved_name in fav_keys or str(facet_id) in fav_keys,
            "myRating": int(r_row["stars"]) if r_row else 0,
            "isHidden": bool(h_row),
            "prefixes": [],
            "posters": [x["poster"] for x in res["items"][:4] if x.get("poster")],
            "logo": self._pub_url(f"/api/user/studio-logo/{facet_id}") if kind == "studio" else "",
            "cover": str(c_row["url"]) if c_row else "",
        }
        if is_virtual:
            facet_meta["virtual"] = True

        return {
            "kind": kind,
            "id": facet_id,
            "facet": facet_meta,
            "items": res["items"],
            "total": res["total"],
            "offset": res["offset"],
            "limit": res["limit"],
            "sort_by": res["sort"],
        }

    def get_facet_co_tags(
        self,
        kind: str,
        facet_id: int,
        *,
        name: str = "",
        limit: int = 16,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        resolved = self.resolve_facet_name(kind, facet_id, explicit_name=name, user_id=user_id, allowed_library_keys=allowed_library_keys)
        lim = max(1, min(int(limit or 16), 64))
        with self.db.user_db() as uconn:
            tagged = {r[0] for r in uconn.execute(
                "SELECT canonical_key FROM personal_tags WHERE user_id=? AND name=? AND removed=0",
                (user_id, resolved),
            )} if kind == "user_tag" else set()
            hidden_tags = {
                str(r["facet_key"])
                for r in uconn.execute(
                    "SELECT facet_key FROM facet_hidden WHERE user_id = ? AND kind = 'tag'",
                    (user_id,),
                )
            }
        tag_counts: Counter[str] = Counter()
        total_films = 0
        if resolved:
            with self.db.catalog_for_user(user_id) as cconn:
                query = "SELECT canonical_key,tags_json,series,studio,publisher,director FROM catalog_items"
                if allowed_library_keys is not None:
                    marks = ",".join("?" for _ in allowed_library_keys) or "NULL"
                    query += f" WHERE id IN (SELECT item_id FROM catalog_sources WHERE library_key IN ({marks}))"
                for r in cconn.execute(query, sorted(allowed_library_keys or [])):
                    tags = [str(t).strip() for t in json.loads(r["tags_json"] or "[]") if str(t).strip()]
                    hit = (
                        (kind == "tag" and resolved in tags)
                        or (kind == "user_tag" and r["canonical_key"] in tagged)
                        or (kind in ("series", "studio", "publisher", "director") and str(r[kind] or "") == resolved)
                    )
                    if not hit:
                        continue
                    total_films += 1
                    for t in tags:
                        if t in hidden_tags or (kind == "tag" and t == resolved):
                            continue
                        tag_counts[t] += 1
        denom = max(1, total_films)
        items = [
            {"id": stable_facet_id("tag", tn), "name": tn, "count": int(cnt), "ratio": round(cnt / denom, 3)}
            for tn, cnt in tag_counts.most_common(lim)
        ]
        return {"kind": kind, "id": facet_id, "total": denom, "items": items}

    def series_by_tags(
        self,
        tags_raw: str,
        *,
        user_id: int | None = None,
        limit: int = 40,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(int(limit or 40), 80))
        tokens = _parse_str_csv(tags_raw, max_items=8)
        if not tokens:
            return {"items": [], "total": 0, "tags": []}

        # Resolve tag IDs or direct tag names
        tag_buckets = self._collect_native_facets("tag", user_id=user_id, allowed_library_keys=allowed_library_keys)
        id_to_tag = {int(b["id"]): nm for nm, b in tag_buckets.items()}
        wanted_names: list[str] = []
        parsed_ids: list[int] = []
        for tok in tokens:
            if tok.isdigit() and int(tok) in id_to_tag:
                wanted_names.append(id_to_tag[int(tok)])
                parsed_ids.append(int(tok))
            elif tok in tag_buckets:
                wanted_names.append(tok)
                parsed_ids.append(int(tag_buckets[tok]["id"]))

        if not wanted_names:
            return {"items": [], "total": 0, "tags": parsed_ids}
        wanted_set = set(wanted_names)

        # Series-level AND (inherits legacy facets/server_ext.py:1852-1897)
        series_tags: dict[str, set[str]] = {}
        series_counts: Counter[str] = Counter()
        series_sample: dict[str, tuple[int, bool | str]] = {}
        sg = getattr(self, "smart_groups", None) or getattr(getattr(self, "qb", None), "smart_groups", None)
        hidden = sg.get_hidden_item_ids(scope="catalog", user_id=user_id) if sg is not None and user_id is not None else set()
        with self.db.catalog_for_user(user_id) as cconn:
            for r in cconn.execute(
                "SELECT id, series, tags_json, poster_path FROM catalog_items WHERE series != '' "
                + ("AND EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?))) " if allowed_library_keys is not None else "")
                + "ORDER BY id ASC", (json.dumps(sorted(allowed_library_keys)),) if allowed_library_keys is not None else ()
            ):
                if int(r["id"]) in hidden:
                    continue
                sname = str(r["series"]).strip()
                if not sname:
                    continue
                tags = set(json.loads(r["tags_json"] or "[]"))
                overlap = tags & wanted_set
                if overlap:
                    series_tags.setdefault(sname, set()).update(overlap)
                    series_counts[sname] += 1
                    if sname not in series_sample and (art := _sample_art(int(r["id"]), r["poster_path"])):
                        series_sample[sname] = int(r["id"]), art

        matched = [sn for sn, tset in series_tags.items() if len(tset) == len(wanted_set)]
        matched.sort(key=lambda sn: (-series_counts[sn], sn))
        items = [
            {
                "id": stable_facet_id("series", sn),
                "name": sn,
                "count": int(series_counts[sn]),
                "poster": _sample_url(sign_fn, *series_sample[sn]) if sn in series_sample else "",
            }
            for sn in matched[:lim]
        ]
        return {"items": items, "total": len(matched), "tags": parsed_ids}

    def set_facet_favorite(self, kind: str, facet_id: int, favorite: bool, *, name: str = "", user_id: int = 1) -> dict[str, Any]:
        resolved = self.resolve_facet_name(kind, facet_id, explicit_name=name, user_id=user_id)
        if not resolved and kind == "plot":
            # The grant may have disappeared since the route resolved the ID.
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="分类不存在")
        resolved = resolved or str(facet_id)
        key = f"facet_favorites:{user_id}:{kind}"
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
            cur = set(json.loads(row["value_json"] or "[]")) if row else set()
            had = resolved in cur
            if favorite:
                cur.add(resolved)
            else:
                cur.discard(resolved)
                cur.discard(str(facet_id))
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?)",
                (key, json.dumps(sorted(cur), ensure_ascii=False), now),
            )
        changed = 1 if (favorite != had) else 0
        return {"kind": kind, "id": facet_id, "favorite": favorite, "changed": changed, "unchanged": 1 - changed}

    def set_facet_rating(self, kind: str, facet_id: int, stars: int, *, name: str = "", user_id: int = 1) -> dict[str, Any]:
        if kind not in RATING_KINDS:
            raise ValueError(f"不支持评分的维度：{kind}")
        st = max(0, min(5, int(stars)))
        resolved = name.strip() or (
            self._resolve_actor_name_by_id(facet_id, user_id) if kind == "actor" else self.resolve_facet_name(kind, facet_id, user_id=user_id)
        ) or str(facet_id)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if st == 0:
                uconn.execute(
                    "DELETE FROM facet_rating WHERE user_id = ? AND kind = ? AND facet_key IN (?, ?)",
                    (user_id, kind, resolved, str(facet_id)),
                )
            else:
                uconn.execute(
                    "INSERT INTO facet_rating(user_id, kind, facet_key, stars, updated_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(user_id, kind, facet_key) DO UPDATE SET stars=excluded.stars, updated_at=excluded.updated_at",
                    (user_id, kind, resolved, st, now),
                )
        return {"kind": kind, "id": facet_id, "stars": st}

    def set_facet_hidden(self, kind: str, facet_id: int, hidden: bool, *, name: str = "", user_id: int = 1) -> dict[str, Any]:
        resolved = self.resolve_facet_name(kind, facet_id, explicit_name=name, user_id=user_id) or str(facet_id)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if hidden:
                uconn.execute(
                    "INSERT OR IGNORE INTO facet_hidden(user_id, kind, facet_key, created_at) VALUES(?,?,?,?)",
                    (user_id, kind, resolved, now),
                )
            else:
                uconn.execute(
                    "DELETE FROM facet_hidden WHERE user_id = ? AND kind = ? AND facet_key IN (?, ?)",
                    (user_id, kind, resolved, str(facet_id)),
                )
        return {"kind": kind, "id": facet_id, "hidden": hidden}

    # --- Virtual Facets (`self_facets` + `meta_override`) ---

    def list_virtual_facets(
        self,
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
        selected: tuple[str, frozenset[str]] | None = None,
    ) -> dict[str, Any]:
        # Most accounts have no overrides. Avoid two extra catalog passes.
        native = {}
        def matches(kind, name):
            return selected is None or (kind == selected[0] and name in selected[1])

        def virtual(kind, name):
            if not matches(kind, name):
                return False
            if kind not in native:
                native[kind] = self._collect_native_facets(
                    kind, user_id=user_id, allowed_library_keys=allowed_library_keys,
                    requested=selected[1] if selected else None)
            return name not in native[kind]

        vf_cks: dict[tuple[str, str], set[str]] = {}
        owned: set[tuple[str, str]] = set()
        with self.db.user_db() as uconn:
            for r in uconn.execute("SELECT kind, name FROM self_facets WHERE user_id = ?", (user_id,)):
                key = (str(r["kind"]), str(r["name"]))
                if not matches(*key):
                    continue
                owned.add(key)
                vf_cks.setdefault(key, set())
            for r in uconn.execute("SELECT canonical_key, fields_json FROM meta_override WHERE user_id = ?", (user_id,)):
                try:
                    f = json.loads(r["fields_json"] or "{}")
                except Exception:
                    continue
                s = str(f.get("series") or "").strip()
                if s and virtual("series", s):
                    vf_cks.setdefault(("series", s), set()).add(str(r["canonical_key"]))
                for t in (f.get("tags") or []):
                    ts = str(t).strip()
                    if ts and virtual("tag", ts):
                        vf_cks.setdefault(("tag", ts), set()).add(str(r["canonical_key"]))
            cover_map = {
                (str(r["kind"]), str(r["key"])): str(r["url"] or "")
                for r in uconn.execute(
                    "SELECT kind, key, url FROM cover_override WHERE user_id = ? AND kind IN ('series', 'tag')",
                    (user_id,),
                )
            }

        all_cks = sorted({ck for s in vf_cks.values() for ck in s})
        if allowed_library_keys is not None and all_cks:
            with self.db.catalog_for_user(user_id) as cconn:
                visible = {r[0] for r in cconn.execute("SELECT canonical_key FROM catalog_items WHERE EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?)))", (json.dumps(sorted(allowed_library_keys)),))}
            vf_cks = {key: cks & visible for key, cks in vf_cks.items()}
            all_cks = sorted({ck for cks in vf_cks.values() for ck in cks})
        ck_poster: dict[str, str] = {}
        if all_cks and sign_fn:
            with self.db.catalog_for_user(user_id) as cconn:
                for i in range(0, len(all_cks), 500):
                    chunk = all_cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(
                        f"SELECT id, canonical_key, poster_path FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        iid = int(r["id"])
                        if art := _sample_art(iid, r["poster_path"]):
                            ck_poster[str(r["canonical_key"])] = _sample_url(sign_fn, iid, art)

        items = []
        for (kind, name), cks in sorted(vf_cks.items(), key=lambda kv: (-len(kv[1]), kv[0][1])):
            if allowed_library_keys is not None and not cks and (kind, name) not in owned:
                continue
            posters = [ck_poster[ck] for ck in sorted(cks) if ck in ck_poster][:4]
            items.append({
                "kind": kind,
                "name": name,
                "owned": (kind, name) in owned,
                "films": len(cks),
                "cover": cover_map.get((kind, name), ""),
                "posters": posters,
            })
        return {"items": items, "total": len(items)}

    def create_virtual_facet(self, kind: str, name: str, *, user_id: int = 1, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        if kind not in ("series", "tag"):
            raise ValueError("仅支持自建 series 或 tag 分类")
        nm = name.strip()
        if not nm or len(nm) > 60:
            raise ValueError("名称需为 1–60 个字符")
        if nm in self._collect_native_facets(kind, user_id=user_id, allowed_library_keys=allowed_library_keys):
            raise FileExistsError(f"片库中已存在同名 {kind}：{nm}")
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO self_facets(user_id, kind, name, created_at) VALUES(?,?,?,?)",
                (user_id, kind, nm, utc_now_iso()),
            )
        return {"kind": kind, "name": nm}

    def rename_virtual_facet(self, kind: str, old_name: str, new_name: str, *, user_id: int = 1) -> dict[str, Any]:
        if kind not in ("series", "tag"):
            raise ValueError("仅支持重命名 series 或 tag")
        src = old_name.strip()
        dst = new_name.strip()
        if not src or not dst or len(dst) > 60:
            raise ValueError("原名称与新名称不能为空（≤60字符）")
        now = utc_now_iso()
        renamed = 0
        with self.db.user_db() as uconn:
            # Fix legacy bug: also rename in self_facets!
            uconn.execute(
                "DELETE FROM self_facets WHERE user_id = ? AND kind = ? AND name = ?",
                (user_id, kind, src),
            )
            native_exists = dst in self._collect_native_facets(kind, user_id=user_id)
            if not native_exists:
                uconn.execute(
                    "INSERT OR IGNORE INTO self_facets(user_id, kind, name, created_at) VALUES(?,?,?,?)",
                    (user_id, kind, dst, now),
                )
            for r in uconn.execute(
                "SELECT canonical_key, fields_json FROM meta_override WHERE user_id = ?",
                (user_id,),
            ).fetchall():
                try:
                    f = json.loads(r["fields_json"] or "{}")
                except Exception:
                    continue
                changed = False
                if kind == "series" and str(f.get("series") or "").strip() == src:
                    f["series"] = dst
                    changed = True
                elif kind == "tag" and isinstance(f.get("tags"), list) and src in f["tags"]:
                    f["tags"] = list(dict.fromkeys(dst if x == src else x for x in f["tags"]))
                    changed = True
                if changed:
                    uconn.execute(
                        "UPDATE meta_override SET fields_json = ?, updated_at = ? WHERE user_id = ? AND canonical_key = ?",
                        (json.dumps(f, ensure_ascii=False), now, user_id, r["canonical_key"]),
                    )
                    renamed += 1
        return {"kind": kind, "from": src, "to": dst, "renamed": renamed, "native": native_exists}

    def delete_virtual_facet(self, kind: str, name: str, *, user_id: int = 1) -> dict[str, Any]:
        if kind not in ("series", "tag"):
            raise ValueError("仅支持删除 series 或 tag")
        nm = name.strip()
        removed = 0
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "DELETE FROM self_facets WHERE user_id = ? AND kind = ? AND name = ?",
                (user_id, kind, nm),
            )
            for r in uconn.execute(
                "SELECT canonical_key, fields_json, cover FROM meta_override WHERE user_id = ?",
                (user_id,),
            ).fetchall():
                try:
                    f = json.loads(r["fields_json"] or "{}")
                except Exception:
                    continue
                changed = False
                if kind == "series" and str(f.get("series") or "").strip() == nm:
                    f.pop("series", None)
                    changed = True
                elif kind == "tag" and isinstance(f.get("tags"), list) and nm in f["tags"]:
                    f["tags"] = [x for x in f["tags"] if x != nm]
                    if not f["tags"]:
                        f.pop("tags", None)
                    changed = True
                if changed:
                    if not f and not str(r["cover"] or ""):
                        uconn.execute(
                            "DELETE FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                            (user_id, r["canonical_key"]),
                        )
                    else:
                        uconn.execute(
                            "UPDATE meta_override SET fields_json = ?, updated_at = ? WHERE user_id = ? AND canonical_key = ?",
                            (json.dumps(f, ensure_ascii=False), now, user_id, r["canonical_key"]),
                        )
                    removed += 1
        return {"kind": kind, "name": nm, "removed": removed}

    # ------------------------------------------------------------------
    # 2. Actors Suite (List / Lookup / Detail / Favorite / Gallery / Stills / Series / Co-Actors / Cast)
    # ------------------------------------------------------------------

    def _resolve_actor_name_by_id(self, actor_id: int, user_id=None) -> str:
        with self.db.catalog_for_user(user_id) as cconn:
            r = cconn.execute("SELECT canonical_name FROM actors WHERE id = ?", (actor_id,)).fetchone()
        return str(r["canonical_name"]) if r else ""

    def _avatar_ref(self, actor, aliases: list[str], fallback: str) -> str:
        raw = str(actor["avatar_path"] or "").strip()
        if not raw:
            hits = self._gf_urls_for_actor(actor["canonical_name"], aliases, limit=1, blocking=False)
            raw = hits[0] if hits else fallback
        return (raw or "").strip()

    def _static_avatar(self, actor, aliases: list[str], fallback: str) -> str:
        return self._pub_url(self._avatar_ref(actor, aliases, fallback))

    def _live_portrait(self, aid: int, gif: str, *, allow_local: bool = True, still: bool = False) -> tuple[str, str]:
        path = get_live_portrait_path(self.assets_dir, aid) if allow_local else None
        if path:
            try:
                stamp = int(path.stat().st_mtime)
                url = f"/api/user/actors/{aid}/live-portrait?v={LIVE_PORTRAIT_VERSION}&t={stamp}"
                if still:
                    url += f"&still={PORTRAIT_STILL_VERSION}"
                return self._pub_url(url), "local_video"
            except OSError:
                pass  # Concurrent eviction.
        if gif:
            try:
                path = self.vision.local_image_path(gif)
                if _has_motion(path, path.stat().st_mtime_ns):
                    return self._pub_url(gif), "gallery_gif"
            except (OSError, ValueError):
                pass
        return "", ""

    def invalidate_actors_cache(self) -> None:
        self._actors_base.clear()
        self._actors_gallery.clear()
        self._actors_pages.clear()

    @staticmethod
    def _actor_rows(conn, keys=None):
        # An old numeric key may also be another actor's literal name.
        where, args = "", ()
        if keys is not None:
            where = (" WHERE canonical_name IN (SELECT value FROM json_each(?1)) "
                     "OR CAST(id AS TEXT) IN (SELECT value FROM json_each(?1))")
            args = (json.dumps(list(keys)),)
        actors = {}
        for row in conn.execute(
            "SELECT id,canonical_name,bio_json,aliases_json,gender,birthday,avatar_path,external_ids_json,updated_at "
            "FROM actors" + where, args,
        ):
            actor = dict(row)
            actor["bio"] = json.loads(actor.pop("bio_json") or "{}")
            actor["aliases"] = json.loads(actor.pop("aliases_json") or "[]")
            actors[actor["id"]] = actor
        return actors

    def _favorite_actors(self, user_id, keys, allowed, group, types):
        counts, samples = Counter(), {}
        with self.db.catalog_for_user(user_id) as conn:
            actors = self._actor_rows(conn, keys)
            if not actors:
                return actors, counts, samples
            encoded = json.dumps(list(actors))
            ids = {iid for iid, in conn.execute(
                "SELECT DISTINCT item_id FROM item_actors WHERE actor_id IN (SELECT value FROM json_each(?))",
                (encoded,),
            )}
        if group is not None:
            ids.intersection_update(group)
        if not ids:
            return actors, counts, samples
        # Count all visible works, including those without artwork, in the
        # same release-ordered pass that provides the four poster samples.
        with self.db.catalog_for_user(user_id, item_ids=ids) as conn:
            for aid, iid, ct, poster, art in conn.execute(
                "SELECT ia.actor_id, ci.id, ci.content_type, ci.poster_path, ci.fanart_path "
                "FROM item_actors ia JOIN catalog_items ci ON ci.id=ia.item_id "
                "WHERE ia.actor_id IN (SELECT value FROM json_each(?)) "
                "AND ci.id IN (SELECT value FROM json_each(?)) "
                "AND (? OR EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id "
                "AND cs.library_key IN (SELECT value FROM json_each(?)))) ORDER BY ci.release_date DESC",
                (encoded, json.dumps(list(ids)), allowed is None, json.dumps(list(allowed or []))),
            ):
                if types and catalog_content_type(ct) not in types:
                    continue
                counts[aid] += 1
                if sample := _sample_art(iid, poster, art):
                    slot = samples.setdefault(aid, [])
                    if len(slot) < 4:
                        slot.append((iid, sample))
        return actors, counts, samples

    def _actor_catalog_base(self, user_id, *, scoped):
        with self.db.catalog_for_user(user_id) as conn:
            actors = self._actor_rows(conn)
            counts: Counter[int] = Counter()
            by_type: dict[str, Counter[int]] = {}
            if scoped:
                # The caller computes counts in the requested group and libraries.
                return actors, counts, by_type
            for aid, ct, n in packed_rows(
                conn, "SELECT ia.actor_id, ci.content_type, count(*) FROM item_actors ia "
                "JOIN catalog_items ci ON ci.id=ia.item_id GROUP BY ia.actor_id, ci.content_type",
                columns=("actor_id", "content_type", "count"),
            ):
                counts[aid] += n
                by_type.setdefault(catalog_content_type(ct), Counter())[aid] += n
        return actors, counts, by_type

    def _actor_gallery_base(self, user_id: int):
        with self.db.user_db() as uconn:
            gallery_first: dict[str, str] = {}
            gallery_gif_first: dict[str, str] = {}
            for r in uconn.execute(
                "SELECT actor_key, url FROM actor_gallery WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ):
                key, raw = str(r["actor_key"]), str(r["url"])
                if not _is_gif(raw):
                    gallery_first.setdefault(key, raw)
                elif raw.startswith("/api/user/photo/"):
                    gallery_gif_first.setdefault(key, raw)

        return gallery_first, gallery_gif_first

    def list_actors(
        self,
        *,
        allowed_library_keys: set[str] | None = None,
        group_item_ids: set[int] | None = None,
        offset: int = 0,
        limit: int = 30,
        sort_by: str = "count",
        order: str = "desc",
        search: str = "",
        gender: str = "",
        has_image: bool | None = None,
        has_person: bool | None = None,
        birthday_min: str = "",
        birthday_max: str = "",
        height_min: int | None = None,
        height_max: int | None = None,
        bust_min: int | None = None,
        bust_max: int | None = None,
        waist_min: int | None = None,
        waist_max: int | None = None,
        hip_min: int | None = None,
        hip_max: int | None = None,
        cup_min: str = "",
        cup_max: str = "",
        birthplace: str = "",
        favorite: bool = False,
        rating: str = "",
        content_type: str = "",
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        favorite_keys = None
        if favorite:
            with self.db.user_db() as conn:
                favorite_keys = frozenset(str(r[0]) for r in conn.execute(
                    "SELECT actor_key FROM actor_favorites WHERE user_id=?", (user_id,),
                ))
            if not favorite_keys:
                return {"items": [], "total": 0, "offset": max(0, int(offset or 0)),
                        "limit": max(1, min(int(limit or 30), 200))}
        # “Has avatar” means the same picture the account can actually see. Count
        # generated stills before pagination and scope the cached result to them.
        portraits = frozenset(allowed_portrait_ids(
            self.db, portrait_image_ids(self.assets_dir), allowed_library_keys,
        )) if has_image is not None else frozenset()
        filters = (offset, limit, sort_by, order, search, gender, has_image, has_person, birthday_min,
                   birthday_max, height_min, height_max, bust_min, bust_max, waist_min, waist_max,
                   hip_min, hip_max, cup_min, cup_max, birthplace, favorite, rating, content_type, user_id, portraits,
                   None if group_item_ids is None else frozenset(group_item_ids),
                   None if allowed_library_keys is None else frozenset(allowed_library_keys), favorite_keys)
        version = self.db.version("actors", "item_actors", "catalog_items", "catalog_sources", "actor_gallery",
                                  "actor_favorites", "facet_rating", "personal_works", "personal_cast", "users")
        page = self._actors_pages.get_or_create(
            filters, lambda: self._filter_actors(*filters), version=(version, self._gf.get("at")),
        )
        visible = portraits if has_image is not None else allowed_portrait_ids(
            self.db, [c["id"] for c in page["items"]], allowed_library_keys,
        )
        for card in page["items"]:
            gif = card.pop("_gif")
            card["live_portrait"], source = self._live_portrait(card["id"], gif, allow_local=card["id"] in visible)
            if not card.get("avatar") and source == "local_video":
                card["avatar"], _ = self._live_portrait(card["id"], "", still=True)
            samples = card.pop("_samples")
            if favorite and sign_fn:
                card["posters"] = [{"id": iid, "url": _sample_url(sign_fn, iid, art)} for iid, art in samples]
        return page

    def _filter_actors(
        self,
        offset: int = 0,
        limit: int = 30,
        sort_by: str = "count",
        order: str = "desc",
        search: str = "",
        gender: str = "",
        has_image: bool | None = None,
        has_person: bool | None = None,
        birthday_min: str = "",
        birthday_max: str = "",
        height_min: int | None = None,
        height_max: int | None = None,
        bust_min: int | None = None,
        bust_max: int | None = None,
        waist_min: int | None = None,
        waist_max: int | None = None,
        hip_min: int | None = None,
        hip_max: int | None = None,
        cup_min: str = "",
        cup_max: str = "",
        birthplace: str = "",
        favorite: bool = False,
        rating: str = "",
        content_type: str = "",
        user_id: int = 1,
        portraits: frozenset[int] = frozenset(),
        group_item_ids: frozenset[int] | None = None,
        allowed_library_keys: frozenset[str] | None = None,
        favorite_keys: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(int(limit or 30), 200))
        off = max(0, int(offset or 0))
        ct_allowed = content_type_filter(content_type)
        if allowed_library_keys is not None and not allowed_library_keys:
            return {"items": [], "total": 0, "offset": off, "limit": lim}
        if favorite:
            actors, counts, sample_items = self._favorite_actors(
                user_id, favorite_keys, allowed_library_keys, group_item_ids, ct_allowed,
            )
        else:
            sample_items = {}
            scoped = group_item_ids is not None or allowed_library_keys is not None
            actors, counts, by_type = self._actors_base.get_or_create(
                (user_id, scoped), lambda: self._actor_catalog_base(user_id, scoped=scoped),
                version=self.db.version("actors", "item_actors", "catalog_items", "personal_works", "personal_cast", "users"),
                shared=True,
            )
            if ct_allowed and not scoped:
                counts = Counter()
                for ct in ct_allowed:
                    counts.update(by_type.get(ct, {}))
            if scoped:
                counts = Counter()
                # Apply both visibility filters before counting. In a library
                # scope, keep the previous DISTINCT (actor, work, type) rule.
                where, args = [], []
                if group_item_ids is not None:
                    where.append("ci.id IN (SELECT value FROM json_each(?))")
                    args.append(json.dumps(list(group_item_ids)))
                if allowed_library_keys is not None:
                    where.append("EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id "
                                 "AND cs.library_key IN (SELECT value FROM json_each(?)))")
                    args.append(json.dumps(list(allowed_library_keys)))
                total = "count(DISTINCT ci.id)" if allowed_library_keys is not None else "count(*)"
                with self.db.catalog_for_user(user_id, item_ids=group_item_ids) as conn:
                    for aid, ct, n in packed_rows(
                        conn, f"SELECT ia.actor_id, ci.content_type, {total} FROM item_actors ia "
                        "JOIN catalog_items ci ON ci.id=ia.item_id WHERE " + " AND ".join(where)
                        + " GROUP BY ia.actor_id, ci.content_type",
                        tuple(args), columns=("actor_id", "content_type", "count"),
                    ):
                        if not ct_allowed or catalog_content_type(ct) in ct_allowed:
                            counts[aid] += n
        with self.db.user_db() as uconn:
            fav_keys = favorite_keys if favorite_keys is not None else {
                str(r["actor_key"])
                for r in uconn.execute("SELECT actor_key FROM actor_favorites WHERE user_id = ?", (user_id,))
            }
            rating_map = {
                str(r["facet_key"]): int(r["stars"])
                for r in uconn.execute(
                    "SELECT facet_key, stars FROM facet_rating WHERE user_id = ? AND kind = 'actor'",
                    (user_id,),
                )
            }
        gallery_first, gallery_gif_first = self._actors_gallery.get_or_create(
            (user_id,), lambda: self._actor_gallery_base(user_id),
            version=self.db.version("actor_gallery"), shared=True,
        )

        g_filters = {g.strip().lower() for g in gender.split(",") if g.strip()} if gender else set()
        q_low = norm_query(search).lower() if search else ""
        out: list[dict[str, Any]] = []

        relevance: dict[int, int] = {}
        for aid, a in actors.items():
            if (ct_allowed or group_item_ids is not None or allowed_library_keys is not None) and counts.get(aid, 0) <= 0:
                continue
            nm = str(a["canonical_name"])
            bio, aliases = a["bio"], a["aliases"]
            ag = str(a["gender"] or "female").lower()
            if g_filters and ag not in g_filters:
                continue
            is_fav = nm in fav_keys or str(aid) in fav_keys
            if favorite and not is_fav:
                continue
            my_r = rating_map.get(nm, rating_map.get(str(aid), 0))
            if rating:
                if rating == "none" and my_r > 0:
                    continue
                elif rating.strip().rstrip("+").isdigit() and my_r < int(rating.strip().rstrip("+")):
                    continue
            if q_low:
                names = [norm_query(str(x)).lower() for x in (nm, *aliases)]
                if not any(q_low in x for x in names):
                    continue
                relevance[aid] = 0 if q_low in names else 1 if any(x.startswith(q_low) for x in names) else 2

            if has_person is not None and bool(a["birthday"] or bio or json.loads(a["external_ids_json"] or "{}")) != has_person:
                continue
            if birthplace and birthplace.casefold() not in str(bio.get("birthplace") or "").casefold():
                continue
            birthday = str(a["birthday"] or "")
            cup = str(bio.get("cup") or "").strip().upper()
            if (birthday_min or birthday_max) and (
                not birthday or birthday < birthday_min or (birthday_max and birthday > birthday_max)
            ):
                continue
            if (cup_min or cup_max) and (not cup or cup < cup_min.upper() or (cup_max and cup > cup_max.upper())):
                continue
            measures = {k: int(bio.get(k) or 0) for k in ("height", "bust", "waist", "hip")}
            if any(
                not measures[key] or (lo is not None and measures[key] < lo) or (hi is not None and measures[key] > hi)
                for key, lo, hi in (
                    ("height", height_min, height_max), ("bust", bust_min, bust_max),
                    ("waist", waist_min, waist_max), ("hip", hip_min, hip_max),
                ) if lo is not None or hi is not None
            ):
                continue
            # The publisher signs nonempty references and may stat local files.
            # Test presence before pagination but publish only the final page.
            avatar = ""
            if has_image is not None:
                fallback = gallery_first.get(nm) or gallery_first.get(str(aid), "")
                avatar = self._avatar_ref(a, aliases, fallback)
                if (bool(avatar) or aid in portraits) != has_image:
                    continue
            card: dict[str, Any] = {
                "id": aid,
                "name": nm,
                "count": counts.get(aid, 0),
                "gender": ag,
                "birthday": str(a["birthday"] or ""),
                "birthplace": str(bio.get("birthplace") or ""),
                **measures,
                "cup": str(bio.get("cup") or ""),
                "avatar": avatar,
                "aliases": aliases,
                "favorite": is_fav,
                "isFavorite": is_fav,
                "myRating": my_r,
                "updated_at": str(a["updated_at"] or ""),
            }
            out.append(card)

        rev = order.lower() != "asc"
        if sort_by == "name":
            out.sort(key=lambda x: x["name"].lower(), reverse=rev)
        elif sort_by == "my_rating":
            out.sort(key=lambda x: (x["myRating"], x["count"]), reverse=rev)
        elif sort_by in ("height", "bust", "waist", "hip"):
            out.sort(key=lambda x: (int(x.get(sort_by) or 0), x["count"]), reverse=rev)
        elif sort_by in ("birthday", "cup", "updated_at"):
            out.sort(key=lambda x: (str(x.get(sort_by) or ""), x["count"]), reverse=rev)
        else:
            out.sort(key=lambda x: (x["count"], x["name"]), reverse=rev)

        if q_low:
            out.sort(key=lambda x: relevance[x["id"]])
        page = out[off : off + lim]
        for card in page:
            aid, nm = card["id"], card["name"]
            if has_image is None:
                fallback = gallery_first.get(nm) or gallery_first.get(str(aid), "")
                card["avatar"] = self._static_avatar(actors[aid], card["aliases"], fallback)
            else:
                card["avatar"] = self._pub_url(card["avatar"])
            card["_gif"] = gallery_gif_first.get(nm) or gallery_gif_first.get(str(aid), "")
            card["_samples"] = sample_items.get(aid, [])
        return {"items": page, "total": len(out), "offset": off, "limit": lim}

    def is_actor_visible(self, actor_id: int, allowed_library_keys: set[str] | None, *, user_id: int | None = None) -> bool:
        with self.db.catalog_for_user(user_id) as conn:
            if allowed_library_keys is None:
                return conn.execute("SELECT 1 FROM actors WHERE id=?", (actor_id,)).fetchone() is not None
            return conn.execute(
                "SELECT 1 FROM item_actors ia JOIN catalog_sources cs ON cs.item_id=ia.item_id "
                "WHERE ia.actor_id=? AND cs.library_key IN (SELECT value FROM json_each(?)) LIMIT 1",
                (actor_id, json.dumps(list(allowed_library_keys))),
            ).fetchone() is not None

    def lookup_actor(self, name: str, *, user_id: int | None = None, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        target = name.strip()
        if not target:
            return {"id": 0, "name": ""}
        t_low = norm_query(target).lower()
        with self.db.catalog_for_user(user_id) as cconn:
            visible_sql = (" WHERE EXISTS (SELECT 1 FROM item_actors ia JOIN catalog_sources cs "
                           "ON cs.item_id=ia.item_id WHERE ia.actor_id=actors.id "
                           "AND cs.library_key IN (SELECT value FROM json_each(?)))")
            clause = visible_sql if allowed_library_keys is not None else ""
            params = (json.dumps(list(allowed_library_keys)),) if allowed_library_keys is not None else ()
            for r in cconn.execute("SELECT id, canonical_name, aliases_json FROM actors" + clause + " ORDER BY canonical_name = ? DESC", (*params, target)):
                if norm_query(str(r["canonical_name"])).lower() == t_low:
                    return {"id": int(r["id"]), "name": str(r["canonical_name"])}
                aliases = json.loads(r["aliases_json"] or "[]")
                if any(norm_query(str(al)).lower() == t_low for al in aliases):
                    return {"id": int(r["id"]), "name": str(r["canonical_name"])}
        return {"id": 0, "name": target}

    def get_actor_detail(self, actor_id: int, *, user_id: int = 1,
                         allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        with self.db.catalog_for_user(user_id) as cconn:
            row = cconn.execute("SELECT * FROM actors WHERE id = ?", (actor_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"演员 #{actor_id} 不存在")
            cnt = int(cconn.execute(
                "SELECT COUNT(DISTINCT ia.item_id) FROM item_actors ia WHERE ia.actor_id=? AND "
                "(? OR EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ia.item_id "
                "AND cs.library_key IN (SELECT value FROM json_each(?))))",
                (actor_id, allowed_library_keys is None, json.dumps(list(allowed_library_keys or []))),
            ).fetchone()[0])
            if allowed_library_keys is not None and not cnt:
                raise FileNotFoundError(f"演员 #{actor_id} 不存在")
        nm = str(row["canonical_name"])
        bio = json.loads(row["bio_json"] or "{}")
        aliases = json.loads(row["aliases_json"] or "[]")
        gallery = self.list_actor_gallery(actor_id, user_id=user_id, auto_fill=False)
        show_gallery = str(row["gender"] or "").strip().lower() not in ("male", "m", "男")
        avatars = gallery["items"] if show_gallery else []
        with self.db.user_db() as uconn:
            images = [r[0] for r in uconn.execute(
                "SELECT url FROM actor_gallery WHERE user_id=? AND actor_key IN (?,?) ORDER BY id DESC",
                (user_id, nm, str(actor_id)),
            )]
            gif = next((u for u in images if u.startswith("/api/user/photo/") and _is_gif(u)), "")
            fallback = next((u for u in images if not _is_gif(u)), "")
            is_fav = bool(
                uconn.execute(
                    "SELECT 1 FROM actor_favorites WHERE user_id = ? AND actor_key IN (?, ?)",
                    (user_id, nm, str(actor_id)),
                ).fetchone()
            )
            r_row = uconn.execute(
                "SELECT stars FROM facet_rating WHERE user_id = ? AND kind = 'actor' AND facet_key IN (?, ?)",
                (user_id, nm, str(actor_id)),
            ).fetchone()
            follow = uconn.execute(
                "SELECT created_at FROM radar_follows WHERE user_id = ? AND actor_key IN (?, ?) "
                "UNION ALL SELECT updated_at FROM radar_subscriptions WHERE user_id = ? AND kind = 'actor' "
                "AND lower(target_value) = lower(?) ORDER BY 1 DESC LIMIT 1",
                (user_id, nm, str(actor_id), user_id, nm),
            ).fetchone()
            radar_followed = follow is not None
        progress = {}
        if radar_followed:
            from server.ai.search_and_curate import compute_actor_radar_progress

            progress = compute_actor_radar_progress(
                self.db,
                actor_name=nm,
                actor_id=actor_id,
                user_id=user_id,
                fallback_sync=str(follow[0] or "") if follow else "",
            )
        bust_v = int(bio.get("bust") or 0)
        waist_v = int(bio.get("waist") or 0)
        hip_v = int(bio.get("hip") or 0)
        measurements = f"B{bust_v}-W{waist_v}-H{hip_v}" if (bust_v or waist_v or hip_v) else ""
        visible = actor_id in allowed_portrait_ids(self.db, [actor_id], allowed_library_keys)
        live, source = self._live_portrait(actor_id, gif, allow_local=visible)
        avatar = self._static_avatar(row, aliases, fallback)
        if not avatar:
            avatar = next((p["url"] for p in gallery["photos"] if not _is_gif(p["raw_url"])), "")
        if not avatar and source == "local_video":
            # No reference photo: pausing the portrait must not leave an empty panel.
            # This is view-only. Do not turn it into a gallery photo or face reference.
            avatar, _ = self._live_portrait(actor_id, "", still=True)
        return {
            "id": actor_id,
            "name": nm,
            "count": cnt,
            "gender": str(row["gender"] or "female").lower(),
            "birthday": str(row["birthday"] or ""),
            "birthplace": str(bio.get("birthplace") or ""),
            "height": int(bio.get("height") or 0),
            "bust": bust_v,
            "waist": waist_v,
            "hip": hip_v,
            "measurements": measurements,
            "cup": str(bio.get("cup") or ""),
            "overview": str(bio.get("overview") or ""),
            "tagline": str(bio.get("tagline") or ""),
            "aliases": aliases,
            "avatar": avatar,
            "live_portrait": live,
            "live_portrait_source": source,
            "can_generate_live_portrait": visible and bool(local_actor_films(self.db, actor_id)),
            "avatars": avatars,
            "photos": gallery["photos"] if show_gallery else [],
            "updated_at": str(row["updated_at"] or ""),
            "favorite": is_fav,
            "isFavorite": is_fav,
            "radar_followed": radar_followed,
            **({"radar_progress": progress} if radar_followed else {}),
            "myRating": int(r_row["stars"]) if r_row else 0,
        }

    def set_actor_favorite(self, actor_id: int, favorite: bool, *, user_id: int = 1) -> dict[str, Any]:
        nm = self._resolve_actor_name_by_id(actor_id, user_id) or str(actor_id)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if favorite:
                uconn.execute(
                    "INSERT OR IGNORE INTO actor_favorites(user_id, actor_key, created_at) VALUES(?,?,?)",
                    (user_id, nm, now),
                )
            else:
                uconn.execute(
                    "DELETE FROM actor_favorites WHERE user_id = ? AND actor_key IN (?, ?)",
                    (user_id, nm, str(actor_id)),
                )
            total = int(uconn.execute("SELECT COUNT(*) FROM actor_favorites WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {"ok": True, "id": actor_id, "favorite": favorite, "total": total}

    def _actor_row(self, aid):
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM actors WHERE id=?", (aid,)).fetchone()
        if not row:
            raise FileNotFoundError("演员不存在")
        return row

    def actor_sns(self, aid):
        actor = self._actor_row(aid)
        name = actor["canonical_name"]
        by_platform = {}

        def add(platform, url, handle="", label="", verified=1):
            try:
                link = _sns_link(str(platform), str(url).strip(), handle, label, verified)
                by_platform.setdefault(link["platform"], link)
            except ValueError:
                return

        with self.db.user_db() as conn:
            for row in conn.execute("SELECT platform,url,handle FROM actor_sns_links "
                                    "WHERE actor_id=? AND verified=1 ORDER BY platform", (aid,)):
                add(*row)
        for field in ("bio_json", "external_ids_json"):
            try:
                data = json.loads(actor[field] or "{}")
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            for item in data.get("sns") or []:
                if isinstance(item, dict) and item.get("url"):
                    add(item.get("platform", "web"), item["url"], item.get("handle"), item.get("label"))
            for key in ("twitter", "x", "instagram", "wiki", "homepage"):
                if data.get(key):
                    add(key, data[key])
        has_verified_social = any(
            by_platform.get(p, {}).get("verified") == 1 for p in ("x", "instagram")
        )
        if not has_verified_social and name:
            now_ts = time.time()
            if now_ts - self._sns_probe_at.get(aid, 0.0) > 21600.0:
                self._sns_probe_at[aid] = now_ts
                threading.Thread(
                    target=self._enrich_actor_sns_from_avbase,
                    args=(aid, name),
                    daemon=True,
                    name=f"sns-avbase-{aid}",
                ).start()
        q = urllib.parse.quote(name, safe="")
        defaults = [
            ("minnano", f"https://www.minnano-av.com/search_result.php?search_scope=actress&search_word={q}", "公式百科"),
            ("x", f"https://x.com/search?q={q}&f=user", "X / Twitter"),
            ("instagram", f"https://www.instagram.com/explore/search/keyword/?q={q}", "Instagram"),
        ]
        for plat, url, label in defaults:
            add(plat, sites(self.db).url(plat, url), label, label, 0)
        rows = list(by_platform.values())
        return dict(ok=True, actor_id=aid, actor_name=name, links=rows, items=rows, sns=rows)

    def _enrich_actor_sns_from_avbase(self, aid: int, name: str) -> int:
        """从 AVBase 公开演员页自动识别并缓存官方 X / Instagram 认证账号（不阻塞常规查询）。"""
        if not name or self.vision._transport is not None or not self.discovery_enabled:
            return 0
        try:
            url = f"https://www.avbase.net/talents/{urllib.parse.quote(name, safe='')}"
            hdr = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                "Accept-Language": "ja,en;q=0.9",
            }
            view = sites(self.db)
            st, _, body = public_fetch(self.vision.proxy_router, view.url("avbase", url), timeout=5.0,
                                       limit=4 << 20, headers=hdr,
                                       **({"follow_redirects": False} if "avbase" in view.overrides else {}))
            if st != 200 or not body:
                return 0
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', body.decode("utf-8", "ignore"), re.S)
            if not m:
                return 0
            nd = json.loads(m.group(1))
            talent = (nd.get("props") or {}).get("pageProps", {}).get("talent") or {}
            meta = talent.get("meta") if isinstance(talent.get("meta"), dict) else {}
            saved = 0
            for item in meta.get("sns") or []:
                if not isinstance(item, dict):
                    continue
                plat = str(item.get("sns") or item.get("platform") or "").strip().lower()
                handle = str(item.get("id") or item.get("handle") or "").strip().lstrip("@")
                if plat in ("twitter", "x", "instagram") and handle:
                    try:
                        link = _sns_link(plat, handle, f"@{handle}", verified=1)
                        with self.db.user_db() as conn:
                            conn.execute(
                                "INSERT OR IGNORE INTO actor_sns_links(actor_id, platform, url, handle, verified, updated_at) "
                                "VALUES(?,?,?,?,1,?)",
                                (aid, link["platform"], link["url"], link["handle"], utc_now_iso()),
                            )
                            saved += 1
                    except ValueError:
                        continue
            return saved
        except Exception:
            return 0

    def save_actor_sns(self, aid, platform, url, handle):
        self._actor_row(aid)
        link = _sns_link(platform.strip()[:24], url.strip()[:300], handle.strip()[:60])
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO actor_sns_links(actor_id, platform, url, handle, verified, updated_at) VALUES(?,?,?,?,1,?) "
                "ON CONFLICT(actor_id,platform) DO UPDATE SET url=excluded.url, handle=excluded.handle, "
                "verified=1, updated_at=excluded.updated_at",
                (aid, link["platform"], link["url"], link["handle"], utc_now_iso()))
        return {**self.actor_sns(aid), **link}

    def _gf_index(self, blocking=False):
        path = self.assets_dir / "gfriends-index.json"
        gf = self._gf
        if time.time() - gf["at"] < GF_TTL:
            return gf["by_name"]
        if not gf["by_name"]:
            try:
                stamp = path.stat().st_mtime
                by_name, compact = _parse_gf_raw(path.read_text(encoding="utf-8"))
                if by_name:
                    gf.update(by_name=by_name, by_compact=compact, at=stamp)
                    if time.time() - stamp < GF_TTL:
                        return by_name
            except (OSError, ValueError, AttributeError):
                pass
        if not self.discovery_enabled:
            return gf["by_name"]
        if "PYTEST_CURRENT_TEST" in os.environ and self.vision._transport is None:
            return gf["by_name"]
        if not blocking and time.time() < gf["retry"]:
            return gf["by_name"]
        if not self._gf_lock.acquire(blocking=blocking):
            return gf["by_name"]

        def refresh():
            try:
                if time.time() - gf["at"] < GF_TTL:
                    return
                view = sites(self.db)
                status, _, blob = public_fetch(self.vision.proxy_router, view.url("gfriends", GF_INDEX_URL),
                                              timeout=45, limit=32 << 20,
                                              **({"follow_redirects": False} if "gfriends" in view.overrides else {}))
                if status != 200:
                    raise ValueError("索引不可用")
                names, compact = _parse_gf_raw(blob.decode("utf-8"))
                if not names:
                    raise ValueError("空索引")
                gf.update(by_name=names, by_compact=compact, at=time.time())
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(blob)
                tmp.replace(path)
            except (ValueError, OSError, AttributeError, httpx.HTTPError):
                gf["retry"] = time.time() + 120
            finally:
                self._gf_lock.release()

        if blocking:
            refresh()
        else:
            threading.Thread(target=refresh, daemon=True, name="gf-idx-bg").start()
        return gf["by_name"]

    def _gf_urls_for_actor(self, name: str, aliases: list[str], limit: int = 24, blocking=False) -> list[str]:
        """从本地已缓存的 gfriends-index.json（32,000+ 演员）O(1) 命中主名+别名写真 URL。"""
        index = self._gf_index(blocking=blocking)
        if not index:
            return []
        compact = self._gf.get("by_compact") or {}
        out: list[str] = []
        seen: set[str] = set()
        names = [name.strip()] + [a.strip() for a in aliases if a and a.strip() != name.strip()]
        for nm in names:
            if not nm:
                continue
            hits = list(index.get(nm, []))
            if not hits:
                key = nm.replace(" ", "")
                hits = list(compact.get(key, []))
            for u in hits:
                u = sites(self.db).url("gfriends", u)
                if u not in seen:
                    seen.add(u)
                    out.append(u)
                    if len(out) >= limit:
                        return out
        return out


    def _probe_gf_urls_worker(self, urls: list[str]) -> None:
        if not self.discovery_enabled:
            for url in urls:
                self._gf_probe_inflight.discard(url)
            return
        from concurrent.futures import ThreadPoolExecutor
        now = time.time()

        def _probe(u: str) -> tuple[str, bool, str, int]:
            try:
                status, headers, _ = public_fetch(self.vision.proxy_router, u, method="HEAD", timeout=2.5)
                return u, 200 <= status < 300, headers.get("etag", "").strip('"'), int(headers.get("content-length") or 0)
            except Exception:
                return u, False, "", 0

        try:
            with ThreadPoolExecutor(max_workers=8) as ex:
                for u, ok, etag, clen in ex.map(_probe, urls[:24]):
                    if len(self._gf_probe_cache) > 8000:
                        self._gf_probe_cache.clear()
                    self._gf_probe_cache[u] = (now, ok, etag, clen)
        except Exception:
            pass
        finally:
            for u in urls:
                self._gf_probe_inflight.discard(u)


    def _filter_live_gf_urls(self, urls: list[str], max_keep: int = 16, blocking: bool = False) -> list[str]:
        """gfriends 外链验活 + 按 ETag / Content-Length 跨厂牌去重：
        默认 non-blocking（演员详情页 0ms 返回不卡 2.5~5s，未缓存链接交给后台并发 HEAD 验活与指纹采集）。
        """
        if not urls:
            return []
        if not self.discovery_enabled:
            return []
        import threading
        now = time.time()
        need_probe: list[str] = []
        for u in urls:
            hit = self._gf_probe_cache.get(u)
            if (not hit or (now - hit[0]) > 21600.0) and u not in self._gf_probe_inflight:
                need_probe.append(u)

        if need_probe:
            if blocking:
                for u in need_probe[:24]:
                    self._gf_probe_inflight.add(u)
                self._probe_gf_urls_worker(need_probe[:24])
            else:
                batch = need_probe[:24]
                for u in batch:
                    self._gf_probe_inflight.add(u)
                threading.Thread(target=self._probe_gf_urls_worker, args=(batch,), daemon=True, name="gf-probe-bg").start()

        live: list[str] = []
        seen_etags: set[str] = set()
        seen_lens: set[int] = set()
        for u in urls:
            hit = self._gf_probe_cache.get(u)
            if hit is not None:
                _, ok, etag, clen = hit
                if not ok:
                    continue
                if etag and etag in seen_etags:
                    continue
                if clen > 2048 and clen in seen_lens:
                    continue
                if etag:
                    seen_etags.add(etag)
                if clen > 2048:
                    seen_lens.add(clen)
            live.append(u)
            if len(live) >= max_keep:
                break
        return live


    def _scan_local_actor_photos(self, actor_id, name):
        if not name or name in (".", "..") or Path(name).name != name or "/" in name or "\\" in name:
            return

        def names(folder):
            with os.scandir(folder) as entries:
                return tuple(entry.path for entry in islice(entries, 80)
                             if Path(entry.name).suffix.lower() in ALLOWED_IMAGE_EXTS
                             and entry.is_file(follow_symlinks=False))

        rows = []
        for root in (Path(os.environ.get("ACTOR_PHOTOS_DIR") or "/photos"), self.photos_dir):
            base = root / name
            for kind, folder in (("gravure", base / "gravure"), ("sns", base / "sns"), ("gravure", base)):
                try:
                    resolved = folder.resolve()
                    if root.resolve() not in resolved.parents:
                        continue
                    # Only cache directory membership. Each file is still resolved,
                    # authorized and fingerprinted against its own current stamp.
                    paths = self._photo_folders.get_or_create(
                        (folder, resolved), lambda: names(folder),
                        version=_photo_stamp(resolved.stat()), shared=True)
                    rows.extend((name, kind, path) for path in paths)
                except OSError:
                    continue
        if rows:
            with self.db.user_db() as conn:
                known = {p for p, in conn.execute("SELECT file_path FROM actor_photos WHERE actor_key=?", (name,))}
                pending = [(*row, utc_now_iso()) for row in rows if row[2] not in known]
                if pending:
                    conn.executemany("INSERT OR IGNORE INTO actor_photos(actor_key,kind,file_path,created_at) "
                                     "VALUES(?,?,?,?)", pending)

    def local_actor_photos(self, aid, name, user_id):
        self._scan_local_actor_photos(aid, name)
        with self.db.user_db() as conn:
            entries = conn.execute("SELECT url,'gallery','gravure' FROM actor_gallery "
                                   "WHERE user_id=? AND actor_key IN (?,?) ORDER BY id DESC",
                                   (user_id, name, str(aid))).fetchall()
            entries += conn.execute("SELECT file_path,'photo',kind FROM actor_photos "
                                    "WHERE actor_key IN (?,?) ORDER BY id DESC", (name, str(aid))).fetchall()
        seen = set()
        for raw, source, kind in entries:
            try:
                path = None
                if not raw.startswith(("http://", "https://")):
                    path = self.vision.local_image_path(raw)
                    if not path.is_file():
                        continue
                if (path or raw) not in seen:
                    seen.add(path or raw)
                    yield raw, source, "sns" if kind == "sns" else "gravure", path
            except (ValueError, OSError):
                continue

    @staticmethod
    def _actor_images(actor):
        urls = [actor["avatar_path"]]
        for field in ("bio_json", "external_ids_json"):
            data = json.loads(actor[field] or "{}")
            if isinstance(data, dict):
                for key in ("image_urls", "wikimedia", "wikipedia", "avatar_url"):
                    value = data.get(key)
                    urls.extend(value if isinstance(value, list) else [value])
        return [u for u in urls if isinstance(u, str) and u.strip()]

    def _get_actor_ref_features(self, actor, actor_id: int) -> list[Any]:
        """Use trusted portraits only. Never train a reference from web search hits."""
        avatar = str(actor["avatar_path"] or "")
        aliases = json.loads(actor["aliases_json"] or "[]")
        gf = self._gf_urls_for_actor(actor["canonical_name"], aliases, limit=24, blocking=False)
        keys = [self._canonical_photo_key(u) for u in gf]
        saved = self._load_photo_fps(keys)
        paths: list[Path] = []
        for raw in filter(None, [avatar, *gf]):
            try:
                entry = saved.get(self._canonical_photo_key(raw), {})
                if entry.get("bad"):
                    continue
                local = entry.get("local_url") or raw
                if local.startswith(("http://", "https://")):
                    path = self.vision.portrait_cache_path(local)
                    if not path.is_file():
                        digest = hashlib.sha256(local.encode()).hexdigest()[:24]
                        path = next((p for ext in ("jpg", "webp", "png", "gif", "avif")
                                     if (p := self.assets_dir / "img_proxy_cache" / f"p_{digest}.{ext}").is_file()), None)
                else:
                    path = self.vision.local_image_path(local)
                if path and path.is_file() and path not in paths:
                    paths.append(path)
            except (OSError, ValueError):
                continue
            if len(paths) == 2 + bool(avatar):
                break
        from server.media.portrait_verify import component_revision, _MODEL, YUNET_MODEL_PATH
        # A replaced portrait can keep its URL and the actor's metadata timestamp.
        sources = (*paths, self.assets_dir / "models" / _MODEL, Path(YUNET_MODEL_PATH))
        signature = (avatar, actor["updated_at"], tuple((p, component_revision(p)) for p in sources))
        with self._ref_lock:
            cached = self._ref_cache.get(actor_id)
            if cached and cached[0] == signature and cached[1] > time.monotonic():
                return cached[2]
        refs = []
        for path in paths:
            try:
                with path.open("rb") as stream:
                    info = inspect_portrait_bytes(stream.read(MAX_UPLOAD_BYTES + 1))
                if info["ok"] and info["face_count"] == 1:
                    refs.extend(extract_face_features(
                        info["best_bgr"], info["all_faces"], self.assets_dir,
                        proxy_router=self.vision.proxy_router, allow_download=True,
                    ))
            except (OSError, ValueError):
                continue
        after = tuple((p, component_revision(p)) for p in sources)
        if any(a != b for a, b in zip(signature[2], after)
               if a[0] in paths or a[1] is not None):
            return []
        signature = (avatar, actor["updated_at"], after)
        with self._ref_lock:
            if len(self._ref_cache) >= 512:
                self._ref_cache.pop(next(iter(self._ref_cache)))
            self._ref_cache[actor_id] = (signature, time.monotonic() + (3600 if refs else 60), refs)
        return refs

    def _discover_web_lifestyle_urls(
        self, name: str, aliases: list[str], *, handles: list[str] | None = None, max_urls: int = 64
    ) -> list[str]:
        """多源并发聚合公开高清生活照 / グラビア / 写真集 / オフショット：
        1. 查询词严格双引号锁死演员名；
        2. 逐条解析结果标题与来源页 URL，必须命中演员名/别名/官号；
        3. 剔除新闻政治/拍卖商品/DVD 封套/通用百科占位图。
        """
        if not name or self.vision._transport is not None:
            return []
        from concurrent.futures import ThreadPoolExecutor

        hdr = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "ja,en;q=0.9",
        }
        q_name = name.strip()
        exact_tokens, word_pairs = _build_actor_match_tokens(q_name, aliases, handles)
        tasks: list[tuple[str, str]] = [
            ("yahoo", f"https://search.yahoo.co.jp/image/search?p={urllib.parse.quote(f'\"{q_name}\" グラビア 写真')}"),
            ("yahoo", f"https://search.yahoo.co.jp/image/search?p={urllib.parse.quote(f'\"{q_name}\" オフショット インスタ')}"),
            ("bing", f"https://www.bing.com/images/async?q={urllib.parse.quote(f'\"{q_name}\" グラビア 写真集')}&first=1&count=35&adlt=off&qft=+filterui:imagesize-medium"),
            ("bing", f"https://www.bing.com/images/async?q={urllib.parse.quote(f'\"{q_name}\" イベント オフショット')}&first=1&count=35&adlt=off&qft=+filterui:imagesize-medium"),
        ]
        for hdl in (handles or [])[:2]:
            clean_h = hdl.strip().lstrip("@")
            if len(clean_h) >= 4:
                tasks.append(("bing", f"https://www.bing.com/images/async?q={urllib.parse.quote(f'\"{clean_h}\"')}&first=1&count=25&adlt=off&qft=+filterui:imagesize-medium"))

        def _extract_yahoo_algos(obj: Any) -> list[dict[str, Any]]:
            if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "original" in obj[0]:
                return obj
            if isinstance(obj, dict):
                for v in obj.values():
                    res = _extract_yahoo_algos(v)
                    if res:
                        return res
            return []

        def _accept_candidate(img_url: str, title: str, page_url: str) -> bool:
            if not _is_clean_lifestyle_url(img_url):
                return False
            if page_url and _GALLERY_REJECT_URL_RE.search(page_url):
                return False
            # Reject generic Wikimedia images unless filename itself references the actor
            if wiki_image(img_url) and not _result_matches_actor(img_url, exact_tokens, word_pairs):
                return False
            return _result_matches_actor(f"{title} {page_url} {img_url}", exact_tokens, word_pairs)

        def _fetch_one(kind: str, url: str) -> list[str]:
            found: list[str] = []
            try:
                view = sites(self.db)
                st, _, body = public_fetch(self.vision.proxy_router, view.url(kind, url), timeout=5.0,
                                           limit=6 << 20, headers=hdr,
                                           **({"follow_redirects": False} if kind in view.overrides else {}))
                if st != 200 or not body:
                    return []
                txt = body.decode("utf-8", "ignore")
                if kind == "yahoo":
                    m_nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', txt, re.S)
                    if m_nd:
                        nd = json.loads(m_nd.group(1))
                        for item in _extract_yahoo_algos(nd):
                            orig = item.get("original") if isinstance(item.get("original"), dict) else {}
                            iu = str(orig.get("url") or "").strip()
                            ttl = str(item.get("title") or "")
                            pu = str(item.get("url") or "")
                            if iu and _accept_candidate(iu, ttl, pu):
                                found.append(iu)
                else:
                    for mb in re.findall(r'm="(\{[^"]+?\})"', txt):
                        try:
                            d = json.loads(mb.replace("&quot;", '"'))
                        except Exception:
                            continue
                        iu = str(d.get("murl") or "").strip()
                        ttl = str(d.get("t") or "")
                        pu = str(d.get("purl") or "")
                        if iu and _accept_candidate(iu, ttl, pu):
                            found.append(iu)
            except Exception:
                return []
            return found

        out: list[str] = []
        seen: set[str] = set()
        try:
            with ThreadPoolExecutor(max_workers=len(tasks)) as ex:
                for batch in ex.map(lambda t: _fetch_one(t[0], t[1]), tasks):
                    for u in batch:
                        if u not in seen:
                            seen.add(u)
                            out.append(u)
                            if len(out) >= max_urls:
                                return out
        except Exception:
            pass
        return out

    def _bg_fingerprint_remote_urls(self, actor_id: int, urls: list[str]) -> None:
        """后台静默计算未缓存外链写真的感知指纹并入库，确保二次刷新与跨厂牌彻底零重复。"""
        from concurrent.futures import ThreadPoolExecutor

        def _fp_one(raw: str) -> None:
            key = self._canonical_photo_key(raw)
            try:
                blob = self.vision.image_bytes(raw, timeout=8.0)
                if len(blob) < 6000 or _is_placeholder_bytes(blob):
                    self._save_photo_fp(key, None, bad=True)
                    return
                fp = _calc_photo_fp_bytes(blob)
                if not fp or min(fp["w"], fp["h"]) < 200:
                    self._save_photo_fp(key, None, bad=True)
                    return
                self._save_photo_fp(key, fp, bad=False)
            except Exception:
                self._save_photo_fp(key, None, bad=True)

        try:
            with ThreadPoolExecutor(max_workers=6) as ex:
                list(ex.map(_fp_one, urls[:32]))
        finally:
            self._gallery_bg_inflight.discard(actor_id)

    def _prune_duplicate_gallery_rows(self, actor_id: int, name: str, user_id: int) -> int:
        """清理同一演员历史已入库但视觉重复或来自黑名单/误判站点的 actor_gallery 记录（优先保留更高分辨率版本）。"""
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT id, url FROM actor_gallery WHERE user_id=? AND actor_key IN (?,?) ORDER BY id ASC",
                (user_id, name, str(actor_id)),
            ).fetchall()
            src_by_local = {
                str(r["local_url"]): str(r["url_key"])
                for r in conn.execute(
                    "SELECT local_url, url_key FROM actor_photo_fingerprints WHERE local_url != ''"
                ).fetchall()
            }
        if not rows:
            return 0
        kept: list[tuple[int, str, dict[str, Any]]] = []
        drop_ids: list[int] = []
        bad_keys: list[str] = []
        for r in rows:
            rid, raw = int(r["id"]), str(r["url"] or "")
            src_key = src_by_local.get(raw, "")
            if src_key.startswith(("http://", "https://")) and not _is_clean_lifestyle_url(src_key):
                drop_ids.append(rid)
                bad_keys.append(src_key)
                continue
            fp = None
            if not raw.startswith(("http://", "https://")):
                try:
                    p = self.vision.local_image_path(raw)
                    fp = _photo_fp(p) if p.is_file() else None
                except Exception:
                    fp = None
            if not fp:
                continue
            dup_idx = next((i for i, (_, _, kfp) in enumerate(kept) if _is_visual_dup(fp, kfp)), -1)
            if dup_idx >= 0:
                prev_id, prev_raw, prev_fp = kept[dup_idx]
                if (fp["w"] * fp["h"]) > (prev_fp["w"] * prev_fp["h"]):
                    drop_ids.append(prev_id)
                    kept[dup_idx] = (rid, raw, fp)
                else:
                    drop_ids.append(rid)
            else:
                kept.append((rid, raw, fp))
        if drop_ids:
            with self.db.user_db() as conn:
                conn.executemany("DELETE FROM actor_gallery WHERE id=?", [(i,) for i in drop_ids])
                for bk in bad_keys:
                    conn.execute(
                        "UPDATE actor_photo_fingerprints SET bad=1, local_url='', updated_at=? WHERE url_key=?",
                        (utc_now_iso(), bk),
                    )
        return len(drop_ids)

    def _kick_gallery_autofill(self, actor_id: int, user_id: int) -> bool:
        """首次访问写真数量不足的演员页时，后台静默并发多源补齐并深度去重（6 小时防重入冷却，最多 2 路并发）。"""
        if not self.discovery_enabled and self.vision._transport is None and "gallery_fetch" not in self.__dict__:
            return False
        now_ts = time.time()
        with self._gallery_autofill_lock:
            if actor_id in self._gallery_autofill_inflight:
                return True
            if self.warmup.paused("photos"):
                return False
            if (now_ts - self._gallery_autofill_at.get(actor_id, 0.0)) < 21600.0:
                return False
            self._gallery_autofill_inflight.add(actor_id)
            self._gallery_autofill_at[actor_id] = now_ts

        def _worker() -> None:
            acquired = False
            try:
                self._gallery_autofill_sem.acquire()
                acquired = True
                # Another request can pause automatic photo enrichment while
                # this worker is waiting for one of the two free slots.
                if self.warmup.paused("photos"):
                    with self._gallery_autofill_lock:
                        self._gallery_autofill_at.pop(actor_id, None)
                    return
                self.gallery_fetch(actor_id, limit=36, user_id=user_id)
            except Exception:
                pass
            finally:
                if acquired:
                    self._gallery_autofill_sem.release()
                with self._gallery_autofill_lock:
                    self._gallery_autofill_inflight.discard(actor_id)

        threading.Thread(target=_worker, daemon=True, name=f"gal-fill-{actor_id}").start()
        return True

    def list_actor_gallery(self, actor_id: int, *, user_id: int = 1, auto_fill: bool = True) -> dict[str, Any]:
        if actor_id >= FIRST_PERSONAL_ID:
            # A private credit is not a permission to search for photos or generate a portrait.
            if not self._resolve_actor_name_by_id(actor_id, user_id):
                raise FileNotFoundError("演员不存在")
            return {"items": [], "photos": [], "total": 0}
        actor = self._actor_row(actor_id)
        name = actor["canonical_name"]
        aliases = json.loads(actor["aliases_json"] or "[]")
        local_entries = list(self.local_actor_photos(actor_id, name, user_id))
        actor_imgs = list(self._actor_images(actor))
        gf_hits = self._gf_urls_for_actor(name, aliases, limit=60)
        gf_live = self._filter_live_gf_urls(gf_hits, max_keep=48)

        keys = [self._canonical_photo_key(u) for u in [*actor_imgs, *gf_live, *(item[0] for item in local_entries)]]
        fp_store = self._load_photo_fps(list(dict.fromkeys(keys)))

        photos: list[dict[str, Any]] = []
        fps: list[dict[str, Any]] = []
        seen: set[str] = set()
        seen_local_urls: set[str] = set()
        need_bg_fp: list[str] = []

        def add(raw: str, source: str, path: Path | None = None, prepared=None) -> None:
            key = self._canonical_photo_key(raw)
            if key in seen or fp_store.get(key, {}).get("bad"):
                return
            remote = raw.startswith(("http://", "https://"))
            fp: dict[str, Any] | None = None
            if remote:
                rec = fp_store.get(key)
                if rec:
                    if rec.get("local_url") and rec["local_url"] in seen_local_urls:
                        return
                    fp = rec.get("fp")
                if fp is None:
                    cpath = self.vision.portrait_cache_path(raw)
                    if cpath.is_file():
                        fp = _photo_fp(cpath)
                        if fp:
                            self._save_photo_fp(key, fp, bad=False)
                    else:
                        need_bg_fp.append(raw)
            else:
                if not path:
                    try:
                        path = self.vision.local_image_path(raw)
                        if not path.is_file():
                            return
                    except (OSError, ValueError):
                        return
                    fp = _photo_fp(path)
                else:
                    fp = prepared

            if fp is not None:
                if any(_is_visual_dup(fp, prev) for prev in fps):
                    return
                fps.append(fp)

            seen.add(key)
            if raw.startswith("/api/user/photo/"):
                seen_local_urls.add(raw)
            url = self._pub_url(raw) if raw.startswith("/api/user/photo/") else self.vision.portrait_url(raw, mode="raw")
            photos.append({
                "url": url,
                "raw_url": raw,
                "source": source,
                "width": int(fp["w"]) if fp else 0,
                "height": int(fp["h"]) if fp else 0,
            })

        def fingerprint(entry):
            raw, _, _, path = entry
            key = self._canonical_photo_key(raw)
            if path and key not in seen and not fp_store.get(key, {}).get("bad"):
                return _photo_fp(path)

        for i in range(0, len(local_entries), 2):
            pair = local_entries[i:i + 2]
            for (raw, source, _, path), fp in zip(pair, _read_pair(fingerprint, pair)):
                add(raw, source, path, fp)
        for raw in actor_imgs:
            add(raw, "wikimedia" if wiki_image(raw) else "avatar")
        for raw in gf_live:
            add(raw, "gfriends")

        local_saved = sum(1 for p in photos if p.get("source") in ("gallery", "photo"))
        warming = actor_id in self._gallery_autofill_inflight
        if (
            auto_fill
            and local_saved < 18
            and self.vision._transport is None
            and "PYTEST_CURRENT_TEST" not in os.environ
        ):
            warming = self._kick_gallery_autofill(actor_id, user_id)
        elif (need_bg_fp and not self.warmup.paused("photos")
              and self.vision._transport is None and "PYTEST_CURRENT_TEST" not in os.environ):
            now_ts = time.time()
            if actor_id not in self._gallery_bg_inflight and (now_ts - self._gallery_bg_at.get(actor_id, 0.0)) > 180.0:
                self._gallery_bg_inflight.add(actor_id)
                self._gallery_bg_at[actor_id] = now_ts
                threading.Thread(
                    target=self._bg_fingerprint_remote_urls,
                    args=(actor_id, need_bg_fp),
                    daemon=True,
                    name=f"gf-fp-{actor_id}",
                ).start()

        return {
            "ok": True,
            "actor_id": actor_id,
            "warming": warming,
            "items": [p["url"] for p in photos],
            "photos": photos,
        }

    def _pick_prewarm_actor_ids(self, max_actors: int = 80) -> list[int]:
        """按「收藏演员 → 雷达追更演员 → 库内作品数最多的女演员」优先级筛选待预热演员列表。"""
        cutoff_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
        with self.db.user_db() as uconn:
            fav_keys = {str(r[0]) for r in uconn.execute("SELECT actor_key FROM actor_favorites").fetchall()}
            rad_keys = {str(r[0]) for r in uconn.execute("SELECT actor_key FROM radar_follows").fetchall()}
            try:
                rad_keys.update(
                    str(r[0])
                    for r in uconn.execute("SELECT target_value FROM radar_subscriptions WHERE kind='actor'").fetchall()
                )
            except Exception:
                pass
            local_counts: dict[str, int] = {}
            for r in uconn.execute("SELECT actor_key, COUNT(*) FROM actor_gallery GROUP BY actor_key").fetchall():
                local_counts[str(r[0])] = int(r[1])
            recent_ids = {
                int(r[0])
                for r in uconn.execute(
                    "SELECT actor_id FROM actor_photo_prewarm WHERE last_attempt_at >= ?", (cutoff_iso,)
                ).fetchall()
            }

        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT a.id, a.canonical_name, a.gender, COUNT(ia.item_id) AS film_cnt "
                "FROM actors a LEFT JOIN item_actors ia ON ia.actor_id = a.id "
                "GROUP BY a.id ORDER BY film_cnt DESC LIMIT 400"
            ).fetchall()

        tier1: list[int] = []
        tier2: list[int] = []
        tier3: list[int] = []
        for r in rows:
            aid = int(r["id"])
            nm = str(r["canonical_name"] or "").strip()
            if not nm or aid in recent_ids or str(r["gender"] or "").strip().lower() in ("male", "m", "男"):
                continue
            have = local_counts.get(nm, 0) + local_counts.get(str(aid), 0)
            if have >= 18:
                continue
            is_fav = nm in fav_keys or str(aid) in fav_keys
            is_rad = nm in rad_keys or str(aid) in rad_keys
            if is_fav:
                tier1.append(aid)
            elif is_rad:
                tier2.append(aid)
            elif str(r["gender"] or "female").lower() != "male" and int(r["film_cnt"] or 0) >= 2:
                tier3.append(aid)
        return (tier1 + tier2 + tier3)[:max_actors]

    def _record_prewarm(self, actor_id: int, photo_count: int) -> None:
        try:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO actor_photo_prewarm(actor_id, photo_count, last_attempt_at) VALUES(?,?,?) "
                    "ON CONFLICT(actor_id) DO UPDATE SET photo_count=excluded.photo_count, last_attempt_at=excluded.last_attempt_at",
                    (actor_id, int(photo_count), utc_now_iso()),
                )
        except Exception:
            pass

    def _load_live_rotation_state(self) -> dict[str, dict[str, Any]]:
        try:
            with self.db.user_db() as conn:
                row = conn.execute(
                    "SELECT value_json FROM app_settings WHERE key = 'actor_live_portrait_rotation'"
                ).fetchone()
                if row and row["value_json"]:
                    data = json.loads(row["value_json"])
                    if isinstance(data, dict):
                        return data
        except Exception:
            pass
        return {}

    def _save_live_rotation_entry(self, actor_id: int, seed: int, *, made: bool, protect: bool = False) -> None:
        with self._rotation_lock:
            self._update_live_rotation(actor_id, seed, made=made, protect=protect)

    def _update_live_rotation(self, actor_id: int, seed: int, *, made: bool, protect: bool) -> None:
        from server.media import portrait_storage
        try:
            # Serialize the whole read/modify/write with cache publication. A late
            # rotation may not clear a manual selection made during encoding.
            with portrait_storage.LOCK, self.db.user_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                state = portrait_storage._load(conn, portrait_storage._ROTATION)
                previous = state.get(str(actor_id)) or {}
                state[str(actor_id)] = {
                    "seed": int(seed), "attempted_at": time.time(),
                    "protected": protect or bool(previous.get("protected")),
                    "rotated_at": time.time() if made else previous.get("rotated_at", 0.0),
                }
                # Explicit choices and opt-outs are user preferences, not cache entries.
                if len(state) > 1500:
                    pinned = {k: r for k, r in state.items() if r.get("protected")}
                    recent = sorted(
                        ((k, r) for k, r in state.items() if k not in pinned),
                        key=lambda pair: float(pair[1].get("attempted_at") or pair[1].get("rotated_at") or 0.),
                        reverse=True,
                    )
                    state = {**pinned, **dict(recent[:1500])}
                portrait_storage._write(conn, portrait_storage._ROTATION, state)
        except Exception:
            logging.getLogger(__name__).warning("无法保存肖像轮换记录，保留当前头像。")

    def protect_portrait(self, actor_id: int) -> None:
        self.warmup.forget(actor_id)
        old = self._load_live_rotation_state().get(str(actor_id)) or {}
        self._save_live_rotation_entry(actor_id, old.get("seed", 0), made=False, protect=True)

    def generate_live_portrait(self, actor_id: int, regenerate: bool = False, **sampling) -> dict[str, Any]:
        from server.media.live_portrait import requester_allowed
        if not requester_allowed(self.db, actor_id, sampling.get("requester")):
            return {"ok": False, "reason": "permission", "error": "片库权限有变化，已保留原头像。"}
        try:
            actor = self._actor_row(actor_id)
        except FileNotFoundError:
            return {"ok": False, "reason": "gone", "error": "演员不存在，请刷新演员列表。"}
        acquired = self._live_lock.acquire(blocking=False)
        if not acquired and not sampling.get("automatic"):
            self.warmup.preempt_auto()
            acquired = self._live_lock.acquire(timeout=8.0)
        if not acquired:
            return {"ok": False, "busy": True, "error": "正在制作另一张动态肖像，请稍后再试。"}
        try:
            if not regenerate and get_live_portrait_path(self.assets_dir, actor_id):
                url, src = self._live_portrait(actor_id, "")
                return {"ok": True, "source": src or "local_video", "cached": True, "live_portrait": url}
            if not local_actor_films(self.db, actor_id):
                return {"ok": False, "reason": "no_files", "error": "没有可用的本地影片，请添加已在线的本地视频后再试。"}
            if actor_id not in self._live_seeds:
                saved = self._load_live_rotation_state().get(str(actor_id)) or {}
                # Store the last actual attempt, not the moment of a busy/failed request.
                self._live_seeds[actor_id] = int(saved["seed"]) + 1 if "seed" in saved else int(regenerate)
            refs = self._get_actor_ref_features(actor, actor_id)
            with self._ref_lock:
                cached = self._ref_cache.get(actor_id)

            def reference_check():
                from server.media.portrait_verify import component_revision
                if not cached or cached[2] is not refs:
                    return False
                signature = cached[0]
                try:
                    current = self._actor_row(actor_id)
                except FileNotFoundError:
                    return False
                return (str(current["avatar_path"] or "") == signature[0] and
                        current["updated_at"] == signature[1] and
                        all(component_revision(p) == rev for p, rev in signature[2]))

            result = generate_actor_live_portrait(
                self.db, self.assets_dir, actor_id, ref_features=refs,
                seed_offset=self._live_seeds[actor_id], reference_check=reference_check,
                reference_revision=hashlib.sha256(repr(cached[0]).encode()).hexdigest() if cached else "",
                **sampling,
            )
            result.pop("path", None)  # Never expose server disk paths.
            made = bool(result.get("ok"))
            if made or result.get("reason") in ("no_match", "no_frames", "no_motion", "no_reference"):
                self._save_live_rotation_entry(actor_id, self._live_seeds[actor_id], made=made)
                self._live_seeds[actor_id] += 1
            if made:
                result["live_portrait"], _ = self._live_portrait(actor_id, "")
            return result
        finally:
            self._live_lock.release()

    def delete_live_portrait(self, actor_id: int) -> dict[str, Any]:
        from server.media.portrait_storage import Conflict
        try:
            self.warmup.forget(actor_id)
            removed = delete_actor_live_portrait(self.assets_dir, actor_id, db=self.db)
        except (OSError, Conflict, ValueError):
            return {"ok": False, "error": "肖像暂时无法删除，请稍后重试。"}
        self._live_seeds.pop(actor_id, None)
        return {"ok": True, "deleted": removed}

    def rotate_stale_live_portraits(
        self,
        *,
        max_age_days: float | None = None,
        max_rotate: int = 4,
        background: bool = False,
    ) -> dict[str, Any]:
        """Periodically refresh cached actor animated WebPs older than `max_age_days` (default 7d) for freshness."""
        days = float(
            max_age_days
            if max_age_days is not None
            else os.environ.get("AVERA_LIVE_PORTRAIT_ROTATE_DAYS", "7") or 7
        )
        max_age_sec = max(60.0, days * 86400.0)
        now = time.time()
        lp_dir = self.assets_dir / "live_portraits"
        if not lp_dir.is_dir() or lp_dir.is_symlink():
            return {"ok": True, "rotated": 0, "checked": 0}
        saved_state = self._load_live_rotation_state()
        stale: list[tuple[float, int]] = []
        checked = 0
        for p in lp_dir.glob(f"actor_*_v{LIVE_PORTRAIT_VERSION}.webp"):
            if p.is_symlink():
                continue
            m = re.match(r"^actor_([1-9]\d{0,17})_v\d+\.webp$", p.name)
            if not m:
                continue
            checked += 1
            aid = int(m.group(1))
            try:
                mtime = float(p.stat().st_mtime)
            except OSError:
                continue
            entry = saved_state.get(str(aid)) or {}
            recorded = float(entry.get("rotated_at") or 0.0)
            if entry.get("protected") or (background and (not recorded or mtime > recorded+2.)):
                continue
            last_ts = min(mtime, recorded) if recorded > 0 else mtime
            age = now - last_ts
            if age >= max_age_sec:
                stale.append((last_ts, aid))
        stale.sort(key=lambda x: x[0])  # Oldest rotated first
        rotated = 0
        for _ts, aid in stale:
            if rotated >= max_rotate or self._prewarm_stop.is_set() or self._gallery_autofill_inflight:
                break
            if not local_actor_films(self.db, aid):
                continue
            if background:
                if self.warmup.paused("portraits") or self.warmup.is_playing():
                    break
                res = self.warmup.enqueue(aid, regenerate=True, automatic=True)
            else:
                res = self.generate_live_portrait(aid, regenerate=True)
            if res.get("ok") or (res.get("auto") and res["state"] in ("pending", "running")):
                rotated += 1
        return {"ok": True, "rotated": rotated, "checked": checked, "stale_candidates": len(stale)}

    def _portrait_avatar_revision(self, raw, cloud_roots):
        """Local change signal only. No downloads, image decoding or identity claims."""
        from server.media.cloud_guard import is_path_on_cloud_mount
        from server.media.portrait_evidence import unambiguous_file
        from server.media.portrait_verify import component_revision

        if not isinstance(raw, str) or not raw:
            return ""
        if raw.startswith(("https://", "http://")):
            path = self.vision.portrait_cache_path(raw)
        elif raw.startswith("/api/user/photo/"):
            name = raw.split("?", 1)[0].removeprefix("/api/user/photo/")
            if not name or Path(name).name != name or ":" in name:
                return ""
            path = self.assets_dir / "photos" / name
        else:
            path = Path(raw)
        if (path.suffix.lower() not in ALLOWED_IMAGE_EXTS or not path.is_relative_to(self.assets_dir)
                or is_path_on_cloud_mount(path, cloud_roots)):
            return ""
        try:
            if not unambiguous_file(path, self.assets_dir):
                return ""
            stamp = component_revision(path)
        except (OSError, ValueError, RuntimeError):
            return ""
        return hashlib.sha256(repr((raw, stamp)).encode()).hexdigest() if stamp else ""

    def _prewarm_live_portraits(self) -> None:
        from server.media.cloud_guard import get_cloud_mount_scope

        if self.warmup.paused("portraits"):
            return
        cloud, cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.user_db() as conn:
            preferred = {r[0] for r in conn.execute(
                "SELECT actor_key FROM actor_favorites UNION "
                "SELECT facet_key FROM facet_rating WHERE kind='actor' AND stars>=4"
            )}
            gifs = dict(conn.execute(
                "SELECT actor_key,url FROM actor_gallery WHERE url LIKE '/api/user/photo/%.gif' ORDER BY id"
            ))
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT a.id,a.canonical_name,a.avatar_path,group_concat(DISTINCT ia.item_id) "
                "FROM actors a JOIN item_actors ia ON ia.actor_id=a.id "
                "JOIN catalog_sources s ON s.item_id=ia.item_id JOIN libraries l ON l.library_key=s.library_key "
                "WHERE lower(a.gender)='female' AND s.is_online=1 AND s.is_strm=0 AND s.file_path!='' "
                "AND s.provider IN ('local','legacy_amane') AND l.provider IN ('local','legacy_amane') "
                "AND s.library_key NOT IN (SELECT value FROM json_each(?)) "
                "GROUP BY a.id ORDER BY COUNT(DISTINCT ia.item_id) DESC,a.id", (json.dumps(sorted(cloud)),),
            ).fetchall()
        state = self._load_live_rotation_state()
        now = time.time()
        from server.media.portrait_storage import deferred, preflight
        if not preflight(self.db, self.assets_dir):
            return
        recent = self.warmup.recent(now-86400)
        waiting = recent & self.warmup.waiting_for_material()
        held = deferred(self.db, self.assets_dir)
        # Rank all locally eligible actors. A failed start must not consume
        # one of the first slots on every subsequent cycle.
        candidates = []
        for aid, name, avatar, ids in rows:
            record = state.get(str(aid)) or {}
            if aid in held or record.get("protected") or (aid in recent and aid not in waiting):
                continue
            last = float(record.get("attempted_at", 0))
            if aid not in recent and last and now-last < 86400:
                continue
            candidates.append((name not in preferred and str(aid) not in preferred, last, aid, name,
                               avatar, ids))
        # Check recent new evidence before a large untouched backlog can
        # evict its completed job from the bounded history.
        candidates.sort(key=lambda row: (row[2] not in waiting, *row[:2]))
        enqueued = 0
        for _, _, aid, name, avatar, ids in candidates:
            if enqueued >= 8 or self._prewarm_stop.is_set() or self.warmup.paused("portraits"):
                break
            if self._gallery_autofill_inflight or self.warmup.is_playing():
                break
            works = frozenset(map(int, ids.split(",")))
            retry = None
            if aid in recent:
                revision = self._portrait_avatar_revision(avatar, cloud_roots)
                retry = self.warmup.reconsider(aid, revision, works)
                if retry is None:
                    continue
            if self._live_portrait(aid, gifs.get(name) or gifs.get(str(aid), ""))[0]:
                continue
            check = {"exclude": retry[1]} if retry and retry[1] else {}
            if local_actor_films(self.db, aid, **check):
                if retry is None:
                    revision = self._portrait_avatar_revision(avatar, cloud_roots)
                result = self.warmup.enqueue(aid, automatic=True, avatar_revision=revision,
                                             works=works, reconsider=retry)
                if result["state"] == "full":
                    break
                if result.get("auto") and result["state"] in ("pending", "running"):
                    enqueued += 1
        if not self._prewarm_stop.is_set() and not self._gallery_autofill_inflight:
            self.rotate_stale_live_portraits(max_rotate=2, background=True)

    def background_allowed(self) -> bool:
        return (
            self.vision._transport is None
            and "PYTEST_CURRENT_TEST" not in os.environ
            and os.environ.get("AVERA_DISABLE_BG_PREWARM", "").strip().lower() not in ("1", "true", "yes")
        )

    def start_gallery_prewarm(self) -> None:
        """Low-priority: give startup, direct requests and playback precedence."""
        if not self.background_allowed():
            return
        if self._prewarm_thread and self._prewarm_thread.is_alive():
            return
        self._prewarm_stop.clear()

        def _loop() -> None:
            # 启动后静默让出 60 秒给首页与常规监控初始化，避免刚启动就占用 NAS 磁盘与 CPU
            if self._prewarm_stop.wait(60.0):
                return
            while not self._prewarm_stop.is_set():
                # Portraits have an independent one-at-a-time worker. Never
                # leave them behind a large batch of external photo lookups.
                try:
                    self._prewarm_live_portraits()
                    self.warmup.activity("portraits", failed=False)
                except Exception:
                    self.warmup.activity("portraits", failed=True)
                if not self.warmup.paused("covers") and not self.warmup.is_playing():
                    from server.media.live_portrait import prewarm_local_live_covers

                    self.warmup.activity("covers", running=True)
                    try:
                        report = prewarm_local_live_covers(
                            self.db, self.assets_dir, limit=6, include_wide_top=3, stop_event=self._prewarm_stop,
                            pause_event=self.warmup.lane_stop("covers"), cooldown_sec=3.0,
                            yielding=self.warmup.is_playing,
                        )
                        self.warmup.activity("covers", running=False, done=report.get("generated", 0),
                                             failed=bool(report.get("errors")))
                    except Exception:
                        self.warmup.activity("covers", running=False, failed=True)
                if not self.warmup.paused("photos") and not self._prewarm_stop.is_set():
                    done = 0
                    failed = False
                    try:
                        self.warmup.activity("photos", running=True)
                        self._gf_index(blocking=True)
                        queue = self._pick_prewarm_actor_ids(max_actors=80)
                        for aid in queue:
                            if self._prewarm_stop.is_set() or self.warmup.paused("photos"):
                                break
                            while self._gallery_autofill_inflight or self.warmup.is_playing():
                                if self._prewarm_stop.wait(2.0):
                                    return
                                if self.warmup.paused("photos"):
                                    break
                            if self.warmup.paused("photos"):
                                break
                            if not self._gallery_autofill_sem.acquire(timeout=2.0):
                                continue
                            try:
                                if self._prewarm_stop.is_set() or self.warmup.paused("photos"):
                                    break
                                self.warmup.activity("photos", running=True, done=done, total=len(queue))
                                res = self.gallery_fetch(aid, limit=32, user_id=1)
                                self._record_prewarm(aid, len(res.get("photos") or []))
                                done += 1
                            except Exception:
                                self._record_prewarm(aid, 0)
                                failed = True
                            finally:
                                self._gallery_autofill_sem.release()
                            if self._prewarm_stop.wait(2.5):
                                return
                    except Exception:
                        failed = True
                    finally:
                        self.warmup.activity("photos", running=False, done=done, failed=failed)
                # 每 45 分钟巡检一轮新收藏/新追更/新入库热门演员
                if self._prewarm_stop.wait(2700.0):
                    return

        self._prewarm_thread = threading.Thread(target=_loop, daemon=True, name="avera-gallery-prewarm")
        self._prewarm_thread.start()

    def stop_gallery_prewarm(self) -> None:
        self._prewarm_stop.set()

    def gallery_fetch(self, actor_id: int, limit: int = 36, *, user_id: int = 1) -> dict[str, Any]:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        actor = self._actor_row(actor_id)
        name = actor["canonical_name"]
        aliases = json.loads(actor["aliases_json"] or "[]")
        target_total = max(1, min(int(limit or 36), 60))

        # 0. Clean up any legacy duplicate rows & kick off official SNS enrichment asynchronously (never block downloads!)
        pruned = self._prune_duplicate_gallery_rows(actor_id, name, user_id)
        if self.vision._transport is None:
            threading.Thread(
                target=self._enrich_actor_sns_from_avbase,
                args=(actor_id, name),
                daemon=True,
                name=f"sns-fetch-{actor_id}",
            ).start()

        # 1. Aggregate candidates from gfriends (all aliases) + Wikimedia + Yahoo JP + Bing lifestyle/gravure
        with self.db.user_db() as uconn:
            verified_handles = [
                str(r[0]) for r in uconn.execute(
                    "SELECT handle FROM actor_sns_links WHERE actor_id=? AND verified=1 AND handle != ''", (actor_id,)
                ).fetchall()
            ]
        gf_urls = self._gf_urls_for_actor(name, aliases, limit=60, blocking=True)
        wiki_urls = [u for u in self._actor_images(actor) if wiki_image(u)]
        web_urls = self._discover_web_lifestyle_urls(name, aliases, handles=verified_handles, max_urls=72)
        candidates: list[tuple[str, str]] = []
        seen_c: set[str] = set()
        for src_tag, seq in (("gfriends", gf_urls), ("wikimedia", wiki_urls), ("web", web_urls)):
            for u in seq:
                k = self._canonical_photo_key(u)
                if k not in seen_c:
                    seen_c.add(k)
                    candidates.append((u, src_tag))

        # 2. Load existing local fingerprints so we NEVER re-import visual duplicates
        fps: list[dict[str, Any]] = []
        for _, _, _, path in self.local_actor_photos(actor_id, name, user_id):
            fp = _photo_fp(path)
            if fp:
                fps.append(fp)

        existing_cnt = len(fps)
        need_more = max(4, target_total - existing_cnt) if existing_cnt < target_total else min(12, target_total)
        fp_store = self._load_photo_fps([self._canonical_photo_key(u) for u, _ in candidates])

        queue: list[tuple[str, str]] = []
        for u, src_tag in candidates:
            rec = fp_store.get(self._canonical_photo_key(u))
            if rec:
                if rec.get("bad") or rec.get("local_url"):
                    continue
                if rec.get("fp") and any(_is_visual_dup(rec["fp"], prev) for prev in fps):
                    continue
            queue.append((u, src_tag))

        added = duplicates_skipped = failures = 0
        sources_hit: set[str] = set()

        batch_urls = queue[: max(need_more * 3, 48)]
        refs = self._get_actor_ref_features(actor, actor_id) if any(tag == "web" for _, tag in batch_urls) else []

        def _download(item: tuple[str, str]) -> tuple[str, str, bytes | None, str, dict[str, Any] | None]:
            url, src_tag = item
            try:
                blob = self.vision.image_bytes(url, timeout=5.0)
                if len(blob) < 10_000 or _is_placeholder_bytes(blob):
                    return url, src_tag, None, "", None
                with Image.open(io.BytesIO(blob)) as img:
                    ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}.get(img.format or "", "")
                if not ext:
                    return url, src_tag, None, "", None
                fp = _calc_photo_fp_bytes(blob)
                if not fp:
                    return url, src_tag, None, "", None
                w, h = fp["w"], fp["h"]
                ratio = w / float(max(1, h))
                if min(w, h) < 280 or ratio < 0.35 or ratio > 2.45:
                    return url, src_tag, None, "", None
                if src_tag == "web":
                    reason = _portrait_rejection(blob, ext == "gif", refs, self.assets_dir)
                    if reason:
                        return url, src_tag, None, reason, None
                return url, src_tag, blob, ext, fp
            except Exception:
                return url, src_tag, None, "", None

        if batch_urls:
            ex = ThreadPoolExecutor(max_workers=12)
            deadline = time.monotonic() + 14.0
            try:
                fut_map = {ex.submit(_download, item): item for item in batch_urls}
                try:
                    for fut in as_completed(fut_map, timeout=14.0):
                        if time.monotonic() > deadline:
                            break
                        url, src_tag, blob, ext, fp = fut.result()
                        key = self._canonical_photo_key(url)
                        if not blob or not fp:
                            failures += 1
                            if ext != "detector_unavailable":
                                self._save_photo_fp(key, None, bad=True)
                            continue
                        if any(_is_visual_dup(fp, prev) for prev in fps):
                            duplicates_skipped += 1
                            self._save_photo_fp(key, fp, bad=False)
                            continue
                        fname, _ = self.save_photo_bytes(blob, ext)
                        local_url = f"/api/user/photo/{fname}"
                        with self.db.user_db() as conn:
                            ins = conn.execute(
                                "INSERT OR IGNORE INTO actor_gallery(user_id,actor_key,url,created_at) VALUES(?,?,?,?)",
                                (user_id, name, local_url, utc_now_iso()),
                            ).rowcount
                        self._save_photo_fp(key, fp, local_url=local_url, bad=False)
                        fps.append(fp)
                        if ins:
                            added += ins
                            sources_hit.add(src_tag)
                        if added >= need_more:
                            break
                except TimeoutError:
                    pass
            finally:
                # Immediately abandon slow/dead stragglers once target count or time budget is hit!
                ex.shutdown(wait=False, cancel_futures=True)

        gal = self.list_actor_gallery(actor_id, user_id=user_id, auto_fill=False)
        self._record_prewarm(actor_id, len(gal["photos"]))
        total_now = len(gal["photos"])
        parts: list[str] = []
        if added > 0:
            parts.append(f"已补齐 {added} 张高清不重复写真（现共 {total_now} 张）")
        elif total_now > 0:
            parts.append(f"当前写真墙共 {total_now} 张高清不重复写真，已无更多新图")
        else:
            parts.append(f"暂未找到「{name}」的公开高清写真")
        if pruned > 0 or duplicates_skipped > 0:
            parts.append(f"已智能去重 {pruned + duplicates_skipped} 张重复图")
        if not candidates and not self._gf["by_name"]:
            parts = ["写真索引暂不可用，已保留本地图片。请检查代理后重试"]
        return {
            **gal,
            "added": added,
            "pruned": pruned,
            "duplicates_skipped": duplicates_skipped,
            "total": len(candidates),
            "source": ",".join(sorted(sources_hit)) or "multi",
            "note": "，".join(parts) + "。",
        }

    def audit_actor_galleries(self, actor_id: int = 0, user_id: int = 1, max_actors: int = 0) -> dict[str, Any]:
        """Only remove attributable web rows. Never unlink shared content-addressed files."""
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT g.id,g.actor_key,g.url,f.url_key FROM actor_gallery g "
                "JOIN actor_photo_fingerprints f ON f.local_url=g.url "
                "WHERE g.user_id=? AND g.url!='' ORDER BY g.id", (user_id,),
            ).fetchall()
        origins: dict[str, set[str]] = {}
        for _, _, raw, src in rows:
            origins.setdefault(raw, set()).add(src)
        with self.db.catalog_db() as conn:
            actors = conn.execute("SELECT * FROM actors WHERE ?=0 OR id=? ORDER BY id",
                                  (actor_id, actor_id)).fetchall()
        by_key = {key: a for a in actors for key in (str(a["id"]), a["canonical_name"])}
        groups: dict[int, dict[int, str]] = {}
        for rid, key, raw, _ in rows:
            actor = by_key.get(key)
            if actor is None or raw.startswith(("http://", "https://")):
                continue
            if not all(s.startswith(("http://", "https://")) and "gfriends" not in s.lower()
                       for s in origins[raw]):
                continue  # Includes gf: keys, user uploads and ambiguous provenance.
            groups.setdefault(actor["id"], {})[rid] = raw

        reasons: Counter[str] = Counter()
        checked = scanned = 0
        for aid, photos in groups.items():
            if 0 < max_actors <= scanned:
                break
            scanned += 1
            refs = self._get_actor_ref_features(by_key[str(aid)], aid)
            for rid, raw in photos.items():
                checked += 1
                reason = "blocked_url"
                if all(_is_clean_lifestyle_url(s) for s in origins[raw]):
                    try:
                        path = self.vision.local_image_path(raw)
                        with path.open("rb") as stream:
                            blob = stream.read(MAX_UPLOAD_BYTES + 1)
                    except (ValueError, OSError):
                        continue  # Unavailable storage is not evidence of a bad photo.
                    reason = _portrait_rejection(blob, _is_gif(raw), refs, self.assets_dir)
                if not reason or reason == "detector_unavailable":
                    continue
                with self.db.user_db() as conn:
                    if conn.execute("DELETE FROM actor_gallery WHERE id=? AND user_id=? AND url=?",
                                    (rid, user_id, raw)).rowcount:
                        conn.executemany(
                            "UPDATE actor_photo_fingerprints SET bad=1,local_url='',updated_at=? "
                            "WHERE url_key=? AND local_url=?",
                            [(utc_now_iso(), src, raw) for src in origins[raw]],
                        )
                        reasons[reason] += 1
        return dict(ok=True, checked=checked, removed=sum(reasons.values()),
                    by_reason=dict(reasons), actors_scanned=scanned)

    def add_actor_gallery_url(self, actor_id: int, url: str, *, user_id: int = 1) -> dict[str, Any]:
        u = url.strip()
        if not u.startswith(("http://", "https://", "/api/")):
            raise ValueError("无效的写真图片地址")
        nm = self._resolve_actor_name_by_id(actor_id, user_id) or str(actor_id)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(?,?,?,?)",
                (user_id, nm, u, utc_now_iso()),
            )
        return {"ok": True, "items": self.list_actor_gallery(actor_id, user_id=user_id)["items"]}

    def upload_actor_gallery_photo(self, actor_id: int, data: str, ext: str = "", *, user_id: int = 1) -> dict[str, Any]:
        blob, real_ext = decode_base64_image(data, ext)
        fname, _ = self.save_photo_bytes(blob, real_ext)
        url = f"/api/user/photo/{fname}"
        # Uploads and crawls can share the same SHA-1 filename.
        self._save_photo_fp(f"upload:{fname}", local_url=url)
        nm = self._resolve_actor_name_by_id(actor_id, user_id) or str(actor_id)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO actor_gallery(user_id, actor_key, url, created_at) VALUES(?,?,?,?)",
                (user_id, nm, url, utc_now_iso()),
            )
        return {"ok": True, "url": self._pub_url(url), "items": self.list_actor_gallery(actor_id, user_id=user_id)["items"]}

    def delete_actor_gallery_url(self, actor_id: int, url: str, *, user_id: int = 1) -> dict[str, Any]:
        nm = self._resolve_actor_name_by_id(actor_id, user_id) or str(actor_id)
        raw = url.strip()
        parsed = urllib.parse.urlsplit(raw)
        if parsed.path == "/api/user/vision/portrait":
            raw = urllib.parse.parse_qs(parsed.query).get("src", [raw])[0]
        elif parsed.path.startswith("/api/user/photo/"):
            raw = parsed.path
        key = self._canonical_photo_key(raw)
        if not key:
            raise ValueError("图片地址不能为空")
        with self.db.user_db() as uconn:
            # A cached photo and its remote origin must stay dismissed together.
            keys = {key}
            paths = {raw, url.strip()}
            for origin, local in uconn.execute(
                "SELECT url_key, local_url FROM actor_photo_fingerprints WHERE url_key = ? OR local_url = ?",
                (key, raw),
            ):
                keys.add(origin)
                if local:
                    paths.add(local)
            for path, in uconn.execute(
                "SELECT file_path FROM actor_photos WHERE actor_key IN (?, ?)", (nm, str(actor_id)),
            ):
                if self._canonical_photo_key(path) in keys:
                    paths.add(path)
            uconn.executemany(
                "DELETE FROM actor_gallery WHERE user_id = ? AND actor_key IN (?, ?) AND url = ?",
                [(user_id, nm, str(actor_id), path) for path in paths],
            )
            uconn.executemany(
                "DELETE FROM actor_photos WHERE actor_key IN (?, ?) AND file_path = ?",
                [(nm, str(actor_id), path) for path in paths],
            )
            uconn.executemany(
                "INSERT INTO actor_photo_fingerprints(url_key, bad, updated_at) VALUES(?,1,?) "
                "ON CONFLICT(url_key) DO UPDATE SET bad=1, updated_at=excluded.updated_at",
                [(k, utc_now_iso()) for k in keys | paths],
            )
        return {"ok": True, "items": self.list_actor_gallery(actor_id, user_id=user_id)["items"]}

    def get_actor_stills(self, actor_id: int, *, limit: int = 12,
                         allowed_library_keys: set[str] | None = None, ctx: Any = None) -> dict[str, Any]:
        from server.media.cloud_guard import get_cloud_mount_scope
        from server.media.scene_art import actor_motion, motion_works, spread_motion, still_art, still_id, still_refs, still_route

        cached = motion_works(self.assets_dir)

        lim = max(1, min(int(limit or 12), 36))
        with self.db.catalog_db() as conn:
            scope = ""
            keys = sorted(allowed_library_keys or [])
            if allowed_library_keys is not None:
                ph = ",".join("?" for _ in keys) or "NULL"
                scope = f" AND ci.id IN (SELECT item_id FROM catalog_sources WHERE library_key IN ({ph}))"
            rows = conn.execute(
                "SELECT ci.id,ci.canonical_key,ci.number,ci.extrafanart_json FROM item_actors ia "
                "JOIN catalog_items ci ON ci.id=ia.item_id "
                "WHERE ia.actor_id=? AND ci.extrafanart_json!='[]'" + scope +
                " ORDER BY ci.id IN (SELECT value FROM json_each(?)) DESC, RANDOM() LIMIT ?",
                (actor_id, *keys, json.dumps(cached), max(lim * 3, 24)),
            ).fetchall()
        lanes = []
        for row in rows:
            urls = still_refs(row["extrafanart_json"])
            if urls:
                random.shuffle(urls)
                lanes.append((int(row["id"]), str(row["canonical_key"]), str(row["number"] or ""), urls))
        lanes = spread_motion(lanes, set(cached))
        _, roots = get_cloud_mount_scope(self.db)
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        checked_motion: set[int] = set()

        def candidates():
            for round_no in range(min(48, max((len(urls) for _, _, _, urls in lanes), default=0))):
                for iid, ck, num, urls in lanes:
                    if len(seen) >= lim * 6:
                        return
                    if round_no >= len(urls):
                        continue
                    raw = urls[round_no]
                    key = still_id(raw)
                    if key not in seen:
                        seen.add(key)
                        yield iid, ck, num, raw

        # Interleave works in the original order. Never start more inspections
        # than remaining visible slots, including when a candidate is rejected.
        pending = candidates()
        while len(items) < lim:
            pair = list(islice(pending, min(2, lim - len(items))))
            if not pair:
                break
            checked = _read_pair(lambda row: still_art(ctx, row[3], roots), pair)
            for (iid, ck, num, raw), art in zip(pair, checked):
                if not art:
                    continue
                dims, revision = art
                item = {
                    "id": iid, "canonical_key": ck, "number": num,
                    "ratio": round(dims[0] / dims[1], 3) if dims else 0.,
                    "url": self._pub_url(still_route(iid, raw, revision) if ctx else raw),
                }
                if iid not in checked_motion:
                    checked_motion.add(iid)
                    item.update(actor_motion(self.assets_dir, iid, self._pub_url))
                items.append(item)
        return {"items": items, "actor_id": actor_id}

    def get_actor_series(
        self,
        actor_id: int,
        *,
        user_id: int | None = None,
        limit: int = 24,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(int(limit or 24), 60))
        with self.db.catalog_for_user(user_id) as cconn:
            rows = cconn.execute(
                "WITH works AS (SELECT ci.series AS name, ci.release_date, ci.id, ci.poster_path, ci.fanart_path "
                "FROM item_actors ia JOIN catalog_items ci ON ci.id = ia.item_id "
                "WHERE ia.actor_id = ? AND ci.series != '' AND (? OR EXISTS "
                "(SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND cs.library_key IN (SELECT value FROM json_each(?))))), "
                "series AS (SELECT name, COUNT(*) AS n, MAX(release_date) AS last_rel, "
                "MIN(CASE WHEN poster_path!='' OR fanart_path!='' THEN id END) AS sample_id "
                "FROM works GROUP BY name ORDER BY n DESC, last_rel DESC LIMIT ?) "
                "SELECT s.*, w.poster_path, w.fanart_path FROM series s LEFT JOIN works w ON w.id=s.sample_id "
                "ORDER BY s.n DESC, s.last_rel DESC",
                (actor_id, allowed_library_keys is None, json.dumps(list(allowed_library_keys or [])), lim),
            ).fetchall()
        items = [
            {
                "id": stable_facet_id("series", str(r["name"])),
                "name": str(r["name"]),
                "count": int(r["n"]),
                "poster": _sample_url(sign_fn, r["sample_id"],
                                      _sample_art(r["sample_id"], r["poster_path"], r["fanart_path"]))
                if r["sample_id"] is not None else "",
            }
            for r in rows
        ]
        return {"items": items}

    def get_actor_co_actors(
        self,
        actor_id: int,
        *,
        user_id: int | None = None,
        limit: int = 24,
        offset: int = 0,
        search: str = "",
        gender: str = "",
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(int(limit or 24), 60))
        off = max(0, int(offset or 0))
        q_low = norm_query(search).lower() if search else ""
        g_low = gender.strip().lower()
        with self.db.catalog_for_user(user_id) as cconn:
            rows = cconn.execute(
                "SELECT a.id, a.canonical_name AS name, a.gender, a.avatar_path, COUNT(*) AS shared "
                "FROM item_actors ma JOIN actors a ON a.id = ma.actor_id "
                "WHERE ma.item_id IN (SELECT item_id FROM item_actors WHERE actor_id = ?) "
                "AND ma.actor_id != ? AND (? OR EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ma.item_id "
                "AND cs.library_key IN (SELECT value FROM json_each(?)))) GROUP BY a.id ORDER BY shared DESC, a.id ASC",
                (actor_id, actor_id, allowed_library_keys is None, json.dumps(list(allowed_library_keys or []))),
            ).fetchall()
        filtered = []
        for r in rows:
            if g_low and str(r["gender"] or "").lower() != g_low:
                continue
            if q_low and q_low not in norm_query(str(r["name"])).lower() and q_low not in str(r["name"]).lower():
                continue
            filtered.append({
                "id": int(r["id"]),
                "name": str(r["name"]),
                "gender": str(r["gender"] or "female").lower(),
                "avatar": self._pub_url(str(r["avatar_path"] or "")),
                "shared": int(r["shared"]),
                "count": int(r["shared"]),
            })
        return {"items": filtered[off : off + lim], "total": len(filtered), "offset": off, "limit": lim}

    def get_item_cast(
        self, canonical_key: str, *, user_id: int | None = None, item_id: int | None = None,
    ) -> dict[str, Any]:
        ids = (item_id,) if item_id is not None else None
        reader = self.db.catalog_for_user(user_id, item_ids=ids) if user_id else self.db.catalog_db()
        with reader as cconn:
            item = cconn.execute(
                "SELECT id, release_date, actors_json FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
            if not item:
                return {"items": []}
            rel = str(item["release_date"] or "")
            rows = cconn.execute(
                "SELECT a.id, a.canonical_name AS name, a.gender, a.birthday, a.avatar_path "
                "FROM actors a WHERE a.id IN (SELECT actor_id FROM item_actors WHERE item_id = ?) "
                "ORDER BY a.id ASC",
                (item["id"],),
            ).fetchall()
        out = [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "gender": str(r["gender"] or "female").lower(),
                "age": _age_at_release(rel, str(r["birthday"] or "")),
                "avatar": self._pub_url(str(r["avatar_path"] or "")),
            }
            for r in rows
        ]
        return {"items": out}

    # ------------------------------------------------------------------
    # 3. Item Relations (`similar`, `siblings`, `facets`) & `meta_override`
    # ------------------------------------------------------------------

    @staticmethod
    def _related_library_filter(allowed: list[str] | set[str] | None) -> tuple[str, list[str]]:
        if allowed is None:
            return "", []
        return (
            " AND EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id = catalog_items.id "
            f"AND cs.library_key IN ({','.join('?' * len(allowed))}))",
            sorted(allowed),
        )

    def _similar_index(self):
        def load():
            index = {kind: {} for kind in ("series", "studio", "year", "actor", "tag")}
            rows = {}
            with self.db.catalog_db() as conn:
                linked = {}
                for iid, name in conn.execute("SELECT ia.item_id,a.canonical_name FROM item_actors ia JOIN actors a ON a.id=ia.actor_id"):
                    linked.setdefault(int(iid), set()).add(str(name))
                for r in conn.execute("SELECT id,canonical_key,series,studio,release_date,actors_json,tags_json FROM catalog_items"):
                    iid = int(r["id"])
                    series = str(r["series"] or "").strip()
                    studio = str(r["studio"] or "").strip()
                    release = str(r["release_date"] or "")
                    actors = frozenset(json.loads(r["actors_json"] or "[]"))
                    tags = frozenset(json.loads(r["tags_json"] or "[]"))
                    rows[iid] = (str(r["canonical_key"]), series, studio, release, actors, tags)
                    values = {"series": (series,), "studio": (studio,), "year": (release[:4],),
                              "actor": actors | linked.get(iid, set()), "tag": tags}
                    for kind, terms in values.items():
                        for term in terms:
                            if term:
                                index[kind].setdefault(term, set()).add(iid)
            return index, rows
        return self._similar_index_cache.get_or_create(
            (), load, version=self.db.version("catalog_items", "actors", "item_actors"), shared=True)

    def get_item_similar(
        self,
        canonical_key: str,
        *,
        limit: int = 12,
        user_id: int = 1,
        allowed_library_keys: list[str] | set[str] | None = None,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Exact legacy formula (`core/logic.py:3355`): 40*series + 12*actors + 3*tags + 6*studio + 2*year."""
        if allowed_library_keys is not None and not allowed_library_keys:
            return {"items": []}
        scope, keys = self._related_library_filter(allowed_library_keys)
        lim = max(1, min(int(limit or 12), 24))
        with self.db.catalog_db() as cconn:
            base = cconn.execute(f"SELECT series, studio, actors_json, tags_json, release_date FROM catalog_items WHERE canonical_key = ?{scope}", (canonical_key, *keys)).fetchone()
            if not base:
                return {"items": []}
            base_actors = set(json.loads(base["actors_json"] or "[]")[:8])
            base_tags = set(json.loads(base["tags_json"] or "[]"))
            base_series = str(base["series"] or "").strip()
            base_studio = str(base["studio"] or "").strip()
            base_year = str(base["release_date"] or "")[:4]

        index, compact_rows = self._similar_index()
        candidate_ids = set()
        for kind, values in (("series", (base_series,)), ("studio", (base_studio,)),
                             ("year", (base_year,)), ("actor", base_actors), ("tag", base_tags)):
            for value in values:
                if value:
                    candidate_ids.update(index[kind].get(value, ()))
        if allowed_library_keys is not None and candidate_ids:
            with self.db.catalog_db() as cconn:
                visible = {int(r[0]) for r in cconn.execute(
                    "SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(allowed_library_keys)),))}
            candidate_ids.intersection_update(visible)
        scored: list[tuple[int, str, int]] = []
        for iid in candidate_ids:
            ck, series, studio, release, actors, tags = compact_rows[iid]
            if ck == canonical_key:
                continue
            score = (40 * bool(base_series and series == base_series)
                     + 6 * bool(base_studio and studio == base_studio)
                     + 2 * bool(base_year and release[:4] == base_year)
                     + 12 * len(base_actors & actors) + 3 * len(base_tags & tags))
            if score:
                scored.append((score, release, iid))

        ids = [iid for _, _, iid in sorted(scored, reverse=True)[:lim]]
        if not ids:
            return {"items": []}
        # Only fetch plots and card metadata for winners.
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, studio, series, "
                "release_date, runtime_sec, content_type, scores_json, poster_path, fanart_path, updated_at "
                f"FROM catalog_items WHERE id IN ({','.join('?' * len(ids))}){scope}", (*ids, *keys),
            )
            cards = {r["id"]: dict(r) for r in rows}
        items = [self._row_to_simple_card(cards[i], sign_fn=sign_fn) for i in ids if i in cards]
        from server.domains.library_art import style_domestic_cards
        style_domestic_cards(self.db, self.qb, items, user_id=user_id, allowed_library_keys=allowed_library_keys)
        return {"items": items}

    def get_item_siblings(
        self,
        canonical_key: str,
        *,
        limit: int = 40,
        user_id: int = 0,
        allowed_library_keys: list[str] | set[str] | None = None,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if allowed_library_keys is not None and not allowed_library_keys:
            return {"series_id": 0, "name": "", "items": [], "total": 0}
        scope, keys = self._related_library_filter(allowed_library_keys)
        lim = max(1, min(int(limit or 40), 80))
        with self.db.catalog_db() as cconn:
            base = cconn.execute(f"SELECT id, series FROM catalog_items WHERE canonical_key = ?{scope}", (canonical_key, *keys)).fetchone()
            if not base or not str(base["series"] or "").strip():
                return {"series_id": 0, "name": "", "items": [], "total": 0}
            sname = str(base["series"]).strip()
            rows = cconn.execute(
                "SELECT id, canonical_key, number, title, release_date, poster_path, scores_json, actors_json, content_type "
                f"FROM catalog_items WHERE series = ?{scope} ORDER BY release_date DESC, id DESC LIMIT ?",
                (sname, *keys, lim),
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "canonical_key": str(r["canonical_key"]),
                "number": str(r["number"] or r["canonical_key"]),
                "title": str(r["title"] or ""),
                "series": sname,
                "release": str(r["release_date"] or ""),
                "poster": sign_fn(int(r["id"])).get("thumb_md", "") if (sign_fn and r["poster_path"]) else "",
                "score": _best_score_of(str(r["scores_json"] or "{}")),
                "actors": json.loads(r["actors_json"] or "[]")[:3],
                "content_type": str(r["content_type"] or ""),
                "current": str(r["canonical_key"]) == canonical_key,
            }
            for r in rows
        ]
        from server.domains.library_art import reader_art, resolve_fallback_covers, style_domestic_cards
        style_domestic_cards(self.db, self.qb, items, user_id=user_id, allowed_library_keys=allowed_library_keys)
        lacking = [it for it in items if not it.get("poster") and not it.get("fanart")]
        if lacking:
            art = reader_art(self.db, user_id, [it["canonical_key"] for it in lacking])
            for it in lacking:
                selected = art.get(it["canonical_key"])
                if selected:
                    it["poster"] = self.qb._pub_url(selected[0])
                    it["fanart"] = self.qb._pub_url(selected[1])
            remaining = [it for it in lacking if not it.get("poster") and not it.get("fanart")]
            if remaining:
                fb = resolve_fallback_covers(
                    self.db,
                    [{
                        "canonical_key": str(it.get("canonical_key") or ""),
                        "series": str(it.get("series") or ""),
                        "actors": it.get("actors") or [],
                        "content_type": str(it.get("content_type") or ""),
                    } for it in remaining],
                    user_id=user_id,
                    pub_url_fn=self.qb._pub_url,
                )
                for it in remaining:
                    hit = fb.get(str(it.get("canonical_key") or ""))
                    if hit:
                        it["poster"] = it["fanart"] = hit[0]
                        it["cover_fallback"] = hit[1]
        return {"series_id": stable_facet_id("series", sname), "name": sname, "items": items, "total": len(items)}

    def get_item_facets(
        self,
        canonical_key: str,
        *,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.db.catalog_for_user(user_id) as cconn:
            row = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                raise FileNotFoundError(f"影片 {canonical_key} 不存在")
            iid = int(row["id"])
            m_pref = _PREFIX_EXTRACT_RE.match(str(row["number"] or ""))
            prefix = m_pref.group(1).upper() if m_pref else ""

            def _dim_block(kind: str, val: str, include_posters: bool = False) -> dict[str, Any] | None:
                v = val.strip()
                if not v:
                    return None
                cnt = int(cconn.execute(f"SELECT COUNT(*) FROM catalog_items WHERE {kind} = ?", (v,)).fetchone()[0])
                blk: dict[str, Any] = {"id": stable_facet_id(kind, v), "name": v, "count": cnt}
                if include_posters and sign_fn:
                    p_rows = cconn.execute(
                        f"SELECT id FROM catalog_items WHERE {kind} = ? AND poster_path != '' "
                        "ORDER BY release_date DESC, id DESC LIMIT 3",
                        (v,),
                    ).fetchall()
                    blk["posters"] = [sign_fn(int(pr["id"])).get("thumb_md", "") for pr in p_rows]
                return blk

            prefix_b: dict[str, Any] | None = None
            if prefix:
                p_cnt = int(
                    cconn.execute(
                        "SELECT COUNT(*) FROM catalog_items WHERE UPPER(number) LIKE ? OR UPPER(number) = ?",
                        (f"{prefix}-%", prefix),
                    ).fetchone()[0]
                )
                prefix_b = {"id": stable_facet_id("prefix", prefix), "name": prefix, "count": p_cnt}
                if sign_fn:
                    p_rows = cconn.execute(
                        "SELECT id FROM catalog_items WHERE (UPPER(number) LIKE ? OR UPPER(number) = ?) AND poster_path != '' "
                        "ORDER BY release_date DESC, id DESC LIMIT 3",
                        (f"{prefix}-%", prefix),
                    ).fetchall()
                    prefix_b["posters"] = [sign_fn(int(pr["id"])).get("thumb_md", "") for pr in p_rows]

            series_b = _dim_block("series", str(row["series"] or ""), include_posters=True)
            studio_b = _dim_block("studio", str(row["studio"] or ""), include_posters=True)
            pub_b = _dim_block("publisher", str(row["publisher"] or ""))
            dir_v = str(row["director"] or "").strip()
            director_b = _dim_block("director", dir_v, include_posters=True)
            tags = [
                {"id": stable_facet_id("tag", str(t)), "name": str(t), "count": 0}
                for t in json.loads(row["tags_json"] or "[]")
                if str(t).strip()
            ]
            directors = [director_b] if director_b else []
        from server.domains.personal_tags import item_labels
        with self.db.user_db() as conn:
            personal = item_labels(conn, user_id, canonical_key)
        return {
            "id": iid,
            "canonical_key": canonical_key,
            "prefix": prefix,
            "prefix_block": prefix_b,
            "series": series_b,
            "studio": studio_b,
            "publisher": pub_b,
            "director": director_b,
            "tags": tags,
            "user_tags": personal,
            "directors": directors,
        }

    # --- Meta Override CRUD ---

    def get_meta_override(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT fields_json, cover, wide FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        if not row:
            return {"canonical_key": canonical_key, "fields": {}, "cover": "", "wide": ""}
        return {
            "canonical_key": canonical_key,
            "fields": json.loads(row["fields_json"] or "{}"),
            "cover": str(row["cover"] or ""),
            "wide": str(row["wide"] or ""),
        }

    def put_meta_override(self, canonical_key: str, body: dict[str, Any], *, user_id: int = 1) -> dict[str, Any]:
        now = utc_now_iso()
        cur = self.get_meta_override(canonical_key, user_id=user_id)
        fields = dict(cur["fields"])
        limits = {"title": 200, "plot": 2000, "series": 200, "studio": 200, "release": 20, "note": 500, "number": 32}
        for k, maxlen in limits.items():
            if k in body:
                v = str(body[k] or "").strip()[:maxlen]
                if v:
                    fields[k] = v
                else:
                    fields.pop(k, None)
        for lk in ("actors", "tags"):
            if lk in body:
                if isinstance(body[lk], list):
                    cleaned = list(dict.fromkeys(str(x).strip()[:60] for x in body[lk] if str(x).strip()))[:50]
                    if cleaned:
                        fields[lk] = cleaned
                    else:
                        fields.pop(lk, None)

        cover = cur["cover"]
        wide = cur["wide"]
        with self.db.user_db() as uconn:
            if not fields and not cover:
                uconn.execute(
                    "DELETE FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                    (user_id, canonical_key),
                )
            else:
                uconn.execute(
                    "INSERT INTO meta_override(user_id, canonical_key, fields_json, cover, wide, updated_at) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                    "fields_json=excluded.fields_json, updated_at=excluded.updated_at",
                    (user_id, canonical_key, json.dumps(fields, ensure_ascii=False), cover, wide, now),
                )

        # Also lock overridden fields in catalog_items so re-scraping NEVER clobbers user edits!
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
            if row and fields:
                locks = set(json.loads(row["locked_fields_json"] or "[]")) | set(fields.keys())
                cconn.execute(
                    "UPDATE catalog_items SET locked_fields_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(sorted(locks)), now, row["id"]),
                )

        return {"canonical_key": canonical_key, "fields": fields, "cover": cover, "wide": wide}

    def delete_meta_override(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "DELETE FROM meta_override WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            )
        return {"removed": cur.rowcount}

    def clear_meta_overrides(self, *, confirm: bool = False, user_id: int = 1) -> dict[str, Any]:
        if not confirm:
            raise ValueError("清空全部手工修改必须传入 confirm=true")
        with self.db.user_db() as uconn:
            cur = uconn.execute("DELETE FROM meta_override WHERE user_id = ?", (user_id,))
        return {"removed": cur.rowcount}

    # ------------------------------------------------------------------
    # 4. Curation: Static Collections, Watch Later, Ratings, History Delete
    # ------------------------------------------------------------------

    def list_collections(self, *, user_id: int = 1, allowed_library_keys: set[str] | None = None) -> dict[str, Any]:
        if allowed_library_keys is not None:
            with self.db.catalog_for_user(user_id) as conn:
                args = (json.dumps(sorted(allowed_library_keys)), user_id)
                visible = "SELECT i.canonical_key FROM catalog_items i WHERE EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=i.id AND cs.library_key IN (SELECT value FROM json_each(?)))"
                rows = conn.execute(
                    "SELECT c.id, c.name, c.created_at, COUNT(ci.canonical_key) AS n FROM personal.collections c "
                    "LEFT JOIN personal.collection_items ci ON ci.collection_id=c.id AND ci.canonical_key IN (" + visible + ") "
                    "WHERE c.user_id=? AND c.kind='static' GROUP BY c.id ORDER BY c.id", args).fetchall()
                placed = conn.execute("SELECT COUNT(DISTINCT canonical_key) FROM personal.collection_items WHERE canonical_key IN (" + visible + ") AND user_id=?", args).fetchone()[0]
                favs = conn.execute("SELECT COUNT(*) FROM personal.favorites WHERE canonical_key IN (" + visible + ") AND user_id=?", args).fetchone()[0]
            return {"items": [{"id": int(r["id"]), "name": str(r["name"]), "created_at": str(r["created_at"]), "n": int(r["n"])} for r in rows], "placed": int(placed), "favorites": int(favs)}
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT c.id, c.name, c.created_at, COUNT(ci.canonical_key) AS n "
                "FROM collections c LEFT JOIN collection_items ci ON ci.collection_id = c.id "
                "WHERE c.user_id = ? AND c.kind = 'static' GROUP BY c.id ORDER BY c.id ASC",
                (user_id,),
            ).fetchall()
            placed = int(
                uconn.execute(
                    "SELECT COUNT(DISTINCT canonical_key) FROM collection_items WHERE user_id = ?",
                    (user_id,),
                ).fetchone()[0]
            )
            favs = int(uconn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (user_id,)).fetchone()[0])
        return {
            "items": [
                {"id": int(r["id"]), "name": str(r["name"]), "created_at": str(r["created_at"]), "n": int(r["n"])}
                for r in rows
            ],
            "placed": placed,
            "favorites": favs,
        }

    def create_collection(self, name: str, *, user_id: int = 1) -> dict[str, Any]:
        nm = re.sub(r"\s+", " ", (name or "").strip())[:MAX_COLLECTION_NAME]
        if not nm:
            raise ValueError("收藏夹名称不能为空")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            cnt = int(
                uconn.execute(
                    "SELECT COUNT(*) FROM collections WHERE user_id = ? AND kind = 'static'",
                    (user_id,),
                ).fetchone()[0]
            )
            if cnt >= MAX_COLLECTIONS:
                raise ValueError(f"最多创建 {MAX_COLLECTIONS} 个静态收藏夹")
            dup = uconn.execute(
                "SELECT id FROM collections WHERE user_id = ? AND name = ?",
                (user_id, nm),
            ).fetchone()
            if dup:
                raise FileExistsError(f"收藏夹「{nm}」已存在")
            cur = uconn.execute(
                "INSERT INTO collections(user_id, name, kind, rule_json, created_at) VALUES(?, ?, 'static', '{}', ?)",
                (user_id, nm, now),
            )
            cid = int(cur.lastrowid)
        return {"ok": True, "id": cid, "name": nm}

    def rename_collection(self, cid: int, name: str, *, user_id: int = 1) -> dict[str, Any]:
        nm = re.sub(r"\s+", " ", (name or "").strip())[:MAX_COLLECTION_NAME]
        if not nm:
            raise ValueError("收藏夹名称不能为空")
        with self.db.user_db() as uconn:
            ex = uconn.execute(
                "SELECT id FROM collections WHERE id = ? AND user_id = ?",
                (cid, user_id),
            ).fetchone()
            if not ex:
                raise FileNotFoundError(f"收藏夹 #{cid} 不存在")
            dup = uconn.execute(
                "SELECT id FROM collections WHERE user_id = ? AND name = ? AND id != ?",
                (user_id, nm, cid),
            ).fetchone()
            if dup:
                raise FileExistsError(f"收藏夹「{nm}」已存在")
            uconn.execute("UPDATE collections SET name = ? WHERE id = ?", (nm, cid))
        return {"ok": True, "id": cid, "name": nm}

    def delete_collection(self, cid: int, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute("DELETE FROM collection_items WHERE collection_id = ? AND user_id = ?", (cid, user_id))
            cur = uconn.execute("DELETE FROM collections WHERE id = ? AND user_id = ?", (cid, user_id))
        return {"ok": True, "removed": cur.rowcount}

    def get_item_collections(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            ids = [
                int(r["collection_id"])
                for r in uconn.execute(
                    "SELECT ci.collection_id FROM collection_items ci JOIN collections c "
                    "ON ci.collection_id=c.id AND ci.user_id=c.user_id WHERE ci.user_id=? AND ci.canonical_key=? "
                    "AND ci.start_ms=0 AND ci.end_ms=0 AND c.kind='static' ORDER BY ci.collection_id ASC",
                    (user_id, canonical_key),
                )
            ]
        return {"ids": ids}

    def set_item_collections(self, canonical_key: str, ids: list[int], *, user_id: int = 1,
                             previous_ids: list[int] | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            valid = {r[0] for r in uconn.execute(
                "SELECT id FROM collections WHERE user_id=? AND kind='static'", (user_id,),
            )}
            current = {row[0] for row in uconn.execute(
                "SELECT collection_id FROM collection_items WHERE user_id=? AND canonical_key=? AND start_ms=0 AND end_ms=0",
                (user_id, canonical_key),
            )} & valid
            desired = {int(x) for x in ids}
            # An older client supplies the complete selection. With a snapshot,
            # apply only explicit toggles, preserving changes made on another device.
            before = current if previous_ids is None else {int(x) for x in previous_ids}
            added = desired - before
            if added - valid:
                # A move to a just-deleted list must not remove the original placement.
                raise ConcurrentMemoryEdit("目标清单已变更，请重新打开归类后再试。")
            removed = (before - desired) & valid
            chosen = sorted((current - removed) | added)
            uconn.executemany(
                "DELETE FROM collection_items WHERE user_id=? AND canonical_key=? AND collection_id=? AND start_ms=0 AND end_ms=0",
                ((user_id, canonical_key, cid) for cid in removed),
            )
            for cid in chosen:
                uconn.execute(
                    "INSERT OR IGNORE INTO collection_items(user_id, collection_id, canonical_key, start_ms, created_at) "
                    "VALUES(?,?,?,0,?)",
                    (user_id, cid, canonical_key, now),
                )
            if chosen:
                uconn.execute(
                    "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                    (user_id, canonical_key, now),
                )
            is_fav = bool(
                uconn.execute(
                    "SELECT 1 FROM favorites WHERE user_id = ? AND canonical_key = ?",
                    (user_id, canonical_key),
                ).fetchone()
            )
        return {"ok": True, "ids": chosen, "favorite": is_fav}

    def visible_memory_keys(self, user_id, keys):
        """Personal library records require a visible source for a restricted reader.

        Acquisition wishes use the separate subscription pool, even without a file.
        Never infer an external wish from a failed scoped lookup.
        """
        from server.ingest.inventory import inventory_scope

        allowed = inventory_scope(self.db, user_id)
        if allowed is None or not keys:
            return set(keys)
        with self.db.catalog_db() as db:
            return {row[0] for row in db.execute(
                "SELECT i.canonical_key FROM catalog_items i WHERE i.canonical_key IN "
                "(SELECT value FROM json_each(?)) AND EXISTS (SELECT 1 FROM catalog_sources s "
                "WHERE s.item_id=i.id AND s.library_key IN (SELECT value FROM json_each(?)))",
                (json.dumps(list(keys)), json.dumps(sorted(allowed))),
            )}

    def memory_total(self, conn, user_id, *, favorites=False):
        table = "favorites" if favorites else "watch_later"
        keys = [row[0] for row in conn.execute(f"SELECT canonical_key FROM {table} WHERE user_id=?", (user_id,))]
        return len(self.visible_memory_keys(user_id, keys))

    def list_watch_later(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            cks = [
                str(r["canonical_key"])
                for r in uconn.execute(
                    "SELECT canonical_key FROM watch_later WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                )
            ]
        visible = self.visible_memory_keys(user_id, cks)
        cks = [key for key in cks if key in visible]
        ids: list[int] = []
        if cks:
            ck_to_id: dict[str, int] = {}
            with self.db.catalog_for_user(user_id) as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in cconn.execute(
                        f"SELECT id, canonical_key FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        ck_to_id[str(r["canonical_key"])] = int(r["id"])
            ids = [ck_to_id[ck] for ck in cks if ck in ck_to_id]
        return {"ids": ids, "canonical_keys": cks, "total": len(cks)}

    def add_watch_later(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR IGNORE INTO watch_later(user_id, canonical_key, created_at) VALUES(?,?,?)",
                (user_id, canonical_key, utc_now_iso()),
            )
            total = self.memory_total(uconn, user_id)
        return {"ok": True, "canonical_key": canonical_key, "watch_later": True, "total": total}

    def remove_watch_later(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            uconn.execute(
                "DELETE FROM watch_later WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            )
            total = self.memory_total(uconn, user_id)
        return {"ok": True, "canonical_key": canonical_key, "watch_later": False, "total": total}

    def list_ratings(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, score, updated_at FROM user_ratings WHERE user_id = ? "
                "ORDER BY score DESC, updated_at DESC",
                (user_id,),
            ).fetchall()
        ck_to_id: dict[str, int] = {}
        cks = self.visible_memory_keys(user_id, [str(r["canonical_key"]) for r in rows])
        rows = [r for r in rows if r["canonical_key"] in cks]
        cks = list(cks)
        if cks:
            with self.db.catalog_db() as cconn:
                for i in range(0, len(cks), 500):
                    chunk = cks[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    for cr in cconn.execute(
                        f"SELECT id, canonical_key FROM catalog_items WHERE canonical_key IN ({ph})",
                        tuple(chunk),
                    ):
                        ck_to_id[str(cr["canonical_key"])] = int(cr["id"])
        return {
            "items": [
                {
                    "metadata_id": ck_to_id.get(str(r["canonical_key"]), 0),
                    "canonical_key": str(r["canonical_key"]),
                    "score": int(r["score"]),
                    "updated_at": str(r["updated_at"]),
                }
                for r in rows
            ]
        }

    def get_rating(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            r = uconn.execute(
                "SELECT score, updated_at FROM user_ratings WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        return {"score": int(r["score"]) if r else 0, "updated_at": str(r["updated_at"]) if r else ""}

    def set_rating(self, canonical_key: str, score: int, *, user_id: int = 1,
                   previous_score: int | None = None) -> dict[str, Any]:
        sc = max(0, min(5, int(score)))
        with self.db.user_db() as uconn:
            if previous_score is not None:
                # The absence of a row is itself a visible value (unrated).
                uconn.execute("BEGIN IMMEDIATE")
                row = uconn.execute(
                    "SELECT score FROM user_ratings WHERE user_id=? AND canonical_key=?",
                    (user_id, canonical_key),
                ).fetchone()
                current = int(row["score"]) if row else 0
                if current == sc:
                    return {"ok": True, "score": sc}
                if current != previous_score:
                    raise ConcurrentMemoryEdit("这部作品的评分已经变了，请看下最新评分再选。")
            if sc == 0:
                uconn.execute(
                    "DELETE FROM user_ratings WHERE user_id = ? AND canonical_key = ?",
                    (user_id, canonical_key),
                )
            else:
                uconn.execute(
                    "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at",
                    (user_id, canonical_key, sc, utc_now_iso()),
                )
        return {"ok": True, "score": sc}

    def delete_history(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            cur = uconn.execute(
                "DELETE FROM history WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            )
            playback_history.record_clear(uconn, user_id, canonical_key)
            for table in ("play_progress", "stats_daily", "stats_heat"):
                uconn.execute(f"DELETE FROM {table} WHERE user_id=? AND canonical_key=?", (user_id, canonical_key))
            uconn.execute("DELETE FROM stats_meta WHERE user_id=?", (user_id,))
        return {"ok": True, "removed": cur.rowcount}

    # ------------------------------------------------------------------
    # 5. Daily Config, Verified Banners & Home Free Pool
    # ------------------------------------------------------------------

    def get_daily_config(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (f"daily_config:{user_id}",),
            ).fetchone()
        saved = json.loads(row["value_json"] or "{}") if row else {}
        preset = str(saved.get("preset") or "balanced")
        if preset not in ("taste", "balanced", "explore"):
            preset = "balanced"
        explore_ratio = saved.get("explore_ratio")
        return {
            "preset": preset,
            "explore_ratio": float(explore_ratio) if explore_ratio is not None else None,
            "presets": [
                {"key": "taste", "label": "更懂我", "desc": "多一点你熟悉的口味"},
                {"key": "balanced", "label": "均衡", "desc": "老口味和新发现各来一些"},
                {"key": "explore", "label": "多惊喜", "desc": "多推你还没碰过的"},
            ],
        }

    def set_daily_config(
        self,
        *,
        preset: str | None = None,
        explore_ratio: float | None = None,
        user_id: int = 1,
    ) -> dict[str, Any]:
        cur = self.get_daily_config(user_id=user_id)
        data = {"preset": cur["preset"], "explore_ratio": cur["explore_ratio"]}
        if preset is not None:
            p = preset.strip().lower()
            if p not in ("taste", "balanced", "explore"):
                raise ValueError("preset 仅支持 taste / balanced / explore")
            data["preset"] = p
        if explore_ratio is not None:
            data["explore_ratio"] = round(max(0.0, min(0.5, float(explore_ratio))), 3)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?)",
                (f"daily_config:{user_id}", json.dumps(data, ensure_ascii=False), utc_now_iso()),
            )
        return {"ok": True, **data}

    def build_banners(
        self,
        *,
        limit: int = 12,
        day: str = "",
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Verified wide daily banners (`w >= 720, ratio >= 1.25`) powered by 128KB header probe."""
        lim = max(1, min(int(limit or 12), 24))
        day_s = day.strip() or dt.date.today().isoformat()
        dcfg = self.get_daily_config(user_id=user_id)
        recs = self.search_curate.build_daily_recommendations(
            limit=max(lim, 12),
            preset=dcfg["preset"],
            explore_ratio=dcfg["explore_ratio"],
            date_iso=day_s,
            user_id=user_id,
            allowed_library_keys=allowed_library_keys,
        )
        if not recs:
            return {"day": day_s, "items": []}

        cks = [str(r["canonical_key"]) for r in recs]
        with self.db.user_db() as uconn:
            banner_cache = {
                str(r["canonical_key"]): (str(r["url"]), float(r["ratio"]))
                for r in uconn.execute(
                    f"SELECT canonical_key, url, ratio FROM banner_ok WHERE url != '' AND canonical_key IN ({','.join('?' * len(cks))})",
                    cks,
                )
            }
        with self.db.catalog_db() as cconn:
            ph = ",".join("?" * len(cks))
            rows_by_ck = {
                str(r["canonical_key"]): dict(r)
                for r in cconn.execute(f"SELECT * FROM catalog_items WHERE canonical_key IN ({ph})", tuple(cks))
            }

        from server.domains.library_art import style_domestic_cards
        from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
        _, cloud_roots = get_cloud_mount_scope(self.db)
        verified: list[dict[str, Any]] = []
        plain: list[dict[str, Any]] = []
        now = utc_now_iso()
        for rec in recs:
            ck = str(rec["canonical_key"])
            row = rows_by_ck.get(ck)
            if not row:
                continue
            card = self._row_to_simple_card(row, sign_fn=sign_fn)
            card["reason_kind"] = rec.get("reason", "")
            card["reason_text"] = rec.get("reason_text", "")
            if ck in banner_cache:
                card["fanart_ratio"] = round(banner_cache[ck][1], 3)
                card["banner_ok"] = True
                verified.append(card)
            else:
                # Probe local fanart/stills zero-decode (128KB header)
                cand_ref = str(row.get("fanart_path") or "")
                dims = (self.vision.probe_image_dims(cand_ref, allow_remote=False)
                        if cand_ref and not is_path_on_cloud_mount(cand_ref, cloud_roots) else None)
                if dims and dims[0] >= 720 and dims[1] > 0 and (dims[0] / float(dims[1])) >= 1.25:
                    ratio = round(dims[0] / float(dims[1]), 3)
                    with self.db.user_db() as uconn:
                        uconn.execute(
                            "INSERT OR REPLACE INTO banner_ok(canonical_key, url, ratio, updated_at) VALUES(?,?,?,?)",
                            (ck, cand_ref, ratio, now),
                        )
                    card["fanart_ratio"] = ratio
                    card["banner_ok"] = True
                    verified.append(card)
                else:
                    card["banner_ok"] = bool(rec.get("banner_ok", False))
                    plain.append(card)

        chosen = (verified + plain)[:lim]
        style_domestic_cards(self.db, self.qb, chosen, user_id=user_id, allowed_library_keys=allowed_library_keys)
        return {"day": day_s, "items": chosen}

    def clear_history(self, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            removed = uconn.execute("DELETE FROM history WHERE user_id = ?", (user_id,)).rowcount
            playback_history.record_clear(uconn, user_id)
            for table in ("history_versions", "play_progress", "stats_daily", "stats_hour", "stats_heat", "stats_meta"):
                uconn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        return {"ok": True, "removed": removed}

    def attach_history_progress(self, cards: list[dict[str, Any]], *, user_id: int) -> None:
        if not cards:
            return
        keys = [card["canonical_key"] for card in cards]
        ph = ",".join("?" * len(keys))
        with self.db.user_db() as uconn:
            progress = {
                row["canonical_key"]: row for row in uconn.execute(
                    f"SELECT canonical_key,position,duration,file_key,source_stamp FROM history "
                    f"WHERE user_id=? AND canonical_key IN ({ph})", (user_id, *keys),
                )
            }
        from server.ingest.inventory import inventory_scope
        versions = playback_history.sources_for(self.db, progress, inventory_scope(self.db, user_id)) if progress else {}
        for card in cards:
            key = card["canonical_key"]
            row = progress.get(key)
            card.update(position=row["position"] if row else 0.0, duration=row["duration"] if row else 0.0)
            if row:
                card.update(playback_history.resume_fields(row, versions[key]))

    def build_hero_free_pool(
        self,
        params: dict[str, Any],
        *,
        exclude_cks: set[str] | None = None,
        limit: int = 6,
        user_id: int = 1,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
        allowed_library_keys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Home hero free-pool filter (`plib/ptag/pactor/pyear_from/pyear_to/pmin_score/pstate` or legacy `pool`)."""
        if allowed_library_keys is not None and len(allowed_library_keys) == 0:
            return []
        plib = _parse_str_csv(str(params.get("plib") or ""))
        ptag = _parse_str_csv(str(params.get("ptag") or ""))
        pactor = str(params.get("pactor") or "").strip()
        pyear_from = str(params.get("pyear_from") or "").strip()
        pyear_to = str(params.get("pyear_to") or "").strip()
        pmin_score = float(params["pmin_score"]) if str(params.get("pmin_score") or "").strip() else 0.0
        pstate = str(params.get("pstate") or "").strip().lower()
        legacy_pool = str(params.get("pool") or "all").strip().lower()
        has_free = any([plib, ptag, pactor, pyear_from, pyear_to, pmin_score > 0, pstate and pstate != "any"])

        eff_state = pstate if has_free else (legacy_pool if legacy_pool in ("fav", "unwatched", "rated") else "any")
        state_allow: set[str] | None = None
        state_deny: set[str] = set()
        with self.db.user_db() as uconn:
            if eff_state == "fav":
                state_allow = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (user_id,))}
            elif eff_state == "rated":
                state_allow = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM user_ratings WHERE user_id = ? AND score >= 4", (user_id,))}
            elif eff_state == "watched":
                state_allow = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ? AND position > 0", (user_id,))}
            elif eff_state == "unwatched":
                state_deny = {str(r[0]) for r in uconn.execute("SELECT canonical_key FROM history WHERE user_id = ? AND position > 0", (user_id,))}

        with self.db.catalog_db() as cconn:
            cconn.execute("BEGIN")
            lib_id_map = {str(r["id"]): str(r["library_key"]) for r in cconn.execute("SELECT id, library_key FROM libraries")}
            plib_keys = {lib_id_map.get(x, x) for x in plib}
            item_libs: dict[int, set[str]] = {}
            # Sample a playable library first. A metadata-heavy import must not
            # dominate the stage. A brand-new metadata-only install still has
            # a useful static selection with an explicit "find sources" action.
            from server.ingest.inventory import source_condition
            visible, args = source_condition(allowed_library_keys)
            ids = [r[0] for r in cconn.execute(
                f"SELECT DISTINCT cs.item_id FROM catalog_sources cs WHERE cs.is_online=1 AND {visible} "
                "ORDER BY RANDOM() LIMIT 240", args,
            )]
            if not ids and allowed_library_keys is None:
                ids = [r[0] for r in cconn.execute("SELECT id FROM catalog_items ORDER BY RANDOM() LIMIT 240")]
            if ids and (plib_keys or allowed_library_keys is not None):
                for iid, lib in cconn.execute(
                    "SELECT item_id,library_key FROM catalog_sources WHERE item_id IN (SELECT value FROM json_each(?))",
                    (json.dumps(ids),),
                ):
                    item_libs.setdefault(int(iid), set()).add(str(lib))
            rows = [dict(r) for r in cconn.execute(
                "SELECT * FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) ORDER BY RANDOM()",
                (json.dumps(ids),),
            )]
            if allowed_library_keys is not None:
                rows = [r for r in rows if item_libs.get(int(r["id"]), set()) & allowed_library_keys]

        excl = exclude_cks or set()
        cutoff_90d = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=90)).isoformat()
        filtered: list[dict[str, Any]] = []
        for r in rows:
            ck = str(r["canonical_key"])
            if ck in excl or ck in state_deny:
                continue
            if state_allow is not None and ck not in state_allow:
                continue
            if allowed_library_keys is not None and not (item_libs.get(int(r["id"]), set()) & allowed_library_keys):
                continue
            if plib_keys and not (item_libs.get(int(r["id"]), set()) & plib_keys):
                continue
            tags = json.loads(r["tags_json"] or "[]")
            if ptag and not any(t in tags for t in ptag):
                continue
            actors = json.loads(r["actors_json"] or "[]")
            if pactor and not any(pactor.lower() in str(a).lower() for a in actors):
                continue
            yr = str(r["release_date"] or "")[:4]
            if pyear_from and pyear_from.isdigit() and (not yr or yr < pyear_from):
                continue
            if pyear_to and pyear_to.isdigit() and (not yr or yr > pyear_to):
                continue
            if pmin_score > 0 and _best_score_of(str(r["scores_json"] or "{}")) < pmin_score:
                continue
            if not has_free and legacy_pool == "recent" and str(r["updated_at"] or "") < cutoff_90d:
                continue
            filtered.append(r)

        if not filtered:
            filtered = [r for r in rows if str(r["canonical_key"]) not in excl]

        with_fanart = [r for r in filtered if r.get("fanart_path")]
        chosen = (with_fanart if with_fanart else filtered)[:limit]
        chosen_ids = [int(r["id"]) for r in chosen]
        chosen_cks = [str(r["canonical_key"]) for r in chosen]
        marks_by_id: dict[int, list[str]] = {}
        if chosen_ids:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(chosen_ids))
                by_iid: dict[int, list[dict[str, Any]]] = {}
                for s in cconn.execute(
                    f"SELECT item_id, file_path, version_tags_json, has_external_sub, media_info_json "
                    f"FROM catalog_sources WHERE item_id IN ({ph})",
                    tuple(chosen_ids),
                ):
                    by_iid.setdefault(int(s["item_id"]), []).append(dict(s))
                for iid_k, srcs_k in by_iid.items():
                    marks_by_id[iid_k] = compute_marks(srcs_k)
        chap_cks: set[str] = set()
        story_cks: set[str] = set()
        if chosen_cks:
            with self.db.user_db() as uconn:
                ph = ",".join("?" * len(chosen_cks))
                chap_cks = {
                    str(r[0])
                    for r in uconn.execute(
                        f"SELECT DISTINCT canonical_key FROM media_chapters WHERE status = 'ok' AND canonical_key IN ({ph})",
                        tuple(chosen_cks),
                    )
                }
                from server.ai.subtitles import novel_styles_by_key
                story_cks = set(novel_styles_by_key(uconn, list(chosen_cks)))
        out_cards = []
        for r in chosen:
            card = self._row_to_simple_card(r, sign_fn=sign_fn)
            card["marks"] = marks_by_id.get(int(r["id"]), [])
            card["has_chapters"] = str(r["canonical_key"]) in chap_cks
            card["has_story"] = str(r["canonical_key"]) in story_cks
            out_cards.append(card)
        self.attach_history_progress(out_cards, user_id=user_id)
        return out_cards

    def _row_to_simple_card(
        self,
        r: dict[str, Any],
        *,
        sign_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        iid = int(r["id"])
        urls = sign_fn(iid) if sign_fn else {}
        return {
            "id": iid,
            "canonical_key": str(r["canonical_key"]),
            "number": str(r["number"] or r["canonical_key"]),
            "title": str(r["title"] or ""),
            "plot": str(r["plot"] or ""),
            "actors": json.loads(r["actors_json"] or "[]")[:8],
            "tags": json.loads(r["tags_json"] or "[]")[:12],
            "studio": str(r["studio"] or ""),
            "series": str(r["series"] or ""),
            "release": str(r["release_date"] or ""),
            "runtime": int(r["runtime_sec"] or 0),
            "runtime_sec": int(r["runtime_sec"] or 0),
            "content_type": str(r["content_type"] or ""),
            "score": _best_score_of(str(r["scores_json"] or "{}")),
            "poster": urls.get("thumb_md", "") if r.get("poster_path") else "",
            "fanart": urls.get("thumb_orig", "") if r.get("fanart_path") else "",
            "updated_at": str(r["updated_at"] or ""),
            "marks": [],
        }
