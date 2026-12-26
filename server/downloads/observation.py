"""Bounded evidence from existing receipt queries. No I/O to providers on the list path."""
from __future__ import annotations

import json
import math
import secrets
import time

from server.downloads import queue as q
from server.downloads.providers import BOUND, account, counter

WINDOW = 30 * 60
FRESH = 180
SLOW_POLL = 300
WAIT_WINDOW = 120
POLL_TIMEOUT = 12
POLL_LEASE = POLL_TIMEOUT + 15
LIVE = ("submitted", "running")


def matches_order(task, reply):
    """Older receivers need not echo the host IDs. An explicit conflict is never a match."""
    return all(key not in reply or reply[key] == task.get(key)
               for key in ("task_id", "resource_id", "request_id", "account_ref"))


def settled(reply):
    return (reply.get("final", True) is True and reply.get("confirmed", True) is True
            and reply.get("retry_pending", False) is False)


def fresh_reply(reply, *, after=0):
    if "observed_at" not in reply:
        return True
    stamp = counter(reply["observed_at"])
    return bool(stamp and stamp > after and 0 <= time.time() - stamp <= FRESH)


def binding(task, entry):
    return q.digest(task["user_id"], task["task_id"], task["provider"], task["provider_plugin"],
                    entry.get("revision", ""), task["account_ref"], task["request_id"], task["remote_id"])


def linked(c, task, entry):
    """The original owner and instance must still be the ones answering."""
    uid, pid = task["user_id"], task["provider"]
    if (not entry or task["migration_hold"] or task["paused"] or not task["account_ref"]
            or not task["remote_id"] or not task["request_id"]
            or task["provider_plugin"] and entry["plugin_id"] != task["provider_plugin"]
            or q.receiver_changed(c, task, entry) or not q.matches(c, uid, pid, entry)):
        return False
    if entry.get("authorization") == "account" and not c.execute(
            "SELECT 1 FROM users WHERE id=? AND is_disabled=0 AND role='admin'", (uid,)).fetchone():
        return False
    conn = account(c, uid, pid)
    return (conn.get("plugin_id") == entry["plugin_id"] and conn.get("account_ref") == task["account_ref"]
            and conn.get("state") in BOUND)


def previous(c, task, entry):
    row = c.execute("SELECT * FROM download_observations WHERE task_id=? AND binding=?",
                    (task["task_id"], binding(task, entry))).fetchone()
    return dict(row) if row else {}


def reserve(c, task, entry, manual):
    """Collapse concurrent automatic and manual reads even across host processes."""
    now = int(time.time())
    last = previous(c, task, entry)
    if (last.get("lease_until", 0) > now or last.get("retry_after", 0) > now
            or manual and now - last.get("checked", 0) < 5):
        return None
    key = secrets.token_hex(12)
    if not last:
        c.execute("INSERT OR REPLACE INTO download_observations(task_id,binding) VALUES(?,?)",
                  (task["task_id"], binding(task, entry)))
    c.execute("UPDATE download_observations SET lease=?,lease_until=? WHERE task_id=?",
              (key, now + POLL_LEASE, task["task_id"]))
    return key


def finish(c, task, entry, key):
    """A late result cannot consume the lease of a more recent query."""
    result = c.execute("UPDATE download_observations SET lease='',lease_until=0 "
                       "WHERE task_id=? AND binding=? AND lease=? AND lease_until>=?",
                       (task["task_id"], binding(task, entry), key, int(time.time())))
    return result.rowcount == 1


def percent(value):
    if type(value) in (float, int) and 0 <= value <= 100 and math.isfinite(value):
        return value
    return None


def _valid(last, now):
    ttl = SLOW_POLL + FRESH if last.get("status") == "stalled" else FRESH
    return bool(last.get("sampled") and 0 <= now - last["sampled"] <= ttl)


def phase_of(reply):
    # Submitted alone only proves acceptance. It says nothing about slot occupancy.
    phase = reply.get("phase") or reply["state"]
    return phase if phase in ("running", "submitted", "waiting", "downloading", "transferring",
                              "verifying", "saving", "processing") else ""


