"""One durable reservation per task. Provider calls run without SQLite write locks."""
from __future__ import annotations

import datetime as dt
import logging
import math
import secrets
import sqlite3
import threading
import time
from contextlib import nullcontext


from server.downloads import rotation, editions, inboxes, observation as obs, order_routes, queue as q, remote_cancel
from server.downloads.providers import BOUND, ReceiptCalls, Unavailable, account, call, task_destination
from server.ingest.inventory import inventory_scope, source_condition

log = logging.getLogger(__name__)
TRACKED = {"submitted", "running", "downloaded"}
FRESH = q.WAIT - {"waiting_resource"}
RETRYABLE = {"waiting_login", "waiting_quota", "waiting_space"}
STATUSES = sorted(TRACKED | FRESH)


def _delay(c, task, seconds, **changes):
    """A poll without a visible change must not grow the history or stale the UI."""
    next_at = int(time.time()) + seconds
    if (task["issue"] in ("cancel_pending", "cancel_unknown") and changes.get("state", task["state"]) in obs.LIVE
            and changes.get("issue") not in ("cancel_pending", "cancel_unknown")):
        # A temporary disconnect must not reopen the cancellation or dismissal actions.
        changes["issue"] = task["issue"]
    if all(task[key] == value for key, value in changes.items()):
        checked = int(time.time())
        c.execute("UPDATE download_tasks SET checked_at=?,not_before=? WHERE task_id=? AND revision=?",
                  (checked, next_at, task["task_id"], task["revision"]))
        return {**task, "checked_at": checked, "not_before": next_at}
    return q.update(c, task, "refresh", checked_at=int(time.time()), not_before=next_at, **changes)


def _progress(value):
    if type(value) not in (float, int) or not 0 <= value <= 100 or not math.isfinite(value):
        return None
    return int(value)


