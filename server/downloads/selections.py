"""Explicit one-link selections on a restricted instance.

A grant allows the account to *ask*. Only a new pool row confirmed from the
current selection screen may be handed to a receiver. The proof is not an
attribute that plugins, restored queues or general task actions can set.
"""
from __future__ import annotations

import hashlib
import json
import secrets

from server.db.connection import utc_now_iso
from server.downloads import order_routes, queue as q
from server.downloads.providers import Unavailable, account, destination
from server.downloads.upgrades import _admin, _operator
from server.ingest.source_clues import chosen_resource


def protocol(uri):
    identity = q.resource_identity(uri)
    if identity.startswith("bt:"):
        return "magnet"
    if identity.startswith("ed:"):
        return "ed2k"
    raise ValueError("请选择有效的资源。")


def _revision(c, row):
    """Bind an open confirmation form to the current account and folder choices."""
    digest = hashlib.sha256(row["grant_id"].encode())
    digest.update(row["routes_json"].encode())
    for route in order_routes.choices(json.loads(row["routes_json"])):
        uid, pid = row["user_id"], route["provider"]
        ref = account(c, uid, pid).get("account_ref") or ""
        folder = destination(c, uid, pid, ref, route["destination_key"]) if ref else ""
        digest.update(json.dumps((pid, ref, folder or "")).encode())
    return digest.hexdigest()[:32]


