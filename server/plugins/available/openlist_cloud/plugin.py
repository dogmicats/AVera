"""Optional OpenList 4.x REST client. No account or work is installed by default.

API references https://fox.oplist.org/364155732e0, /364155748e0 and /538914410e0.
The server must supply an explicit per-task receipt. A successful HTTP response
alone does not prove acceptance, completion or arrival in a library.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import ssl
import threading
import time
from urllib.parse import urlencode, urlsplit

from cryptography.fernet import Fernet

DRIVERS = ("115 Open", "115 Cloud", "PikPak", "Thunder")
MAX_RESPONSE = 4 * 1024 * 1024
MAX_FOLDERS = 4096
INSTRUCTIONS = (
    "请在 OpenList 创建专用普通用户，根目录限定到单个云盘下的专属文件夹，"
    "只开启写入与添加离线下载任务。确认该盘启用了离线下载，任务重试次数为 0。"
    "这里填 OpenList 的 HTTPS 地址和该用户，不填网盘密码。只保留加密登录会话。"
)


class Stop(Exception):
    """Fixed categories only. Server error descriptions can contain links."""


def _endpoint(raw):
    try:
        if re.search(r"[\x00-\x20\x7f\\?#@%]", raw):
            raise Stop("endpoint")
        url = urlsplit(raw)
        host = (url.hostname or "").encode("idna").decode("ascii").lower()
        if (url.scheme != "https" or not host or url.path not in ("", "/")
                or not 1 <= (url.port if url.port is not None else 443) <= 65535):
            raise Stop("endpoint")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]", host) or ".." in host:
                raise Stop("endpoint")
        else:
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_multicast or ip.is_link_local or ip.is_unspecified:
                raise Stop("endpoint")
            host = f"[{ip}]" if ip.version == 6 else str(ip)
        return "https://" + host + (f":{url.port}" if url.port and url.port != 443 else "")
    except (ValueError, UnicodeError):
        raise Stop("endpoint") from None


def _safe_name(name):
    return (isinstance(name, str) and name == name.strip() and name not in (".", "..")
            and 0 < len(name) <= 128 and name.isprintable() and not any(ch in name for ch in "/\\%?#"))


def _base_path(s):
    return (isinstance(s, str) and s.startswith("/") and s != "/" and len(s) <= 1024
            and all(_safe_name(part) for part in s.strip("/").split("/")))


def _digest(*args):
    return hashlib.sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()


class Client:
    def __init__(self, config):
        self.origin = _endpoint(config["endpoint"])
        self.token = config.get("session", "")
        self.driver = config["driver"]
        if self.driver not in DRIVERS:
            raise Stop("driver")

    def request(self, route, body=None, *, public=False):
        # One request, no redirects, retries, proxy discovery or credential logging.
        url = urlsplit(self.origin)
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if not public:
            if not self.token:
                raise Stop("auth")
            headers["Authorization"] = self.token
        conn = http.client.HTTPSConnection(url.hostname, url.port or 443, timeout=12, context=ssl.create_default_context())
        try:
            payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
            conn.request("POST" if payload is not None else "GET", "/api/" + route, body=payload, headers=headers)
            reply = conn.getresponse()
            if reply.status in (401, 403):
                raise Stop("auth")
            if reply.status == 404:
                raise Stop("not_found")
            if reply.status != 200:
                raise Stop("offline")
            data = reply.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise Stop("unsupported")
            parsed = json.loads(data)
            if not isinstance(parsed, dict):
                raise Stop("unsupported")
            if parsed.get("code") in (401, 403):
                raise Stop("auth")
            if parsed.get("code") == 404:
                raise Stop("not_found")
            if parsed.get("code") != 200:
                raise Stop("unsupported")
            return parsed.get("data")
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            raise Stop("offline") from None
        finally:
            conn.close()

    def login(self, username, password, otp):
        if not username or username.lower() in ("guest", "admin") or not password:
            raise Stop("permission")
        if otp and not re.fullmatch("[0-9]{6,8}", otp):
            raise Stop("auth")
        settings = self.request("public/settings", public=True)
        version = settings.get("version") if isinstance(settings, dict) else None
        # Official binaries append commit, frontend and build metadata.
        version = version.partition(" ")[0] if isinstance(version, str) else ""
        if not re.fullmatch(r"v?4\.\d+\.\d+", version):
            raise Stop("unsupported")
        version = tuple(map(int, version.lstrip("v").split(".")))
        if version < (4, 2, 10):
            raise Stop("unsupported")
        result = self.request("auth/login", dict(username=username, password=password, otp_code=otp), public=True)
        token = result.get("token") if isinstance(result, dict) else None
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_.=-]{16,8192}", token):
            raise Stop("auth")
        self.token = token

    def identity(self):
        who = self.request("me")
        if (not isinstance(who, dict) or type(who.get("id")) is not int or who["id"] < 1
                or type(who.get("role")) is not int or who["role"] != 0 or who.get("disabled")
                or not isinstance(who.get("username"), str) or not who["username"]
                or who.get("permission") != 12 or not _base_path(who.get("base_path"))):
            raise Stop("permission")
        owner = who["username"]
        ref = _digest(self.origin, self.driver, who["id"], owner, who["base_path"])
        return ref, owner

    def check_tool(self):
        tools = self.request("public/offline_download_tools", public=True)
        if not isinstance(tools, list) or self.driver not in tools:
            raise Stop("driver")

    def directory(self, remote, *, enumerate_children=False):
        if remote != "/" and not _base_path(remote):
            raise Stop("permission")
        reply = self.request("fs/list", dict(path=remote, refresh=False, page=1,
                                            per_page=2000 if enumerate_children else 1))
        if (not isinstance(reply, dict) or reply.get("provider") != self.driver
                or reply.get("write") is False):
            raise Stop("driver")
        if not enumerate_children:
            return []
        content = reply.get("content")
        if content is None and reply.get("total") == 0:
            return []
        if (not isinstance(content, list) or len(content) > 2000 or
                reply.get("total", len(content)) != len(content)):
            raise Stop("unsupported")
        return [row["name"] for row in content if isinstance(row, dict) and row.get("is_dir") is True
                and _safe_name(row.get("name"))]

    def query(self, tid, owner):
        if not isinstance(tid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", tid):
            raise Stop("unsupported")
        row = self.request("task/offline_download/info?" + urlencode({"tid": tid}), {})
        return _receipt(row, owner, expected=tid)

    def undone(self):
        rows = self.request("task/offline_download/undone")
        if not isinstance(rows, list) or len(rows) > 500:
            raise Stop("unsupported")
        return rows

    def cancel(self, tid):
        if not isinstance(tid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", tid):
            raise Stop("unsupported")
        return self.request("task/offline_download/cancel?" + urlencode({"tid": tid}), {})

    def info(self, tid):
        return self.request("task/offline_download/info?" + urlencode({"tid": tid}), {})


    def submit(self, remote, uri, owner):
        if not _base_path(remote) or not uri.lower().startswith(("magnet:?", "ed2k://|file|")):
            return {"state": "failed"}
        # Verify the current storage before this one irreversible call. Never
        # transfer between tools or rely on a returned filename for identity.
        self.check_tool()
        self.directory(remote)
        try:
            result = self.request("fs/add_offline_download", dict(
                urls=[uri], path=remote, tool=self.driver, delete_policy="delete_never",
            ))
            tasks = result.get("tasks") if isinstance(result, dict) else None
            if isinstance(tasks, list) and len(tasks) == 1:
                return _receipt(tasks[0], owner)
        except Exception:
            pass
        return {"state": "needs_review"}

def _queue_sample(rows, owner, ref, now):
    from server.downloads import queue as q
    occupied, waiting = [], []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("state")) is not int or row["state"] not in (0, 1, 3, 5, 6, 8):
            raise ValueError
        tid = q.remote_identifier(row.get("id"))
        if tid in seen or not isinstance(row.get("creator"), str) or type(row.get("creator_role")) is not int:
            raise ValueError
        seen.add(tid)
        owned = row["creator"] == owner and row["creator_role"] == 0
        unit = dict(unit_id=tid, owned=owned)
        if owned:
            unit.update(account_ref=ref, remote_id=tid)
        if row["state"] in (0, 5, 8):
            unit["ready"] = True
            waiting.append(unit)
        else:
            occupied.append(unit)
    revision = _digest(sorted(x["unit_id"] for x in occupied), sorted(x["unit_id"] for x in waiting))
    snapshot = dict(scope="openlist-offline", stage="intermediate", account_ref=ref, complete=True,
                    paginated=False, includes_external=True, shared=True, runtime=True, observed_at=now,
                    capacity=max(5, len(occupied)), occupied=occupied, waiting=waiting, flow_revision=revision)
    lane = dict(account_ref=ref, observed_at=now, complete_for_owner=True,
                running=[x["unit_id"] for x in occupied if x["owned"]],
                pending=[x["unit_id"] for x in waiting if x["owned"]])
    return snapshot, lane


def _receipt(row, owner, expected=None):
    if not isinstance(row, dict) or row.get("creator") != owner or row.get("creator_role") != 0:
        return {"state": "needs_review"}
    tid = row.get("id")
    if (not isinstance(tid, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,120}", tid)
            or (expected is not None and tid != expected)):
        return {"state": "needs_review"}
    # An OpenList task may have its own retries. Only pending, running and
    # unambiguous success are safe to interpret automatically.
    state = row.get("state")
    if type(state) is int and state == 3:
        return {"state": "cancelling", "remote_id": tid, "scope": "intermediate"}
    if type(state) is int and state == 4:
        return {"state": "failed", "remote_id": tid, "issue": "remote_cancelled"}
    if type(state) is int and state == 7 and (row.get("error") or row.get("status")):
        detail = " ".join(str(row.get(k) or "") for k in ("error", "status")).lower()
        issue = ("remote_deleted" if "deleted" in detail or "已删除" in detail else
                 "remote_timeout" if any(s in detail for s in ("超时", "timeout", "timed out")) else
                 "remote_failed")
        return {"state": "failed", "remote_id": tid, "issue": issue}
    if type(state) is not int or state not in (0, 1, 2):
        return {"state": "needs_review", "remote_id": tid}
    result = dict(remote_id=tid, state=("submitted", "running", "downloaded")[state])
    pct = row.get("progress")
    if type(pct) in (float, int) and 0 <= pct <= 100 and math.isfinite(pct):
        result["progress"] = pct
    return result


class Sessions:
    """Single encrypted profile per local account, outside plugin config and SQL exports."""
    def __init__(self, root):
        self.root = Path(root) / ".openlist-cloud"

    @staticmethod
    def _read(path, limit):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
            raise Stop("unsupported")
        return path.read_bytes()

    def _key(self, create=False):
        key = self.root / "session.key"
        if create:
            self.root.mkdir(mode=0o700, exist_ok=True)
            if self.root.is_symlink():
                raise Stop("unsupported")
            if not key.exists():
                fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(Fernet.generate_key())
        return Fernet(self._read(key, 128))

    def read(self, uid):
        path = self.root / f"{uid}.session"
        if self.root.is_symlink() or path.is_symlink():
            raise Stop("unsupported")
        if not path.exists():
            return None
        info = json.loads(self._key().decrypt(self._read(path, 8 * 1024 * 1024)))
        if info.get("owner") != uid:
            raise Stop("account_mismatch")
        return info

    def write(self, uid, info):
        contents = self._key(create=True).encrypt(json.dumps(info, ensure_ascii=False).encode())
        if len(contents) > 8 * 1024 * 1024:
            raise Stop("unsupported")
        # One bounded file per user. Atomic replacement never exposes a partial session.
        tmp = self.root / f"{uid}.new"
        if tmp.is_symlink():
            raise Stop("unsupported")
        if tmp.exists():
            tmp.unlink()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(contents)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.root / f"{uid}.session")
        finally:
            tmp.unlink(missing_ok=True)


class Adapter:
    def __init__(self, root):
        self.sessions = Sessions(root)
        self.lock = threading.RLock()

    def __call__(self, op, payload):
        try:
            # Queries open a fresh client from an atomically replaced profile.
            # Never queue all users' reads, submissions and logins behind a slow
            # read of one task. Profile updates remain serialized below.
            if op == "query":
                return self._run(op, payload)
            with self.lock:
                return self._run(op, payload)
        except Stop as error:
            code = str(error)
        except Exception:
            code = "unsupported"
        if op == "submit":
            # Only pre-flight failures can arrive here. A request with uncertain
            # acceptance always returns needs_review directly from submit().
            if code in ("auth", "permission", "account_mismatch"):
                return dict(state="waiting_login")
            return dict(state="failed")
        return dict(state="waiting_login" if op == "connect" or code == "auth" else "unavailable", code=code)

    def _run(self, op, payload):
        uid = payload.get("user_id")
        if type(uid) is not int or uid < 1:
            raise Stop("permission")
        profile = self.sessions.read(uid)
        current = payload.get("account_ref")
        if op == "connect":
            client = Client(payload)
            client.login(payload["username"], payload["password"], payload["otp"])
        else:
            if not profile:
                raise Stop("auth")
            client = Client(profile)
        ref, owner = client.identity()
        if (profile and ref != profile["ref"]) or (current and ref != current):
            raise Stop("account_mismatch")
        if op == "connect" and owner != payload["username"]:
            raise Stop("account_mismatch")
        answer = dict(state="ready", account_ref=ref, account_label="OpenList · " + client.driver)
        if op in ("connect", "status"):
            client.check_tool()
            client.directory("/")
            if op == "connect":
                self.sessions.write(uid, dict(
                    owner=uid, ref=ref, endpoint=client.origin, driver=client.driver, session=client.token,
                    folders=profile["folders"] if profile else {},
                ))
            return answer
        if not current:
            raise Stop("permission")
        folders = profile["folders"]
        if op == "folders":
            parent = payload.get("parent_id")
            directory = "/" if parent == "0" else folders.get(parent)
            if not directory:
                raise Stop("permission")
            answer["items"] = []
            for child in client.directory(directory, enumerate_children=True):
                remote = directory.rstrip("/") + "/" + child
                if not _base_path(remote):
                    continue
                key = _digest(ref, remote)
                folders[key] = remote
                answer["items"].append(dict(id=key, name=child))
            if len(folders) > MAX_FOLDERS:
                raise Stop("unsupported")
            self.sessions.write(uid, profile)
            return answer
        if op == "query":
            result = client.query(payload.get("remote_id"), owner)
            now = int(time.time())
            result.update(observed_at=now, request_id=payload.get("request_id"), account_ref=ref)
            if result.get("state") == "failed" and result.get("issue") == "remote_cancelled":
                result.update(confirmed=True, scope="intermediate")
            if result.get("state") in ("submitted", "running"):
                result.update(phase=result["state"], can_cancel=True, cancel_scope="intermediate")
            try:
                result["queue_snapshot"], result["lane"] = _queue_sample(client.undone(), owner, ref, now)
            except Exception:
                # Queue evidence is optional; preserve the verified task receipt.
                pass
            return result
        if op == "cancel":
            from server.downloads import queue as q
            tid = q.remote_identifier(payload.get("remote_id"))
            request_id = q.identifier(payload.get("request_id"))
            if payload.get("scope") != "intermediate" or payload.get("delete_files") is not False:
                raise Stop("permission")
            before = client.query(tid, owner)
            if before.get("remote_id") != tid or before.get("state") not in ("submitted", "running"):
                return dict(state="unavailable")
            client.cancel(tid)
            result = dict(request_id=request_id, account_ref=ref, remote_id=tid)
            try:
                row = client.info(tid)
            except Stop as error:
                if str(error) != "not_found":
                    raise
                return dict(result, state="cancelled", confirmed=True, scope="intermediate")
            if (not isinstance(row, dict) or row.get("id") != tid or row.get("creator") != owner
                    or type(row.get("creator_role")) is not int or row["creator_role"] != 0
                    or type(row.get("state")) is not int):
                return dict(result, state="unavailable")
            if row["state"] == 4:
                return dict(result, state="cancelled", confirmed=True, scope="intermediate")
            if row["state"] == 3:
                return dict(result, state="cancelling", scope="intermediate")
            if row["state"] == 2:
                return dict(result, state="downloaded", progress=100)
            return dict(result, state="unavailable")
        if op == "submit":
            remote = folders.get(payload.get("destination"))
            if not remote:
                return dict(state="failed")
            return client.submit(remote, payload["uri"], owner)
        raise Stop("unsupported")


def setup(api):
    api.register_download_provider(api.plugin_id, Adapter(api.db.db_dir), authorization="account",
                                   drivers=DRIVERS, instructions=INSTRUCTIONS, supports_cancel=True,
                                   cancel_scope="intermediate", queue_scope="openlist-offline",
                                   queue_stage="intermediate", rotation=True)
