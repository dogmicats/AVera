"""User-facing download center. Listing never contacts a plugin or reads media."""
from __future__ import annotations

import time

from server.downloads.directories import Directories
from server.downloads.planning import Planning, display
from server.downloads import inboxes, observation, order_routes, queue as q, reconcile, remote_cancel
from server.downloads.dispatch import Dispatch
from server.downloads.upgrades import Upgrades
from server.downloads.selections import Selections
from server.downloads.links import Shelf
from server.downloads.providers import PROTOCOLS, InteractiveServices, Unavailable


def _review_rows(c, uid, *, dismiss=False):
    sql = ("SELECT * FROM download_tasks WHERE user_id=? AND (state='failed' OR "
           "(state='needs_review' AND issue='library_missing' AND paused=0)) "
           "AND provider!='bridge' AND migration_hold=0 ORDER BY id")
    return c.execute(sql + (" LIMIT 200" if dismiss else ""), (uid,))


def _dismiss_action(c, row):
    if row["state"] == "needs_review" and not inboxes.missing_receipt(c, row):
        return None
    action = "dismiss" if row["remote_id"] else "cancel"
    return action if action in q.actions(row) else None


class DownloadCenter:
    def __init__(self, db, plugins, smart_groups, *, dispatch=False, upgrade_dispatch=False, ingest_pipeline=None):
        self.db, self.plugins, self.smart_groups = db, plugins, smart_groups
        self.ingest_pipeline = ingest_pipeline
        if dispatch and upgrade_dispatch:
            raise ValueError("请明确选择普通派送或仅按授权版本派送。")
        self.dispatch = Dispatch(self, enabled=dispatch, upgrades_only=upgrade_dispatch)
        self.reconciliation = reconcile.Reconciliation(self)
        self.upgrades = Upgrades(self)
        self.selections = Selections(self)
        self.links = Shelf(self)
        self.directories = Directories(self)
        self.planning = Planning(self)
        self.access = InteractiveServices(db, plugins, upgrades=self.upgrades)
        if hasattr(plugins, "_upgrade_center"):
            plugins._upgrade_center = self.upgrades

    def _owned_online_map(self, c, uid, canonical_keys):
        from server.auth import parse_allowed_library_ids
        from server.rbac import library_keys_for_ids
        from server.ingest.inventory import source_condition
        from server.downloads.editions import source_marks

        keys = {k for k in canonical_keys if isinstance(k, str) and k and not k.startswith("RESOURCE:")}
        if not keys:
            return {}
        profile = c.execute("SELECT role,allowed_library_ids_json FROM users WHERE id=?", (uid,)).fetchone()
        if not profile:
            return {}
        grants = parse_allowed_library_ids(profile["allowed_library_ids_json"])
        allowed = None if profile["role"] == "admin" or grants is None else library_keys_for_ids(self.db, grants)
        condition, args = source_condition(allowed)
        hidden = set(self.smart_groups.get_hidden_item_ids(user_id=uid))
        result = {}
        with self.db.catalog_db() as cat:
            for key in keys:
                matches = cat.execute("SELECT id FROM catalog_items WHERE canonical_key=? OR number=? LIMIT 2", (key, key)).fetchall()
                if len(matches) != 1 or matches[0][0] in hidden:
                    continue
                rows = cat.execute("SELECT cs.* FROM catalog_sources cs WHERE cs.item_id=? AND " + condition +
                                   " AND cs.is_online=1 AND cs.is_strm=0 AND cs.file_size>0 "
                                   "AND lower(cs.file_path) NOT GLOB '*.part' AND lower(cs.file_path) NOT GLOB '*.tmp' "
                                   "AND lower(cs.file_path) NOT GLOB '*.downloading'", (matches[0][0], *args)).fetchall()
                marks = set()
                for row in rows:
                    try:
                        marks.update(source_marks(row))
                    except (ValueError, TypeError, KeyError):
                        continue
                result[key] = (bool(rows), marks)
        return result

    @staticmethod
    def _target_owned(owned, row):
        any_online, marks = owned.get(row["canonical_key"], (False, set()))
        mark = row["target_mark"] if "target_mark" in row.keys() else ""
        return any_online, bool(any_online and (not mark or mark in marks))

    def set_selection_permission(self, *, user_id, enabled, routes=None):
        """Local operator only. No HTTP, MCP or plugin registration."""
        return self.selections.permission(user_id=user_id, enabled=enabled, routes=routes)

    def future_route_revision(self, *, user_id):
        from server.downloads.order_routes import maintenance_revision
        with self.plugins._installation_lock, self.db.user_db() as c:
            c.execute("BEGIN")
            return maintenance_revision(self, c, user_id)

    def change_future_routes(self, *, user_id, expected, selections, editions, priorities=None, batch_providers=None):
        """Local operator only, for existing scoped grants. No implied replay or dispatch."""
        from server.downloads.order_routes import change_future
        with self.plugins._installation_lock, self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            return change_future(self, c, user_id=user_id, expected=expected, selections=selections,
                                 editions=editions, priorities=priorities, batch_providers=batch_providers)

    def set_upgrade_permission(self, *, user_id, plugin_id, target_mark, enabled, routes=None):
        """Local operator only. Not registered as a plugin action, remote API or assistant tool."""
        return self.upgrades.permission(user_id=user_id, plugin_id=plugin_id, target_mark=target_mark,
                                         enabled=enabled, routes=routes)

    def run_upgrade_refresh(self, *, user_id, plugin_id, target_mark):
        return self.upgrades.refresh(user_id=user_id, plugin_id=plugin_id, target_mark=target_mark)

    def start(self):
        self.reconciliation.start()
        self.dispatch.start()

    def close(self):
        self.reconciliation.close()
        self.dispatch.close()

    def choices(self, uid):
        entries = {} if self.dispatch.upgrades_only else self.plugins.download_providers()
        with self.db.user_db() as c:
            q.check_user(c, uid)
            admin = c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] == "admin"
            assigned = c.execute("SELECT protocol,provider,plugin_id FROM download_routes WHERE user_id=?", (uid,))
            # A disabled service remains the preference. Do not fall through
            # to an unrelated service with the same name or a lone old bridge.
            routes = {p: v for p, v, _ in assigned}
            breakdown = q.review_counts(c, "user_id=?", [uid])
            attention = sum(breakdown.values())
            scoped = self.dispatch.upgrades_only
            return {"link_shelf": True, "intent_preview": True, "routes": {} if scoped else routes, "dispatch_enabled": self.dispatch.enabled,
                    "restricted": scoped, "selection": self.selections.options(c, uid),
                    "attention": attention, "review_counts": breakdown, "services": [
                {"id": pid, "name": q.safe_text(entry["name"], 48) or pid} for pid, entry in entries.items()
                if q.matches(c, uid, pid, entry) and (admin or entry.get("authorization") != "account")
            ]}

    def listing(self, uid, *, tab="active", limit=30, offset=0, queue=""):
        entries = self.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN")
            can = True
            try:
                q.check_user(c, uid)
            except PermissionError:
                can = False
            alerts, roles = observation.queues(c, uid, entries) if can else ([], {})
            matching = next((a["related"] for a in alerts if a["key"] == queue), None)
            review_filter = queue[7:] if queue.startswith("review-") else ""
            data = q.fetch(c, user_id=uid, tab=tab, limit=limit, offset=offset, internal=False,
                           review_filter=review_filter)
            from server.downloads import rotation
            if can and queue.startswith("group-") and tab == "active":
                data = q.fetch(c, user_id=uid, tab="all", limit=limit, offset=offset, internal=False, section=queue[6:])
            elif queue and tab == "active":
                related = q.fetch(c, user_id=uid, task_ids=matching or [], tab=tab, limit=limit,
                                  offset=offset, internal=False)
                data.update(items=related["items"], total=related["total"])
            for a in alerts:
                a.pop("related")
            providers, routes, installable = [], {}, []
            selection = self.selections.options(c, uid) if can else None
            if can:
                routes = dict(c.execute("SELECT protocol,provider FROM download_routes WHERE user_id=?", (uid,)))
                task_counts = {}
                regular = set()
                for pid, state, count, has_regular in c.execute(
                    "SELECT provider,state,count(*),MAX(target_mark='') FROM download_tasks WHERE user_id=? "
                    "AND state NOT IN ('cancelled','completed') AND provider NOT IN ('pending','bridge') "
                    "GROUP BY provider,state", (uid,),
                ):
                    task_counts.setdefault(pid, {})[state] = count
                    if has_regular:
                        regular.add(pid)
                accounts = dict(c.execute("SELECT provider,state FROM download_accounts WHERE user_id=?", (uid,)))
                visible = (entries.keys() | set(routes.values()) | task_counts.keys() | accounts.keys()) - {"pending", "bridge"}
                admin = c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] == "admin"
                if not admin:
                    visible -= {pid for pid, entry in entries.items() if entry.get("authorization") == "account"}
                elif not self.dispatch.upgrades_only:
                    installable = self.plugins.available_receivers(c)
                names = visible
                if self.dispatch.upgrades_only:
                    names = self.upgrades.providers(c, uid)
                    routes = {}
                    if selection:
                        names.update(r["provider"] for r in selection["routes"].values())
                channels = []
                for pid in sorted(visible | names):
                    entry = entries.get(pid)
                    if pid in names:
                        service = self.access.describe(c, uid, pid, entry, private=True)
                    else:
                        # Keep out-of-scope destinations and controls private.
                        enabled = q.matches(c, uid, pid, entry)
                        service = dict(id=pid, name=(q.safe_text(entry["name"], 48) if enabled else "") or pid,
                                       state=accounts.get(pid, "waiting_login") if enabled else "unavailable",
                                       destinations=[], status_only=True)
                    service["task_counts"] = task_counts.get(pid, {})
                    # A detached upgrade grant must not resurrect its provider
                    # in settings. Its outstanding work remains on the channel bar.
                    if pid in names or (pid in regular and pid in accounts):
                        providers.append(service)
                    if pid in names or pid in entries or pid in task_counts:
                        channels.append(service)
            if can:
                from server.downloads.retarget import annotate
                display(c, uid, data["items"])
                annotate(c, uid, data["items"], entries)
                inboxes.explain(self, c, uid, data["items"])
            available = {p["id"]: p["state"] for p in providers}
            backup_ids = set()
            clearable = 0
            already_owned = 0
            if can:
                review_rows = _review_rows(c, uid).fetchall()
                owned = self._owned_online_map(c, uid, [r["canonical_key"] for r in review_rows] +
                                               [r["canonical_key"] for r in data["items"]])
                for row in review_rows:
                    if _dismiss_action(c, row):
                        clearable += 1
                        already_owned += self._target_owned(owned, row)[1]
                    if self.dispatch.upgrades_only and order_routes.can_move_to_backup(self, c, dict(row)):
                        backup_ids.add(row["task_id"])
                    elif (self.dispatch.enabled and not self.dispatch.upgrades_only and row["provider"] == "thunder"
                          and (row["state"] == "failed" or (row["state"] == "needs_review" and row["issue"] == "library_missing"))
                          and not self._target_owned(owned, row)[1]
                          and order_routes.can_failover_thunder_to_115(self, c, dict(row), automatic=False)):
                        backup_ids.add(row["task_id"])
            for item in data["items"]:
                if can and item["state"] != "completed":
                    any_online, target_met = self._target_owned(owned, item)
                    mark = item.get("target_mark", "")
                    item.update(library_owned=target_met, library_target_met=target_met, library_any_online=any_online,
                                library_summary=(f"片库已有在线 {mark} 片源" if target_met and mark else
                                                 "片库已有在线片源" if target_met else
                                                 "片库已有其他版本在线" if any_online else ""))
                if not can:
                    item["actions"] = []
                elif item["state"] in ("failed", "needs_review"):
                    item["can_move_to_backup"] = item["task_id"] in backup_ids
                elif item["state"] in q.WAIT and item["state"] != "waiting_resource" and not item["migration_hold"]:
                    state = available.get(item["provider"])
                    if state in ("unavailable", "waiting_login", None):
                        item.pop("can_choose_folder", None)
                    if state == "unavailable" or (state == "waiting_login" and item["state"] != "waiting_login"):
                        item["reason"] = q.REASONS[state]
                elif item["state"] in observation.LIVE:
                    task = q.get_task(c, uid, item["task_id"])
                    entry = entries.get(task["provider"])
                    observation.explain(item, observation.describe(c, task, entry, roles), task["issue"])
                    option = remote_cancel.option(self, c, task, entry)
                    if option:
                        item["remote_cancel"] = option
            from server.downloads import batches
            editions, next_check = self.upgrades.status(c, uid) if can else ([], None)
            arrival_candidates = 0
            if can:
                data["schedule"] = rotation.overview(c, uid, entries, admin and self.dispatch.upgrades_only, channels)
                rotation.annotate(c,uid,data["items"],entries)
                for row in c.execute(
                    "SELECT * FROM download_tasks WHERE user_id=? AND state='downloaded' "
                    "AND issue IN ('','check_library') ORDER BY id LIMIT 100",
                    (uid,),
                ).fetchall():
                    task_row = dict(row)
                    entry = entries.get(task_row["provider"])
                    if entry and inboxes.arrival_candidate(self, c, task_row, entry):
                        arrival_candidates += 1
            return dict(data, dispatch_enabled=self.dispatch.enabled, can_download=can, providers=providers,
                        queue_alerts=alerts, server_time=int(time.time()),
                        arrival_candidates=arrival_candidates,
                        backup_candidates=len(backup_ids), clearable_review_count=clearable,
                        already_in_library_review_count=already_owned,
                        retarget=can and (not self.dispatch.upgrades_only or admin),
                        link_shelf=can, intent_preview=can, completed_view=can, installable=installable,
                        saved_count=self.links.count(c, uid) if can else 0,
                        restricted=self.dispatch.upgrades_only, selection=selection,
                        edition_dispatch=editions, edition_check_in=next_check,
                        batch_choices=batches.listing(self, c, uid) if can else [],
                        edition_routes=self.upgrades.routes(c, uid) if can else [], routes=routes)

    def change(self, uid, task_id, action, revision):
        if action == "move_to_backup":
            return q.present(self._move_to_backup(uid, task_id, revision))
        if action in ("check", "confirm_arrival", "mark_arrived"):
            if action == "check":
                self.dispatch.step(uid, task_id, check_revision=revision)
            elif action == "confirm_arrival":
                inboxes.confirm_arrival(self, uid, task_id, revision)
            else:
                inboxes.mark_arrived(self, uid, task_id, revision)
            entries = self.plugins.download_providers()
            with self.db.user_db() as c:
                c.execute("BEGIN")
                q.check_user(c, uid)
                row = q.get_task(c, uid, task_id)
                task = q.present(row)
                display(c, uid, [task])
                inboxes.explain(self, c, uid, [task])
                if row["state"] in ("failed", "needs_review"):
                    task["can_move_to_backup"] = (order_routes.can_move_to_backup(self, c, row)
                        if self.dispatch.upgrades_only else bool(self.dispatch.enabled and
                            (row["state"] == "failed" or row["issue"] == "library_missing") and
                            order_routes.can_failover_thunder_to_115(self, c, row, automatic=False)))
                if row["state"] in observation.LIVE:
                    _, roles = observation.queues(c, uid, entries)
                    observation.explain(task, observation.describe(c, row, entries.get(row["provider"]), roles),
                                        row["issue"])
            return task
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.mutate(c, user_id=uid, task_id=task_id, action=action, revision=revision)
            return q.present(q.get_task(c, uid, task_id))

    def _move_to_backup(self, uid, tid, revision):
        from server.downloads.upgrades import _operator
        _operator()
        with self.db.user_db() as c:
            q.check_user(c, uid)
            task = q.get_task(c, uid, tid)
            allowed = (order_routes.can_move_to_backup(self, c, task) if self.dispatch.upgrades_only else
                       self.dispatch.enabled and (task["state"] == "failed" or
                           (task["state"] == "needs_review" and task["issue"] == "library_missing")) and
                       order_routes.can_failover_thunder_to_115(self, c, task, automatic=False))
            if task["revision"] != revision or not allowed:
                raise ValueError("任务或原授权已变化，请刷新后核对。")
        if task["issue"] == "library_missing":
            entry = self.plugins.download_providers().get(task["provider"])
            inventory = inboxes.refresh(self, task, entry)
        with self.plugins._installation_lock, self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            current = q.get_task(c, uid, tid)
            if current["revision"] != revision:
                raise ValueError("任务已变化，请刷新后核对。")
            if current["issue"] == "library_missing":
                updated, issue = inboxes.check_indexed(self, c, current, entry, inventory=inventory)
                if updated["state"] == "completed":
                    return updated
                if issue != "library_missing":
                    raise ValueError("无法确认文件仍然缺失，请先核对挂载目录。")
            moved = (order_routes.handle_remote_failure(self, c, current, current["issue"])
                     if self.dispatch.upgrades_only else
                     order_routes.failover_thunder_to_115(self, c, current, current["issue"] or "manual_backup", automatic=False))
            if not moved:
                raise ValueError("无法确认原授权和备用目录，请刷新后核对。")
            return moved

    def review_batch(self, uid, action):
        if action not in ("recheck_all", "confirm_arrivals", "dismiss_failed", "move_to_backup", "reconcile_owned"):
            raise ValueError("操作无效。")
        if action == "move_to_backup":
            with self.db.user_db() as c:
                q.check_user(c, uid)
                sql = (
                    "SELECT t.task_id,t.revision FROM download_tasks t JOIN download_order_routes r "
                    "ON r.task_id=t.task_id AND r.user_id=t.user_id WHERE t.user_id=? AND r.rejected_digest='' "
                    "AND r.backup_json!='{}' AND (t.state='failed' OR "
                    "(t.state='needs_review' AND t.issue='library_missing')) ORDER BY t.id LIMIT 200")
                if self.dispatch.enabled and not self.dispatch.upgrades_only:
                    sql = ("SELECT task_id,revision FROM download_tasks WHERE user_id=? AND provider='thunder' "
                           "AND migration_hold=0 AND legacy_order IS NULL AND (state='failed' OR "
                           "(state='needs_review' AND issue='library_missing')) ORDER BY id LIMIT 200")
                candidates = c.execute(sql, (uid,)).fetchall()
            moved = skipped = 0
            for tid, revision in candidates:
                try:
                    result = self._move_to_backup(uid, tid, revision)
                    moved += result["state"] in q.WAIT
                    skipped += result["state"] not in q.WAIT
                except (ValueError, PermissionError):
                    skipped += 1
            return dict(action=action, moved=moved, skipped=skipped)
        with self.db.user_db() as c:
            q.check_user(c, uid)
            if action in ("dismiss_failed", "reconcile_owned"):
                c.execute("BEGIN IMMEDIATE")
                rows = _review_rows(c, uid, dismiss=True).fetchall()
                owned = self._owned_online_map(c, uid, [r["canonical_key"] for r in rows]) if action == "reconcile_owned" else {}
                dismissed = skipped = 0
                for row in rows:
                    op = _dismiss_action(c, row)
                    if not op or (action == "reconcile_owned" and not self._target_owned(owned, row)[1]):
                        skipped += 1
                        continue
                    try:
                        q.mutate(c, user_id=uid, task_id=row["task_id"], revision=row["revision"],
                                 action=op)
                        dismissed += 1
                    except (ValueError, PermissionError):
                        skipped += 1
                if action == "reconcile_owned":
                    return dict(action=action, reconciled=dismissed, dismissed=dismissed, skipped=skipped)
                return dict(action=action, dismissed=dismissed, skipped=skipped)
            limit = " LIMIT 100" if action == "confirm_arrivals" else ""
            downloaded = c.execute("SELECT task_id,revision FROM download_tasks WHERE user_id=? AND state='downloaded' "
                                   "ORDER BY id" + limit, (uid,)).fetchall()
        completed = skipped = 0
        for tid, revision in downloaded:
            try:
                if action == "confirm_arrivals":
                    inboxes.confirm_arrival(self, uid, tid, revision)
                    completed += 1
                else:
                    result = self.dispatch.step(uid, tid, check_revision=revision)
                    completed += result["state"] == "completed"
            except (ValueError, Unavailable, PermissionError):
                skipped += 1
        if action == "confirm_arrivals":
            return dict(action=action, confirmed=completed, skipped=skipped)
        with self.db.user_db() as c:
            q.check_user(c, uid)
            rows = [dict(r) for r in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND state='needs_review' "
                                               "AND migration_hold=0 AND paused=0 AND issue!='stopped_verified' "
                                               "ORDER BY id LIMIT 50", (uid,)) if "check" in q.actions(r)]
        checked = failed = still_review = 0
        for row in rows:
            try:
                result = self.dispatch.step(uid, row["task_id"], check_revision=row["revision"])
                checked += 1
                completed += result["state"] == "completed"
                failed += result["state"] == "failed"
                still_review += result["state"] == "needs_review"
            except (ValueError, Unavailable, PermissionError):
                skipped += 1
        candidates = 0
        with self.db.user_db() as c:
            q.check_user(c, uid)
            entries = self.plugins.download_providers()
            for row in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND state='downloaded' "
                                 "AND issue IN ('','check_library') ORDER BY id", (uid,)).fetchall():
                task = dict(row)
                entry = entries.get(task["provider"])
                if entry and inboxes.arrival_candidate(self, c, task, entry):
                    candidates += 1
        return dict(action=action, checked=checked, completed=completed, failed=failed,
                    still_review=still_review, skipped=skipped, arrival_candidates=candidates)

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
        return self.planning.select(uid, item_id=item_id, selected_uri=link, provider=provider,
                                    use_route=use_route, selection_revision=selection_revision)
