"""User-facing download center. Listing never contacts a plugin or reads media."""
from __future__ import annotations

import json

from server.db.connection import utc_now_iso
from server.downloads import queue as q
from server.downloads.dispatch import Dispatch
from server.downloads.upgrades import Upgrades
from server.downloads.selections import Selections
from server.downloads.providers import DEFAULT_DIRECTORY, PROTOCOLS, InteractiveServices, Unavailable
from server.ingest.pool import _RADAR_CHANNELS
from server.ingest.source_clues import chosen_resource


class DownloadCenter:
    def __init__(self, db, plugins, smart_groups, *, dispatch=False, upgrade_dispatch=False):
        self.db, self.plugins, self.smart_groups = db, plugins, smart_groups
        if dispatch and upgrade_dispatch:
            raise ValueError("请明确选择普通派送或仅按授权版本派送。")
        self.dispatch = Dispatch(self, enabled=dispatch, upgrades_only=upgrade_dispatch)
        self.upgrades = Upgrades(self)
        self.selections = Selections(self)
        self.access = InteractiveServices(db, plugins, upgrades=self.upgrades)
        if hasattr(plugins, "_upgrade_center"):
            plugins._upgrade_center = self.upgrades

    def set_selection_permission(self, *, user_id, enabled, routes=None):
        """Local operator only. No HTTP, MCP or plugin registration."""
        return self.selections.permission(user_id=user_id, enabled=enabled, routes=routes)

    def set_upgrade_permission(self, *, user_id, plugin_id, target_mark, enabled, routes=None):
        """Local operator only. Not registered as a plugin action, remote API or assistant tool."""
        return self.upgrades.permission(user_id=user_id, plugin_id=plugin_id, target_mark=target_mark,
                                         enabled=enabled, routes=routes)

    def run_upgrade_refresh(self, *, user_id, plugin_id, target_mark):
        return self.upgrades.refresh(user_id=user_id, plugin_id=plugin_id, target_mark=target_mark)

    def start(self):
        self.dispatch.start()

    def close(self):
        self.dispatch.close()

    def choices(self, uid):
        entries = {} if self.dispatch.upgrades_only else self.plugins.download_providers()
        with self.db.user_db() as c:
            q.check_user(c, uid)
            assigned = c.execute("SELECT protocol,provider,plugin_id FROM download_routes WHERE user_id=?", (uid,))
            # A disabled service remains the preference. Do not fall through
            # to an unrelated service with the same name or a lone old bridge.
            routes = {p: v for p, v, _ in assigned}
            attention = c.execute(
                "SELECT count(*) FROM download_tasks WHERE user_id=? AND state IN ('needs_review','failed')",
                (uid,),
            ).fetchone()[0]
            scoped = self.dispatch.upgrades_only
            return {"routes": {} if scoped else routes, "dispatch_enabled": self.dispatch.enabled,
                    "restricted": scoped, "selection": self.selections.options(c, uid),
                    "attention": attention, "services": [
                {"id": pid, "name": q.safe_text(entry["name"], 48) or pid} for pid, entry in entries.items()
                if q.matches(c, uid, pid, entry)
            ]}

    def listing(self, uid, *, tab="active", limit=30, offset=0):
        entries = self.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN")
            data = q.fetch(c, user_id=uid, tab=tab, limit=limit, offset=offset, internal=False)
            can = True
            try:
                q.check_user(c, uid)
            except PermissionError:
                can = False
            providers, routes = [], {}
            selection = self.selections.options(c, uid) if can else None
            if can:
                routes = dict(c.execute("SELECT protocol,provider FROM download_routes WHERE user_id=?", (uid,)))
                names = (entries.keys() | set(routes.values()) | {r[0] for r in c.execute(
                    "SELECT DISTINCT provider FROM download_tasks WHERE user_id=? AND state NOT IN ('cancelled','completed') "
                    "UNION SELECT provider FROM download_accounts WHERE user_id=?", (uid, uid),
                )}) - {"pending", "bridge"}
                if self.dispatch.upgrades_only:
                    names = self.upgrades.providers(c, uid)
                    routes = {}
                    if selection:
                        names.update(r["provider"] for r in selection["routes"].values())
                providers = [self.access.describe(c, uid, pid, entries.get(pid), private=True) for pid in sorted(names)]
            available = {p["id"]: p["state"] for p in providers}
            for item in data["items"]:
                if not can:
                    item["actions"] = []
                elif item["state"] in q.WAIT and item["state"] != "waiting_resource" and not item["migration_hold"]:
                    state = available.get(item["provider"])
                    if state == "unavailable" or (state == "waiting_login" and item["state"] != "waiting_login"):
                        item["reason"] = q.REASONS[state]
            editions, next_check = self.upgrades.status(c, uid) if can else ([], None)
            return dict(data, dispatch_enabled=self.dispatch.enabled, can_download=can, providers=providers,
                        restricted=self.dispatch.upgrades_only, selection=selection,
                        edition_dispatch=editions, edition_check_in=next_check,
                        edition_routes=self.upgrades.routes(c, uid) if can else [], routes=routes)

    def change(self, uid, task_id, action, revision):
        if action == "check":
            return q.present(self.dispatch.step(uid, task_id, check_revision=revision))
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.mutate(c, user_id=uid, task_id=task_id, action=action, revision=revision)
            return q.present(q.get_task(c, uid, task_id))

    def route(self, uid, protocol, provider, previous):
        if self.dispatch.upgrades_only:
            raise PermissionError("此处仅能管理已授权版本的接收目录。")
        if protocol not in PROTOCOLS:
            raise ValueError("请选择可用的链接类型。")
        entries = self.plugins.download_providers()
        if provider and provider not in entries:
            raise Unavailable
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            if provider and not q.matches(c, uid, provider, entries.get(provider)):
                raise Unavailable
            current = c.execute("SELECT provider FROM download_routes WHERE user_id=? AND protocol=?", (uid, protocol)).fetchone()
            if (current[0] if current else "") != previous:
                raise ValueError("设置已经变化，请刷新后再修改。")
            if not provider:
                c.execute("DELETE FROM download_routes WHERE user_id=? AND protocol=?", (uid, protocol))
            else:
                c.execute(
                    "INSERT INTO download_routes(user_id,protocol,provider,plugin_id) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id,protocol) DO UPDATE SET provider=excluded.provider,plugin_id=excluded.plugin_id",
                    (uid, protocol, provider, entries[provider]["plugin_id"]),
                )
        return {"protocol": protocol, "provider": provider}

    def from_pool(self, uid, item_id, link, provider, *, use_route, selection_revision=""):
        """Confirm one exact resource in the current user's pool. Never accept an arbitrary URL."""
        restricted = self.dispatch.upgrades_only
        if restricted != bool(selection_revision):
            raise PermissionError("请回到订阅池重新确认下载方式。")
        entries = self.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            row = c.execute(
                "SELECT * FROM subscription_pool_items i WHERE id=? AND user_id=? "
                "AND decision IN ('new','pending','wanted') AND NOT EXISTS ("
                "SELECT 1 FROM tombstone_ledger t WHERE t.user_id=i.user_id AND t.canonical_key=i.canonical_key)",
                (item_id, uid),
            ).fetchone()
            if not row:
                raise ValueError("选择已变化，请核对原条目。")
            meta = json.loads(row["meta_json"] or "{}")
            ck = row["canonical_key"]
            selected, _ = chosen_resource(c, uid, ck, meta, uri=link)
            scope, rule = "", {}
            if restricted:
                if use_route:
                    raise PermissionError("此项下载只允许本人确认的服务。")
                scope, rule = self.selections.prepare(c, uid, provider, selected, selection_revision)
            elif use_route:
                protocol = "magnet" if selected.lower().startswith("magnet:") else "ed2k"
                saved = c.execute("SELECT provider,plugin_id FROM download_routes WHERE user_id=? AND protocol=?",
                                  (uid, protocol)).fetchone()
                if not saved or saved[0] != provider:
                    raise ValueError("接收服务已更改，请确认后再加入。")
                if provider in entries and entries[provider]["plugin_id"] != saved[1]:
                    raise Unavailable
            elif provider not in entries:
                raise Unavailable
            result = q.enqueue(c, dict(
                user_id=uid, canonical_key=ck, title=meta.get("title"), source="pool", source_ref=f"pool:{item_id}",
                uri=selected, provider=provider, destination_key=rule.get("destination_key", DEFAULT_DIRECTORY),
                destination_label=rule.get("label", ""),
            ), origin="pool", confirm_new=restricted, provider_plugin=rule["plugin_id"] if restricted else (
                saved[1] if use_route else entries[provider]["plugin_id"]))
            if restricted:
                task = q.get_task(c, uid, result["task_id"])
                if not result["created"]:
                    return {"task": q.present(task), "created": False}
                self.selections.confirm(c, task, item_id, selected, scope)
            now = utc_now_iso()
            if row["channel"] in _RADAR_CHANNELS:
                c.execute(
                    "UPDATE radar_items SET state='wanted',updated_at=? WHERE user_id=? AND canonical_key=? "
                    "AND state NOT IN ('ignored','folded_compilation')", (now, uid, ck),
                )
            c.execute("UPDATE subscription_pool_items SET decision='wanted',updated_at=? WHERE id=? AND user_id=?",
                      (now, item_id, uid))
            return {"task": q.present(q.get_task(c, uid, result["task_id"])), "created": result["created"]}
