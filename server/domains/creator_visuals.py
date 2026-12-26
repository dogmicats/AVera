"""Background-only discovery portraits. Remote candidates are never browser URLs."""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from server.plugins.site_adapters import sites
from PIL import Image, ImageOps

from server.ai import vision
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso

ASSET_PREFIX = "/api/v1/creators/discover/asset/"
_FILENAME = re.compile(r"^[a-f0-9]{16,40}\.webp$")
_MAX_FILES = 1500
_MAX_BYTES = 250 * 1024 * 1024
_JUNK = ("pinterest.com", "pinimg.com", "shutterstock.com", "istockphoto.com",
         "gettyimages.com", "alamy.com", "freepik.com", "pngtree.com", "logowik.com")
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}


def _is_or_crop_contact_sheet(rgb: Image.Image) -> tuple[bool, Image.Image]:
    """Recognize strong grid dividers; leave ambiguous pictures untouched."""
    if rgb.width < 800 or rgb.height < 450:
        return False, rgb
    sample = rgb.resize((240, 240), Image.Resampling.BILINEAR)

    def divider(axis: int, fraction: float) -> bool:
        center = round(240 * fraction)
        for at in range(max(0, center - 2), min(240, center + 3)):
            line = [sample.getpixel((at, j) if axis == 0 else (j, at)) for j in range(5, 235, 3)]
            means = [sum(pixel[c] for pixel in line) / len(line) for c in range(3)]
            adjacent = [sample.getpixel((at + 5, j) if axis == 0 else (j, at + 5)) for j in range(5, 235, 3)]
            contrast = sum(sum((a[c] - b[c]) ** 2 for c in range(3)) for a, b in zip(line, adjacent)) / len(line)
            if contrast > 300 and sum(sum((pixel[c] - means[c]) ** 2 for c in range(3)) for pixel in line) / len(line) < 180:
                return True
        return False

    for columns, rows in ((4, 4), (3, 4), (4, 3)):
        if all(divider(0, i / columns) for i in range(1, columns)) and all(
            divider(1, i / rows) for i in range(1, rows)
        ):
            x, y = columns // 2, rows // 2
            margin = 3
            tile = rgb.crop((rgb.width * x // columns + margin, rgb.height * y // rows + margin,
                             rgb.width * (x + 1) // columns - margin, rgb.height * (y + 1) // rows - margin))
            if tile.width < 360:
                tile = tile.resize((360, max(1, round(tile.height * 360 / tile.width))), Image.Resampling.LANCZOS)
            return True, tile
    return False, rgb


def is_asset_url(url: str) -> bool:
    return url.startswith(ASSET_PREFIX) and bool(_FILENAME.fullmatch(url[len(ASSET_PREFIX):]))


def _owner_prefix(owner: str) -> str:
    # Version and owner form part of the cache key. The old unqualified URLs
    # remain readable by previous clients during an upgrade or rollback.
    return "c4" + hashlib.sha256(owner.encode("utf-8")).hexdigest()[:12]


def qualified_image(url: str, owner: str) -> bool:
    return bool(owner and isinstance(url, str) and is_asset_url(url)
                and url.startswith((ASSET_PREFIX + _owner_prefix(owner), ASSET_PREFIX + "c5" + _owner_prefix(owner)[2:]))
                and len(url) == len(ASSET_PREFIX) + 38 + len(".webp"))


class _SearchCards(HTMLParser):
    """Keep each caption with its own image. Page/search text is not evidence."""

    def __init__(self):
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag != "a" or len(self.items) >= 60:
            return
        values = dict(attrs)
        raw = values.get("m")
        if not raw or len(raw) > 32_768:
            return
        try:
            meta = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(meta, dict) or not isinstance(meta.get("murl"), str):
            return
        caption = " ".join(part[:256] for part in (
            meta.get("t"), meta.get("desc"), values.get("title"), values.get("aria-label")
        ) if isinstance(part, str))
        caption = html.unescape(re.sub(r"<[^>]{1,48}>", "", caption)).strip()
        if caption:
            self.items.append((meta["murl"].strip(), caption, meta.get("purl")))


def _attributed_candidates(raw, row, directory):
    from server.domains.creator_profiles import key
    from server.domains.creators import _alias_matches_text

    owner = row["canonical_key"]
    # A short, generic word on an unrelated page isn't enough to identify a person.
    names = {key(s) for s in [row["canonical_name"], *json.loads(row["aliases_json"]),
                              *json.loads(row["handles_json"])] if isinstance(s, str)}
    terms = {s for s in names if len(s) >= (5 if s.isascii() else 3)
             and any(c.isalpha() for c in s) and directory.by_term.get(s) == {owner}}
    if not terms:
        return []
    page = _SearchCards()
    page.feed(raw.decode("utf-8", "replace"))
    page.close()
    result = []
    for url, caption, source in page.items:
        if url in result or not url or len(url) > 4096:
            continue
        try:
            locations = [urlsplit(url)]
            if isinstance(source, str) and source:
                locations.append(urlsplit(source))
            if any(loc.scheme not in ("http", "https") or not loc.hostname or loc.username is not None
                   or any(loc.hostname == d or loc.hostname.endswith("." + d) for d in _JUNK)
                   for loc in locations):
                continue
        except (ValueError, UnicodeError):
            continue
        value = key(caption)
        if not any(_alias_matches_text(s, value) for s in terms):
            continue
        if re.search(r"(?:换脸|仿妆|合影|多人|明星合集|撞脸|同框|deepfake|lookalike|face\s*swap)", value):
            continue
        if {p["canonical_key"] for p in directory.from_text(value, set())} != {owner}:
            continue
        result.append(url)
        if len(result) == 10:
            break
    return result


def _single_face(rgb: Image.Image) -> bool:
    """Reject group shots. A single face does not by itself establish identity."""
    import numpy as np
    from server.scraper.cropper import _get_yunet_detector, _YUNET_LOCK

    detector = _get_yunet_detector()
    if detector is None:
        return False
    bgr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
    with _YUNET_LOCK:
        detector.setInputSize(rgb.size)
        _, boxes = detector.detect(bgr)
    if boxes is None:
        return False
    return sum(1 for f in boxes if float(f[-1]) >= 0.7 and min(f[2], f[3]) >= 24) == 1


def _dhash(image: Image.Image) -> int:
    pixels = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    return sum((pixels[y * 9 + x] > pixels[y * 9 + x + 1]) << (y * 8 + x)
               for y in range(8) for x in range(8))


class CreatorVisualsService:
    def __init__(self, db: DatabaseManager, assets_dir: Path, *, proxy_router: ProxyRouter | None = None,
                 transport: httpx.BaseTransport | None = None, discovery_enabled: bool = True):
        self.db = db
        self.discovery_enabled = discovery_enabled
        self.cache_dir = Path(assets_dir) / "creator_discover"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.proxy_router = proxy_router
        self.transport = transport
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="creator-vis")
        self._inflight: set[str] = set()
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._pending_files: Counter[str] = Counter()
        self._batch = threading.local()
        self._stop = threading.Event()
        self._discovery_job = None
        self.discovery_deferred = False
        self.warmup = None
        self._retry_after: dict[str, float] = {}
        self._hints: dict[str, tuple[str, list[str]]] = {}
        self._hint_meta: dict[str, dict[str, Any]] = {}
        self._resolving: bool = False
        self._work_previews: dict[str, tuple[list, list[str]]] = {}
        self._prune_cache()

    @staticmethod
    def asset_url(filename: str) -> str:
        if not _FILENAME.fullmatch(filename):
            raise ValueError("无效的预览图文件名")
        return ASSET_PREFIX + filename

    def cached_path(self, url: str) -> Path | None:
        if not is_asset_url(url):
            return None
        path = self.cache_dir / url[len(ASSET_PREFIX):]
        return path if not path.is_symlink() and path.is_file() else None

    def _ready(self, row) -> bool:
        if self._locked(row):
            return True
        def present(url):
            return qualified_image(url, row["canonical_key"]) and self.cached_path(url)
        return bool(present(row["avatar_url"]) and
                    len({u for u in json.loads(row["preview_images_json"]) if present(u)}) >= 2)

    def _fetch(self, url: str, limit: int, *, referer: str = ""):
        view = sites(self.db)
        url = view.asset(url)
        from server.ingest.cn_portraits import FIXED_HOSTS
        host = urlsplit(url).netloc
        profile_api = host in {"api.fxtwitter.com", "api.vxtwitter.com", "api.fansly.com", "apiv3.fansly.com"}
        fixed = profile_api or host in FIXED_HOSTS or view.match(url, view.overrides)
        headers = {"Accept": "application/json", "User-Agent": "AVera (public profile metadata)"} if profile_api else _HEADERS
        if referer and not fixed:
            headers = {**headers, "Referer": referer}
        return vision.public_fetch(self.proxy_router, url, timeout=6.0, limit=limit,
                                   headers=headers, transport=self.transport,
                                   follow_redirects=not fixed)

    def cache_remote_image(self, url: str, *, require_face: bool = True) -> tuple[str, float] | None:
        return self._cache_candidate(url, require_face, set())

    def _cache_candidate(self, url: str, require_face: bool, hashes: set[int],
                         pending: list[str] | None = None, *, owner: str = "",
                         referer: str = "") -> tuple[str, float] | None:
        try:
            status, headers, raw = self._fetch(url, 5 * 1024 * 1024, referer=referer) if referer else self._fetch(url, 5 * 1024 * 1024)
            if status != 200 or not headers.get("content-type", "").lower().startswith("image/"):
                return None
            with Image.open(io.BytesIO(raw)) as image:
                w, h = image.size
                if min(w, h) < 140 or max(w, h) > min(w, h) * 3.5 or w * h > 24_000_000:
                    return None
                rgb = ImageOps.exif_transpose(image).convert("RGB")
                cropped, rgb = _is_or_crop_contact_sheet(rgb)
                if cropped:
                    buf = io.BytesIO()
                    rgb.save(buf, "JPEG", quality=90)
                    raw = buf.getvalue()
                score = 0.0
                if require_face:
                    _, score, features = vision._detect_person_and_garment(raw)
                    # The fallback skin/edge heuristic can also score above threshold.
                    if score < 0.42 or not features.get("face_detected"):
                        return None
                rgb.thumbnail((720, 720), Image.Resampling.LANCZOS)
                if owner and require_face and not _single_face(rgb):
                    return None
                if cropped:
                    score -= 2.0
                digest = _dhash(rgb)
                if any((digest ^ prev).bit_count() <= 2 for prev in hashes):
                    return None
                buf = io.BytesIO()
                rgb.save(buf, "WEBP", quality=84)
            data = buf.getvalue()
            prefix = _owner_prefix(owner) if owner else ""
            stored = self._store(data, prefix, pending)
            if not stored:
                return None
            hashes.add(digest)
            return stored, score
        except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL, Image.DecompressionBombError, SyntaxError, EOFError):
            return None

    def _store(self, data, prefix, pending=None):
        filename = prefix + hashlib.sha1(data).hexdigest()[:24] + ".webp"
        path = self.cache_dir / filename
        with self._cache_lock:
            if not path.is_file() or path.is_symlink():
                if not self._prune_cache(reserve=len(data)):
                    return None
                tmp = tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False)
                tmp_path = Path(tmp.name)
                try:
                    with tmp:
                        tmp.write(data)
                    tmp_path.replace(path)
                finally:
                    tmp_path.unlink(missing_ok=True)
            if pending is not None:
                pending.append(filename)
                self._pending_files[filename] += 1
        return self.asset_url(filename)

    @staticmethod
    def _locked(row):
        return row["avatar_url"].startswith(ASSET_PREFIX + "c5") and qualified_image(
            row["avatar_url"], row["canonical_key"])

    def picture(self, key, revision="", candidate="", upload=""):
        """Review owner-bound legacy candidates in private. Never fetch a supplied URL."""
        with self.db.user_db() as conn:
            row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                               (key,)).fetchone()
        if not row:
            raise ValueError("已找不到这位创作者")
        state = [row[k] for k in ("canonical_key", "canonical_name", "handles_json", "aliases_json",
                                   "kind", "source_plugin", "avatar_url", "preview_images_json", "updated_at")]
        version = hashlib.sha256(json.dumps(state).encode()).hexdigest()
        bound = ASSET_PREFIX + "c3" + _owner_prefix(key)[2:]
        options = [url for url in dict.fromkeys([row["avatar_url"], *json.loads(row["preview_images_json"])])
                   if isinstance(url, str) and url.startswith(bound) and len(url) == len(bound)+29
                   and self.cached_path(url)]
        if not candidate and not upload:
            return dict(revision=version, candidates=options, manual=self._locked(row))
        if not revision or revision != version:
            raise ValueError("资料已更新，请重新打开封面选择")
        if candidate and (upload or candidate not in options):
            raise ValueError("请选择这份档案中的图片")
        try:
            if candidate:
                path = self.cached_path(candidate)
                if not path or path.stat().st_size > 3145728:
                    raise ValueError
                data = path.read_bytes()
            else:
                data = base64.b64decode(upload, validate=True)
            with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
                if im.width * im.height > 16000000 or getattr(im, "is_animated", False):
                    raise ValueError
                im.thumbnail((960, 960))
                rgb = ImageOps.exif_transpose(im).convert("RGB")
                rgb.info.clear()
                out = io.BytesIO()
                rgb.save(out, "WEBP", quality=88)
        except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, EOFError) as exc:
            raise ValueError("请选择 3 MB 以内的静态 JPG、PNG 或 WebP 图片") from exc
        pending = []
        try:
            url = self._store(out.getvalue(), "c5" + _owner_prefix(key)[2:], pending)
            if not url:
                raise ValueError("图片空间不足，请清理缓存后重试")
            with self.db.user_db() as conn:
                now = utc_now_iso()
                saved = conn.execute(
                    "UPDATE creator_discover_entries SET avatar_url=?, visuals_updated_at=?, updated_at=? "
                    "WHERE canonical_key=? AND canonical_name=? AND handles_json=? AND aliases_json=? "
                    "AND kind=? AND source_plugin=? AND avatar_url=? AND preview_images_json=? AND updated_at=? AND dismissed=0",
                    (url, now, now, *state))
                if not saved.rowcount:
                    raise ValueError("档案已变化，请重新打开后确认")
            return {"ok": True}
        finally:
            self._unpin(pending)

    def _unpin(self, pending):
        with self._cache_lock:
            for filename in pending:
                self._pending_files[filename] -= 1
                if not self._pending_files[filename]:
                    del self._pending_files[filename]

    def _prune_cache(self, *, reserve: int = 0) -> bool:
        """Called under the cache lock. Never evict a referenced or in-progress asset."""
        files = []
        with os.scandir(self.cache_dir) as entries:
            for entry in entries:
                if not entry.name.endswith(".webp") or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                files.append((stat.st_mtime, stat.st_size, Path(entry.path)))
        size = sum(f[1] for f in files) + reserve
        count = len(files) + int(bool(reserve))
        if count <= _MAX_FILES and size <= _MAX_BYTES:
            return True
        with self.db.user_db() as conn:
            refs = {url for avatar, previews in conn.execute(
                "SELECT avatar_url,preview_images_json FROM creator_discover_entries"
            ) for url in (avatar, *json.loads(previews))}
            from server.ingest.cn_directory import INDEX, get
            from server.ingest.cn_archive import INDEX as archive_index
            from server.ingest.cn_identity import INDEX as identity_index
            from server.ingest.cn_portraits import INDEX as portraits_index
            for index in (INDEX, archive_index, identity_index, portraits_index):
                refs.update(r.get("image", "") for r in get(conn, index, {}).get("entries", []))
        for _, length, path in sorted(files):
            if ASSET_PREFIX + path.name in refs or path.name in self._pending_files:
                continue
            try:
                path.unlink()
            except OSError:
                continue
            size -= length
            count -= 1
            if count <= _MAX_FILES and size <= _MAX_BYTES:
                return True
        return False

    def _bing_candidates(self, row) -> list[str]:
        # A company name in a caption can just be a site footer. There is
        # no subject check for studios, so use only attributed provider art.
        if row["kind"] == "cn_studio":
            return []
        aliases = json.loads(row["aliases_json"])
        hint = next(iter(aliases), "") or ("网红" if row["kind"] == "cn_selfie" else "写真")
        params = urlencode({"q": f"{row['canonical_name']} {hint}", "count": "14", "adlt": "off"})
        try:
            status, _, raw = self._fetch(sites(self.db).url("bing", "https://www.bing.com/images/async?" + params), 2 << 20)
            if status != 200:
                return []
            from server.domains.creator_profiles import Directory
            return _attributed_candidates(raw, row, Directory.read(self.db))
        except (OSError, ValueError, httpx.HTTPError):
            return []

    def fetch_visuals_for_entry(self, canonical_key: str, *, plugin_avatar: str = "",
                                plugin_previews: list[str] | None = None, force: bool = False,
                                allow_scene_previews: bool = False,
                                referers: dict[str, str] | None = None) -> dict[str, Any]:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                               (canonical_key,)).fetchone()
        if not row:
            return {"ok": False, "detail": "创作者不存在或已隐藏"}
        if self._locked(row) or (not force and self._ready(row)):
            return {"ok": True, "skipped": True, "avatar_url": row["avatar_url"],
                    "preview_images": json.loads(row["preview_images_json"])}
        pending: list[str] = []
        try:
            return self._collect(
                row, plugin_avatar, plugin_previews, pending, force,
                allow_scene_previews=allow_scene_previews, referers=referers or {},
            )
        finally:
            self._unpin(pending)

    def work_previews(self, conn, page):
        """Release artwork is a revocable overlay, never a profile portrait."""
        from server.domains.creator_trends_live import _preview_targets
        from server.ingest.cn_identity import _rev
        with self._lock:
            saved = {p["canonical_key"]: self._work_previews[p["canonical_key"]] for p in page
                     if p["canonical_key"] in self._work_previews}
        if not saved:
            return {}
        rows = _preview_targets(conn)
        return {key: urls for key, (revision, urls) in saved.items()
                if key in rows and not self._locked(rows[key]) and _rev(rows[key]) == revision}

    def _collect(self, row, plugin_avatar, plugin_previews, pending, force, *,
                 allow_scene_previews: bool = False, referers: dict[str, str] | None = None):
        people = row["kind"] != "cn_studio"
        ref_map = referers or {}
        found: dict[str, float] = {}
        hashes: set[int] = set()
        previous = dict.fromkeys([row["avatar_url"], *json.loads(row["preview_images_json"])])
        def reuse_cached() -> None:
            for url in previous:
                if len(found) >= 3:
                    break
                if not qualified_image(url, row["canonical_key"]):
                    continue
                path = self.cached_path(url)
                if not path or url in found:
                    continue
                try:
                    with Image.open(path) as cached:
                        digest = _dhash(cached)
                    if any((digest ^ prev).bit_count() <= 2 for prev in hashes):
                        continue
                    score = vision._detect_person_and_garment(path.read_bytes())[1] if people else 0.0
                    found[url] = score
                    hashes.add(digest)
                except OSError:
                    continue

        seen: set[str] = set()

        def collect(urls, *, need_face=people):
            for url in urls:
                if self._stop.is_set() or len(found) >= 3:
                    return
                if not url or url in seen:
                    continue
                seen.add(url)
                ref = ref_map.get(url, "")
                result = self._cache_candidate(
                    url, need_face, hashes, pending, owner=row["canonical_key"], referer=ref,
                ) if ref else self._cache_candidate(
                    url, need_face, hashes, pending, owner=row["canonical_key"],
                )
                if result:
                    found[result[0]] = result[1]

        if allow_scene_previews:
            # Keep the worker's legacy thumbnail result, but never write a
            # release still to the profile or reuse it as a face candidate.
            from server.ingest.cn_identity import _rev
            collect(plugin_previews or [], need_face=False)
            previews = sorted(found, key=lambda url: found[url] < 0)
            if not previews or self._stop.is_set():
                return {"ok": False, "avatar_url": "", "preview_images": []}
            key = row["canonical_key"]
            with self._lock:
                self._work_previews.pop(key, None)
                if len(self._work_previews) >= 200:
                    self._work_previews.pop(next(iter(self._work_previews)))
                self._work_previews[key] = (_rev(row), previews)
            return {"ok": True, "avatar_url": previews[0], "preview_images": previews}

        if not force:
            reuse_cached()
        previous_urls = set(found)
        collect([plugin_avatar])
        avatar = next((url for url in found if url not in previous_urls), "")
        collect(plugin_previews or [])
        if force:
            reuse_cached()
        if not found or self._stop.is_set():
            return {"ok": False, "avatar_url": "", "preview_images": []}
        if not avatar and row["avatar_url"] in found:
            avatar = row["avatar_url"]
        previews = sorted(found, key=lambda url: found[url] < 0)[:3]
        now = utc_now_iso()
        with self.db.user_db() as conn:
            saved = conn.execute(
                "UPDATE creator_discover_entries SET avatar_url=?,preview_images_json=?,visuals_updated_at=?,"
                "updated_at=? WHERE canonical_key=? AND dismissed=0 AND kind=? AND canonical_name=? "
                "AND aliases_json=? AND handles_json=? AND source_plugin=? AND updated_at=? "
                "AND avatar_url=? AND preview_images_json=?",
                (avatar, json.dumps(previews), now, now, row["canonical_key"], row["kind"], row["canonical_name"],
                 row["aliases_json"], row["handles_json"], row["source_plugin"], row["updated_at"],
                 row["avatar_url"], row["preview_images_json"]),
            )
            if not saved.rowcount:
                return {"ok": False, "avatar_url": "", "preview_images": []}
        return {"ok": bool(found), "avatar_url": avatar, "preview_images": previews}

    @contextmanager
    def batch_warmup(self):
        """Collect all provider results before applying one per-refresh limit."""
        self._batch.keys = []
        try:
            yield self._batch.keys
        finally:
            del self._batch.keys

    def offer_plugin_images(
        self,
        images: dict[str, tuple[str, list[str]]],
        *,
        allow_scene_previews: bool = False,
        referers: dict[str, dict[str, str]] | None = None,
    ) -> None:
        with self._lock:
            for key, (avatar, previews) in images.items():
                if avatar or previews:
                    self._hints[key] = (avatar, previews)
                    self._hint_meta[key] = {
                        "allow_scene_previews": bool(allow_scene_previews),
                        "referers": dict((referers or {}).get(key) or {}),
                    }
                    self._retry_after.pop(key, None)

    def schedule_warmup(self, canonical_keys: list[str], *, limit: int = 12) -> int:
        if not self.discovery_enabled:
            return 0
        if hasattr(self._batch, "keys"):
            self._batch.keys.extend(canonical_keys)
            return 0
        if limit <= 0 or not canonical_keys or self._stop.is_set() or (self.warmup and self.warmup.paused("creators")):
            return 0
        keys = list(dict.fromkeys(canonical_keys))
        with self._lock:
            now = time.monotonic()
            self._retry_after = {k: t for k, t in self._retry_after.items() if t > now}
        queued = 0
        with self.db.user_db() as conn:
            for row in conn.execute(
                "SELECT e.canonical_key,e.kind,e.avatar_url,e.preview_images_json FROM json_each(?) k "
                "JOIN creator_discover_entries e ON e.canonical_key=k.value WHERE e.dismissed=0 ORDER BY k.key",
                (json.dumps(keys),),
            ):
                key = row["canonical_key"]
                if self._ready(row):
                    with self._lock:
                        self._hints.pop(key, None)
                        self._hint_meta.pop(key, None)
                    continue
                with self._lock:
                    if key not in self._hints:
                        continue
                    if self._stop.is_set() or key in self._inflight or self._retry_after.get(key, 0) > time.monotonic():
                        continue
                    self._inflight.add(key)
                    self._executor.submit(self._warm, key)
                queued += 1
                if queued >= limit:
                    break
        return queued

    def _warm(self, key: str) -> None:
        with self._lock:
            if self.warmup and self.warmup.paused("creators"):
                self._inflight.discard(key)
                return
            avatar, previews = self._hints.pop(key, ("", []))
            meta = self._hint_meta.pop(key, {})
        complete = False
        try:
            if meta.get("allow_scene_previews"):
                from server.domains.creator_trends_live import _preview_targets
                with self.db.user_db() as conn:
                    if key not in _preview_targets(conn):
                        return
            result = self.fetch_visuals_for_entry(
                key,
                plugin_avatar=avatar,
                plugin_previews=previews,
                allow_scene_previews=bool(meta.get("allow_scene_previews")),
                referers=meta.get("referers") or {},
            )
            complete = len(result.get("preview_images", [])) >= 2
        except Exception as exc:
            logging.getLogger(__name__).warning("创作者预览暂不可用，请稍后同步榜单 (%s)", type(exc).__name__)
        finally:
            with self._lock:
                self._inflight.discard(key)
                if complete:
                    self._hints.pop(key, None)
                    self._hint_meta.pop(key, None)
                if not complete and key not in self._hints:
                    self._retry_after[key] = time.monotonic() + 600
                else:
                    self._retry_after.pop(key, None)

    def set_resolving(self, active: bool) -> None:
        with self._lock:
            self._resolving = bool(active)

    def discovery_running(self):
        return bool(self._discovery_job and not self._discovery_job.done())

    def schedule_discovery(self):
        if not self.discovery_enabled:
            return False
        with self._lock:
            if self._stop.is_set() or self.discovery_running():
                return False
            self.discovery_deferred = False
            self._discovery_job = self._executor.submit(self._discovery_batch)
            return True

    def _discovery_batch(self):
        from server.domains.cn_assets import batch, busy
        from server.ingest import cn_directory, cn_archive, cn_identity, cn_portraits
        import logging
        def interrupted():
            return self._stop.is_set() or bool(self.warmup and (
                self.warmup.paused("creators") or
                (getattr(self.warmup, "is_playing", None) and self.warmup.is_playing())))
        for task in (lambda: cn_identity.refresh(self.db, self, stop=lambda: interrupted() or busy(self.db)),
                     lambda: batch(self.db, self.cache_dir.parent, stop=interrupted),
                     lambda: cn_portraits.refresh(self.db, self, stop=lambda: interrupted() or busy(self.db)),
                     lambda: cn_archive.refresh(self.db, self, stop=lambda: interrupted() or busy(self.db)),
                     lambda: cn_directory.refresh(self.db, self)):
            try:
                if interrupted() or busy(self.db):
                    self.discovery_deferred = True
                    break
                if task().get("state") in ("paused", "busy"):
                    self.discovery_deferred = True
                    break
            except Exception as exc:
                logging.getLogger(__name__).warning("Creator maintenance deferred (%s)", type(exc).__name__)

    def warming_count(self) -> int:
        with self._lock:
            return len(self._inflight)

    def is_warming(self) -> bool:
        with self._lock:
            return bool(self._inflight) or self._resolving or self.discovery_running()

    def close(self) -> None:
        with self._lock:
            self._stop.set()
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._inflight.clear()
