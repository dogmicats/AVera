"""Optional owner-approved upgrades. The host never delegates proof of ownership."""
from __future__ import annotations

import contextvars
import json
import logging
import time
import secrets
from dataclasses import dataclass
from typing import Callable

from server.db.connection import utc_now_iso
from server.downloads import _actor, _assistant, _reviewing, batches, order_routes, queue as q
from server.ingest.inventory import inventory_scope, source_condition
from server.providers.base import MARK_ORDER, source_edition_marks

_refresh = contextvars.ContextVar("edition_refresh", default=None)
_verification = contextvars.ContextVar("edition_verification", default=None)


def confirmed(registration, payload):
    proof = _verification.get()
    return bool(proof and proof[0] is registration and proof[1] == q.digest(payload)
                and not _assistant.get() and not _reviewing.get())


@dataclass(frozen=True)
class Target:
    owner: int
    mark: str
    revision: str
    verify: Callable
    refresh: Callable | None
    batch_routes: bool = False


@dataclass(frozen=True)
class Edition:
    item_id: int
    present: bool
    online: bool


def key_for(owner, plugin_id, mark):
    if type(owner) is not int or owner < 1 or mark not in MARK_ORDER:
        raise ValueError("请选择有效的账号及片源版本。")
    return owner, q.identifier(plugin_id), mark


def _operator():
    if _actor.get() is not None or _assistant.get() or _refresh.get() is not None:
        raise PermissionError("版本更新授权仅供本人在服务端管理。")


def _admin(c, uid):
    q.check_user(c, uid)
    if c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] != "admin":
        raise PermissionError("请由原管理员核对版本授权。")


