"""Offline handoff proof for already accepted, independently executing orders.

No permission to send, poll or change an order is created here. Admission remains
closed unless the operator can prove an unchanged receiver with a second,
durable receipt store. Compare the returned commitment while quiescing, on the
cold copy, and before starting either version. Recheck other activity separately.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Callable, NamedTuple


class Unconfirmed(RuntimeError):
    def __init__(self):
        super().__init__("正在等网盘任务完成核对，原任务会继续。")


class Proof(NamedTuple):
    count: int
    commitment: str


class Witness(NamedTuple):
    receiver: str     # installed and verified implementation revision
    transaction: str  # independent single-use acceptance digest


def _require(condition):
    if not condition:
        raise Unconfirmed()


def _exact(c, statement, args):
    rows = c.execute(statement, args).fetchmany(2)
    _require(len(rows) == 1)
    return tuple(rows[0])


def _check_receipts(c, task):
    rows = [tuple(row) for row in c.execute(
        "SELECT user_id,revision,state,event,occurred_at FROM download_receipts "
        "WHERE task_id=? ORDER BY revision", (task["task_id"],))]
    _require(len(rows) == task["revision"] and rows)
    reserved = False
    previous = None
    for index, (uid, rev, state, event, at) in enumerate(rows, 1):
        _require((uid, rev) == (task["user_id"], index) and at)
        if not reserved:
            if (state, event) == ("sending", "reserve"):
                reserved = True
            else:
                _require(state == "queued" and event in ("selected", "location", "queued"))
        else:
            _require(event == "refresh" and state in ("submitted", "running"))
            _require(previous != "running" or state == "running")
        previous = state
    _require(reserved and previous == task["state"])
    return rows


def _account(c, task):
    uid, service = task["user_id"], task["provider"]
    account, plugin = task["account_ref"], task["provider_plugin"]
    _require(_exact(c, "SELECT role,is_disabled FROM users WHERE id=?", (uid,)) == ("admin", 0))
    _require(_exact(c, "SELECT account_ref,plugin_id,state FROM download_accounts "
                    "WHERE user_id=? AND provider=?", (uid, service)) == (account, plugin, "ready"))
    _require(_exact(c, "SELECT folder_id FROM download_destinations WHERE user_id=? "
                    "AND provider=? AND account_ref=? AND destination_key=?",
                    (uid, service, account, task["destination_key"])) == (task["folder_id"],))
    revision, = _exact(c, "SELECT revision FROM download_receiver_pins WHERE task_id=? AND provider=?",
                       (task["task_id"], service))
    _require(re.fullmatch("[0-9a-f]{64}", revision))
    status, enabled, version = _exact(c, "SELECT status,enabled,version FROM plugin_registry "
                                       "WHERE plugin_id=?", (plugin,))
    _require((status, enabled) == ("loaded", 1) and version)
    return revision, version


def _checkpoint(c, attest, now):
    _require(c.in_transaction and c.execute("PRAGMA query_only").fetchone()[0] == 1)
    _require(type(now) is int and now > 0)
    _require(not c.execute("SELECT 1 FROM download_tasks WHERE state IN "
                           "('sending','needs_review') LIMIT 1").fetchone())
    result, seen = [], set()
    cur = c.execute("SELECT * FROM download_tasks WHERE state IN ('submitted','running') ORDER BY id")
    columns = [v[0] for v in cur.description]
    for row in cur:
        task = dict(zip(columns, row))
        _require(not task["issue"] and task["paused"] == task["migration_hold"] == 0
                 and task["legacy_order"] is None and task["item_id"] is None)
        _require(task["progress"] is None or type(task["progress"]) is int and 0 <= task["progress"] < 100)
        for key in ("task_id", "request_id", "remote_id", "account_ref", "provider", "provider_plugin",
                    "canonical_key", "resource_id", "uri", "source_ref", "origin", "folder_id", "destination_key"):
            value = task[key]
            _require(isinstance(value, str) and value.strip() and value == value.strip())
        _require(re.fullmatch("[0-9a-f]{64}", task["resource_id"]))
        _require(0 <= now - task["checked_at"] <= 150 and
                 0 < task["not_before"] - task["checked_at"] <= 60)
        _require(not c.execute(
            "SELECT 1 FROM download_tasks WHERE task_id<>? AND (request_id=? OR "
            "(provider=? AND account_ref=? AND remote_id=?) OR (user_id=? AND resource_id=?)) LIMIT 1",
            (task["task_id"], task["request_id"], task["provider"], task["account_ref"], task["remote_id"],
             task["user_id"], task["resource_id"])).fetchone())
        history = _check_receipts(c, task)
        pin, version = _account(c, task)
        witness = attest(dict(task))
        _require(type(witness) is Witness and witness.receiver == pin
                 and re.fullmatch("[0-9a-f]{64}", witness.transaction)
                 and witness.transaction not in seen)
        seen.add(witness.transaction)
        for field in ("checked_at", "not_before"):
            del task[field]
        result.append((task, version, history, witness))
    raw = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return Proof(len(result), hashlib.sha256(raw).hexdigest())


def checkpoint(c: sqlite3.Connection, attest: Callable[[dict], Witness], *, now: int) -> Proof:
    """A trusted, read-only attester must verify source, grant, resource and receipt.

    Never load a third-party callback or expose this check to an API caller. The
    receiver's independent receipt must be available again after restoration.
    Failure, missing evidence and malformed database state all block handoff.
    """
    try:
        return _checkpoint(c, attest, now)
    except Exception:
        # Do not include query data or exceptions from a private witness.
        pass
    raise Unconfirmed()
