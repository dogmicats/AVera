"""Fetch signed releases from the installer's one configured directory. Never install from a client URL."""
from __future__ import annotations

from email.utils import parsedate_to_datetime
import http.client
import math
import json
import os
from pathlib import Path
import re
import shutil
import time
from urllib.parse import urlsplit

from .cache import DownloadCache
from .supervisor import Deferred
from .packages import (_DIGEST, _MAX_SIZE, atomic, digest, inspect_bundle, read_description,
                       read_release, regular, sync_dir)


def retry_seconds(value):
    """A service may return either seconds or an absolute UTC date."""
    if re.fullmatch(r"[0-9]{1,12}", value):
        return max(300, int(value))
    if len(value) <= 128:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is not None:
                return max(300, math.ceil(when.timestamp() - time.time()) + 1)
        except (OSError, ValueError, OverflowError, TypeError):
            pass
    return 300


def location(address: str):
    """Only the local installation command can opt in. No credentials, redirects or proxy environment."""
    url = urlsplit(address)
    if (len(address) > 512 or url.scheme != "https" or not url.hostname
            or url.username is not None or url.password is not None or url.query or url.fragment
            or url.geturl() != address or not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", url.netloc)
            or url.port == 0 or not re.fullmatch(r"(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*/", url.path)):
        raise ValueError("release directory")
    return url


