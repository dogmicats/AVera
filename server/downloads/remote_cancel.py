"""An explicit owner-confirmed operation. A local dismissal never reaches this module."""
from __future__ import annotations

import hmac
import secrets
import time

from server.downloads import queue as q, observation as obs
from server.downloads.providers import Unavailable, counter
from server.downloads.upgrades import _operator

_KEY = secrets.token_bytes(32)


def _authorized(center, c, task):
    if not center.dispatch._can_send(task, c):
        return False
    if not center.dispatch.upgrades_only:
        return True
    uid = task["user_id"]
    if not c.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (uid,)).fetchone():
        return False
    if not task["target_mark"]:
        return not center.selections.check(c, task, submitted=True)
    from server.downloads.upgrades import key_for
    try:
        key = key_for(uid, task["origin"], task["target_mark"])
        _, grant = center.upgrades._authorized(c, key, task["upgrade_grant"])
        center.upgrades._check_route(c, uid, grant, task, existing=True)
    except (PermissionError, ValueError):
        return False
    return True


def option(center, c, task, entry):
    if (not entry or entry.get("supports_cancel") is not True
            or entry.get("cancel_scope") not in ("intermediate", "cloud")
            or task["state"] not in obs.LIVE or task["legacy_order"] is not None
            or not task["provider_plugin"] or not entry.get("revision")
            or task["issue"] in ("cancel_pending", "cancel_unknown")
            or not obs.linked(c, task, entry)):
        return None
    uid, tid = task["user_id"], task["task_id"]
    if (not _authorized(center, c, task)
            or not c.execute("SELECT 1 FROM download_receiver_pins WHERE task_id=? AND revision=?",
                             (tid, entry["revision"])).fetchone()
            or not c.execute("SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? "
                             "AND revision=? AND state=?", (uid, tid, task["revision"], task["state"])).fetchone()
            or not c.execute("SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? "
                             "AND event='reserve' AND state='sending' AND revision<?",
                             (uid, tid, task["revision"])).fetchone()
            or c.execute("SELECT 1 FROM download_cancel_requests WHERE task_id=?", (tid,)).fetchone()
            or c.execute("SELECT 1 FROM download_tasks WHERE provider=? AND account_ref=? AND remote_id=? "
                         "AND task_id<>?", (task["provider"], task["account_ref"], task["remote_id"], tid)).fetchone()):
        return None
    if obs.previous(c, task, entry).get("retry_after", 0) > time.time():
        return None
    scope = entry["cancel_scope"]
    proof = q.digest(obs.binding(task, entry), task["revision"], task["resource_id"], task["folder_id"], scope)
    return dict(scope=scope, confirmation=hmac.digest(_KEY, proof.encode(), "sha256").hex())


def exact(task, reply):
    return (obs.matches_order(task, reply)
            and all(task[k] and task[k] == reply.get(k) for k in ("account_ref", "remote_id", "request_id")))


def result(c, task, entry, reply, *, query=False):
    """A request acknowledgement is not cancellation and never proves capacity."""
    if task["issue"] not in ("cancel_pending", "cancel_unknown"):
        return None
    saved = c.execute("SELECT scope,binding FROM download_cancel_requests WHERE task_id=?",
                      (task["task_id"],)).fetchone()
    if not saved or saved[1] != obs.binding(task, entry):
        return None
    if query and reply.get("state") == "downloaded" and exact(task, reply) and obs.settled(reply):
        c.execute("UPDATE download_cancel_requests SET status='downloaded' WHERE task_id=?", (task["task_id"],))
        return None
    status = "unknown"
    if exact(task, reply) and reply.get("scope") == saved[0]:
        if (reply.get("confirmed") is True and obs.settled(reply)
                and (reply["state"] == "cancelled" or query and reply["state"] == "failed"
                     and reply.get("issue") == "remote_cancelled")):
            status = "confirmed"
        elif reply["state"] in ("cancelling", "cancel_requested"):
            status = "pending"
    c.execute("UPDATE download_cancel_requests SET status=? WHERE task_id=?", (status, task["task_id"]))
    if status == "confirmed":
        return dict(state="cancelled", issue="remote_cancelled")
    return dict(issue="cancel_" + status)