def record(c, task, entry, reply):
    """Update one rolling row. Preserve last good values across gaps, but break continuity."""
    now = int(time.time())
    last = previous(c, task, entry)
    valid = reply.get("state") in LIVE
    stamp = counter(reply.get("observed_at", now))
    phase = phase_of(reply) if valid else ""
    pct = percent(reply.get("progress"))
    size = counter(reply.get("bytes_done"))
    usable = (valid and phase and (pct is not None or size is not None)
              and stamp is not None and 0 <= now - stamp <= FRESH
              and stamp > last.get("sampled", 0))
    tid = task["task_id"]
    jitter = int(q.digest(tid, now // 60)[:4], 16) % 31
    if not usable:
        misses = min(5, last.get("misses", 0) + 1)
        # Retry-After is a lower bound for the user button as well as the worker.
        wait = counter(reply.get("retry_after")) or 0
        wait = min(wait, 2**53 - now - 1)
        c.execute("UPDATE download_observations SET status='unknown',baseline=0,checked=?,misses=?,"
                  "retry_after=? WHERE task_id=?", (now, misses, now + wait, tid))
        return max(wait, min(600, 60 * 2 ** (misses - 1) + jitter))
    equal_stage = last.get("phase") == phase
    compares = [(old, new) for old, new in ((last.get("percent"), pct), (last.get("received"), size))
                if old is not None and new is not None]
    same_fields = ((last.get("received") is None) == (size is None)
                   and (last.get("percent") is None) == (pct is None))
    advanced = last.get("advanced", 0)
    if any(new > old for old, new in compares) or (last.get("phase") and not equal_stage):
        advanced = stamp
    stable = (equal_stage and same_fields and compares and all(new == old for old, new in compares)
              and _valid(last, stamp) and last["baseline"] > 0)
    baseline = last["baseline"] if stable else stamp
    if phase in ("submitted", "waiting"):
        # A provider's generic waiting state alone cannot prove slot contention.
        status = "watching"
    elif phase in ("running", "downloading") and stamp - baseline >= WINDOW:
        status = "stalled"
    else:
        status = "watching"
    c.execute("UPDATE download_observations SET phase=?,status=?,checked=?,sampled=?,advanced=?,baseline=?,"
              "percent=?,received=?,misses=0,retry_after=0 WHERE task_id=?",
              (phase, status, now, stamp, advanced, baseline, pct, size, tid))
    return SLOW_POLL + jitter if status == "stalled" else 60


def _scope(uid, pid, entry, ref):
    return q.digest(uid, pid, ref, entry["plugin_id"], entry.get("revision"), entry["queue_scope"],
                    entry["queue_stage"])


def _units(items, ref, waiting=False):
    """Count explicitly identified execution units, not files or AVera task rows."""
    if not isinstance(items, list) or len(items) > 500:
        raise ValueError
    keys = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get("owned")) is not bool:
            raise ValueError
        unit = q.remote_identifier(item.get("unit_id"))
        remote = None
        if item["owned"]:
            if item.get("account_ref") != ref:
                raise ValueError
            remote = q.remote_identifier(item.get("remote_id"))
        if waiting and item.get("ready") is not True:
            raise ValueError
        if unit in keys and keys[unit] != remote:
            raise ValueError
        keys[unit] = remote
    return keys


def snapshot(c, task, entry, reply):
    """Accept only complete, fresh, runtime queue samples from the declared single queue.

    A provider may include queue_snapshot on its normal query. The opaque flow_revision
    must change whenever a slot turns over, even between polls. No external identifiers
    or names are retained. Providers without this capability need no extra permission.
    """
    if not entry.get("queue_scope"):
        return
    uid, pid, ref = task["user_id"], task["provider"], task["account_ref"]
    now = int(time.time())
    scope = _scope(uid, pid, entry, ref)
    prior = c.execute("SELECT * FROM download_queue_evidence WHERE user_id=? AND provider=?",
                      (uid, pid)).fetchone()
    data = reply.get("queue_snapshot")
    try:
        if (not isinstance(data, dict) or data.get("scope") != entry["queue_scope"]
                or data.get("stage") != entry["queue_stage"] or data.get("account_ref") != ref
                or data.get("complete") is not True or data.get("paginated") is not False
                or data.get("includes_external") is not True or type(data.get("shared")) is not bool
                or data.get("runtime") is not True):
            raise ValueError
        stamp, cap = counter(data.get("observed_at")), counter(data.get("capacity"))
        if not cap or not stamp or not 0 <= now - stamp <= FRESH:
            raise ValueError
        if prior and prior["scope"] == scope and stamp <= prior["sampled"]:
            return
        active = _units(data.get("occupied"), ref)
        waiting = _units(data.get("waiting"), ref, True)
        if (active.keys() & waiting.keys() or len(active) > cap or len(active) + len(waiting) > 500
                or (set(active.values()) & set(waiting.values())) - {None}):
            raise ValueError
        flow = q.digest(q.identifier(data.get("flow_revision")), data["shared"], cap, active, waiting)
        roles = {rid: "occupied" for rid in active.values() if rid}
        roles.update({rid: "waiting" for rid in waiting.values() if rid})
        seen, members = set(), {}
        for row in c.execute(
                "SELECT * FROM download_tasks WHERE user_id=? AND provider=? AND account_ref=? "
                "AND state IN ('running','submitted') AND paused=0 AND migration_hold=0 "
                "AND request_id<>'' AND remote_id IN (SELECT value FROM json_each(?))",
                (uid, pid, ref, json.dumps(list(roles)))):
            rid = row["remote_id"]
            if rid in seen or row["provider_plugin"] != entry["plugin_id"] or q.receiver_changed(c, row, entry):
                raise ValueError
            seen.add(rid)
            members[row["task_id"]] = [roles[rid], binding(row, entry)]
        if task["task_id"] not in members and reply.get("state") in LIVE:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        c.execute("DELETE FROM download_queue_evidence WHERE user_id=? AND provider=?", (uid, pid))
        return
    since = stamp
    if (prior and prior["scope"] == scope and prior["flow"] == flow
            and 0 < stamp - prior["sampled"] <= FRESH):
        since = prior["since"]
    c.execute("INSERT OR REPLACE INTO download_queue_evidence VALUES(?,?,?,?,?,?,?,?,?)",
              (uid, pid, scope, stamp, since, flow, cap, len(active), json.dumps(members)))


def saturated(c, uid, pid, entry):
    if not entry or not entry.get("queue_scope") or not q.matches(c, uid, pid, entry):
        return False
    conn = account(c, uid, pid)
    if conn.get("state") not in BOUND or not conn.get("account_ref"):
        return False
    now = int(time.time())
    row = c.execute("SELECT * FROM download_queue_evidence WHERE user_id=? AND provider=? "
                    "AND sampled BETWEEN ? AND ?", (uid, pid, now - FRESH, now)).fetchone()
    return bool(row and row["scope"] == _scope(uid, pid, entry, conn["account_ref"])
                and row["capacity"] > 0 and row["occupied"] >= row["capacity"])


def queues(c, uid, entries):
    """One authorized, page-independent decision shared by list, tray and dispatch."""
    now = int(time.time())
    alerts, roles = [], {}
    for row in c.execute("SELECT * FROM download_queue_evidence WHERE user_id=? AND sampled BETWEEN ? AND ?",
                         (uid, now - FRESH, now)):
        pid = row["provider"]
        entry = entries.get(pid)
        conn = account(c, uid, pid)
        if (not entry or not entry.get("queue_scope") or conn.get("state") not in BOUND
                or row["scope"] != _scope(uid, pid, entry, conn["account_ref"])
                or not q.matches(c, uid, pid, entry)):
            continue
        members = json.loads(row["members"])
        group, stalled, waiting = {}, 0, 0
        expires = row["sampled"] + FRESH
        for task in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND provider=? "
                              "AND task_id IN (SELECT value FROM json_each(?))",
                              (uid, pid, json.dumps(list(members)))):
            tid = task["task_id"]
            role, old = members[tid]
            if (task["state"] not in LIVE or task["issue"] in ("cancel_pending", "cancel_unknown")
                    or binding(task, entry) != old or not linked(c, task, entry)):
                continue
            group[tid] = role
            if role == "waiting":
                waiting += 1
            else:
                last = previous(c, task, entry)
                if (last.get("status") == "stalled" and _valid(last, now)
                        and task["issue"] not in ("waiting_login", "access", "receiver_changed",
                                                  "unavailable", "query_later")):
                    stalled += 1
                    expires = min(expires, last["sampled"] + SLOW_POLL + FRESH)
        if len(group) != len(members):
            continue
        roles.update(group)
        if (stalled and waiting and row["occupied"] == row["capacity"]
                and row["sampled"] - row["since"] >= WAIT_WINDOW):
            alerts.append(dict(key=row["scope"], provider=pid, waiting=waiting, stalled=stalled,
                               occupied=row["occupied"], capacity=row["capacity"], observed_at=row["sampled"],
                               expires_at=expires, related=list(group)))
    return alerts, roles