class Upgrades:
    def __init__(self, center):
        self.center = center
        self.db = center.db
        self.plugins = center.plugins

    @property
    def enabled(self):
        engine = self.center.dispatch
        return (engine.enabled or engine.upgrades_only) and not engine._stop.is_set()

    def _routes(self, routes, *, secondary=False):
        """Freeze exact protocol, service implementation and logical destination together."""
        if routes is None and not self.center.dispatch.upgrades_only:
            return "{}"
        if not isinstance(routes, dict) or not routes or routes.keys() - {"ed2k", "magnet"}:
            raise ValueError("请选择接收服务和对应的资源类型。")
        checked = {}
        for kind, src in routes.items():
            if not isinstance(src, dict):
                raise ValueError("接收规则不完整。")
            name = q.identifier(src.get("provider"))
            plugin = q.identifier(src.get("plugin_id"))
            folder = q.identifier(src.get("destination_key"))
            label = q.safe_text(src.get("label"), 36)
            entry = self.plugins._download_providers.get(name)
            if (not entry or entry["plugin_id"] != plugin or not entry.get("revision") or
                    not label or name in ("bridge", "pending")):
                raise ValueError("原接收服务未就绪，请核对接收服务和目录。")
            checked[kind] = dict(provider=name, plugin_id=plugin, revision=entry["revision"],
                                 destination_key=folder, label=label)
            if "backup" in src:
                if secondary or not self.center.dispatch.upgrades_only:
                    raise ValueError("仅支持一个明确授权的备用接收器。")
                fallback = json.loads(self._routes({kind: src["backup"]}, secondary=True))[kind]
                if fallback["provider"] == name or fallback["destination_key"] != folder:
                    raise ValueError("备用接收器需要独立服务及相同的用途。")
                checked[kind]["backup"] = fallback
        return json.dumps(checked, sort_keys=True)

    def _check_route(self, c, uid, grant, payload, *, existing=False, preview=False):
        row = c.execute("SELECT routes_json FROM download_upgrade_permissions WHERE user_id=? AND grant_id=?",
                        (uid, grant)).fetchone()
        routes = json.loads(row[0]) if row else {}
        if not routes and row and not self.center.dispatch.upgrades_only:
            return
        ident = q.resource_identity(payload.get("uri", ""))
        kind = "magnet" if ident.startswith("bt:") else "ed2k" if ident.startswith("ed:") else None
        route = routes.get(kind)
        if existing:
            route = order_routes.pinned_route(c, payload, grant, route)
        elif route and _refresh.get():
            route = batches.override(self.center, c, uid, grant, _refresh.get()[2]) or route
        if (not route or (not preview and route["provider"] != payload["provider"])
                or route["destination_key"] != payload["destination_key"]
                or not self._matches(route)):
            raise PermissionError("资源、目录或接收服务与授权不符。")
        return route

    def _matches(self, route):
        entry = self.plugins._download_providers.get(route["provider"])
        return bool(entry and entry["plugin_id"] == route["plugin_id"]
                    and entry.get("revision") == route["revision"])

    def _for_user(self, c, uid):
        if not self.center.dispatch.upgrades_only:
            return
        for row in c.execute("SELECT * FROM download_upgrade_permissions WHERE user_id=?", (uid,)):
            try:
                self._authorized(c, (uid, row["plugin_id"], row["target_mark"]), row["grant_id"])
            except PermissionError:
                continue
            if row["routes_json"] != "{}":
                yield row

    def providers(self, c, uid):
        return {r["provider"] for row in self._for_user(c, uid)
                for r in order_routes.choices(json.loads(row["routes_json"]))}

    def destinations(self, c, uid, provider):
        return {r["destination_key"]: r["label"] for row in self._for_user(c, uid)
                for r in order_routes.choices(json.loads(row["routes_json"]))
                if r["provider"] == provider and self._matches(r)}

    def routes(self, c, uid):
        from server.downloads.providers import account
        result = []
        for row in self._for_user(c, uid):
            mark = row["target_mark"]
            facts = dict(marks=[mark], source="plugin", decision="selected", purpose="upgrade")
            try:
                selected = batches.override(self.center, c, uid, row["grant_id"])
            except PermissionError:
                # A missing personal destination is not permission to show the default instead.
                continue
            for kind, route in json.loads(row["routes_json"]).items():
                route = selected or route
                pid = route["provider"]
                item = dict(protocol=kind, provider=pid, label=route["label"], target_mark=mark, name=pid,
                            folder="", state="unavailable", fallback="", exact=False)
                result.append(item)
                if not self._matches(route):
                    continue
                entry = self.plugins._download_providers[pid]
                if not q.matches(c, uid, pid, entry):
                    continue
                place = self.center.directories.choose(c, uid, pid, entry, facts, route["destination_key"],
                                                       override=route["destination_key"] if selected else "")
                prefs = self.center.directories.snapshot(c, uid, pid, entry)
                exact = not place["needs_review"]
                for rule in ([] if selected else prefs["rules"]):
                    if any(rule.get(key) and rule[key] != facts[key] for key in ("source","decision","purpose")):
                        continue
                    if set(rule["marks"]) <= {mark}:
                        break
                    exact = False
                item.update(name=place["service"], state=account(c, uid, pid).get("state","waiting_login"),
                            folder=place["folder"] if exact else "", exact=exact,
                            fallback=order_routes.backup_label(order_routes.backup_for(self.center, c, uid, route, facts))
                            if exact else "")
        return result

    def status(self, c, uid):
        if not self.center.dispatch.upgrades_only or c.execute(
                "SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (uid,),
        ).fetchone() is None:
            return [], None
        now = int(time.time())
        statuses, due = [], []
        for row in c.execute("SELECT * FROM download_upgrade_permissions WHERE user_id=? "
                             "AND routes_json!='{}' ORDER BY target_mark,plugin_id", (uid,)):
            try:
                self._authorized(c, (uid, row["plugin_id"], row["target_mark"]), row["grant_id"])
                authorized = True
            except PermissionError:
                authorized = False
            last = row["last_success"]
            delayed = (not authorized or not self.enabled or bool(row["refresh_error"])
                       or bool(last and not 0 <= now - last <= 360))
            statuses.append({"target_mark": row["target_mark"], "delayed": delayed})
            if authorized and self.enabled:
                due.append(max(0, min(300, row["next_refresh"] - now)))
        return statuses, min(due) if due else None

    def poll(self):
        """Claim due registrations in the host's existing loop. No plugin-owned timers."""
        if not self.center.dispatch.upgrades_only or not self.enabled:
            return
        now = int(time.time())
        with self.db.user_db() as c:
            rows = c.execute("SELECT user_id,plugin_id,target_mark,grant_id FROM download_upgrade_permissions "
                             "WHERE routes_json!='{}' AND next_refresh<=? ORDER BY next_refresh LIMIT 8", (now,)).fetchall()
        for owner, pid, mark, grant in rows:
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                if c.execute("UPDATE download_upgrade_permissions SET next_refresh=? WHERE grant_id=? "
                             "AND next_refresh<=?", (now + 300, grant, now)).rowcount != 1:
                    continue
            try:
                self.refresh(user_id=owner, plugin_id=pid, target_mark=mark, _claimed=grant)
            except Exception as exc:
                logging.getLogger(__name__).warning("Edition checks held (%s)", type(exc).__name__)
                with self.db.user_db() as c:
                    c.execute("UPDATE download_upgrade_permissions SET refresh_error=1 WHERE grant_id=?", (grant,))

    def _target(self, c, key):
        uid, pid, _ = key
        _admin(c, uid)
        current = self.plugins._upgrade_targets.get(key)
        if (current is None or pid not in self.plugins._loaded_modules or not c.execute(
            "SELECT 1 FROM plugin_registry WHERE plugin_id=? AND enabled=1 AND status='loaded'", (pid,)
        ).fetchone()):
            raise PermissionError("版本来源已停用，请核对插件。")
        return current

    def _authorized(self, c, key, grant=None):
        entry = self._target(c, key)
        row = c.execute(
            "SELECT grant_id FROM download_upgrade_permissions WHERE user_id=? AND plugin_id=? "
            "AND target_mark=? AND revision=?", (*key, entry.revision),
        ).fetchone()
        if not row or (grant is not None and grant != row[0]):
            raise PermissionError("当前版本来源尚未获得本人的授权。")
        return entry, row[0]

    def permission(self, *, user_id, plugin_id, target_mark, enabled, routes):
        _operator()
        if type(enabled) is not bool:
            raise ValueError("请明确选择启用或停用。")
        key = key_for(user_id, plugin_id, target_mark)
        with self.plugins._installation_lock, self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            _admin(c, user_id)
            target = self._target(c, key) if enabled else None
            rules = self._routes(routes) if enabled else "{}"
            old = c.execute(
                "SELECT revision,grant_id,routes_json FROM download_upgrade_permissions "
                "WHERE user_id=? AND plugin_id=? AND target_mark=?", key,
            ).fetchone()
            if old and target and old[0] == target.revision and old[2] == rules:
                return {"enabled": True, "changed": False}
            if old:
                c.execute("DELETE FROM download_upgrade_permissions WHERE grant_id=?", (old[1],))
                # A revoked selection never wakes up on a later approval. Accepted
                # transfers and ambiguous receipts remain query-only.
                for row in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND upgrade_grant=? "
                                     "AND migration_hold=0", (user_id, old[1])).fetchall():
                    if row["state"] in q.WAIT:
                        q.update(c, dict(row), "revoke", state="failed", issue="upgrade_permission", paused=0)
            if target:
                c.execute("INSERT INTO download_upgrade_permissions "
                          "(user_id,plugin_id,target_mark,revision,grant_id,created_at,routes_json) VALUES(?,?,?,?,?,?,?)",
                          (*key, target.revision, secrets.token_hex(24), utc_now_iso(), rules))
            return {"enabled": enabled, "changed": bool(old or target)}

    def refresh(self, *, user_id, plugin_id, target_mark, _claimed=None):
        _operator()
        key = key_for(user_id, plugin_id, target_mark)
        with self.plugins._installation_lock:
            if not self.enabled:
                raise PermissionError("自动接收已关闭，不会增加版本任务。")
            with self.db.user_db() as c:
                entry, grant = self._authorized(c, key, _claimed)
                if self.center.dispatch.upgrades_only and not self.providers(c, user_id):
                    raise PermissionError("请明确绑定接收规则。")
            if not entry.refresh:
                raise ValueError("此插件不提供版本更新检查。")
            token = _refresh.set((key, grant, secrets.token_hex(16)))
            try:
                result = entry.refresh()
            finally:
                _refresh.reset(token)
            with self.db.user_db() as c:
                c.execute("UPDATE download_upgrade_permissions SET last_success=?,refresh_error=0 WHERE grant_id=?",
                          (int(time.time()), grant))
            return result

    def edition(self, uid, ck, mark, original=None):
        """Only a unique visible work counts. Offline targets suppress duplicates."""
        visible, args = source_condition(inventory_scope(self.db, uid))
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT ci.id,ci.canonical_key,ci.number,cs.provider,cs.file_path,cs.is_online,"
                "cs.version_tags_json,cs.has_external_sub,cs.media_info_json FROM catalog_items ci "
                "JOIN catalog_sources cs ON ci.id=cs.item_id "
                "WHERE (ci.canonical_key=? OR (ci.number=? AND ci.number<>'')) AND " + visible +
                " AND lower(cs.file_path) NOT GLOB '*.part' AND lower(cs.file_path) NOT GLOB '*.tmp' "
                "AND lower(cs.file_path) NOT GLOB '*.downloading'",
                (ck, ck, *args),
            ).fetchall()
        if len({r["id"] for r in rows}) != 1:
            return None
        iid = rows[0]["id"]
        if ((original is not None and original != iid) or rows[0]["canonical_key"] != ck
                or iid in self.center.smart_groups.get_hidden_item_ids()):
            return None
        hits = [r for r in rows if mark in source_edition_marks(r)]
        return Edition(iid, bool(hits), any(r["is_online"] for r in hits))

    @staticmethod
    def _proof(target, payload):
        fields = ("user_id", "canonical_key", "source_ref", "resource_id", "target_mark", "provider", "destination_key")
        try:
            verified = {k: payload[k] for k in fields}
            token = _verification.set((target, q.digest(verified)))
            try:
                return target.verify(verified) is True
            finally:
                _verification.reset(token)
        except Exception:
            return False

    def resolve(self, c, payload, *, mark, plugin_id, registration):
        """Only the registered source inside its own refresh may preview the owner's choice."""
        q.require_write(c)
        uid = payload.get("user_id")
        key = key_for(uid, plugin_id, mark)
        context = _refresh.get()
        if (_assistant.get() or _reviewing.get() or _actor.get() or not self.enabled or not context
                or context[0] != key or not self.center.dispatch.upgrades_only):
            raise PermissionError
        target, grant = self._authorized(c, key, context[1])
        if target is not registration or not target.batch_routes:
            raise PermissionError
        route = self._check_route(c, uid, grant, payload, preview=True)
        return {k: route[k] for k in ("provider", "destination_key")}

    def enqueue(self, c, payload, *, mark, plugin_id, registration):
        q.require_write(c)
        uid = payload.get("user_id")
        key = key_for(uid, plugin_id, mark)
        context = _refresh.get()
        if (_assistant.get() or _reviewing.get() or not self.enabled or (self.center.dispatch.upgrades_only and not context)
                or (not context and _actor.get() != (plugin_id, uid))
                or (context and context[0] != key)):
            raise PermissionError("请从已授权的本人版本来源操作。")
        target, grant = self._authorized(c, key, context[1] if context else None)
        if registration is not target:
            raise PermissionError("版本来源已更新，请重新打开。")
        ck = payload.get("canonical_key")
        if not isinstance(ck, str) or ck != ck.strip():
            raise ValueError("作品编号不完整。")
        q.work_key(ck)
        provider = q.identifier(payload.get("provider"))
        q.identifier(payload.get("source_ref"))
        q.identifier(payload.get("destination_key"))
        rk = q.resource_key(payload.get("uri") or "")
        if provider in ("bridge", "pending") or (payload.get("resource_id") not in (None, rk)):
            raise ValueError("请选择有效资源和明确的接收服务。")
        route = self._check_route(c, uid, grant, payload)
        seen = self.edition(uid, ck, mark)
        if not seen or seen.present:
            raise ValueError("原作品不唯一、不可见或已收录该版本。")
        if not self._proof(target, dict(payload, resource_id=rk, target_mark=mark)):
            raise ValueError("目标版本缺少已核实的资源。")
        entry = self.plugins._download_providers.get(provider, {})
        result = self.center.planning.upgrade(c, dict(payload), mark, seen.item_id, entry, plugin_id, grant, route)
        if result["created"] and route and route.get("batch"):
            batches.record(c, uid, grant, context[2], q.safe_text(entry.get("name"), 48))
        return result

    def check(self, c, task, *, before_reservation=False):
        """Run after the task revision check and before reserving an external request."""
        key = key_for(task["user_id"], task["origin"], task["target_mark"])
        try:
            entry, grant = self._authorized(c, key, task["upgrade_grant"])
            self._check_route(c, task["user_id"], grant, task, existing=True)
            if self.center.dispatch.upgrades_only:
                last, error = c.execute("SELECT last_success,refresh_error FROM download_upgrade_permissions "
                                        "WHERE grant_id=?", (grant,)).fetchone()
                if task["issue"] == "upgrade_recheck" and (
                        error or last <= task["checked_at"] or not 0 <= int(time.time()) - last <= 360):
                    return "upgrade_recheck"
                if error or not 0 <= int(time.time()) - last <= 360:
                    return "upgrade_wait"
        except PermissionError:
            return "upgrade_permission"
        if not self._proof(entry, task):
            # A source can publish its next snapshot before the scheduled refresh
            # observes it. A negative proof never permits sending. An unsubmitted
            # capacity wait gets one confirmation against a *new* successful cycle.
            if (before_reservation and self.center.dispatch.upgrades_only
                    and task["state"] in ("waiting_quota", "waiting_space")
                    and task["issue"] != "upgrade_recheck" and not task["request_id"]
                    and not task["remote_id"] and not task["migration_hold"]):
                return "upgrade_recheck"
            return "upgrade_unverified"
        return ""