class Repository:
    """One metadata offer and one partial body. A pending job pins its own signed offer."""
    def __init__(self, root: Path, address: str, key, arch, reserve):
        self.root, self.repo = root, root / "repository"
        self.url = location(address)
        self.key, self.arch, self.reserve = key, arch, reserve
        self.cache = DownloadCache(root, key, arch)
        self.offer = self.repo / "offer.json"
        self.part = self.repo / "package.part"
        self.marker = self.repo / "partial.json"
        self.next_check = 0
        self.issue = ""

    def _connect(self):
        return http.client.HTTPSConnection(self.url.hostname, self.url.port, timeout=12)

    def _request(self, client, name, start=0):
        if not re.fullmatch("(?:channel|[a-f0-9]{64})[.](?:json|sig|zip)", name):
            raise ValueError("unknown release file")
        headers = {"Accept-Encoding": "identity", "Connection": "close"}
        if start:
            headers["Range"] = f"bytes={start}-"
        client.request("GET", self.url.path + name, headers=headers)
        response = client.getresponse()
        if response.status == 429 or 500 <= response.status <= 599:
            delay = response.getheader("Retry-After", "")
            raise Deferred("network", seconds=retry_seconds(delay))
        if (response.status != (206 if start else 200) or response.getheader("Content-Encoding", "identity") != "identity"
                or response.getheader("Transfer-Encoding") is not None):
            raise ValueError("unexpected release response")
        raw = response.getheader("Content-Length", "")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", raw):
            raise ValueError("unbounded release response")
        return response, int(raw)

    def _metadata(self, name, maximum):
        client = self._connect()
        try:
            response, size = self._request(client, name)
            if size > maximum:
                raise ValueError("release metadata size")
            data = response.read()
            if len(data) != size:
                raise Deferred("network", seconds=90)
            return data
        finally:
            client.close()

    def _verify_offer(self, payload, *, required=None):
        parts = json.loads(payload)
        if not isinstance(parts, list) or len(parts) != 4:
            raise ValueError("offer")
        raw, sig, manifest, signature = (bytes.fromhex(v) for v in parts)
        self.key.verify(sig, raw)
        channel = json.loads(raw)
        target = channel.get("target")
        if (set(channel) != {"product", "arch", "target", "expires"} or channel["arch"] != self.arch
                or channel["product"] != "AVera" or type(channel["expires"]) is not int
                or channel["expires"] <= time.time() or not _DIGEST.fullmatch(target)
                or required and required != target):
            raise ValueError("channel identity")
        return read_description(self.repo, target, self.key, self.arch, manifest, signature)

    def cached(self, required=None):
        regular(self.offer, 51200)
        return self._verify_offer(self.offer.read_bytes(), required=required)

    def poll(self, current, *, pending=None, idle=False):
        # Never refresh an offer out from under an already scheduled operation.
        if idle and not pending and self.next_check <= time.time():
            self.next_check = time.time() + 3600
            try:
                raw = self._metadata("channel.json", 8192)
                sig = self._metadata("channel.sig", 64)
                self.key.verify(sig, raw)
                channel = json.loads(raw)
                target = channel["target"]
                if (channel.get("product") != "AVera" or channel.get("arch") != self.arch
                        or type(channel.get("expires")) is not int or channel["expires"] <= time.time()
                        or not isinstance(target, str) or not _DIGEST.fullmatch(target)):
                    raise ValueError("channel")
                if target == current:
                    self.issue = ""
                    if self.offer.exists():
                        regular(self.offer, 51200)
                        self.offer.unlink()
                    return None
                manifest = self._metadata(target + ".json", 16384)
                signature = self._metadata(target + ".sig", 64)
                data = json.dumps([v.hex() for v in (raw, sig, manifest, signature)]).encode()
                result = self._verify_offer(data)
                atomic(self.offer, data)
                self.issue = ""
                return result
            except Deferred as exc:
                self.next_check = max(self.next_check, exc.reason["until"])
                self.issue = "offline"
            except (OSError, http.client.HTTPException):
                self.issue = "offline"
            except Exception:
                self.issue = "untrusted"
        if self.issue == "untrusted" or not self.offer.exists():
            return None
        try:
            return self.cached(required=pending)
        except Exception:
            self.issue = "untrusted"
            return None

    def _remove_partial(self):
        # Only installation-owned, fixed scratch names may be recycled.
        for path in (self.part, self.marker):
            if path.exists():
                regular(path, _MAX_SIZE if path == self.part else 1024)
                path.unlink()
        sync_dir(self.repo)

    def _resume(self, target):
        if not self.marker.exists():
            if self.part.exists():
                raise ValueError("unknown file")
            return 0, 0
        regular(self.marker, 1024)
        info = json.loads(self.marker.read_bytes())
        if (set(info) != {"target", "size"} or not _DIGEST.fullmatch(info["target"])
                or type(info["size"]) is not int or not 0 < info["size"] <= _MAX_SIZE):
            raise ValueError("unexpected checkpoint")
        if info["target"] != target:
            self._remove_partial()
            return 0, 0
        received = regular(self.part, info["size"]).st_size if self.part.exists() else 0
        return received, info["size"]

    def _publish(self, edition, release):
        if digest(self.part) != edition.target:
            self._remove_partial()
            raise ValueError("wrong package")
        inspect_bundle(self.part, edition.version)
        # Never replace a known release. In particular, a failed network fetch cannot
        # overwrite the live or rollback archive. Publish the archive last.
        for suffix, payload in ((".sig", release.signature), (".json", release.manifest)):
            dest = self.repo / (edition.target + suffix)
            if dest.exists():
                regular(dest, 16384)
                if dest.read_bytes() != payload:
                    raise ValueError("changed manifest")
            else:
                atomic(dest, payload)
        if release.artifact.exists() or release.artifact.is_symlink():
            raise ValueError("existing release")
        self.part.rename(release.artifact)
        sync_dir(self.repo)
        self._remove_partial()
        read_release(self.repo, edition.target, self.key, self.arch)
        self.cache.record(edition.target, release)

    def obtain(self, release, *, available, burst=8 * 1024**2):
        """Make a bounded amount of progress, yielding to a new viewer between reads."""
        target = release.artifact.stem
        if release.artifact != self.repo / (target + ".zip") or not _DIGEST.fullmatch(target):
            raise ValueError("unknown edition")
        if release.artifact.exists():
            _, installed = read_release(self.repo, target, self.key, self.arch)
            if installed != release:
                raise ValueError("package changed")
            return
        edition, current = self.cached(required=target)
        if current != release:
            raise ValueError("offer changed")
        self.cache.reserve(target, available)
        start, total = self._resume(target)
        if total and total == start:
            return self._publish(edition, release)
        received = start
        client = self._connect()
        try:
            response, size = self._request(client, target + ".zip", start)
            if total and size + start != total:
                raise ValueError("changed size")
            total = size + start
            if total > _MAX_SIZE:
                raise ValueError("size")
            if (start and response.getheader("Content-Range") != f"bytes {start}-{total-1}/{total}"
                    or not start and response.getheader("Content-Range") is not None):
                raise ValueError("unexpected range")
            free = shutil.disk_usage(self.root).free
            if size + self.reserve > free:
                raise Deferred("space", seconds=300, received=received, total=total,
                               shortfall=size + self.reserve - free)
            if not start:
                atomic(self.marker, json.dumps(dict(target=target, size=total)).encode())
            if self.part.resolve() != self.part or self.part.is_symlink():
                raise ValueError("unsafe path")
            if self.part.exists():
                regular(self.part, start)
            with self.part.open("ab") as out:
                if os.fstat(out.fileno()).st_size != start or os.fstat(out.fileno()).st_nlink != 1:
                    raise ValueError("partial changed")
                allowed = min(total, start + burst)
                deadline = time.monotonic() + 8
                try:
                    poll_at = 0
                    while received < allowed:
                        now = time.monotonic()
                        if now >= deadline:
                            break
                        if now >= poll_at:
                            if not available():
                                break
                            poll_at = now + .5
                        block = response.read(min(131072, allowed - received))
                        if not block:
                            raise Deferred("network", seconds=90, received=received, total=total)
                        out.write(block)
                        received += len(block)
                finally:
                    out.flush()
                    os.fsync(out.fileno())
        except (OSError, http.client.HTTPException):
            raise Deferred("network", seconds=90, received=received, total=total) from None
        finally:
            client.close()
        if received != total:
            raise Deferred("fetch", received=received, total=total)
        self._publish(edition, release)