def describe(c, task, entry, roles):
    if task["state"] not in LIVE or task["paused"] or task["migration_hold"] or not task["remote_id"]:
        return None
    last = previous(c, task, entry) if entry else {}
    role = roles.get(task["task_id"])
    status = last.get("status", "watching")
    if (not linked(c, task, entry) or last and not _valid(last, int(time.time()))
            or task["issue"] in ("waiting_login", "access", "receiver_changed", "unavailable", "query_later")):
        status = "unknown"
    elif role == "waiting":
        status = "waiting"
    result = dict(status=status, checked_at=last.get("checked") or task["checked_at"] or None,
                  last_success_at=last.get("sampled") or None, last_progress_at=last.get("advanced") or None,
                  next_check_at=task["not_before"] or None, capacity_known=bool(role))
    if (entry and entry.get("rotation") and status=="watching" and task["state"]=="running"
            and last.get("baseline") and last.get("sampled",0)-last["baseline"]>=600
            and last.get("percent")==0 and not last.get("received")):
        result["slow_start"]=True
    if role:
        result["queue_role"] = role
    return result


def explain(item, info, issue=""):
    if not info or item.get("cancel_status"):
        return
    item["observation"] = info
    if info["status"] == "unknown" and not item.get("progress"):
        item["progress"] = None
    if issue in ("receiver_changed", "access", "waiting_login", "unavailable"):
        return
    if info["status"] == "stalled":
        item["reason"] = "长时间无进展，已降低核对频率。网盘任务没有暂停。"
    elif info.get("slow_start"):
        item["reason"]="已观察十分钟，尚未看到下载进度。将继续核对，无需重发。"
    elif info["status"] == "waiting":
        item["reason"] = "正在等空位，接收服务会继续处理。"
    elif info["status"] == "unknown":
        item["reason"] = "暂时无法核实进度，请稍后核对原任务。"
