"""Interactive, per-user download service bindings. Never return provider payloads."""
from __future__ import annotations

import base64
from collections import Counter
import hashlib
import json
import io
import secrets
import threading
import time
import weakref

from PIL import Image

from server.db.connection import utc_now_iso
from server.downloads import queue as q

BOUND = ("ready", "waiting_quota", "waiting_space")
LIMITS = ("quota_total", "quota_left", "free_bytes")
DEFAULT_DIRECTORY = "default"
PROTOCOLS = ("magnet", "ed2k")


CONNECTION_HINT = {
    "endpoint": "请填写服务的 HTTPS 地址，去掉登录信息、参数与页面路径。",
    "auth": "未能登录。请核对普通账号、密码和本次验证码。",
    "permission": "请使用单独的普通账号，限定在对应云盘目录，只授予写入和离线下载权限。",
    "driver": "该目录没有启用所选云盘的离线下载，请在服务中检查挂载和离线下载工具。",
    "account_mismatch": "原任务仍属于先前的账号和目录。请使用原连接，不能用新账号接管。",
    "unsupported": "服务未返回可识别的连接信息，请检查版本和授权。",
    "offline": "服务暂不可达。请检查地址、证书和网络。原账号未改动。",
}


class Unavailable(Exception):
    """A provider could not give a verifiable reply."""


def call(entry, op, uid, *, request_id=None, **fields):
    try:
        result = entry["handler"](op, {"user_id": uid, "request_id": request_id or secrets.token_hex(16), **fields})
    except Exception:
        # A message, traceback or object returned by plugin code can contain secrets.
        raise Unavailable from None
    if not isinstance(result, dict) or not isinstance(result.get("state"), str):
        raise Unavailable
    return result


