"""Optional public R18.dev dataset. A new installation needs no other media server."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from server.db.connection import utc_now_iso
from server.scraper import r18_index as index

_BUCKET = "https://r18dotdev.s3.eu-west-1.wasabisys.com"
_PACKAGE = re.compile(r"dumps/r18dotdev_dump_(\d{4}-\d{2}-\d{2})\.sql\.gz")
_WEEK = 7 * 86400


class Busy(ValueError):
    pass


class Cancelled(Exception):
    pass


def newest_package(raw: bytes) -> tuple[str, int, str]:
    """Parse the public object directory. Only date-based keys on the fixed host are fetched."""
    if len(raw) > 2 << 20 or b"<!" in raw:
        raise index.InvalidDump("公开目录格式异常，稍后再试。")
    tree = ET.fromstring(raw)
    packages = []
    for item in tree.iterfind("{*}Contents"):
        match = _PACKAGE.fullmatch(item.findtext("{*}Key", ""))
        size = item.findtext("{*}Size", "")
        if not match or not size.isdigit() or not 0 < int(size) <= index.MAX_COMPRESSED:
            continue
        day = dt.date.fromisoformat(match[1])
        packages.append((day.isoformat(), int(size), item.findtext("{*}ETag", "").strip('"')))
    if not packages or tree.findtext("{*}IsTruncated", "false") != "false":
        raise index.InvalidDump("暂时无法确认最新资料，稍后重试或从文件导入。")
    return max(packages)


class OfflineR18:
    """One writer. Readers continue to use the old file until the final validated swap."""

    def __init__(self, db, router, *, minimum=500_000):
        # The supported container mounts /data/db and /data/assets separately.
        # A sibling of /data/db disappears on container replacement.
        self.root = Path(db.db_dir) / "r18dev"
        self.index = self.root / "index.db"
        self.router = router
        self.minimum = minimum
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread = None
        self._closed = False
        self._auto = False
        self._last = 0.0
        self._checked = ""
        self._version, self._total = "", 0
        self._stage, self._message, self._percent = "idle", "", None
        if self.root.is_symlink():
            return
        if self.root.is_dir():
            self._cleanup()
            try:
                data = json.loads((self.root / "update.json").read_text(encoding="utf-8"))
                self._auto = data.get("auto") is True
                self._last = float(data.get("last") or 0)
                self._checked = str(data.get("checked") or "")
            except (OSError, ValueError, AttributeError, TypeError):
                pass
            if self.index.is_file():
                try:
                    self._version, self._total = index.inspect(self.index)
                except (index.InvalidDump, sqlite3.Error, OSError):
                    self._stage = "failed"
                    self._message = "当前离线资料无法读取。可重新下载，在线设置不受影响。"

    def _cleanup(self):
        # Only our intermediate files. Never remove the index, uploaded originals
        # elsewhere, an unknown folder, or an arbitrary path supplied by a client.
        if self.root.is_symlink() or not self.root.is_dir():
            return
        for name in ("package.part", "index.next", "index.next-journal", "update.tmp"):
            with contextlib.suppress(OSError):
                (self.root / name).unlink(missing_ok=True)
        for d in self.root.glob("join-*"):
            if not re.fullmatch("join-[a-z0-9_]{8}", d.name) or d.is_symlink() or not d.is_dir():
                continue
            with contextlib.suppress(OSError):
                for part in d.iterdir():
                    if part.name.isdecimal() and part.is_file() and not part.is_symlink():
                        part.unlink()
                d.rmdir()

    def _save(self):
        tmp = self.root / "update.tmp"
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(dict(auto=self._auto, last=self._last, checked=self._checked), f)
        os.replace(tmp, self.root / "update.json")

    @property
    def ready(self):
        return bool(self._total) and not self.root.is_symlink() and self.index.is_file() and not self.index.is_symlink()

    def card_records(self, keys):
        if not keys or not self.ready:
            return {}
        try:
            return index.card_records(self.index, keys)
        except (OSError, sqlite3.Error, ValueError, IndexError, KeyError):
            # A concurrent index replacement must not blank the catalogue.
            return {}

    def lookup(self, code: str):
        with self._lock:
            if not self.ready:
                return None
            try:
                return index.lookup(self.index, code)
            except (OSError, sqlite3.Error, ValueError, IndexError):
                self._total = 0
                self._message = "当前离线资料无法读取。请重新获取。"
                self._stage = "failed"
                return None

    def works_by_actress(self, actress_names: list[str], *, limit: int | None = 1200, strict: bool = False,
                         evidence=None, unresolved=None) -> list[dict]:
        with self._lock:
            if not self.ready:
                return []
            try:
                return index.works_by_actress(self.index, actress_names, limit=limit,
                                              evidence=evidence, unresolved=unresolved)
            except (OSError, sqlite3.Error, ValueError, IndexError):
                if strict:
                    raise
                return []

    def state(self):
        with self._lock:
            return dict(ready=self.ready, version=self._version, total=self._total,
                        stage=self._stage, percent=self._percent, running=self._thread is not None,
                        auto_update=self._auto, checked_at=self._checked, message=self._message)

    def _progress(self, stage, value=None):
        if self._cancel.is_set():
            raise Cancelled
        with self._lock:
            self._stage = stage
            self._percent = value if stage in ("downloading", "indexing") else None

    def _latest(self):
        from server.ai.vision import public_fetch
        url = _BUCKET + "/?list-type=2&prefix=dumps%2F&max-keys=1000"
        code, _, data = public_fetch(self.router, url, limit=2 << 20, timeout=15, follow_redirects=False)
        if code != 200:
            raise index.InvalidDump("无法获取公开目录，请检查刮削网络或从文件导入。")
        return newest_package(data)

    def _download(self, target, version, size, etag):
        url = f"{_BUCKET}/dumps/r18dotdev_dump_{version}.sql.gz"
        proxy = self.router.resolve(url, channel="scraper_proxy")[1] if self.router else None
        digest = hashlib.md5(usedforsecurity=False)  # S3 single-part ETag, transport uses verified TLS.
        length = 0
        with httpx.Client(trust_env=False, proxy=proxy, timeout=30, follow_redirects=False) as cl:
            with cl.stream("GET", url, headers={"Accept-Encoding": "identity"}) as res:
                if res.status_code != 200 or (etag and res.headers.get("etag", "").strip('"') != etag):
                    raise index.InvalidDump("下载地址或数据版本已变化，请重新检查。")
                with target.open("xb") as f:
                    for block in res.iter_raw(262144):
                        length += len(block)
                        if length > size:
                            raise index.InvalidDump("数据包大小不符，已停止。")
                        self._progress("downloading", length * 100 // size)
                        digest.update(block)
                        f.write(block)
        if length != size or (re.fullmatch("[0-9a-f]{32}", etag) and digest.hexdigest() != etag):
            raise index.InvalidDump("下载不完整，请重试。")

    def _run(self, uploaded: str):
        package = self.root / "package.part"
        target = self.root / "index.next"
        stage, message = "idle", ""
        try:
            if uploaded:
                version = uploaded
            else:
                version, size, etag = self._latest()
                self._checked = utc_now_iso()
                if self.ready and version <= self._version:
                    message = "已是最新离线资料。"
                    return
                self._progress("downloading", 0)
                self._download(package, version, size, etag)
            self._progress("reading")
            minimum = max(self.minimum, self._total * 3 // 4)
            def progress(phase, n):
                self._progress("verifying" if phase == "checking" else phase, n)
            total = index.build(package, target, version, progress, minimum=minimum)
            if index.inspect(target) != (version, total):
                raise index.InvalidDump("新索引核对失败，请重试。")
            with self._lock:
                self._progress("verifying")
                os.replace(target, self.index)
                self._version, self._total = version, total
            message = "离线资料已就绪。"
        except Cancelled:
            stage, message = "cancelled", "已取消。"
        except index.InvalidDump as exc:
            stage, message = "failed", str(exc)
        except (httpx.HTTPError, PermissionError):
            stage, message = "failed", "暂时无法下载，请检查刮削网络或导入本地文件。"
        except Exception:
            stage, message = "failed", "建立离线资料失败，请核对文件格式和可用空间后重试。"
        finally:
            with self._lock:
                try:
                    self._cleanup()
                    self._save()
                except OSError:
                    message += " 请检查资料目录的写入权限。"
                if stage != "idle" and self.ready:
                    message += " 原离线资料仍可用。"
                self._thread, self._stage, self._message, self._percent = None, stage, message, None

    def start(self, action: str, *, upload=None, filename=""):
        with self._lock:
            if self._closed or self.root.is_symlink():
                raise Busy("离线资料目录当前不可用。请检查目录或稍后再试。")
            if action == "cancel":
                if self._thread:
                    self._cancel.set()
                return self.state()
            if self._thread:
                raise Busy("已有一个离线资料任务，请等它完成或先取消。")
            self.root.mkdir(parents=True, exist_ok=True)
            self._cleanup()
            if action in ("auto_on", "auto_off", "remove"):
                if action == "auto_on" and not self.ready:
                    raise Busy("请先建立离线资料。")
                if action == "remove":
                    self.index.unlink(missing_ok=True)
                    self._version, self._total = "", 0
                    self._stage, self._message, self._percent = "idle", "已移除离线资料。", None
                self._auto = action == "auto_on"
                self._save()
                return self.state()
            if action != "download":
                raise Busy("不支持此操作。")
            if shutil.disk_usage(self.root).free < 3 << 30:
                raise Busy("剩余空间不足，请先在资料目录腾出至少 3 GB。")
            version = ""
            if upload is not None:
                match = _PACKAGE.fullmatch("dumps/" + filename)
                if not match:
                    raise Busy("请选择官方原文件 r18dotdev_dump_年-月-日.sql.gz。")
                try:
                    version = dt.date.fromisoformat(match[1]).isoformat()
                except ValueError:
                    raise Busy("文件日期无效，请核对原文件名。") from None
                if self.ready and version < self._version:
                    raise Busy("这份资料更早，已保留当前版本。")
                try:
                    with (self.root / "package.part").open("xb") as f:
                        while chunk := upload.read(262144):
                            if f.tell() + len(chunk) > index.MAX_COMPRESSED:
                                raise Busy("数据包超过 512 MB，已停止导入。")
                            f.write(chunk)
                except Exception:
                    self._cleanup()
                    raise
            self._last = time.time()
            self._cancel.clear()
            self._thread = threading.Thread(target=self._run, args=(version,), name="r18-index", daemon=True)
            self._stage, self._message, self._percent = ("reading" if version else "checking"), "", None
            self._thread.start()
            return self.state()

    def tick(self):
        with self._lock:
            if self._auto and self.ready and not self._thread and not self._closed and time.time() >= self._last + _WEEK:
                self._last = time.time()
                self.start("download")

    def close(self):
        with self._lock:
            self._closed = True
            self._cancel.set()
            thread = self._thread
        if thread:
            thread.join(timeout=35)
