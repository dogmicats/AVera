"""Scoped download routes. Existing orders retain the approval they were given.

Upgrade-only backups are opt-in and pinned before the first attempt.
Ordinary dispatch has a separate Thunder-to-115 failure path; neither path
retries an uncertain transport result or imports protected old work.
"""
from __future__ import annotations

import hashlib
import json
import time

from server.db.connection import utc_now_iso
from server.downloads import queue as q
from server.downloads.queue import digest
from server.downloads.providers import BOUND, PROTOCOLS, Unavailable, account, destination


def choices(routes):
    for route in routes.values():
        yield route
        if route.get("backup"):
            yield route["backup"]


def _fingerprint(task, grant):
    return digest(grant, task["user_id"], task["task_id"], task["origin"], task["source_ref"],
                  task["canonical_key"], task["resource_id"], task["target_mark"], task["destination_key"],
                  hashlib.sha256(task["uri"].encode()).hexdigest())


def _primary(raw):
    return {k: v for k, v in raw.items() if k != "backup"}


def _save(c, task, grant, route, backup=None):
    if not route:
        return
    if (task["provider"] != route["provider"] or task["provider_plugin"] != route["plugin_id"]
            or task["destination_key"] != route["destination_key"]):
        raise PermissionError("请核对原任务的接收权限。")
    c.execute(
        "INSERT INTO download_order_routes(task_id,user_id,grant_id,signature,primary_json,backup_json,"
        "changed_at) VALUES(?,?,?,?,?,?,?)",
        (task["task_id"], task["user_id"], grant, _fingerprint(task, grant),
         json.dumps(_primary(route), sort_keys=True), json.dumps(backup or {}, sort_keys=True), utc_now_iso()),
    )


def order_record(c, task, grant):
    if not task.get("task_id"):
        return None
    row = c.execute(
        "SELECT * FROM download_order_routes WHERE task_id=? AND user_id=?",
        (task["task_id"], task["user_id"]),
    ).fetchone()
    if row and (row["grant_id"] != grant or row["signature"] != _fingerprint(task, grant)):
        raise PermissionError("任务与原确认不符。")
    return row


def pinned_route(c, task, grant, live, *, confirmed_provider=None):
    row = order_record(c, task, grant)
    primary = json.loads(row["primary_json"]) if row else live
    if not primary or confirmed_provider is not None and primary["provider"] != confirmed_provider:
        raise PermissionError("原来的接收服务没有获得授权。")
    if row and row["rejected_digest"]:
        secondary = json.loads(row["backup_json"])
        if not secondary or not _same_place(c, task["user_id"], secondary):
            raise PermissionError("备用账号或文件夹已变化。")
        return secondary["route"]
    return primary


def _same_place(c, uid, backup):
    pid = backup["route"]["provider"]
    bound = account(c, uid, pid)
    ref = bound.get("account_ref")
    fid = destination(c, uid, pid, ref, backup["key"]) if ref else None
    return bool(fid and digest(uid, pid, ref, fid) == backup["binding"])


def backup_for(center, c, uid, route, facts):
    """Only an already bound, verified destination can be offered as a backup."""
    other = (route or {}).get("backup")
    if not other or not center.upgrades._matches(other):
        return None
    pid = other["provider"]
    entry = center.plugins._download_providers.get(pid)
    bound = account(c, uid, pid)
    if bound.get("state") not in BOUND or not q.matches(c, uid, pid, entry):
        return None
    dest = center.directories.choose(c, uid, pid, entry, facts, other["destination_key"])
    if not dest["folder"] or dest["needs_review"]:
        return None
    ref = bound["account_ref"]
    fid = destination(c, uid, pid, ref, dest["folder_key"])
    if not fid:
        return None
    return dict(route=other, binding=digest(uid, pid, ref, fid), key=dest["folder_key"],
                service=dest["service"], folder=dest["folder"], label=dest["destination_label"])


def backup_label(value):
    if not value:
        return ""
    return f'{value["service"]} → {value["folder"]}'