class ReceiptCalls:
    """Bound read latency without holding a user's binding lock during network waits.

    Python cannot kill a blocked plugin. Keep its slot and identity until it returns,
    discard late answers and refuse duplicate requests. Submissions never use this path.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._inflight = set()

    def invoke(self, entry, op, task, timeout, **extra):
        if op not in ("query", "cancel"):
            raise ValueError
        uid = task["user_id"]
        key = (uid, task["provider"], task["task_id"])
        with self._lock:
            if (key in self._inflight or len(self._inflight) >= 16
                    or sum(k[:2] == key[:2] for k in self._inflight) >= 4):
                raise Unavailable
            self._inflight.add(key)
        done, answer = threading.Event(), {}
        payload = {k: task[k] for k in ("request_id", "task_id", "account_ref", "remote_id",
                                        "resource_id", "canonical_key")}

        def run():
            try:
                answer.update(call(entry, op, uid, **payload, **extra))
            except Unavailable:
                pass
            finally:
                with self._lock:
                    self._inflight.discard(key)
                done.set()

        try:
            threading.Thread(target=run, daemon=True, name="avera-receipt-" + op).start()
        except RuntimeError:
            with self._lock:
                self._inflight.discard(key)
            raise Unavailable from None
        if not done.wait(timeout) or not answer:
            raise Unavailable
        return answer


def counter(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def png_url(value):
    prefix = "data:image/png;base64,"
    if not isinstance(value, str) or not value.startswith(prefix) or len(value) > 512 * 1024:
        raise Unavailable
    try:
        raw = base64.b64decode(value[len(prefix):], validate=True)
        with Image.open(io.BytesIO(raw), formats=("PNG",)) as img:
            if max(img.size) > 1200 or min(img.size) < 16 or getattr(img, "is_animated", False):
                raise Unavailable
            # Strip embedded data, profiles, ancillary chunks and anything appended.
            clean = img.convert("RGBA")
            clean.info.clear()
            dest = io.BytesIO()
            clean.save(dest, format="PNG")
            if dest.tell() > 384 * 1024:
                raise Unavailable
        return prefix + base64.b64encode(dest.getvalue()).decode("ascii")
    except Exception:
        raise Unavailable from None


def account(conn, uid, provider):
    row = conn.execute("SELECT * FROM download_accounts WHERE user_id=? AND provider=?", (uid, provider)).fetchone()
    return dict(row) if row else {}


def destination(conn, uid, provider, ref, key):
    row = conn.execute(
        "SELECT folder_id FROM download_destinations WHERE user_id=? AND provider=? AND account_ref=? "
        "AND destination_key=?", (uid, provider, ref, key),
    ).fetchone()
    return row[0] if row else ""


def task_destination(c, task, ref):
    uid, pid = task["user_id"], task["provider"]
    key = q.storage_key(c, task)
    if not key.startswith("!"):
        return destination(c, uid, pid, ref, key)
    folder = task["folder_id"]
    if folder and ref and ref == task["account_ref"] and key == q.once_key(uid, pid, ref, folder):
        return folder
    return ""


def _opaque(value, maximum=256):
    if (not isinstance(value, str) or not 0 < len(value) <= maximum or not value.isprintable()
            or value != value.strip()):
        raise Unavailable
    return value


def _folder(value):
    try:
        return q.identifier(value)
    except ValueError:
        raise Unavailable from None


def _clock():
    return time.monotonic()


class InteractiveServices:
    """Only direct AVera sessions can create a login or pick a returned folder."""

    def __init__(self, db, plugins, *, upgrades=None):
        self.upgrades = upgrades
        self.db, self.plugins = db, plugins
        self._guards = weakref.WeakValueDictionary()
        self._guard_lock = threading.Lock()
        self._session_lock = threading.Lock()
        self._sessions = {}

    def guard(self, uid, provider):
        # A hash stripe can put unrelated accounts behind the same slow submit.
        # Hold the guard for exactly as long as a caller owns it or is waiting.
        with self._guard_lock:
            current = self._guards.get((uid, provider))
            if current is None:
                current = self._guards[uid, provider] = threading.RLock()
            return current

    def _entry(self, uid, provider):
        entry = self.plugins.download_providers().get(provider)
        with self.db.user_db() as c:
            q.check_user(c, uid)
            if not q.matches(c, uid, provider, entry):
                raise Unavailable
            if self.upgrades and self.upgrades.center.dispatch.upgrades_only:
                if not self._destinations(c, uid, provider):
                    raise Unavailable
            if entry.get("authorization") == "account":
                from server.downloads.upgrades import _admin
                _admin(c, uid)
            bound = account(c, uid, provider)
        return entry, bound

    def _unchanged(self, provider, entry):
        current = self.plugins.download_providers().get(provider)
        if not current or entry["handler"] is not current["handler"]:
            raise Unavailable

    def _destinations(self, c, uid, provider):
        return {**self.upgrades.destinations(c, uid, provider),
                **self.upgrades.center.selections.destinations(c, uid, provider)}

    def describe(self, c, uid, provider, entry, *, private=False):
        bound = account(c, uid, provider)
        scoped = self.upgrades and self.upgrades.center.dispatch.upgrades_only
        targets = self._destinations(c, uid, provider) if scoped else {}
        enabled = q.matches(c, uid, provider, entry) and (not scoped or bool(targets))
        label = q.safe_text(entry.get("name"), 48) if enabled else ""
        out = {"id": provider, "name": label or provider, "destinations": [],
               "state": bound.get("state", "waiting_login") if enabled else "unavailable"}
        if enabled:
            out["authorization"] = entry.get("authorization", "qr")
            if "protocols" in entry:
                out["protocols"] = list(entry["protocols"])
            out["connection_checked"] = bool(bound)
            out["place_rules"] = True
            if private and c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] == "admin":
                out["inbox_mapping"] = True
                if entry.get("authorization") == "account" and not scoped:
                    out["account_setup"] = dict(revision=entry["revision"], drivers=entry["drivers"],
                                                instructions=entry["instructions"])
        if not private:
            return out
        if bound:
            out.update({k: bound[k] for k in LIMITS if bound[k] is not None})
            out["account_label"] = bound["account_label"]
        names = dict(c.execute("SELECT destination_key,name FROM download_destinations WHERE user_id=? "
                               "AND provider=? AND account_ref=?", (uid, provider, bound.get("account_ref", ""))))
        labels = {DEFAULT_DIRECTORY: "默认保存目录"}
        for key, label in c.execute(
            "SELECT destination_key,destination_label FROM download_tasks WHERE user_id=? AND provider=? "
            "AND state NOT IN ('completed','cancelled') ORDER BY id", (uid, provider),
        ):
            # The label is optional. It can never select or rename a remote folder.
            labels.setdefault(key, label or key)
        if scoped:
            labels = targets
            names = {k: v for k, v in names.items() if k in targets}
        descriptions = {}
        if scoped:
            from server.downloads.order_routes import choices
            manual = self.upgrades.center.selections.destinations(c, uid, provider)
            editions = {}
            for row in self.upgrades._for_user(c, uid):
                for route in choices(json.loads(row["routes_json"])):
                    if route["provider"] == provider and self.upgrades._matches(route):
                        editions.setdefault(route["destination_key"], set()).add(row["target_mark"])
            for key in manual.keys() | editions.keys():
                if key in manual and key in editions:
                    labels[key] = "手动选片与洗版共用目录"
                    descriptions[key] = "本人逐条确认和已授权的版本更新共用。"
                elif key in manual:
                    labels[key] = "手动选片的默认目录"
                    descriptions[key] = "从订阅池逐条确认时使用，可以包含任意版本。"
                elif manual or len(editions) > 1 or labels.get(key) in ("破解", "洗版"):
                    labels[key] = " / ".join(sorted(editions[key])) + " 洗版保存目录"
                    descriptions[key] = "已有原片，由已授权的版本来源补入目标版本。"
        else:
            descriptions[DEFAULT_DIRECTORY] = "没有单独指定或匹配规则时使用。"
        extra = dict(c.execute(
            "SELECT destination_key,label FROM download_places WHERE user_id=? AND provider=? AND account_ref=?",
            (uid, provider, bound.get("account_ref", "")),
        )) if enabled else {}
        if extra:
            labels.update(extra)
            names.update({k: v for k, v in c.execute(
                "SELECT destination_key,name FROM download_destinations WHERE user_id=? AND provider=? AND account_ref=?",
                (uid, provider, bound["account_ref"]),
            ) if k in extra})
        # A default change can make older confirmed orders eligible. Bind the
        # warning to that exact set and to the currently displayed destination.
        waiting = {}
        if enabled and bound.get("state") in BOUND:
            for task in c.execute(
                "SELECT t.*, COALESCE(i.folder_key,t.destination_key) AS slot FROM download_tasks t "
                "LEFT JOIN download_intents i ON t.task_id=i.task_id AND t.user_id=i.user_id "
                "WHERE t.user_id=? AND t.provider=? AND t.migration_hold=0 AND t.folder_id='' "
                "AND t.remote_id='' AND t.request_id='' AND t.state IN ('waiting_login','waiting_destination',"
                "'waiting_quota','waiting_space','queued') AND t.account_ref IN ('',?) ORDER BY t.id",
                (uid, provider, bound["account_ref"]),
            ):
                if scoped and not self.upgrades.center.dispatch._can_send(task, c):
                    continue
                waiting.setdefault(task["slot"], []).append((task["task_id"], task["paused"]))
        repeats = Counter(labels.values())
        for key in sorted(labels.keys() | names.keys(), key=lambda k: (k != DEFAULT_DIRECTORY, k)):
            label = labels.get(key, key)
            if repeats[label] > 1:
                label = f"{label} ({key})"
            impact = {}
            if enabled and bound.get("state") in BOUND and key not in extra:
                orders = waiting.get(key, [])
                before = destination(c, uid, provider, bound["account_ref"], key)
                data = (uid, provider, key, entry.get("revision"), bound["account_ref"], before, orders)
                impact = {"waiting_count": len(orders),
                          "waiting_revision": hashlib.sha256(json.dumps(data).encode()).hexdigest()[:32]}
            out["destinations"].append({"key": key, "label": label, "name": names.get(key, ""), **impact,
                                        **({"description": descriptions[key]} if key in descriptions else {}),
                                        **({"custom": True} if key in extra else {})})
        return out

    def _session(self, uid, provider, session, entry):
        if not session:
            raise PermissionError
        key = uid, provider, hashlib.sha256(session.encode()).digest()
        with self._session_lock:
            now = _clock()
            for old in list(self._sessions):
                if self._sessions[old]["until"] < now:
                    self._sessions.pop(old)
            if key not in self._sessions or self._sessions[key]["handler"] is not entry["handler"]:
                if len(self._sessions) >= 256:
                    self._sessions.pop(next(iter(self._sessions)))
                self._sessions[key] = {"handler": entry["handler"], "folders": {}, "until": now + 300}
            return self._sessions[key]

    def _remember(self, uid, provider, entry, result, *, interactive):
        state = result["state"]
        if state not in (*BOUND, "waiting_login") or result.get("code") == "account_mismatch":
            raise Unavailable
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            if not q.matches(c, uid, provider, entry):
                raise Unavailable
            prev = account(c, uid, provider)
            ref = prev.get("account_ref")
            if prev and (prev["plugin_id"] != entry["plugin_id"] or
                         result.get("account_ref", ref) != ref):
                raise Unavailable
            if state in BOUND:
                ref = _opaque(result.get("account_ref"))
            if not prev:
                if not interactive or not ref:
                    return self.describe(c, uid, provider, entry, private=True)
                c.execute(
                    "INSERT INTO download_accounts(user_id,provider,account_ref,plugin_id,updated_at) VALUES(?,?,?,?,?)",
                    (uid, provider, ref, entry["plugin_id"], utc_now_iso()),
                )
            safe = q.safe_text(result.get("account_label"), 48) or prev.get("account_label", "")
            if safe == ref or "@" in safe or any(i.isdecimal() and len(i) > 6 for i in safe.split()):
                safe = ""
            c.execute(
                "UPDATE download_accounts SET state=?,account_label=?,quota_total=?,quota_left=?,free_bytes=?,"
                "updated_at=? WHERE user_id=? AND provider=?",
                (state, safe, *(counter(result.get(k)) for k in LIMITS), utc_now_iso(), uid, provider),
            )
            q.ready_after_change(c, uid, provider, restricted=bool(self.upgrades and self.upgrades.center.dispatch.upgrades_only))
            return self.describe(c, uid, provider, entry, private=True)

    def connect(self, uid, provider, data):
        from server.downloads.upgrades import _operator
        _operator()
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            if (entry.get("authorization") != "account" or entry.get("revision") != data.revision
                    or data.driver not in entry["drivers"]):
                raise PermissionError
            result = call(entry, "connect", uid, account_ref=bound.get("account_ref", ""),
                          endpoint=data.endpoint.strip(), username=data.username.strip(), driver=data.driver,
                          password=data.password.get_secret_value(), otp=data.otp.get_secret_value())
            self._unchanged(provider, entry)
            if result["state"] not in BOUND:
                reason = CONNECTION_HINT.get(result.get("code"), CONNECTION_HINT["unsupported"])
                return dict(connected=False, reason=reason)
            account_info = self._remember(uid, provider, entry, result, interactive=True)
            return dict(connected=True, provider=account_info)

    def status(self, uid, provider, *, interactive=True):
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            if not interactive and not bound:
                raise Unavailable
            result = call(entry, "status", uid, **({"account_ref": bound["account_ref"]} if bound else {}))
            self._unchanged(provider, entry)
            return dict(self._remember(uid, provider, entry, result, interactive=interactive), connection_checked=True)

    def login(self, uid, provider, session, login_id=None):
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            if entry.get("authorization", "qr") != "qr":
                raise PermissionError
            active = self._session(uid, provider, session, entry)
            if login_id is None:
                active.pop("login", None)
                result = call(entry, "login_start", uid)
                self._unchanged(provider, entry)
                if result["state"] != "waiting_login":
                    raise Unavailable
                handle = _opaque(result.get("login_id"))
                ttl = counter(result.get("expires_in"))
                if not ttl:
                    raise Unavailable
                qr = png_url(result.get("qr_data_url"))
                ttl = min(ttl, 300)
                key = secrets.token_hex(20)
                active.update(login=(key, handle, _clock() + ttl), until=_clock() + ttl)
                return dict(state="waiting_login", login_id=key, qr_data_url=qr, expires_in=ttl)
            pending = active.get("login")
            if not pending or pending[2] <= _clock() or pending[0] != login_id:
                return dict(state="waiting_login", code="expired")
            result = call(entry, "login_poll", uid, login_id=pending[1])
            self._unchanged(provider, entry)
            state, code = result["state"], result.get("code")
            if code in ("expired", "account_mismatch") or state != "waiting_login":
                active.pop("login", None)
            if code in ("expired", "account_mismatch"):
                return dict(state="waiting_login", code=code)
            if state == "waiting_login":
                return dict(state="waiting_login")
            if state != "ready":
                raise Unavailable
            if bound and result.get("account_ref") != bound["account_ref"]:
                return dict(state="waiting_login", code="account_mismatch")
            self._remember(uid, provider, entry, result, interactive=True)
            active["folders"].clear()
            return dict(state=state)

    def _folder_page(self, uid, provider, entry, ref, parent, seen):
        """Read the current writable children without changing what the user has seen."""
        if parent != "0" and seen.get(parent, (None,))[0] != ref:
            raise ValueError("请重新打开目录列表。")
        reply = call(entry, "folders", uid, parent_id=parent, account_ref=ref)
        self._unchanged(provider, entry)
        items = reply.get("items")
        if (reply["state"] != "ready" or reply.get("account_ref", ref) != ref
                or not isinstance(items, list) or len(items) > 2000):
            raise Unavailable
        fresh = {}
        for item in items:
            if not isinstance(item, dict):
                raise Unavailable
            key, name = _folder(item.get("id")), q.safe_text(item.get("name"), 128)
            if (not name or key in ("0", parent) or item.get("read_only") is True
                    or any(flag in item and item[flag] is not True for flag in ("writable", "can_write"))):
                continue
            if key in fresh and fresh[key] != name:
                raise Unavailable
            fresh[key] = name
        return fresh

    def folders(self, uid, provider, session, parent):
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            if bound.get("state") not in BOUND:
                raise Unavailable
            active = self._session(uid, provider, session, entry)
            ref = bound["account_ref"]
            seen = active["folders"]
            fresh = self._folder_page(uid, provider, entry, ref, parent, seen)
            if len(seen) + len(fresh) > 4096:
                seen.clear()
            for key, evidence in list(seen.items()):
                if evidence[2] == parent and key not in fresh:
                    del seen[key]
            seen.update({key: (ref, value, parent) for key, value in fresh.items()})
            return {"items": [{"id": k, "name": v} for k, v in fresh.items()]}

    def recheck_folder(self, uid, provider, session, folder_id):
        """Read the chosen parent again before confirming. No login, binding, settings or submission."""
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            seen = self._session(uid, provider, session, entry)["folders"]
            item = seen.get(folder_id)
            if (not item or bound.get("state") not in BOUND or item[0] != bound.get("account_ref")
                    or folder_id in ("0", "/")):
                raise Unavailable
            latest = self.folders(uid, provider, session, item[2])["items"]
            matching = [r["id"] for r in latest if r["name"] == item[1]]
            if matching != [folder_id] or seen.get(folder_id) != item:
                raise Unavailable
            return entry, item

    def one_folder(self, c, uid, provider, session, entry, folder_id):
        """Only folders the same user browsed with this live plugin and session."""
        bound = account(c, uid, provider)
        value = self._session(uid, provider, session, entry)["folders"].get(folder_id)
        if (not value or value[0] != bound.get("account_ref") or bound.get("state") not in BOUND
                or not q.matches(c, uid, provider, entry)):
            raise ValueError("文件夹或服务已变化，请重新选择。")
        self._unchanged(provider, entry)
        return q.once_key(uid, provider, value[0], folder_id), value[1]

    def bind_folder(self, uid, provider, session, key, folder_id, *, waiting_revision=None):
        with self.guard(uid, provider):
            entry, bound = self._entry(uid, provider)
            seen = self._session(uid, provider, session, entry)["folders"]
            folder = seen.get(folder_id)
            if not folder or not bound or folder[0] != bound["account_ref"] or bound["state"] not in BOUND:
                raise ValueError("目录已过期，请重新选择。")
            ref, name, parent = folder
            if self._folder_page(uid, provider, entry, ref, parent, seen).get(folder_id) != name:
                raise ValueError("目录已变化，请重新选择。")
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                q.check_user(c, uid)
                current = account(c, uid, provider)
                if current.get("account_ref") != ref or current.get("state") not in BOUND:
                    raise Unavailable
                offered = self.describe(c, uid, provider, entry, private=True)["destinations"]
                displayed = next((d for d in offered if d["key"] == key and not d.get("custom")), None)
                if not displayed or waiting_revision is not None and displayed.get("waiting_revision") != waiting_revision:
                    raise ValueError("没有对应的保存位置。")
                c.execute(
                    "INSERT INTO download_destinations(user_id,provider,account_ref,destination_key,folder_id,name)"
                    " VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,provider,account_ref,destination_key) DO UPDATE SET "
                    "folder_id=excluded.folder_id,name=excluded.name",
                    (uid, provider, ref, key, folder_id, name),
                )
                q.ready_after_change(c, uid, provider, key, restricted=bool(self.upgrades and self.upgrades.center.dispatch.upgrades_only))
                return self.describe(c, uid, provider, entry, private=True)
