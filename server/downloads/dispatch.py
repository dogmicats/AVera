"""One durable reservation per task. Provider calls run without SQLite write locks."""
from __future__ import annotations

import logging
import math
import secrets
import sqlite3
import threading
import time

from server.downloads import editions, inboxes, order_routes, queue as q
from server.downloads.providers import BOUND, Unavailable, account, call, task_destination
from server.ingest.inventory import inventory_scope, source_condition

log = logging.getLogger(__name__)
TRACKED = {"submitted", "running", "downloaded"}
FRESH = q.WAIT - {"waiting_resource"}
RETRYABLE = {"waiting_login", "waiting_quota", "waiting_space"}
STATUSES = sorted(TRACKED | FRESH)


def _delay(c, task, seconds, **changes):
    """A poll without a visible change must not grow the history or stale the UI."""
    next_at = int(time.time()) + seconds
    if all(task[key] == value for key, value in changes.items()):
        c.execute("UPDATE download_tasks SET checked_at=?,not_before=? WHERE task_id=? AND revision=?",
                  (int(time.time()), next_at, task["task_id"], task["revision"]))
        return task
    return q.update(c, task, "refresh", checked_at=int(time.time()), not_before=next_at, **changes)


def _progress(value):
    if type(value) not in (float, int) or not 0 <= value <= 100 or not math.isfinite(value):
        return None
    return int(value)


def _receipt(task, answer, *, query):
    """Only a definite refusal before acceptance may go back on the send queue."""
    state, accepted = answer.get("state"), task["remote_id"]
    if task["account_ref"] != answer.get("account_ref", task["account_ref"]):
        return dict(state="needs_review", issue="")
    if state in TRACKED:
        try:
            remote = q.identifier(answer.get("remote_id", accepted))
        except ValueError:
            return dict(state="needs_review", issue="")
        if accepted and remote != accepted:
            return dict(state="needs_review", issue="")
        progress = _progress(answer.get("progress"))
        if state == "downloaded":
            progress = 100
        elif task["state"] == "running" and state == "submitted":
            state = "running"
        if progress is None:
            progress = task["progress"]
        return dict(state=state, remote_id=remote, progress=progress, issue="")
    if query and state in (*RETRYABLE, "unavailable"):
        return dict(issue="waiting_login" if state == "waiting_login" else "query_later")
    if not query and not accepted and not answer.get("remote_id") and state in (*RETRYABLE, "waiting_resource", "failed"):
        return dict(state=state, issue="")
    return dict(state="needs_review", issue="")


