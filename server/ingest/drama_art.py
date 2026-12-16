"""Optional local covers for public short-series cards. Never persist the CDN URL."""
from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from server.ai.vision import public_fetch

log = logging.getLogger(__name__)
_VERSION = "d1"
_KEY = re.compile(r"[0-9a-f]{24}")
_OWNED = re.compile(r"d\d+-[0-9a-f]{24}\.webp")
_PART = re.compile(r"\.d\d+-[0-9a-f]{24}-[a-z0-9_]{8}\.part")
_LIMIT = 3 << 20
_COUNT = 1400
_BYTES = 128 << 20
_FRESH = 7 * 86400
_RETRY_DELAY = 30


def _decode(data: bytes) -> bytes:
    if not data or len(data) > _LIMIT:
        raise ValueError
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as src:
        if (src.width * src.height > 10_000_000 or min(src.size) < 80
                or max(src.size) > min(src.size) * 3 or getattr(src, "is_animated", False)):
            raise ValueError
        src.thumbnail((512, 768), Image.Resampling.LANCZOS)
        image = ImageOps.exif_transpose(src).convert("RGB")
        image.info.clear()
        out = io.BytesIO()
        image.save(out, format="WEBP", quality=83)
        return out.getvalue()


class DramaArt:
    """Independent bounded workers, owned by one tracker. No networking in read()."""

    def __init__(self, root, router):
        self.directory = Path(root) / "drama-posters"
        self.router = router
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="drama-cover")
        self._lock = threading.RLock()
        self._jobs = {}
        self._cooldown = {}
        self._issues = {}
        self._waiting = {}
        self._timer = None
        self._closed = False
        self._prune(startup=True)

    def _file(self, key):
        if not _KEY.fullmatch(key) or self.directory.is_symlink():
            return None
        path = self.directory / f"{_VERSION}-{key}.webp"
        return None if path.is_symlink() else path

    def path(self, key):
        try:
            path = self._file(key)
            if path and path.is_file() and path.stat().st_size > 0:
                return str(path)
        except OSError:
            pass
        return ""

    def _prune(self, *, startup=False):
        try:
            if self.directory.is_symlink() or not self.directory.is_dir():
                return
            files = []
            for file in self.directory.iterdir():
                if file.is_symlink() or not file.is_file():
                    continue
                if startup and _PART.fullmatch(file.name):
                    file.unlink(missing_ok=True)
                elif _OWNED.fullmatch(file.name):
                    info = file.stat()
                    files.append((info.st_mtime_ns, info.st_size, file))
            used = 0
            for index, (_, size, file) in enumerate(sorted(files, reverse=True)):
                used += size
                if index >= _COUNT or used > _BYTES:
                    file.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Short series cover cleanup unavailable (%s)", type(exc).__name__)

    @property
    def pending(self):
        with self._lock:
            return bool(self._jobs or self._waiting)

    def coverage(self, keys):
        """A broken poster is not evidence of a disabled episode source."""
        missing = [key for key in keys if not self.path(key)]
        with self._lock:
            pending = any(k in self._jobs or k in self._waiting for k in missing)
            reasons = {self._issues.get(k) for k in missing}
        message = ""
        if missing and not pending:
            if "network" in reasons:
                message = "部分图片服务器未连通，剧目和分集仍可查看。"
            elif "invalid" in reasons:
                message = "来源没有返回可显示的图片，已改用剧名封面。"
            else:
                message = "部分剧目暂用剧名封面。"
        return dict(cover_pending=pending, cover_missing=len(missing), cover_issue=message)

    def queue(self, source, board, covers):
        if not board or not covers:
            return
        origins = (board.origin, *board.rule.get("cover_origins", ()))
        with self._lock:
            for key, url in covers.items():
                if self._closed or len(self._jobs) + len(self._waiting) >= 256:
                    return
                if key in self._jobs:
                    continue
                try:
                    link = urlsplit(url)
                    if link.scheme != "https" or "https://" + link.netloc not in origins:
                        continue
                    path = self._file(key)
                    if not path or (path.is_file() and path.stat().st_size and time.time() - path.stat().st_mtime < _FRESH):
                        continue
                except (OSError, ValueError):
                    continue
                self._waiting.pop(key, None)
                self._submit(key, source, board.origin, link, path, first=True)

    def _submit(self, key, source, origin, link, path, *, first):
        token = object()
        future = self._workers.submit(self._load, key, token, source, origin, link, path, first)
        self._jobs[key] = (token, source, future)

    def _wake(self, timer):
        with self._lock:
            if self._closed or timer is not self._timer:
                return
            self._timer = None
            now = time.monotonic()
            for key, (source, origin, link, path, due) in list(self._waiting.items()):
                if due <= now:
                    self._waiting.pop(key)
                    self._submit(key, source, origin, link, path, first=False)
            self._arm()

    def _arm(self):
        if self._waiting and not self._timer and not self._closed:
            due = min(entry[-1] for entry in self._waiting.values())
            timer = threading.Timer(max(0, due - time.monotonic()), lambda: self._wake(timer))
            self._timer = timer
            timer.daemon = True
            timer.start()

    def _load(self, key, token, source, origin, link, path, first):
        def current():
            return self._jobs.get(key, (None,))[0] is token

        reason = "invalid"
        retry = 0
        try:
            with self._lock:
                if not current():
                    return
                until = self._cooldown.get(link.netloc, 0)
                if until > time.monotonic():
                    reason, retry = "network", until
                    return
            try:
                code, _, data = public_fetch(
                    self.router, link.geturl(), limit=_LIMIT, timeout=11, follow_redirects=False,
                    headers={"User-Agent": "AVera/0.3", "Accept": "image/webp,image/jpeg,image/png",
                             "Referer": origin + "/"},
                )
            except (ValueError, PermissionError):
                return
            except Exception:
                # Hold the unanswered batch in memory only. One later attempt
                # for the affected host; unrelated image hosts keep progressing.
                with self._lock:
                    if current():
                        now = time.monotonic()
                        self._cooldown = {k: v for k, v in self._cooldown.items() if v > now}
                        retry = self._cooldown.setdefault(link.netloc, now + _RETRY_DELAY)
                        reason = "network"
                return
            if code != 200:
                if code in (502, 503, 504):
                    reason = "network"
                return
            image = _decode(data)
            with self._lock:
                if not current() or self._file(key) != path:
                    return
                self.directory.mkdir(parents=True, exist_ok=True)
                temp = tempfile.NamedTemporaryFile(prefix=f".{path.stem}-", suffix=".part",
                                                   dir=self.directory, delete=False)
                try:
                    with temp:
                        temp.write(image)
                    os.replace(temp.name, path)
                    reason = ""
                finally:
                    Path(temp.name).unlink(missing_ok=True)
        except Exception as exc:
            log.debug("Skipped unavailable short series cover (%s)", type(exc).__name__)
        finally:
            with self._lock:
                if current():
                    del self._jobs[key]
                    self._issues.pop(key, None)
                    if retry and first:
                        self._waiting[key] = (source, origin, link, path, retry)
                        self._arm()
                    elif reason:
                        self._issues[key] = reason
                        if len(self._issues) > _COUNT:
                            self._issues.pop(next(iter(self._issues)))
                    if not self._jobs or len(self._jobs) % 32 == 0:
                        self._prune()

    def revoke(self, source=None):
        with self._lock:
            for key, (_, src, future) in list(self._jobs.items()):
                if source is None or src == source:
                    del self._jobs[key]
                    future.cancel()
            self._waiting = {k: row for k, row in self._waiting.items() if source and row[0] != source}
            if self._timer and not self._waiting:
                self._timer.cancel()
                self._timer = None
            self._cooldown.clear()
            self._issues.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self.revoke()
        self._workers.shutdown(wait=True, cancel_futures=True)
        self._prune()