def _receipt(task, answer, *, query):
    """Normalize provider replies for display. Failover requires separate raw evidence."""
    state, accepted = answer.get("state"), task["remote_id"]
    if not obs.matches_order(task, answer):
        return dict(state="needs_review", issue="")
    if state in TRACKED:
        try:
            remote = q.remote_identifier(answer.get("remote_id", accepted))
        except ValueError:
            return dict(state="needs_review", issue="")
        if (accepted and remote != accepted) or (not query and answer.get("accepted") is False):
            return dict(state="needs_review", issue="")
        if state == "downloaded" and not obs.settled(answer):
            return dict(state="needs_review", remote_id=remote, issue="")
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
    if query and state == "failed" and accepted:
        if not obs.settled(answer):
            return dict(state="needs_review", issue="")
        try:
            remote = q.remote_identifier(answer.get("remote_id", accepted))
        except ValueError:
            return dict(state="needs_review", issue="")
        if remote == accepted:
            issue = answer.get("issue")
            if issue not in ("remote_failed", "remote_timeout", "remote_deleted", "remote_cancelled"):
                issue = "remote_failed"
            return dict(state="failed", remote_id=remote, issue=issue)
    # Waiting makes an order sendable again; failure allows its owner to
    # release the reservation. Neither is safe when acceptance is ambiguous.
    if (not query and not accepted and not answer.get("remote_id")
            and state in (*RETRYABLE, "waiting_resource", "failed")
            and answer.get("accepted", False) is False and answer.get("file_created", False) is False
            and obs.settled(answer)):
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
        self.calls = ReceiptCalls()
        self._checking = set()
        self._sending = {}
        self._flight_lock = threading.Lock()

    def start(self):
        if (self.enabled or self.upgrades_only) and not self._worker:
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name="avera-download-center", daemon=True)
            self._worker.start()

    def close(self):
        self._stop.set()
        deadline = time.monotonic() + 20
        if self._worker:
            self._worker.join(timeout=20)
            if not self._worker.is_alive():
                self._worker = None
        with self._flight_lock:
            sends = list(self._sending.values())
        if getattr(self, "_rotator", None):
            sends.append(self._rotator)
        for worker in sends:
            worker.join(max(0, deadline - time.monotonic()))

    def _background_check(self, uid, task_id):
        try:
            self.step(uid, task_id)
        except (ValueError, PermissionError, sqlite3.Error):
            pass
        except Exception as exc:
            log.warning("Download observation deferred (%s)", type(exc).__name__)
        finally:
            with self._flight_lock:
                self._checking.discard(task_id)

    def _schedule_check(self, uid, task_id):
        with self._flight_lock:
            if len(self._checking) >= 16 or task_id in self._checking or self._stop.is_set():
                return None
            self._checking.add(task_id)
        worker = threading.Thread(target=self._background_check, args=(uid, task_id),
                                  name="avera-observe", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            with self._flight_lock:
                self._checking.discard(task_id)
            return None
        return worker

    def _schedule_send(self, uid, pid, task_id):
        """One sender per binding. A busy receiver cannot freeze the scheduler.

        The existing durable reservation remains the only permission to submit.
        Sends have separate capacity from reads, and never time out into a retry.
        """
        key = uid, pid

        def run():
            try:
                if not self._stop.is_set():
                    self.step(uid, task_id)
            except (ValueError, PermissionError, sqlite3.Error):
                pass
            except Exception as exc:
                log.warning("Download processing deferred (%s)", type(exc).__name__)
            finally:
                with self._flight_lock:
                    self._sending.pop(key, None)

        with self._flight_lock:
            if self._stop.is_set() or key in self._sending or len(self._sending) >= 8:
                return None
            worker = threading.Thread(target=run, name="avera-transfer", daemon=True)
            self._sending[key] = worker
            try:
                worker.start()
            except RuntimeError:
                self._sending.pop(key, None)
                return None
        return worker

    def _run(self):
        # A library mapping can be corrected while a transfer is in flight
        # or while this service is down. Reconcile receipts without dispatch.
        try:
            self.reconcile_indexed()
            self.heal_failed_tasks()
        except Exception as exc:
            log.warning("Arrival check deferred (%s)", type(exc).__name__)
        while not self._stop.wait(15):
            try:
                self.tick(background=True)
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
                "WHERE t.state='downloaded' AND t.migration_hold=0 AND t.paused=0 "
                "AND (t.canonical_key LIKE 'RESOURCE:%' OR t.canonical_key LIKE 'NONSTD-%' OR EXISTS ("
                "SELECT 1 FROM download_inboxes b WHERE b.user_id=t.user_id AND b.provider=t.provider "
                "AND b.account_ref=t.account_ref AND b.folder_id=t.folder_id)) "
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

    def heal_failed_tasks(self, *, limit=100):
        if not self.enabled or self.upgrades_only or self._stop.is_set():
            return dict(moved=0, reconciled=0)
        moved = reconciled = 0
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute(
                "SELECT * FROM download_tasks WHERE state='failed' AND provider!='bridge' "
                "AND migration_hold=0 AND legacy_order IS NULL AND id>? ORDER BY id LIMIT ?",
                (getattr(self, "_heal_cursor", 0), max(1, int(limit))),
            ).fetchall()
            groups = {}
            for row in rows:
                groups.setdefault(row["user_id"], []).append(row)
            for uid, user_rows in groups.items():
                owned = self.center._owned_online_map(c, uid, [r["canonical_key"] for r in user_rows])
                for row in user_rows:
                    current = q.get_task(c, uid, row["task_id"])
                    if current["revision"] != row["revision"]:
                        continue
                    if (c.execute("SELECT 1 FROM download_order_routes WHERE user_id=? AND task_id=?",
                                  (uid, current["task_id"])).fetchone()
                            or c.execute("SELECT 1 FROM download_confirmations WHERE user_id=? AND task_id=?",
                                         (uid, current["task_id"])).fetchone()):
                        continue
                    if self.center._target_owned(owned, current)[1]:
                        action = "dismiss" if current["remote_id"] else "cancel"
                        if action in q.actions(current):
                            try:
                                q.mutate(c, user_id=uid, task_id=current["task_id"],
                                         revision=current["revision"], action=action)
                                reconciled += 1
                            except (ValueError, PermissionError):
                                continue
                    elif (current["provider"] == "thunder" and current["issue"] in ("remote_timeout", "remote_failed")
                          and not current["paused"]):
                        moved += bool(order_routes.failover_thunder_to_115(self.center, c, current, current["issue"]))
        # Advance past permanent manual-review failures so they cannot starve
        # later rows. The next empty pass restarts the bounded scan.
        self._heal_cursor = rows[-1]["id"] if rows else 0
        return dict(moved=moved, reconciled=reconciled)

    def tick(self, limit=12, *, background=False):
        if not (self.enabled or self.upgrades_only) or self._stop.is_set():
            return 0
        self.heal_failed_tasks()
        self.center.upgrades.poll()
        if self.upgrades_only:
            if background:
                with self._flight_lock:
                    if not getattr(self, "_rotator", None) or not self._rotator.is_alive():
                        self._rotator = threading.Thread(target=rotation.service, args=(self.center,),
                                                         daemon=True, name="download-rotation")
                        self._rotator.start()
            else:
                rotation.service(self.center)
        # Reap any orphaned `sending` rows whose worker thread exited unexpectedly.
        with self._flight_lock:
            active_keys = set(self._sending.keys())
        stale_cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=120)).isoformat().replace("+00:00", "Z")
        with self.db.user_db() as c:
            stuck = c.execute(
                "SELECT user_id, provider, task_id, revision FROM download_tasks "
                "WHERE state='sending' AND updated_at < ?",
                (stale_cutoff,),
            ).fetchall()
            for row in stuck:
                if (row["user_id"], row["provider"]) in active_keys:
                    continue
                # Another worker may have received a reply or already recovered it.
                if not c.in_transaction:
                    c.execute("BEGIN IMMEDIATE")
                current = c.execute(
                    "SELECT * FROM download_tasks WHERE user_id=? AND task_id=? AND revision=? "
                    "AND state='sending' AND updated_at < ?",
                    (row["user_id"], row["task_id"], row["revision"], stale_cutoff),
                ).fetchone()
                if current:
                    q.update(c, dict(current), "interrupted", state="needs_review", issue="send_interrupted")
        # Fair across accounts: at most one unsent send per service per cycle
        # (with blocked wait-issues deprioritized behind ready tasks), and up to
        # four least-recently-checked tracked queries per service so large
        # submitted queues never starve behind the oldest four tasks.
        with self.db.user_db() as c:
            due = c.execute(
                "WITH due AS (SELECT t.user_id,t.task_id,t.provider,t.priority,t.not_before,t.checked_at,t.id,"
                "(t.state IN ('submitted','running','downloaded')) AS is_tracked,"
                "(COALESCE(o.status='stalled' OR o.misses>0,0) AND t.state IN ('submitted','running')) AS slow,"
                "ROW_NUMBER() OVER(PARTITION BY t.user_id,t.provider,(t.state IN ('submitted','running','downloaded')),"
                "(COALESCE(o.status='stalled' OR o.misses>0,0) AND t.state IN ('submitted','running')) "
                "ORDER BY "
                "CASE WHEN t.state IN ('submitted','running','downloaded') THEN t.checked_at ELSE 0 END ASC,"
                "CASE WHEN t.state IN ('submitted','running','downloaded') THEN t.not_before ELSE 0 END ASC,"
                "CASE WHEN t.state NOT IN ('submitted','running','downloaded') "
                "AND t.issue IN ('upgrade_wait','upgrade_recheck','selection_wait') THEN 1 ELSE 0 END ASC,"
                "t.priority DESC,t.legacy_order IS NULL,t.legacy_order,t.id ASC) AS seq "
                "FROM download_tasks t JOIN users u ON u.id=t.user_id "
                "LEFT JOIN download_observations o ON o.task_id=t.task_id WHERE u.is_disabled=0 "
                "AND (t.state NOT IN ('submitted','running') OR o.task_id IS NULL "
                "OR (o.lease_until<=? AND o.retry_after<=?)) "
                "AND (u.role='admin' OR u.can_download=1) AND t.migration_hold=0 AND t.paused=0 AND t.not_before<=? "
                "AND (?=1 OR NOT EXISTS (SELECT 1 FROM download_confirmations x WHERE x.task_id=t.task_id)) "
                "AND (?=0 OR (u.role='admin' AND ((t.target_mark<>'' AND t.upgrade_grant<>'') "
                "OR (t.origin IN ('pool','saved') AND t.target_mark='' AND EXISTS (SELECT 1 FROM download_confirmations x "
                "JOIN download_selection_permissions g ON g.user_id=x.user_id AND g.grant_id=x.grant_id "
                "WHERE x.task_id=t.task_id AND x.user_id=t.user_id))))) "
                "AND t.state IN (" + ",".join("?" for _ in STATUSES) + ")) "
                "SELECT user_id,provider,task_id,is_tracked FROM due "
                "WHERE seq=1 OR (is_tracked=1 AND slow=0 AND seq<=4) "
                "ORDER BY seq ASC, checked_at ASC,not_before ASC,is_tracked ASC,id ASC LIMIT ?",
                (int(time.time()), int(time.time()), int(time.time()), int(self.upgrades_only),
                 int(self.upgrades_only), *STATUSES, min(25, max(1, limit))),
            ).fetchall()
        attempts = 0
        workers = []
        for uid, pid, task_id, tracked in due:
            if self._stop.is_set():
                break
            try:
                if tracked or background:
                    worker = (self._schedule_check(uid, task_id) if tracked
                              else self._schedule_send(uid, pid, task_id))
                    if worker:
                        workers.append(worker)
                        attempts += 1
                    continue
                self.step(uid, task_id)
                attempts += 1
            except (ValueError, PermissionError, sqlite3.Error):
                continue
        # Only collect fast replies, never wait out an individual network timeout on this loop.
        deadline = time.monotonic() + 0.45
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))
        return attempts

    def _can_send(self, task, c=None):
        if self._stop.is_set():
            return False
        if self.upgrades_only:
            if task["migration_hold"]:
                return False
            if task["target_mark"]:
                return bool(task["upgrade_grant"])
            if task["origin"] not in ("pool", "saved"):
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
        if self.enabled and task["origin"] in ("pool", "saved"):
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

    def _validate_reservation(self, task, entry):
        """Refuse a stale reservation after waiting for a plugin reload.

        The grant, source proof, receiver or library may have changed since
        the request was reserved. Never hold the database lock during I/O.
        """
        uid = task["user_id"]
        latest = self.center.plugins.download_providers().get(task["provider"])
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = q.get_task(c, uid, task["task_id"])
            if (current["revision"] != task["revision"] or current["state"] != "sending"
                    or current["request_id"] != task["request_id"] or current["migration_hold"]):
                return current
            ref, provider = current["account_ref"], current["provider"]
            try:
                q.check_user(c, uid)
            except PermissionError:
                issue = "upgrade_permission" if current["target_mark"] else "selection_permission"
                return _delay(c, current, 0, state="failed", issue=issue)
            if entry.get("authorization") == "account" and not c.execute(
                    "SELECT 1 FROM users WHERE id=? AND role='admin'", (uid,)).fetchone():
                return _delay(c, current, 300, state="queued", issue="access")
            bound = account(c, uid, provider)
            if (not latest or latest["handler"] is not entry["handler"]
                    or q.receiver_changed(c, current, latest) or not q.matches(c, uid, provider, latest)):
                return _delay(c, current, 300, state="queued", issue="receiver_changed")
            if not ref or bound.get("account_ref") != ref or bound.get("state") not in BOUND:
                return _delay(c, current, 300, state="waiting_login", issue="")
            if task_destination(c, current, ref) != current["folder_id"]:
                return _delay(c, current, 300, state="waiting_destination", issue="folder_changed")
            if bound["state"] != "ready":
                return _delay(c, current, 300, state=bound["state"], issue="")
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
        if task["issue"] == "stopped_verified":
            return task
        provider = task["provider"]
        access = self.center.access
        query = task["state"] in TRACKED or task["state"] == "needs_review"
        if manual and task["state"] == "completed" and task["issue"] == "owned_unconfirmed":
            from server.downloads import reconcile
            return reconcile.late_check(self, uid, task_id, check_revision)
        if manual and task["state"] == "needs_review":
            from server.downloads import reconcile
            if reconcile._eligible(task):
                task = self.center.reconciliation.check(uid, task_id, check_revision, manual=True)
                if task["state"] == "completed":
                    return task
        with nullcontext() if query else access.guard(uid, provider):
            if manual:
                if task["revision"] != check_revision or "check" not in q.actions(task):
                    raise ValueError("请刷新后再核对。")
            elif (not self._can_send(task) or task["not_before"] > time.time()
                  or task["state"] not in STATUSES or task["migration_hold"] or task["paused"]):
                return task
            upgrade = bool(task["target_mark"])
            with self.db.user_db() as probe:
                intent = None if upgrade or query else editions.for_task(self.center, probe, task)
            iid = None if upgrade or intent or query else self._in_library(task)
            entry = self.center.plugins.download_providers().get(provider)
            scoped_selection = self.upgrades_only and not upgrade and task["origin"] in ("pool", "saved")
            inventory = None
            if task["state"] == "downloaded" or task["issue"] == "library_missing":
                inventory = inboxes.refresh(self.center, task, entry)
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
                task = fresh
                if not manual and fresh["not_before"] > time.time():
                    return fresh
                if scoped_selection:
                    issue = self.center.selections.check(c, task, submitted=query)
                    if issue:
                        if task["issue"] == "library_missing":
                            return task
                        if query:
                            return _delay(c, task, 300, issue="query_later")
                        if issue == "selection_wait":
                            return _delay(c, task, 90, issue=issue)
                        return _delay(c, task, 0, state="failed", issue=issue)
                if task["state"] == "downloaded" or task["issue"] == "library_missing":
                    updated, issue = inboxes.check_indexed(self.center, c, task, entry, inventory=inventory)
                    if updated["state"] != "downloaded":
                        return updated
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
                    # A version-only magnet can have a display label derived
                    # from the work number. Keep its existing explicit check.
                    if manual and upgrade and reconcile.version_only(c, task, entry):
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
                    if entry.get("rotation") and rotation.throttle(c, task, entry):
                        return _delay(c, task, 60)
                    if entry.get("queue_scope") and obs.queues(c, uid, {provider: entry})[0]:
                        return _delay(c, task, 60)
                    if entry.get("queue_scope") and obs.saturated(c, uid, provider, entry):
                        return _delay(c, task, 60, issue="queue_full" if not task["issue"] else task["issue"])
                    task = q.update(c, task, "reserve", state="sending", account_ref=ref, folder_id=target,
                                    request_id=task["request_id"] or secrets.token_hex(16), issue="")
                    inboxes.pin(c, task)
                elif not task["request_id"]:
                    return _delay(c, task, 300, state="needs_review", issue="")
                elif not obs.linked(c, task, entry):
                    return _delay(c, task, 300, issue="query_later")
                else:
                    lease = obs.reserve(c, task, entry, manual)
                    if not lease:
                        return task
            payload = {k: task[k] for k in ("request_id", "task_id", "account_ref", "resource_id", "canonical_key")}
            if query:
                payload["remote_id"] = task["remote_id"]
            else:
                payload.update(uri=task["uri"], destination=task["folder_id"], destination_key=task["destination_key"])
            try:
                try:
                    access._unchanged(provider, entry)
                    if not query:
                        stopped = self._validate_reservation(task, entry)
                        if stopped is not None:
                            return stopped
                    if query:
                        response = self.calls.invoke(entry, "query", task, obs.POLL_TIMEOUT)
                    else:
                        response = call(entry, "submit", uid, **payload)
                except Unavailable:
                    response = dict(state="unavailable")
                if query:
                    result = self._observed(task, entry, lease, response)
                    return self._arrival(result, entry)
                changes = _receipt(task, response, query=False)
                with self.db.user_db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    current = q.get_task(c, uid, task_id)
                    if (current["request_id"] != task["request_id"] or current["state"] != task["state"]
                            or current["migration_hold"]):
                        return current
                    if not query and response.get("state") in ("not_accepted", "failed") and current["revision"] == task["revision"]:
                        next_task = order_routes.handle_rejection(self.center, c, current, response)
                        if (not next_task and self.enabled and not self.upgrades_only and not current["remote_id"]
                                and not response.get("remote_id") and response.get("accepted") is False
                                and response.get("file_created", False) is False and obs.settled(response)
                                and obs.matches_order(current, response)):
                            next_task = order_routes.failover_thunder_to_115(
                                self.center, c, current, response.get("reason") or response.get("issue") or "add_failed")
                        if next_task:
                            return next_task
                    delay = {"waiting_quota": 1800, "waiting_space": 900, "waiting_login": 300,
                             "downloaded": 180, "needs_review": 600}.get(changes.get("state"), 60)
                    result = _delay(c, current, delay, **changes)
                return self._arrival(result, entry)
            except Exception:
                if not query:
                    try:
                        with self.db.user_db() as c:
                            c.execute("BEGIN IMMEDIATE")
                            current = q.get_task(c, uid, task_id)
                            if current and current["state"] == "sending" and current["request_id"] == task["request_id"]:
                                _delay(c, current, 300, state="needs_review", issue="send_interrupted")
                    except Exception:
                        pass
                raise

    def _arrival(self, task, entry):
        # Persist the cloud receipt before any mount I/O. A crash here leaves a
        # downloaded order for the next poll, never a sendable reservation.
        if task["state"] != "downloaded":
            return task
        inventory = inboxes.refresh(self.center, task, entry)
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, task["user_id"])
            current = q.get_task(c, task["user_id"], task["task_id"])
            if current["revision"] != task["revision"]:
                return current
            updated, issue = inboxes.check_indexed(self.center, c, current, entry, inventory=inventory)
            if updated["state"] != "downloaded":
                return updated
            return _delay(c, current, 180, issue=issue)

    def _observed(self, task, entry, lease, answer):
        uid, pid = task["user_id"], task["provider"]
        # Snapshot the current instance before taking a database writer lock.
        latest = self.center.plugins.download_providers().get(pid)
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = q.get_task(c, uid, task["task_id"])
            if not obs.finish(c, task, entry, lease):
                return current
            q.check_user(c, uid)
            if (task["state"] == "needs_review" and current["state"] == "completed"
                    and current["issue"] == "owned_unconfirmed" and current["revision"] == task["revision"]+1
                    and latest and latest["handler"] is entry["handler"]
                    and obs.binding(current, latest) == obs.binding(task, entry)):
                from server.downloads import reconcile
                reconcile.record_late(self.center, c, current, latest, answer)
                return current
            if (self._stop.is_set() or current["revision"] != task["revision"]
                    or current["state"] != task["state"] or not latest or latest["handler"] is not entry["handler"]
                    or obs.binding(current, latest) != obs.binding(task, entry) or not obs.linked(c, current, latest)):
                return current
            prior = obs.previous(c, task, entry)
            if (not obs.matches_order(task, answer)
                    or answer.get("remote_id", task["remote_id"]) != task["remote_id"]
                    or not obs.fresh_reply(answer, after=prior["sampled"])):
                answer = {"state": "unavailable"}
            if answer.get("state") in obs.LIVE:
                rotation.record(c, current, entry, answer)
            changes = remote_cancel.result(c, task, entry, answer, query=True)
            changes = rotation.resolve(c, current, entry, answer, changes)
            if changes is None:
                changes = _receipt(task, answer, query=True)
            effective = changes.get("state", task["state"])
            if effective == "failed" and changes.get("issue") in order_routes.REMOTE_FAILURES:
                # _receipt fills missing identifiers and normalizes unknown issues
                # for display. Neither default constitutes a terminal receipt.
                if (answer.get("remote_id") != current["remote_id"] or answer.get("issue") != changes["issue"]
                        or answer.get("file_created", False) is not False):
                    changes = dict(state="needs_review", issue="")
                    effective = "needs_review"
            if effective in obs.LIVE:
                delay = obs.record(c, task, entry, answer)
                obs.snapshot(c, task, entry, answer)
            else:
                delay = 180 if effective == "downloaded" else 600
                if effective == "needs_review" and (task["state"] == "needs_review" or answer.get("retry_after")):
                    # Allow a first explicit check after ambiguity. Collapse repeated
                    # manual requests and retain any receiver-specified cooldown.
                    obs.record(c, task, entry, answer)
                else:
                    c.execute("DELETE FROM download_observations WHERE task_id=?", (task["task_id"],))
                if entry.get("queue_scope"):
                    c.execute("DELETE FROM download_queue_evidence WHERE user_id=? AND provider=?", (uid, pid))
            if effective == "failed" and changes.get("issue") in order_routes.REMOTE_FAILURES:
                moved = order_routes.handle_remote_failure(self.center, c, current, changes["issue"], automatic=True)
                if (not moved and self.enabled and not self.upgrades_only
                        and changes["issue"] in ("remote_timeout", "remote_failed")):
                    moved = order_routes.failover_thunder_to_115(self.center, c, current, changes["issue"])
                if moved:
                    return moved
            return _delay(c, current, delay, **changes)