class Dispatch:
    def __init__(self, center, *, enabled, upgrades_only=False):
        self.upgrades_only = upgrades_only
        self.center = center
        self.db = center.db
        self.enabled = enabled
        self._stop = threading.Event()
        self._worker = None

    def start(self):
        if (self.enabled or self.upgrades_only) and not self._worker:
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name="avera-download-center", daemon=True)
            self._worker.start()

    def close(self):
        self._stop.set()
        if self._worker:
            self._worker.join(timeout=20)
            if not self._worker.is_alive():
                self._worker = None

    def _run(self):
        # A library mapping can be corrected while a transfer is in flight
        # or while this service is down. Reconcile receipts without dispatch.
        try:
            self.reconcile_indexed()
        except Exception as exc:
            log.warning("Arrival check deferred (%s)", type(exc).__name__)
        while not self._stop.wait(15):
            try:
                self.tick()
            except Exception as exc:
                log.warning("Download check deferred (%s)", type(exc).__name__)

    def reconcile_indexed(self, *, limit=32):
        """Use only durable completion receipts and current explicit mappings.

        This pass never calls step(), a provider, or an ingest job. Remaining
        tasks continue on the normal polling cadence.
        """
        if not (self.enabled or self.upgrades_only) or self._stop.is_set():
            return 0
        with self.db.user_db() as c:
            rows = c.execute(
                "SELECT t.user_id,t.provider,t.task_id FROM download_tasks t "
                "JOIN download_inboxes b ON b.user_id=t.user_id AND b.provider=t.provider "
                "AND b.account_ref=t.account_ref AND b.folder_id=t.folder_id "
                "WHERE t.state='downloaded' AND t.migration_hold=0 AND t.paused=0 "
                "AND t.request_id<>'' AND t.remote_id<>'' ORDER BY t.checked_at,t.id LIMIT ?",
                (min(64, max(1, limit)),),
            ).fetchall()
        completed = 0
        for uid, provider, task_id in rows:
            if self._stop.is_set():
                break
            try:
                with self.center.access.guard(uid, provider):
                    entry = self.center.plugins.download_providers().get(provider)
                    with self.db.user_db() as c:
                        c.execute("BEGIN IMMEDIATE")
                        q.check_user(c, uid)
                        task = q.get_task(c, uid, task_id)
                        if task["provider"] != provider or not self._can_send(task, c):
                            continue
                        if self.upgrades_only:
                            if not c.execute("SELECT 1 FROM users WHERE id=? AND role='admin'", (uid,)).fetchone():
                                continue
                            if not task["target_mark"] and self.center.selections.check(c, task, submitted=True):
                                continue
                        completed += int(inboxes.confirm_indexed(self.center, c, task, entry))
            except (ValueError, PermissionError, sqlite3.Error):
                continue
        return completed

    def tick(self, limit=8):
        if not (self.enabled or self.upgrades_only) or self._stop.is_set():
            return 0
        self.center.upgrades.poll()
        # Fair across accounts, one send per service per cycle. Never let slow
        # confirmations block a different account behind all historical tasks.
        with self.db.user_db() as c:
            due = c.execute(
                "WITH due AS (SELECT t.user_id,t.task_id,t.provider,t.priority,t.not_before,t.id,"
                "ROW_NUMBER() OVER(PARTITION BY t.user_id,t.provider,t.state IN ('submitted','running','downloaded') "
                "ORDER BY t.priority DESC,t.legacy_order IS NULL,t.legacy_order,t.id) AS seq "
                "FROM download_tasks t JOIN users u ON u.id=t.user_id WHERE u.is_disabled=0 "
                "AND (u.role='admin' OR u.can_download=1) AND t.migration_hold=0 AND t.paused=0 AND t.not_before<=? "
                "AND (?=1 OR NOT EXISTS (SELECT 1 FROM download_confirmations x WHERE x.task_id=t.task_id)) "
                "AND (?=0 OR (u.role='admin' AND ((t.target_mark<>'' AND t.upgrade_grant<>'') "
                "OR (t.origin='pool' AND t.target_mark='' AND EXISTS (SELECT 1 FROM download_confirmations x "
                "JOIN download_selection_permissions g ON g.user_id=x.user_id AND g.grant_id=x.grant_id "
                "WHERE x.task_id=t.task_id AND x.user_id=t.user_id))))) "
                "AND t.state IN (" + ",".join("?" for _ in STATUSES) + ")) "
                "SELECT user_id,task_id FROM due WHERE seq=1 ORDER BY not_before,id LIMIT ?",
                (int(time.time()), int(self.upgrades_only), int(self.upgrades_only), *STATUSES, min(25, max(1, limit))),
            ).fetchall()
        attempts = 0
        for uid, task_id in due:
            if self._stop.is_set():
                break
            try:
                self.step(uid, task_id)
                attempts += 1
            except (ValueError, PermissionError, sqlite3.Error):
                continue
        return attempts

    def _can_send(self, task, c=None):
        if self._stop.is_set():
            return False
        if self.upgrades_only:
            if task["migration_hold"]:
                return False
            if task["target_mark"]:
                return bool(task["upgrade_grant"])
            if task["origin"] != "pool":
                return False
            if c is None:
                with self.db.user_db() as conn:
                    return self._can_send(task, conn)
            return bool(c.execute(
                "SELECT 1 FROM download_confirmations x JOIN download_selection_permissions g "
                "ON g.user_id=x.user_id AND g.grant_id=x.grant_id JOIN users u ON u.id=x.user_id "
                "WHERE u.role='admin' AND u.is_disabled=0 AND x.task_id=? AND x.user_id=?",
                (task["task_id"], task["user_id"]),
            ).fetchone())
        if self.enabled and task["origin"] == "pool":
            # A change of deployment mode must not turn a restricted approval
            # into an unrestricted one. Do this for direct step() as well.
            if c is None:
                with self.db.user_db() as conn:
                    return self._can_send(task, conn)
            return not c.execute("SELECT 1 FROM download_confirmations WHERE task_id=?",
                                 (task["task_id"],)).fetchone()
        return self.enabled

    def _in_library(self, task):
        visible, args = source_condition(inventory_scope(self.db, task["user_id"]))
        # Require a unique item with a real online source. Never probe a file or
        # a remote mount, and do not trust names for matching.
        with self.db.catalog_db() as c:
            rows = c.execute(
                "SELECT DISTINCT ci.id FROM catalog_items ci JOIN catalog_sources cs ON ci.id=cs.item_id "
                "WHERE (ci.canonical_key=? OR (ci.number=? AND ci.number<>'')) AND cs.is_online=1 AND " + visible +
                " AND lower(cs.file_path) NOT GLOB '*.part' AND lower(cs.file_path) NOT GLOB '*.tmp' "
                "AND lower(cs.file_path) NOT GLOB '*.downloading' LIMIT 2",
                (task["canonical_key"], task["canonical_key"], *args),
            ).fetchall()
        if len(rows) == 1 and rows[0][0] not in self.center.smart_groups.get_hidden_item_ids(user_id=task["user_id"]):
            return rows[0][0]
        return None

    def _validate_reservation(self, task):
        """Refuse a stale reservation after waiting for a plugin reload.

        The grant, source proof, receiver or library may have changed since
        the request was reserved. Never hold the database lock during I/O.
        """
        uid = task["user_id"]
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = q.get_task(c, uid, task["task_id"])
            if (current["revision"] != task["revision"] or current["state"] != "sending"
                    or current["request_id"] != task["request_id"] or current["migration_hold"]):
                return current
            ref, provider = current["account_ref"], current["provider"]
            if (account(c, uid, provider).get("account_ref") != ref or not ref
                    or task_destination(c, current, ref) != current["folder_id"]):
                return _delay(c, current, 300, state="waiting_destination", issue="folder_changed")
            if not current["target_mark"]:
                issue = "selection_permission"
                if self._can_send(current, c):
                    issue = self.center.selections.check(c, current) if self.upgrades_only else ""
                if issue == "selection_wait":
                    return _delay(c, current, 90, state="queued", issue=issue)
                if issue:
                    return _delay(c, current, 0, state="failed", issue=issue)
                seen = editions.for_task(self.center, c, current)
                if seen and seen.ambiguous:
                    return _delay(c, current, 0, state="failed", issue="intent_changed")
                if (seen.present if seen else self._in_library(current)):
                    return _delay(c, current, 0, state="needs_review", issue="already_owned")
                return None
            if self._can_send(current, c):
                issue = self.center.upgrades.check(c, current)
            else:
                issue = "upgrade_wait"
            if not issue:
                seen = self.center.upgrades.edition(uid, current["canonical_key"], current["target_mark"],
                                                    current["original_item_id"])
                if not seen:
                    issue = "upgrade_changed"
                elif seen.online:
                    return _delay(c, current, 0, state="completed", item_id=seen.item_id, progress=100,
                                  issue="upgrade_owned")
                elif seen.present:
                    issue = "upgrade_offline"
            if issue == "upgrade_wait":
                return _delay(c, current, 90, state="queued", issue=issue)
            if issue:
                return _delay(c, current, 0, state="failed", issue=issue)
        return None

    def step(self, uid, task_id, *, check_revision=None):
        manual = check_revision is not None
        with self.db.user_db() as c:
            q.check_user(c, uid)
            task = q.get_task(c, uid, task_id)
        provider = task["provider"]
        access = self.center.access
        with access.guard(uid, provider):
            if manual:
                if task["revision"] != check_revision or "check" not in q.actions(task):
                    raise ValueError("请刷新后再核对。")
            elif (not self._can_send(task) or task["not_before"] > time.time()
                  or task["state"] not in STATUSES or task["migration_hold"] or task["paused"]):
                return task
            upgrade = bool(task["target_mark"])
            with self.db.user_db() as probe:
                intent = None if upgrade else editions.for_task(self.center, probe, task)
            iid = None if upgrade or intent else self._in_library(task)
            query = task["state"] in TRACKED or task["state"] == "needs_review"
            entry = self.center.plugins.download_providers().get(provider)
            scoped_selection = self.upgrades_only and not upgrade and task["origin"] == "pool"
            if scoped_selection and not query:
                with self.db.user_db() as c:
                    if self.center.selections.check(c, task):
                        entry = None
            if entry and not query and not iid and task["state"] in ("waiting_quota", "waiting_space"):
                with self.db.user_db() as c:
                    bound = account(c, uid, provider)
                    changed = q.receiver_changed(c, task, entry)
                if not changed and bound.get("state") in ("waiting_quota", "waiting_space"):
                    try:
                        # Refresh account availability, never bind a new identity in the background.
                        access.status(uid, provider, interactive=False)
                    except Unavailable:
                        pass
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                q.check_user(c, uid)
                fresh = q.get_task(c, uid, task_id)
                if task["revision"] != fresh["revision"] or task["provider"] != fresh["provider"]:
                    raise ValueError("任务已变化，请刷新后再核对。")
                if not manual and fresh["not_before"] > time.time():
                    return fresh
                if scoped_selection:
                    issue = self.center.selections.check(c, task, submitted=query)
                    if issue:
                        if query:
                            return _delay(c, task, 300, issue="query_later")
                        if issue == "selection_wait":
                            return _delay(c, task, 90, issue=issue)
                        return _delay(c, task, 0, state="failed", issue=issue)
                if task["state"] == "downloaded":
                    linked, issue = inboxes.match(self.center, c, task, entry)
                    if linked:
                        return _delay(c, task, 0, item_id=linked, state="completed", progress=100, issue="")
                    return _delay(c, task, 300, issue=issue)
                if upgrade and not query:
                    seen = self.center.upgrades.edition(uid, task["canonical_key"], task["target_mark"],
                                                        task["original_item_id"])
                    if seen and seen.online:
                        return _delay(c, task, 0, item_id=seen.item_id, state="completed", progress=100,
                                      issue="" if query else "upgrade_owned")
                    if not query:
                        issue = ("upgrade_changed" if not seen else "upgrade_offline" if seen.present
                                 else self.center.upgrades.check(c, task, before_reservation=True))
                        if issue == "upgrade_recheck":
                            if task["issue"] != issue:
                                return _delay(c, task, 90, issue=issue)
                            # Keep the first missed proof's timestamp. Revisiting this
                            # row while a refresh is unavailable cannot make it newer.
                            c.execute("UPDATE download_tasks SET not_before=? WHERE task_id=? AND revision=?",
                                      (int(time.time()) + 90, task_id, task["revision"]))
                            return task
                        if issue == "upgrade_wait":
                            return _delay(c, task, 90, issue=issue)
                        if issue:
                            return _delay(c, task, 0, state="failed", issue=issue)
                if intent:
                    if not query and intent.ambiguous:
                        return _delay(c, task, 0, state="failed", issue="intent_changed")
                    if not query and intent.present:
                        return _delay(c, task, 0, state="needs_review", issue="already_owned")
                    if intent.online:
                        iid = intent.item_id
                if iid and not query:
                    return _delay(c, task, 0, state="needs_review", issue="already_owned")
                if query and not task["remote_id"]:
                    if manual and upgrade:
                        linked, _ = inboxes.match(self.center, c, task, entry, manual_target=True)
                        if linked:
                            return q.update(c, task, "checked_inventory", item_id=linked, state="completed",
                                            checked_at=int(time.time()), issue="owned_unconfirmed", not_before=0)
                    return _delay(c, task, 300)
                bound = account(c, uid, provider)
                if not q.matches(c, uid, provider, entry):
                    return _delay(c, task, 300, issue="unavailable")
                if entry.get("authorization") == "account" and not c.execute(
                        "SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (uid,)).fetchone():
                    return _delay(c, task, 300, issue="access")
                if q.receiver_changed(c, task, entry):
                    return _delay(c, task, 300, issue="receiver_changed")
                ref = bound.get("account_ref")
                if not ref or (task["account_ref"] and ref != task["account_ref"]) or bound["state"] not in BOUND:
                    if query:
                        return _delay(c, task, 300, issue="waiting_login")
                    return _delay(c, task, 300, state="waiting_login", issue="")
                if not query:
                    target = task_destination(c, task, ref)
                    if not target:
                        return _delay(c, task, 120, state="waiting_destination", issue="")
                    if task["folder_id"] and task["folder_id"] != target:
                        return _delay(c, task, 300, state="waiting_destination", issue="folder_changed")
                    if not task["uri"] or q.resource_key(task["uri"]) != task["resource_id"]:
                        return _delay(c, task, 0, state="waiting_resource", issue="")
                    if "protocols" in entry:
                        from server.downloads.selections import protocol
                        if protocol(task["uri"]) not in entry["protocols"]:
                            return _delay(c, task, 300, issue="unsupported_protocol")
                    if bound["state"] != "ready":
                        return _delay(c, task, 300, state=bound["state"], issue="")
                    if not self._can_send(task, c):
                        return task
                    task = q.update(c, task, "reserve", state="sending", account_ref=ref, folder_id=target,
                                    request_id=task["request_id"] or secrets.token_hex(16), issue="")
                    inboxes.pin(c, task)
                elif not task["request_id"]:
                    return _delay(c, task, 300, state="needs_review", issue="")
            payload = {k: task[k] for k in ("request_id", "task_id", "account_ref", "resource_id", "canonical_key")}
            if query:
                payload["remote_id"] = task["remote_id"]
            else:
                payload.update(uri=task["uri"], destination=task["folder_id"], destination_key=task["destination_key"])
            try:
                access._unchanged(provider, entry)
                if (upgrade or scoped_selection or intent) and not query:
                    stopped = self._validate_reservation(task)
                    if stopped is not None:
                        return stopped
                response = call(entry, "query" if query else "submit", uid, **payload)
            except Unavailable:
                response = dict(state="unavailable")
            changes = _receipt(task, response, query=query)
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                current = q.get_task(c, uid, task_id)
                if (current["request_id"] != task["request_id"] or current["state"] != task["state"]
                        or current["migration_hold"]):
                    return current
                if not query and response.get("state") == "not_accepted" and current["revision"] == task["revision"]:
                    next_task = order_routes.handle_rejection(self.center, c, current, response)
                    if next_task:
                        return next_task
                delay = {"waiting_quota": 1800, "waiting_space": 900, "waiting_login": 300,
                         "downloaded": 180, "needs_review": 600}.get(changes.get("state"), 60)
                if changes.get("state") == "downloaded":
                    linked, issue = inboxes.match(self.center, c, {**current, **changes}, entry, fresh=True)
                    if linked:
                        changes.update(item_id=linked, state="completed", issue="")
                    else:
                        changes["issue"] = issue
                return _delay(c, current, delay, **changes)