def backup_note(value):
    return ("首选服务明确拒收或回报下载已失败时，自动转交给 " + backup_label(value) + "。"
            if value else "")


def stamp(c, task, grant, route, backup):
    if grant and route:
        _save(c, task, grant, route, backup)


_REFUSAL_REASONS = frozenset({
    "unsupported_protocol",
    "rejected",
    "add_failed",
    "submit_failed",
    "invalid_link",
})


def handle_rejection(center, c, task, response):
    """Change an unsent reservation atomically; never call either service here.

    The original approval and the digest of the declined request remain
    available for review. A later scheduler pass revalidates the source and
    recipient independently, including any external proof of ownership.
    """
    if (task["state"] != "sending" or task["remote_id"] or not task["request_id"]
            or task["migration_hold"] or task["paused"] or not center.dispatch.upgrades_only
            or response.keys() != {"state", "accepted", "reason", "request_id", "account_ref"}
            or response.get("state") not in ("not_accepted", "failed") or response["accepted"] is not False
            or response["reason"] not in _REFUSAL_REASONS
            or not task["account_ref"] or response["account_ref"] != task["account_ref"]
            or response["request_id"] != task["request_id"] or not center.dispatch._can_send(task, c)):
        return None
    from server.downloads.rotation import backup_refused
    return backup_refused(c, task) or _move_to_backup(center, c, task, response["reason"])


REMOTE_FAILURES = ("remote_failed", "remote_timeout", "remote_deleted")


def _already_switched(c, uid, tid):
    return bool(c.execute(
        "SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? "
        "AND event IN ('explicit_refusal','backup_after_stop','auto_failover') "
        "UNION ALL SELECT 1 FROM download_recoveries WHERE user_id=? AND task_id=? LIMIT 1",
        (uid, tid, uid, tid),
    ).fetchone())


