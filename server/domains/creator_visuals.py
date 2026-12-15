"""Background-only discovery portraits. Remote candidates are never browser URLs."""

from __future__ import annotations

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


def is_asset_url(url: str) -> bool:
    return url.startswith(ASSET_PREFIX) and bool(_FILENAME.fullmatch(url[len(ASSET_PREFIX):]))


def _dhash(image: Image.Image) -> int:
    pixels = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    return sum((pixels[y * 9 + x] > pixels[y * 9 + x + 1]) << (y * 8 + x)
               for y in range(8) for x in range(8))


class CreatorVisualsService:
    def __init__(self, db: DatabaseManager, assets_dir: Path, *, proxy_router: ProxyRouter | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.db = db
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
        self.warmup = None
        self._retry_after: dict[str, float] = {}
        self._hints: dict[str, tuple[str, list[str]]] = {}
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
        return bool(self.cached_path(row["avatar_url"]) and
                    len({u for u in json.loads(row["preview_images_json"]) if self.cached_path(u)}) >= 2)

    def _fetch(self, url: str, limit: int):
        view = sites(self.db)
        url = view.asset(url)
        return vision.public_fetch(self.proxy_router, url, timeout=6.0, limit=limit,
                                   headers=_HEADERS, transport=self.transport,
                                   **({"follow_redirects": False} if view.match(url, view.overrides) else {}))

    def cache_remote_image(self, url: str, *, require_face: bool = True) -> tuple[str, float] | None:
        return self._cache_candidate(url, require_face, set())

    def _cache_candidate(self, url: str, require_face: bool, hashes: set[int],
                         pending: list[str] | None = None) -> tuple[str, float] | None:
        try:
            status, headers, raw = self._fetch(url, 5 * 1024 * 1024)
            if status != 200 or not headers.get("content-type", "").lower().startswith("image/"):
                return None
            with Image.open(io.BytesIO(raw)) as image:
                w, h = image.size
                if min(w, h) < 140 or max(w, h) > min(w, h) * 3.2 or w * h > 24_000_000:
                    return None
                score = 0.0
                if require_face:
                    _, score, features = vision._detect_person_and_garment(raw)
                    # The fallback skin/edge heuristic can also score above threshold.
                    if score < 0.42 or not features.get("face_detected"):
                        return None
                image.thumbnail((640, 640), Image.Resampling.LANCZOS)
                rgb = ImageOps.exif_transpose(image).convert("RGB")
                digest = _dhash(rgb)
                if any((digest ^ prev).bit_count() <= 2 for prev in hashes):
                    return None
                buf = io.BytesIO()
                rgb.save(buf, "WEBP", quality=82)
            data = buf.getvalue()
            filename = hashlib.sha1(data).hexdigest()[:24] + ".webp"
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
            hashes.add(digest)
            return self.asset_url(filename), score
        except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL, Image.DecompressionBombError, SyntaxError, EOFError):
            return None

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
        aliases = json.loads(row["aliases_json"])
        hint = "传媒 海报" if row["kind"] == "cn_studio" else (
            next(iter(aliases), "") or ("网红" if row["kind"] == "cn_selfie" else "写真"))
        params = urlencode({"q": f"{row['canonical_name']} {hint}", "count": "14", "adlt": "off"})
        try:
            status, _, raw = self._fetch(sites(self.db).url("bing", "https://www.bing.com/images/async?" + params), 2 << 20)
            if status != 200:
                return []
            urls = re.findall(r'&quot;murl&quot;:&quot;(https?://.*?)&quot;', raw.decode("utf-8", "replace"))
            result = []
            for url in dict.fromkeys(map(html.unescape, urls)):
                try:
                    host = (urlsplit(url).hostname or "").lower()
                except ValueError:
                    continue
                if not host or any(host == d or host.endswith("." + d) for d in _JUNK):
                    continue
                result.append(url)
                if len(result) == 10:
                    break
            return result
        except (OSError, ValueError, httpx.HTTPError):
            return []

    def fetch_visuals_for_entry(self, canonical_key: str, *, plugin_avatar: str = "",
                                plugin_previews: list[str] | None = None, force: bool = False) -> dict[str, Any]:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                               (canonical_key,)).fetchone()
        if not row:
            return {"ok": False, "detail": "创作者不存在或已隐藏"}
        if not force and self._ready(row):
            return {"ok": True, "skipped": True, "avatar_url": row["avatar_url"],
                    "preview_images": json.loads(row["preview_images_json"])}
        pending: list[str] = []
        try:
            return self._collect(row, plugin_avatar, plugin_previews, pending, force)
        finally:
            with self._cache_lock:
                for filename in pending:
                    self._pending_files[filename] -= 1
                    if not self._pending_files[filename]:
                        del self._pending_files[filename]

    def _collect(self, row, plugin_avatar, plugin_previews, pending, force):
        people = row["kind"] != "cn_studio"
        found: dict[str, float] = {}
        hashes: set[int] = set()
        previous = dict.fromkeys([row["avatar_url"], *json.loads(row["preview_images_json"])])
        def reuse_cached() -> None:
            for url in previous:
                if len(found) >= 3:
                    break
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

        def collect(urls):
            for url in urls:
                if self._stop.is_set() or len(found) >= 3:
                    return
                if not url or url in seen:
                    continue
                seen.add(url)
                result = self._cache_candidate(url, people, hashes, pending)
                if result:
                    found[result[0]] = result[1]

        if not force:
            reuse_cached()
        collect([plugin_avatar, *(plugin_previews or [])])
        if len(found) < 3 and not self._stop.is_set():
            collect(self._bing_candidates(row))
        if force:
            reuse_cached()
        avatar = max(found, key=found.get, default="")
        previews = list(found)[:3]
        now = utc_now_iso()
        with self.db.user_db() as conn:
            conn.execute(
                "UPDATE creator_discover_entries SET avatar_url=?,preview_images_json=?,visuals_updated_at=?,"
                "updated_at=? WHERE canonical_key=? AND dismissed=0",
                (avatar, json.dumps(previews), now, now, row["canonical_key"]),
            )
        return {"ok": bool(found), "avatar_url": avatar, "preview_images": previews}

    @contextmanager
    def batch_warmup(self):
        """Collect all provider results before applying one per-refresh limit."""
        self._batch.keys = []
        try:
            yield self._batch.keys
        finally:
            del self._batch.keys

    def offer_plugin_images(self, images: dict[str, tuple[str, list[str]]]) -> None:
        with self._lock:
            for key, (avatar, previews) in images.items():
                if avatar or previews:
                    self._hints[key] = (avatar, previews)
                    self._retry_after.pop(key, None)

    def schedule_warmup(self, canonical_keys: list[str], *, limit: int = 12) -> int:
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
                "SELECT e.canonical_key,e.avatar_url,e.preview_images_json FROM json_each(?) k "
                "JOIN creator_discover_entries e ON e.canonical_key=k.value WHERE e.dismissed=0 ORDER BY k.key",
                (json.dumps(keys),),
            ):
                key = row["canonical_key"]
                if self._ready(row):
                    with self._lock:
                        self._hints.pop(key, None)
                    continue
                with self._lock:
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
        complete = False
        try:
            result = self.fetch_visuals_for_entry(key, plugin_avatar=avatar, plugin_previews=previews)
            complete = len(result.get("preview_images", [])) >= 2
        except Exception as exc:
            logging.getLogger(__name__).warning("创作者预览暂不可用，请稍后同步榜单 (%s)", type(exc).__name__)
        finally:
            with self._lock:
                self._inflight.discard(key)
                if complete:
                    self._hints.pop(key, None)
                if not complete and key not in self._hints:
                    self._retry_after[key] = time.monotonic() + 600
                else:
                    self._retry_after.pop(key, None)

    def warming_count(self) -> int:
        with self._lock:
            return len(self._inflight)

    def is_warming(self) -> bool:
        with self._lock:
            return bool(self._inflight)

    def close(self) -> None:
        with self._lock:
            self._stop.set()
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._inflight.clear()