def request(center, uid, tid, *, revision, confirm, confirmation, automatic=False):
    from server.downloads import rotation
    _operator()
    if confirm is not True or not confirmation:
        raise ValueError

    def validate(c, task, entry):
        q.check_user(c, uid)
        current = option(center, c, task, entry)
        if (task["revision"] != revision or not current
                or not hmac.compare_digest(current["confirmation"], confirmation)):
            raise ValueError
        return current["scope"]

    with center.db.user_db() as c:
        c.execute("BEGIN")
        task = q.get_task(c, uid, tid)
        pid = task["provider"]
    entry = center.plugins.download_providers().get(pid)
    with center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        task = q.get_task(c, uid, tid)
        scope = validate(c, task, entry)
        lease = obs.reserve(c, task, entry, manual=False)
        if not lease:
            raise ValueError

    try:
        center.access._unchanged(pid, entry)
        reply = center.dispatch.calls.invoke(entry, "query", task, obs.POLL_TIMEOUT)
    except Unavailable:
        reply = {"state": "unavailable"}
    with center.plugins._installation_lock, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        current = q.get_task(c, uid, tid)
        if not obs.finish(c, current, entry, lease):
            raise ValueError
        center.access._unchanged(pid, entry)
        validate(c, current, entry)
        verified = (exact(current, reply) and obs.fresh_reply(reply) and reply.get("state") == current["state"]
                    and reply.get("cancel_scope") == scope and reply.get("can_cancel") is True
                    and obs.percent(reply.get("progress")) != 100)
        if verified and automatic:
            try:
                rotation.arm(center, c, current, entry, reply)
            except (ValueError, PermissionError):
                verified = False
        if not verified:
            # Do not turn a stale or conflicting preflight into permission to stop anything.
            if automatic:
                # Commit the break in the observation window even though no
                # cancellation was made. A later zero starts a new interval.
                c.execute("UPDATE download_observations SET baseline=0,status='unknown' "
                          "WHERE task_id=? AND binding=?", (tid, obs.binding(current, entry)))
                c.execute("DELETE FROM download_lane_samples WHERE user_id=? AND provider=?", (uid, pid))
            if wait := counter(reply.get("retry_after")):
                c.execute("UPDATE download_observations SET retry_after=? WHERE task_id=?",
                          (min(int(time.time()) + wait, 2**53-1), tid))
            reserved = None
        else:
            c.execute("INSERT INTO download_cancel_requests VALUES(?,?,?,?,?)",
                      (tid, obs.binding(current, entry), scope, "unknown", int(time.time())))
            # A crash after this commit leaves only check available. Never replay the request.
            reserved = q.update(c, current, "cancel_requested", issue="cancel_unknown",
                                not_before=int(time.time()) + obs.POLL_LEASE)
    if not reserved:
        raise ValueError
    try:
        center.access._unchanged(pid, entry)
        with center.db.user_db() as c:
            c.execute("BEGIN")
            q.check_user(c, uid)
            current = q.get_task(c, uid, tid)
            if (current["revision"] != reserved["revision"] or not _authorized(center, c, current)
                    or automatic and (center.dispatch._stop.is_set() or not rotation.authorized(c, current, entry))
                    or not obs.linked(c, current, entry)
                    or obs.binding(current, entry) != obs.binding(reserved, entry)):
                raise ValueError
        answer = center.dispatch.calls.invoke(entry, "cancel", reserved, obs.POLL_TIMEOUT,
                                              scope=scope, delete_files=False, **({"rotation": True} if automatic else {}))
    except Unavailable:
        answer = {"state": "unavailable"}
    with center.plugins._installation_lock, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        current = q.get_task(c, uid, tid)
        q.check_user(c, uid)
        center.access._unchanged(pid, entry)
        if current["revision"] == reserved["revision"] and obs.linked(c, current, entry):
            changes = result(c, current, entry, answer)
            changes = rotation.resolve(c, current, entry, answer, changes)
            if changes and changes["issue"] != current["issue"]:
                current = q.update(c, current, "cancel_result", **changes)
        return q.present(current)