def resolve_115_failover_target(center, c, task, *, automatic=False):
    from server.downloads.selections import protocol

    uid, tid = task["user_id"], task["task_id"]
    if (not center.dispatch.enabled or center.dispatch.upgrades_only or task["provider"] != "thunder"
            or task["migration_hold"] or task["legacy_order"] is not None or (automatic and task["paused"])
            or not center.dispatch._can_send(task, c)
            or c.execute("SELECT 1 FROM download_order_routes WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
            or c.execute("SELECT 1 FROM download_confirmations WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
            or task["issue"] in ("cancel_pending", "cancel_unknown", "stopped_verified")
            or _already_switched(c, uid, tid)
            or c.execute("SELECT 1 FROM download_cancel_requests WHERE task_id=? "
                         "AND status NOT IN ('confirmed','downloaded')", (tid,)).fetchone()):
        return None
    entry = center.plugins._download_providers.get("115")
    bound = account(c, uid, "115")
    if (not entry or not q.matches(c, uid, "115", entry) or not bound.get("account_ref")
            or bound.get("state") not in BOUND or not task["uri"]):
        return None
    try:
        q.check_user(c, uid)
        if (entry.get("authorization") == "account" and
                c.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] != "admin"):
            return None
        if (q.resource_key(task["uri"]) != task["resource_id"]
                or protocol(task["uri"]) not in entry.get("protocols", PROTOCOLS)):
            return None
    except (ValueError, PermissionError):
        return None
    owned = center._owned_online_map(c, uid, [task["canonical_key"]])
    if center._target_owned(owned, task)[1]:
        return None
    ref = bound["account_ref"]
    rows = c.execute(
        "SELECT d.destination_key,d.folder_id,d.name,COALESCE(p.label,'') AS place_label "
        "FROM download_destinations d LEFT JOIN download_places p ON p.user_id=d.user_id "
        "AND p.provider=d.provider AND p.account_ref=d.account_ref AND p.destination_key=d.destination_key "
        "WHERE d.user_id=? AND d.provider='115' AND d.account_ref=? AND d.folder_id<>'' AND d.name<>''",
        (uid, ref),
    ).fetchall()
    dests = {r["destination_key"]: dict(r) for r in rows}
    if not dests:
        return None
    intent = c.execute("SELECT * FROM download_intents WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
    key = intent["folder_key"] if intent and intent["folder_key"] in dests else None
    if not key and task["destination_key"] in dests:
        key = task["destination_key"]
    if not key and intent and intent["folder_name"]:
        name = intent["folder_name"].strip().casefold()
        matches = [r for r in rows if r["name"].strip().casefold() == name]
        if matches:
            key = min(matches, key=lambda r: r["destination_key"].startswith("place-"))["destination_key"]
    if not key and (task["target_mark"] or (intent and any(mark in (intent["marks_json"] or "") for mark in ("破解", "LTX")))):
        key = "pojie" if "pojie" in dests else next((r["destination_key"] for r in rows if "破解" in r["name"]), None)
    key = key or ("manual" if "manual" in dests else "default" if "default" in dests else next(iter(dests)))
    selected = dests[key]
    return dict(provider="115", plugin_id=entry["plugin_id"], revision=entry.get("revision", ""),
                account_ref=ref, key=key, folder_id=selected["folder_id"], folder_name=selected["name"],
                label=selected["place_label"] or key, service=q.safe_text(entry.get("name"), 48) or "115")


def can_failover_thunder_to_115(center, c, task, *, automatic=False):
    return bool(resolve_115_failover_target(center, c, task, automatic=automatic))


def failover_thunder_to_115(center, c, task, reason, *, automatic=True):
    target = resolve_115_failover_target(center, c, task, automatic=automatic)
    if not target:
        return None
    uid, tid = task["user_id"], task["task_id"]
    rule = "迅雷添加或下载失败，已自动切入 115 队列排队" if automatic else "已从迅雷转入 115 队列排队"
    c.execute("UPDATE download_intents SET folder_key=?,folder_name=?,label=?,rule=?,service=? WHERE user_id=? AND task_id=?",
              (target["key"], target["folder_name"], target["label"], rule, target["service"], uid, tid))
    c.execute("DELETE FROM download_matches WHERE user_id=? AND task_id=?", (uid, tid))
    c.execute("DELETE FROM download_observations WHERE task_id=?", (tid,))
    if target["revision"]:
        c.execute("INSERT OR REPLACE INTO download_receiver_pins(task_id,provider,revision) VALUES(?,?,?)",
                  (tid, "115", target["revision"]))
    else:
        c.execute("DELETE FROM download_receiver_pins WHERE task_id=?", (tid,))
    return q.update(c, task, "auto_failover" if automatic else "backup_after_stop", provider="115",
                    provider_plugin=target["plugin_id"], destination_key=target["key"], account_ref=target["account_ref"],
                    folder_id=target["folder_id"], remote_id="", request_id="", progress=None, paused=0,
                    state=q.prerequisite(c, uid, "115", target["key"]), issue="", checked_at=int(time.time()),
                    not_before=int(time.time()) + 15)


def _remote_target(center, c, task, *, automatic=False):
    from server.downloads import observation, remote_cancel
    from server.downloads.retarget import _conflict

    uid, tid = task["user_id"], task["task_id"]
    if (not center.dispatch.upgrades_only or task["legacy_order"] is not None
            or task["issue"] in ("cancel_pending", "cancel_unknown", "stopped_verified")
            or not observation.linked(c, task, center.plugins._download_providers.get(task["provider"]))):
        return None
    if automatic:
        if task["state"] not in (*observation.LIVE, "needs_review"):
            return None
    elif not ((task["state"] == "failed" and task["issue"] in REMOTE_FAILURES)
              or (task["state"] == "needs_review" and task["issue"] == "library_missing")):
        return None
    # Only a manual decision on a terminal receipt may outlive a settled cancellation.
    if c.execute("SELECT 1 FROM download_cancel_requests WHERE task_id=? "
                 "AND (? OR status NOT IN ('confirmed','downloaded'))", (tid, automatic)).fetchone():
        return None
    if not c.execute("SELECT 1 FROM download_receipts WHERE user_id=? AND task_id=? AND revision=? AND state=?",
                     (uid, tid, task["revision"], task["state"])).fetchone():
        return None
    if task["issue"] == "library_missing":
        from server.downloads.inboxes import missing_receipt
        if not missing_receipt(c, task):
            return None
    try:
        if not remote_cancel._authorized(center, c, task):
            return None
        intent = c.execute("SELECT * FROM download_intents WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
        if not intent or _conflict(c, task, intent):
            return None
        return _backup_target(center, c, task)
    except (KeyError, TypeError, ValueError, PermissionError):
        # A damaged or obsolete approval must not prevent recording the failure.
        return None


def can_move_to_backup(center, c, task):
    return bool(_remote_target(center, c, task))


def handle_remote_failure(center, c, task, issue, *, automatic=False):
    if automatic and issue not in REMOTE_FAILURES:
        return None
    backup = _remote_target(center, c, task, automatic=automatic)
    if not backup:
        return None
    return _apply_backup(c, task, backup, issue, terminated=True)


def _backup_target(center, c, task):
    uid, tid, pid = task["user_id"], task["task_id"], task["provider"]
    if task["target_mark"]:
        grant = task["upgrade_grant"]
    else:
        if center.selections.check(c, task):
            return None
        grant = center.selections._grant(c, uid)["grant_id"]
    row = order_record(c, task, grant)
    if not row or row["rejected_digest"]:
        return None
    backup = json.loads(row["backup_json"])
    if (not backup or not _same_place(c, uid, backup)
            or not all(isinstance(backup.get(k), str) and backup[k] for k in ("key", "folder", "label", "service"))):
        return None
    target = backup["route"]
    provider, slot = target["provider"], target["destination_key"]
    if (not center.upgrades._matches(json.loads(row["primary_json"])) or pid == provider
            or slot != task["destination_key"] or not center.upgrades._matches(target)
            or not q.matches(c, uid, provider, center.plugins._download_providers.get(provider))
            or q.receiver_changed(c, task, center.plugins._download_providers.get(pid))
            or account(c, uid, pid).get("account_ref") != task["account_ref"]
            or not task["folder_id"] or destination(c, uid, pid, task["account_ref"], q.storage_key(c, task)) != task["folder_id"]):
        return None
    recipient = account(c, uid, provider)
    if recipient.get("state") not in BOUND or recipient.get("plugin_id") != target["plugin_id"]:
        return None
    if not c.execute("SELECT 1 FROM download_intents WHERE user_id=? AND task_id=?", (uid,tid)).fetchone():
        return None
    # This reserves a local queue position only. Dispatch checks freshness again before sending.
    if task["target_mark"] and center.upgrades.check(c, task) not in ("", "upgrade_wait", "upgrade_recheck"):
        return None
    return backup


def _move_to_backup(center, c, task, reason, *, terminated=False):
    backup = _backup_target(center, c, task)
    if backup:
        return _apply_backup(c, task, backup, reason, terminated=terminated)


def _apply_backup(c, task, backup, reason, *, terminated):
    uid, tid, pid = task["user_id"], task["task_id"], task["provider"]
    target = backup["route"]
    provider = target["provider"]
    recipient = account(c, uid, provider)
    # Store the rejection, pin the new receiver, and change the existing task
    # as one transaction. No second job and no fallback on an uncertain result.
    rejected = digest(pid, task["request_id"], task["account_ref"], task["folder_id"], reason)
    claimed = c.execute("UPDATE download_order_routes SET rejected_digest=?,changed_at=? "
                        "WHERE task_id=? AND user_id=? AND rejected_digest=''",
                        (rejected, utc_now_iso(), tid, uid))
    if not claimed.rowcount:
        return None
    reason_label = ("挂载目录中未找到文件，已按用户选择转至备用网盘" if reason == "library_missing" else
                    "首选服务已确认终止，按原授权由备用服务接管" if terminated else
                    "首选服务发送前明确拒收" if reason == "unsupported_protocol"
                    else "首选服务提交失败，自动切至备用网盘")
    c.execute("UPDATE download_intents SET folder_key=?,folder_name=?,label=?,rule=?,service=? "
              "WHERE task_id=? AND user_id=?",
              (backup["key"], backup["folder"], backup["label"], reason_label,
               backup["service"], tid, uid))
    c.execute("DELETE FROM download_matches WHERE user_id=? AND task_id=?", (uid, tid))
    c.execute("DELETE FROM download_observations WHERE task_id=?", (tid,))
    c.execute("INSERT OR REPLACE INTO download_receiver_pins(task_id,provider,revision) VALUES(?,?,?)",
              (tid, provider, target["revision"]))
    ref = recipient["account_ref"]
    return q.update(c, task, "backup_after_stop" if terminated else "explicit_refusal",
                    remote_id="", progress=None, provider=provider, provider_plugin=target["plugin_id"],
                    state=q.prerequisite(c, uid, provider, backup["key"]), issue="", request_id="",
                    account_ref=ref, folder_id=destination(c, uid, provider, ref, backup["key"]),
                    checked_at=int(time.time()), not_before=int(time.time()) + 60)


def maintenance_revision(center, c, uid):
    """Local-only compare-and-swap, including exact receiver/source versions."""
    from server.downloads.upgrades import _admin, _operator
    _operator()
    _admin(c, uid)
    if not center.dispatch.upgrades_only:
        raise PermissionError
    sources = sorted((key, value.revision) for key, value in center.plugins._upgrade_targets.items()
                     if key[0] == uid)
    receivers = sorted((k, v["plugin_id"], v.get("revision")) for k, v in
                       center.plugins._download_providers.items())
    tables = {
        "download_tasks": "task_id,state,paused,provider,destination_key,account_ref,folder_id,request_id,remote_id",
        "download_batch_choices": "grant_id,allowed_json,nonce",
        "download_selection_permissions": "grant_id,routes_json",
        "download_upgrade_permissions": "grant_id,routes_json,revision,target_mark,plugin_id",
        "download_accounts": "provider,account_ref,plugin_id",
        "download_destinations": "provider,account_ref,destination_key,folder_id,name",
        "download_folder_rules": "provider,account_ref,plugin_id,rules_json,revision",
    }
    snapshots = [[tuple(r) for r in c.execute(f"SELECT {columns} FROM {table} WHERE user_id=? ORDER BY rowid",
                                              (uid,))] for table, columns in tables.items()]
    return digest(uid, sources, receivers, snapshots)


def change_future(center, c, *, user_id, expected, selections, editions, priorities=None, batch_providers=None):
    """Offline operator transaction. Preserve old orders without reviving expired grants.

    Only the routing of an existing scoped subscription is editable here.
    General permission() still revokes an old grant. A caller must review the
    maintenance fingerprint again after a plugin, queue, or folder change.
    """
    from server.downloads.directories import validate
    from server.downloads.selections import protocol

    q.require_write(c)
    uid = user_id
    if maintenance_revision(center, c, uid) != expected:
        raise ValueError("服务、权限、队列或目录已变化。")
    grant = center.selections._grant(c, uid)
    if not grant:
        raise PermissionError
    selection_config = center.upgrades._routes(selections)
    old_routes = {grant["grant_id"]: json.loads(grant["routes_json"])}
    if old_routes[grant["grant_id"]].keys() != json.loads(selection_config).keys():
        raise ValueError("请保持已有协议范围。")
    service_set = set()
    slots = set()
    upgrades = []
    if batch_providers is not None and not batch_providers.keys() <= editions.keys():
        raise ValueError("请检查批次所对应的来源。")
    for (plugin_id, mark), routes in editions.items():
        owner = uid, plugin_id, mark
        source = center.upgrades._target(c, owner)
        prior = c.execute("SELECT * FROM download_upgrade_permissions WHERE user_id=? AND plugin_id=? "
                          "AND target_mark=?", owner).fetchone()
        if not prior:
            raise PermissionError
        old_routes[prior["grant_id"]] = json.loads(prior["routes_json"])
        current = center.upgrades._routes(routes)
        if old_routes[prior["grant_id"]].keys() != json.loads(current).keys():
            raise ValueError("请保持已有版本更新协议。")
        from server.downloads.batches import authorize
        authorize(c, uid, prior["grant_id"], source, json.loads(current),
                  (batch_providers or {}).get((plugin_id, mark)))
        upgrades.append((current, source.revision, prior["grant_id"]))
        slots.update((v["provider"], v["destination_key"]) for v in choices(json.loads(current)))
    manual = {(v["provider"], v["destination_key"]) for v in choices(json.loads(selection_config))}
    if slots & manual:
        raise ValueError("请分别指定本人选片和版本更新的用途。")
    for pid, key in slots | manual:
        entry = center.plugins._download_providers.get(pid)
        ref = account(c, uid, pid).get("account_ref")
        if not ref or not q.matches(c, uid, pid, entry) or not destination(c, uid, pid, ref, key):
            raise ValueError("请先确认本人连接和文件夹。")
        service_set.add(pid)

    # No old order acquires a backup. Those already booked with an earlier
    # explicit backup keep that choice, subject to the same identity checks.
    kept = 0
    for row in c.execute(
        "SELECT t.*, x.grant_id AS selected FROM download_tasks t LEFT JOIN download_confirmations x "
        "ON t.task_id=x.task_id AND t.user_id=x.user_id WHERE t.user_id=? AND t.migration_hold=0 "
        "AND t.state NOT IN ('cancelled','completed','failed')", (uid,),
    ).fetchall():
        task = dict(row)
        auth = task["upgrade_grant"] or task["selected"]
        if not auth or auth not in old_routes:
            continue
        raw = old_routes[auth].get(protocol(task["uri"]))
        saved = pinned_route(c, task, auth, raw)
        if (not center.upgrades._matches(saved) or saved["provider"] != task["provider"]
                or saved["destination_key"] != task["destination_key"] or task["state"] == "sending"
                or q.receiver_changed(c, task, center.plugins._download_providers[task["provider"]])):
            raise ValueError("有未完成的订单仍依赖上一个接收器。")
        if not order_record(c, task, auth):
            _save(c, task, auth, raw)
        kept += 1
    c.execute("UPDATE download_selection_permissions SET routes_json=? WHERE user_id=? AND grant_id=?",
              (selection_config,uid,grant["grant_id"]))
    for config, revision, auth in upgrades:
        c.execute("UPDATE download_upgrade_permissions SET routes_json=?,revision=?,last_success=0,"
                  "refresh_error=1,next_refresh=0 WHERE grant_id=? AND user_id=?",
                  (config, revision, auth, uid))
    for pid, rules in (priorities or {}).items():
        if pid not in service_set:
            raise PermissionError
        bound = account(c, uid, pid)
        entry = center.plugins._download_providers[pid]
        snap = center.directories.snapshot(c, uid, pid, entry)
        existing = snap["rules"]
        keys = {d["key"] for d in snap["destinations"] if d["name"]}
        first = validate(rules, keys)
        # A conflicting old condition is not ours to replace.
        merged = validate(first + [r for r in existing if r not in first], keys)
        c.execute("INSERT OR REPLACE INTO download_folder_rules(user_id,provider,account_ref,plugin_id,"
                  "revision,rules_json,updated_at) VALUES(?,?,?,?,?,?,?)",
                  (uid, pid, bound["account_ref"], entry["plugin_id"], entry["revision"],
                   json.dumps(merged), utc_now_iso()))
    return {"preserved": kept, "editions": len(upgrades)}