class Selections:
    def __init__(self, center):
        self.center = center

    def permission(self, *, user_id, enabled, routes=None):
        _operator()
        if type(enabled) is not bool or not self.center.dispatch.upgrades_only:
            raise PermissionError("请先核对本机接收模式。")
        with self.center.plugins._installation_lock, self.center.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            _admin(c, user_id)
            rules = self.center.upgrades._routes(routes) if enabled else "{}"
            if enabled:
                for route in order_routes.choices(json.loads(rules)):
                    pid = route["provider"]
                    if route["destination_key"] in self.center.upgrades.destinations(c, user_id, pid):
                        raise ValueError("手动下载需单独选择保存位置。")
                    if not q.matches(c, user_id, pid, self.center.plugins._download_providers.get(pid)):
                        raise PermissionError("接收服务与原绑定不同。")
            old = self._grant(c, user_id)
            if old and enabled and old["routes_json"] == rules:
                return dict(enabled=True, changed=False)
            if old:
                c.execute("DELETE FROM download_selection_permissions WHERE user_id=?", (user_id,))
                for task in c.execute(
                    "SELECT t.* FROM download_tasks t JOIN download_confirmations x ON t.task_id=x.task_id "
                    "AND t.user_id=x.user_id WHERE x.user_id=? AND x.grant_id=? AND t.migration_hold=0",
                    (user_id, old["grant_id"]),
                ).fetchall():
                    if task["state"] in q.WAIT:
                        q.update(c, dict(task), "revoke", state="failed", issue="selection_permission", paused=0)
            if enabled:
                c.execute(
                    "INSERT INTO download_selection_permissions(user_id,grant_id,routes_json,created_at) "
                    "VALUES(?,?,?,?)", (user_id, secrets.token_hex(24), rules, utc_now_iso()),
                )
            return dict(enabled=enabled, changed=bool(old or enabled))

    @staticmethod
    def _grant(c, uid):
        return c.execute(
            "SELECT g.* FROM download_selection_permissions g JOIN users u ON u.id=g.user_id "
            "WHERE u.id=? AND u.role='admin' AND u.is_disabled=0", (uid,),
        ).fetchone()

    def options(self, c, uid):
        if not self.center.dispatch.upgrades_only:
            return None
        row = self._grant(c, uid)
        if not row:
            return None
        routes = {}
        for kind, route in json.loads(row["routes_json"]).items():
            pid = route["provider"]
            entry = self.center.plugins._download_providers.get(pid)
            ok = self.center.upgrades._matches(route) and q.matches(c, uid, pid, entry)
            ref = account(c, uid, pid).get("account_ref") if ok else None
            bound = c.execute(
                "SELECT name FROM download_destinations WHERE user_id=? AND provider=? AND account_ref=? "
                "AND destination_key=?", (uid, pid, ref, route["destination_key"]),
            ).fetchone() if ref else None
            routes[kind] = {
                "folder": q.safe_text(bound[0], 60) if bound else "",
                "provider": pid, "name": (q.safe_text(entry.get("name"), 48) if ok else "") or pid,
                "key": route["destination_key"], "label": route["label"], "available": ok,
            }
        return dict(revision=_revision(c, row), routes=routes)

    def destinations(self, c, uid, provider):
        row = self._grant(c, uid)
        if not row or not self.center.dispatch.upgrades_only:
            return {}
        return {r["destination_key"]:r["label"] for r in order_routes.choices(json.loads(row["routes_json"]))
                if r["provider"] == provider and self.center.upgrades._matches(r)
                and q.matches(c, uid, provider, self.center.plugins._download_providers.get(provider))}

    def prepare(self, c, uid, provider, link, revision):
        _operator()
        _admin(c, uid)
        grant = self._grant(c, uid)
        if not grant or not revision or revision != _revision(c, grant):
            raise PermissionError("请回到订阅池重新确认。")
        route = json.loads(grant["routes_json"]).get(protocol(link))
        if not route or provider != route["provider"]:
            raise PermissionError("请重新确认所选资源和服务。")
        if not self.center.upgrades._matches(route):
            raise Unavailable
        return grant["grant_id"], route

    @staticmethod
    def confirm(c, task, item_id, link, grant):
        """Executed inside the same IMMEDIATE transaction as the fresh reservation."""
        uid, tid = task["user_id"], task["task_id"]
        c.execute(
            "INSERT INTO download_confirmations(task_id,user_id,grant_id,pool_item_id,canonical_key,"
            "link_digest,provider,destination_key,confirmed_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (tid, uid, grant, item_id, task["canonical_key"], hashlib.sha256(link.encode()).hexdigest(),
             task["provider"], task["destination_key"], utc_now_iso()),
        )
        # The queue records the resolved folder independently of the permission slot.

    def check(self, c, task, *, submitted=False):
        uid = task["user_id"]
        proof = c.execute("SELECT * FROM download_confirmations WHERE user_id=? AND task_id=?",
                          (uid, task["task_id"])).fetchone()
        grant = self._grant(c, uid)
        is_pool = (
            proof is not None
            and proof["pool_item_id"] > 0
            and task["origin"] == "pool"
            and task["source_ref"] == f"pool:{proof['pool_item_id']}"
        )
        is_sniff_saved = (
            proof is not None
            and proof["pool_item_id"] == 0
            and task["origin"] == "saved"
            and task["source_ref"].startswith("saved:")
        )
        is_completed_pool_link = (
            proof is not None and proof["pool_item_id"] > 0 and task["origin"] == "saved"
            and task["source_ref"].startswith("saved:")
        )
        if (not grant or not proof or proof["grant_id"] != grant["grant_id"]
                or not (is_pool or is_sniff_saved or is_completed_pool_link)
                or task["target_mark"] or task["upgrade_grant"] or task["migration_hold"]):
            return "selection_permission"
        if (any(task[k] != proof[k] for k in ("destination_key", "canonical_key"))
                or hashlib.sha256(task["uri"].encode()).hexdigest() != proof["link_digest"]):
            return "selection_changed"
        try:
            route = order_routes.pinned_route(c, task, grant["grant_id"],
                                              json.loads(grant["routes_json"]).get(protocol(task["uri"])),
                                              confirmed_provider=proof["provider"])
            if task["resource_id"] != q.resource_key(task["uri"]):
                return "selection_changed"
            if (not route or task["provider"] != route["provider"] or task["provider_plugin"] != route["plugin_id"]
                    or task["destination_key"] != route["destination_key"]):
                return "selection_permission"
            if not self.center.upgrades._matches(route):
                return "selection_wait"
            if submitted:
                return ""
            if is_pool or is_completed_pool_link:
                if is_completed_pool_link and not c.execute(
                    "SELECT 1 FROM download_saved_links WHERE user_id=? AND id=? AND pool_item_id=? "
                    "AND canonical_key=? AND uri=? AND resource_id=?",
                    (uid, task["source_ref"][6:], proof["pool_item_id"], task["canonical_key"],
                     task["uri"], task["resource_id"]),
                ).fetchone():
                    return "selection_changed"
                pool = c.execute(
                    "SELECT meta_json FROM subscription_pool_items i WHERE i.id=? AND i.user_id=? "
                    "AND i.canonical_key=? AND i.decision=? AND NOT EXISTS (SELECT 1 FROM tombstone_ledger t "
                    "WHERE t.user_id=i.user_id AND t.canonical_key=i.canonical_key)",
                    (proof["pool_item_id"], uid, task["canonical_key"],
                     "fulfilled" if is_completed_pool_link else "wanted"),
                ).fetchone()
                if not pool:
                    return "selection_changed"
                chosen_resource(c, uid, task["canonical_key"], json.loads(pool["meta_json"] or "{}"),
                                prior=proof["link_digest"])
            else:
                if c.execute(
                    "SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?",
                    (uid, task["canonical_key"]),
                ).fetchone():
                    return "selection_changed"
                if not c.execute(
                    "SELECT 1 FROM sniff_scoped WHERE user_id=? AND canonical_key=? AND uri=?",
                    (uid, task["canonical_key"], task["uri"]),
                ).fetchone():
                    return "selection_changed"
        except (TypeError, ValueError, AttributeError, PermissionError):
            return "selection_changed"
        return ""
