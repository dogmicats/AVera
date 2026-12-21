"""One owner's explicit destination edits. No receiver submission or change to global routing."""
from __future__ import annotations

from contextlib import contextmanager
import hmac
import json
import secrets
import time

from server.db.connection import utc_now_iso
from server.downloads import editions, order_routes, queue as q
from server.downloads.providers import BOUND, PROTOCOLS, account, task_destination
from server.downloads.selections import protocol
from server.downloads.upgrades import _operator, _admin

_SECRET = secrets.token_bytes(32)  # Preview dies with the server, the committed task does not.
_PRE_SEND_EVENTS = {"selected", "source", "location", "resource", "refresh", "settings", "folder",
                    "pause", "resume", "prioritize", "normalize", "retarget"}
_OLD = "原任务受保护，请在原执行端核对。"
_SENT = "可能已经发送，请在原网盘核对任务。"
_CHANGED = "任务已变化，请刷新后重新选择。"
_TARGET = "当前账号或协议未授权此去向，请选择其他网盘。"


class Ineligible(ValueError):
    """Local, displayable reason. Never include a provider error or task payload."""


def _events(c, uid, ids):
    result = {}
    for tid, n, state, event in c.execute(
        "SELECT task_id,revision,state,event FROM download_receipts WHERE user_id=? AND task_id IN "
        "(SELECT value FROM json_each(?)) ORDER BY task_id,revision", (uid, json.dumps(ids)),
    ):
        result.setdefault(tid, []).append((n, state, event))
    return result


def _can_recover(task, events):
    """Never infer refusal from missing IDs, 0% or the review flag alone."""
    if (task["state"] != "needs_review" or task["migration_hold"] or task["legacy_order"] is not None
            or task["provider"] in ("pending", "bridge") or task["issue"] == "already_owned"
            or not all(task[k] for k in ("account_ref", "request_id", "folder_id", "resource_id", "uri"))
            or not (task["target_mark"] or task["origin"] in ("pool", "saved"))):
        return False
    if not events or events[-1][:2] != (task["revision"], "needs_review"):
        return False
    for _, state, label in reversed(events):
        if label == "reserve":
            return state == "sending"
        if label == "recover" or state not in ("submitted", "running", "needs_review"):
            return False
    return False


def _current_attempt(c, uid, ids, events):
    """Only a separately archived receipt opens a new editable pre-send history."""
    archived = {}
    for tid, revision in c.execute(
            "SELECT r.task_id,r.revision FROM download_recoveries r JOIN download_tasks t "
            "ON t.task_id=r.task_id AND t.user_id=r.user_id AND t.resource_id=r.resource_id "
            "WHERE r.user_id=? AND r.task_id IN (SELECT value FROM json_each(?))",
            (uid, json.dumps(ids))):
        archived.setdefault(tid, set()).add(revision)
    for tid, rows in events.items():
        recovered = {n for n, _, event in rows if event == "recover"}
        if (not rows or rows[0][2] != "selected" or recovered != archived.get(tid, set())
                or any(n != i for i, (n, _, _) in enumerate(rows, 1))
                or any(rows[n - 2][1] != "needs_review" for n in recovered)):
            events[tid] = []
        elif recovered:
            events[tid] = rows[max(recovered) - 1:]
    return events


def _blocked(task, evidence):
    if task["migration_hold"] or task["legacy_order"] is not None or task["provider"] in ("bridge", "pending"):
        return _OLD
    if task["state"] in q.FINISHED:
        return "任务已经结束，不能更换去向。"
    if task["state"] not in q.WAIT or task["request_id"] or task["remote_id"] or task["progress"]:
        return _SENT
    if task["state"] == "waiting_resource" or not task["resource_id"] or not task["uri"]:
        return "请先补齐待下载的资源。"
    # An empty remote id does not prove non-delivery. Require the entire pre-reservation history.
    if (not evidence or evidence[-1][:2] != (task["revision"], task["state"])
            or evidence[0][1] not in q.WAIT
            or any(state not in q.WAIT or event not in _PRE_SEND_EVENTS for _, state, event in evidence[1:])):
        return _SENT
    if not task["target_mark"] and task["origin"] not in ("pool", "saved"):
        return "请在原来源核对这笔任务的接收权限。"
    return ""


_NO_HISTORY = "缺少原去向依据，无法安全更换。请核对原服务和授权，不要重复建单。"


def _early_upgrade(c, task, evidence, original):
    """Pre-planner upgrades stored a logical slot only, resolved right before sending.

    Recover a read-only view of that *current* binding, never a guessed historical
    choice. An existing per-order stamp is mandatory even if live defaults match.
    """
    uid, pid = task["user_id"], task["provider"]
    grant, slot = task["upgrade_grant"], task["destination_key"]
    if (not task["target_mark"] or not task["original_item_id"] or not grant or not slot
            or not task["source_ref"] or not original or not task["provider_plugin"]
            or original["plugin_id"] != task["provider_plugin"]
            or any(label in ("location", "retarget", "folder") for _, _, label in evidence)):
        raise Ineligible(_NO_HISTORY)
    prior = order_routes.order_record(c, task, grant)
    if not prior or prior["rejected_digest"]:
        raise Ineligible(_NO_HISTORY)
    pinned = json.loads(prior["primary_json"])
    if (not isinstance(pinned, dict) or pinned.get("provider") != pid
            or pinned.get("destination_key") != slot or pinned.get("plugin_id") != original["plugin_id"]
            or not original.get("revision") or pinned.get("revision") != original["revision"]
            or q.receiver_changed(c, task, original)):
        raise Ineligible(_NO_HISTORY)
    bound = account(c, uid, pid)
    if (not bound.get("account_ref") or bound.get("state") not in BOUND
            or bound["plugin_id"] != task["provider_plugin"] or not q.matches(c, uid, pid, original)):
        raise Ineligible("请先核对原网盘连接和账号。")
    folder = c.execute(
        "SELECT folder_id,name FROM download_destinations WHERE user_id=? AND provider=? AND account_ref=? "
        "AND destination_key=?", (uid, pid, bound["account_ref"], slot),
    ).fetchone()
    if not folder or not folder[1] or folder[0] in ("", "0", "/"):
        raise Ineligible("请先在原网盘核对这笔任务使用的文件夹。")
    old = task["account_ref"], task["folder_id"]
    if old not in (("", ""), (bound["account_ref"], folder[0])):
        raise Ineligible("原记录与当前账号或文件夹不一致，请在原网盘核对。")
    return dict(source="版本更新插件", decision="旧任务 · 选择方式未记录", purpose="洗版",
                marks_json=json.dumps([task["target_mark"]]), library="已有其他版本，原片保留",
                original_id=task["original_item_id"], folder_key=slot,
                folder_name=q.safe_text(folder[1], 128), label="原用途的现有文件夹",
                rule="原任务按用途选择文件夹", service=q.safe_text(original.get("name"), 48) or pid,
                slot_binding=q.digest(pid, bound["account_ref"], folder[0], slot), slot_folder=folder[0])


def annotate(c, uid, rows, entries):
    """Cheap local hints only. Never call a provider when rendering a list."""
    shown = {row["task_id"]: row for row in rows}
    if not shown:
        return
    ids = list(shown)
    events = _current_attempt(c, uid, ids, _events(c, uid, ids))
    for task in c.execute(
            "SELECT * FROM download_tasks WHERE user_id=? AND task_id IN (SELECT value FROM json_each(?))",
            (uid, json.dumps(ids))):
        out = shown[task["task_id"]]
        evidence = events.get(task["task_id"])
        if _can_recover(task, evidence) and out.get("intent"):
            out["can_recover"] = True
            out["reason"] = "原网盘未确认结果。若已确认添加失败或已取消，可修改任务。"
        why = _blocked(task, evidence)
        if not why and not out.get("intent"):
            from server.downloads.planning import visible_intent
            try:
                legacy = _early_upgrade(c, dict(task), evidence, entries.get(task["provider"]))
                out["intent"] = dict(visible_intent(legacy), protocol=protocol(task["uri"]),
                                     explanation="旧任务显示原用途当前对应的目录，更换前将核对版本和授权。")
            except Ineligible as error:
                why = str(error)
            except (ValueError, TypeError, PermissionError):
                why = _NO_HISTORY
        out.update(can_retarget=not why, retarget_reason=why)


def _approved(center, c, task, pid, kind, *, recover=False):
    """Return a single pinned route for this order. Never inherit the automatic fallback."""
    uid, slot = task["user_id"], task["destination_key"]
    target = center.plugins._download_providers.get(pid)
    if not target or not q.matches(c, uid, pid, target) or not target.get("revision"):
        raise Ineligible(_TARGET)
    if kind not in target.get("protocols", PROTOCOLS):
        raise Ineligible("所选网盘不支持这个链接类型，请选择其他网盘。")
    if target.get("authorization") == "account":
        _admin(c, uid)
    scoped = center.dispatch.upgrades_only
    grant, routes, extra = "", {}, {}
    if task["target_mark"]:
        if center.upgrades.check(c, task):
            raise Ineligible("原版本或来源授权待核对，请等待来源更新后再试。")
        seen = center.upgrades.edition(uid, task["canonical_key"], task["target_mark"], task["original_item_id"])
        if not seen or seen.present:
            raise Ineligible("原片有变化或已有目标版本，请核对片库。")
        grant = task["upgrade_grant"]
        row = c.execute("SELECT routes_json FROM download_upgrade_permissions WHERE user_id=? AND grant_id=?",
                        (uid, grant)).fetchone()
        batch = c.execute("SELECT allowed_json FROM download_batch_choices WHERE user_id=? AND grant_id=?",
                          (uid, grant)).fetchone()
        extra = json.loads(batch[0]) if batch else {}
        routes = json.loads(row[0]) if row else {}
        if not routes and pid != task["provider"]:
            raise Ineligible(_TARGET)
    else:
        seen = editions.for_task(center, c, task)
        if not seen or seen.present or seen.ambiguous:
            raise Ineligible("作品归属有变化或已获得该版本，请核对片库。")
        if scoped:
            if center.selections.check(c, task):
                raise Ineligible("本人选择或来源已变化，请核对原记录。")
            row = center.selections._grant(c, uid)
            grant, routes = row["grant_id"], json.loads(row["routes_json"])
        elif c.execute("SELECT 1 FROM download_confirmations WHERE user_id=? AND task_id=?",
                       (uid, task["task_id"])).fetchone():
            raise Ineligible(_TARGET)
        elif task["origin"] == "pool":
            from server.downloads.links import pool_resource
            if not task["source_ref"].startswith("pool:"):
                raise Ineligible(_OLD)
            original = pool_resource(c, uid, int(task["source_ref"][5:]), task["uri"], sending=True)
            if original.key != task["canonical_key"]:
                raise Ineligible(_CHANGED)
        elif task["origin"] == "saved":
            link = task["source_ref"].removeprefix("saved:")
            original = center.links.resolve(c, uid, link, False)
            if original.key != task["canonical_key"] or original.uri != task["uri"]:
                raise Ineligible(_CHANGED)
    if not routes and not scoped:
        return "", {}
    if not grant or not center.dispatch._can_send(task, c):
        raise Ineligible(_TARGET)
    route = routes.get(kind)
    if not route:
        raise Ineligible(_TARGET)
    # A backup-only service is not a new primary grant before the first attempt.
    # A matching prior service remains available for a one-order folder edit, and
    # explicit single-task recovery after primary failure may move to the already
    # authorized backup service.
    if pid == task["provider"]:
        route = order_routes.pinned_route(c, task, grant, route)
    elif pid != route["provider"]:
        candidate = extra.get(pid)
        if not candidate and recover:
            backup = route.get("backup")
            if isinstance(backup, dict) and backup.get("provider") == pid:
                prior = order_routes.order_record(c, task, grant)
                if prior:
                    pinned_bk = json.loads(prior["backup_json"] or "{}")
                    bk_route = pinned_bk.get("route") if isinstance(pinned_bk, dict) else None
                    if isinstance(bk_route, dict) and bk_route.get("provider") == pid:
                        candidate = bk_route
                else:
                    candidate = backup
        route = candidate
    if (not route or route["provider"] != pid or route["destination_key"] != slot
            or not center.upgrades._matches(route)):
        raise Ineligible(_TARGET)
    return grant, {k: v for k, v in route.items() if k != "backup"}


def _conflict(c, task, intent):
    uid, key, rk = task["user_id"], task["work_key"], task["resource_id"]
    if (not key or q.work_key(task["canonical_key"]) != key or q.resource_key(task["uri"]) != rk
            or q.old_receipt(c, uid, key, rk)):
        return True
    for old in c.execute(
        "SELECT * FROM download_tasks WHERE user_id=? AND task_id!=? AND state!='cancelled' "
        "AND (resource_id=? OR work_key=? OR (origin=? AND source_ref!='' AND source_ref=?))",
        (uid, task["task_id"], rk, key, task["origin"], task["source_ref"]),
    ):
        if (intent["original_id"] and old["state"] == "completed" and old["item_id"] == intent["original_id"]
                and old["work_key"] == key and old["resource_id"] != rk and not old["migration_hold"]
                and (not task["target_mark"] or old["target_mark"] != task["target_mark"])
                and (old["origin"], old["source_ref"]) != (task["origin"], task["source_ref"])):
            continue
        return True
    return False


def _binding(task):
    return q.digest(task["provider"], task["provider_plugin"], task["account_ref"], task["folder_id"])


def _proof(context, prior=""):
    now = int(time.time())
    issued = int(prior.partition(".")[0]) if prior else now
    if not 0 <= now - issued < 300:
        raise Ineligible("预览已过期，请重新核对。")
    payload = json.dumps([issued, context], sort_keys=True).encode()
    token = str(issued) + "." + hmac.digest(_SECRET, payload, "sha256").hex()
    if prior and not hmac.compare_digest(token, prior):
        raise Ineligible("任务、连接或额度已变化，请重新预览。")
    return token


def _apply(c, task, plan, goal, grant, route):
    uid, tid = task["user_id"], task["task_id"]
    # Never create a second order or touch source rows, global bindings, rules or the next batch.
    if grant:
        if not task["target_mark"]:
            changed = c.execute(
                "UPDATE download_confirmations SET provider=? WHERE user_id=? AND task_id=? AND grant_id=? "
                "AND provider=?", (goal["provider"], uid, tid, grant, task["provider"]),
            )
            if changed.rowcount != 1:
                raise Ineligible(_CHANGED)
        c.execute("DELETE FROM download_order_routes WHERE user_id=? AND task_id=?", (uid, tid))
    binding = goal["key"], goal["folder"], "本次文件夹", "本人更换本次去向", goal["service"]
    if "slot_binding" in plan:
        # This is the first explicit per-task destination. No retroactive
        # receipt, approval or purported manual/automatic decision is created.
        c.execute(
            "INSERT INTO download_intents(task_id,user_id,source,decision,purpose,marks_json,library,original_id,"
            "folder_key,folder_name,label,rule,service,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, uid, plan["source"], plan["decision"], plan["purpose"], plan["marks_json"], plan["library"],
             plan["original_id"], *binding, utc_now_iso()),
        )
    elif c.execute("UPDATE download_intents SET folder_key=?,folder_name=?,label=?,rule=?,service=? "
                   "WHERE user_id=? AND task_id=?", (*binding, uid, tid)).rowcount != 1:
        raise Ineligible(_CHANGED)
    c.execute("INSERT OR REPLACE INTO download_receiver_pins VALUES(?,?,?)",
              (tid, goal["provider"], goal["revision"]))
    recover = task["state"] == "needs_review"
    if recover:
        prior = c.execute("SELECT * FROM download_matches WHERE task_id=? AND user_id=?", (tid, uid)).fetchone()
        c.execute(
            "INSERT INTO download_recoveries(user_id,task_id,revision,provider,request_id,remote_id,binding,"
            "resource_id,prior_progress,prior_library_id,prior_root_digest,confirmed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, tid, task["revision"] + 1, task["provider"], task["request_id"], task["remote_id"],
             _binding(task), task["resource_id"], task["progress"], prior and prior["library_id"],
             prior and prior["root_digest"], utc_now_iso()),
        )
        if prior and c.execute("DELETE FROM download_matches WHERE user_id=? AND task_id=? "
                               "AND source_id IS NULL AND confirmed_at IS NULL", (uid, tid)).rowcount != 1:
            raise Ineligible(_CHANGED)
    fresh = q.update(c, task, "recover" if recover else "retarget",
                     **({"request_id": "", "remote_id": "", "progress": None} if recover else {}),
                     provider=goal["provider"], provider_plugin=goal["plugin_id"],
                     account_ref=goal["account"], folder_id=goal["id"], issue="", state=goal["status"],
                     checked_at=0, not_before=max(int(time.time()) + 60,
                         task["not_before"] if task["state"] == "queued" else 0))
    order_routes.stamp(c, fresh, grant, route, None)
    c.execute(
        "INSERT INTO download_target_changes VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (uid, tid, fresh["revision"], task["provider"], plan["folder_name"], plan.get("slot_binding") or _binding(task),
         fresh["provider"], goal["folder"], _binding(fresh), q.digest(grant, route), utc_now_iso()),
    )


def _one(center, c, uid, session, request, evidence, goal, confirm, recover):
    tid = request["task_id"]
    out = dict(task_id=tid, revision=request["revision"], title="", canonical_key="", provider="", service="",
               folder="", protocol="", state="", paused=False, eligible=False, proof="", reason="")
    try:
        task = q.get_task(c, uid, tid)
        plan = c.execute("SELECT * FROM download_intents WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
        plan = dict(plan) if plan else {}
        out.update(provider=task["provider"], title=q.safe_text(task["title"], 220),
                   canonical_key=task["canonical_key"], state=task["state"], paused=bool(task["paused"]),
                   service=plan["service"] if plan else "", folder=plan["folder_name"] if plan else "")
        if task["revision"] != request["revision"]:
            raise Ineligible(_CHANGED)
        why = _blocked(task, evidence)
        if recover:
            if not plan or not _can_recover(task, evidence):
                raise Ineligible("没有可由本人处理的原回执，请刷新任务。")
            if c.execute("SELECT 1 FROM download_observations WHERE task_id=? AND lease_until>?",
                         (tid, int(time.time()))).fetchone():
                raise Ineligible("正在核对原任务，请等核对结束后再修改。")
        elif why:
            raise Ineligible(why)
        out["protocol"] = protocol(task["uri"])
        old = task["provider"]
        entry = center.plugins._download_providers.get(old)
        if not plan:
            plan = _early_upgrade(c, task, evidence, entry)
            out.update(service=plan["service"], folder=plan["folder_name"])
        bound = account(c, uid, old)
        if (not entry or entry["plugin_id"] != task["provider_plugin"] or not q.matches(c, uid, old, entry)
                or q.receiver_changed(c, task, entry) or bound.get("state") not in BOUND
                or (not plan.get("slot_binding") and
                    (bound.get("account_ref") != task["account_ref"] or not task["account_ref"]))):
            raise Ineligible("请先核对原网盘连接和账号。")
        if entry.get("authorization") == "account":
            _admin(c, uid)
        if task["folder_id"] and task_destination(c, task, task["account_ref"]) != task["folder_id"]:
            raise Ineligible("原文件夹绑定已变化，请先核对。")
        if old == goal["provider"] and (task["folder_id"] or plan.get("slot_folder")) == goal["id"]:
            raise Ineligible("已经是这个网盘和文件夹，无需更换。")
        match = c.execute("SELECT * FROM download_matches WHERE user_id=? AND task_id=?", (uid, tid)).fetchone()
        if _conflict(c, task, plan) or (match and (not recover or match["source_id"] is not None
                                                  or match["confirmed_at"] is not None)):
            raise Ineligible("有相同资源或原接收记录，请先核对。")
        grant, route = _approved(center, c, task, goal["provider"], out["protocol"], recover=recover)
        authority = order_routes.order_record(c, task, grant) if grant else None
        if authority and authority["rejected_digest"]:
            raise Ineligible(_SENT)
        signature = _proof((session, uid, tid, recover, task["request_id"], task["remote_id"],
                            dict(match) if match else None, task["revision"], task["resource_id"], task["origin"],
                            task["source_ref"], task["canonical_key"], task["target_mark"], task["destination_key"],
                            task["uri"], _binding(task), entry.get("revision"), dict(plan), grant, route, goal,
                            dict(authority) if authority else None), request.get("proof", ""))
        if confirm:
            if not request.get("proof"):
                raise Ineligible("请先预览新去向。")
            _apply(c, task, plan, goal, grant, route)
        out.update(proof=signature, eligible=True)
    except Ineligible as error:
        out["reason"] = str(error)
    except (PermissionError, LookupError, ValueError, TypeError):
        out["reason"] = "原记录或权限无法确认，请刷新后核对。"
    return out


@contextmanager
def _original_guard(center, uid, ids, recover):
    if not recover:
        yield
        return
    with center.db.user_db() as c:
        q.check_user(c, uid)
        task = q.get_task(c, uid, ids[0])
    # A manual status check may already be obtaining a late receipt.
    # Never wait on two provider locks in opposite orders.
    lock = center.access.guard(uid, task["provider"])
    if not lock.acquire(blocking=False):
        raise ValueError(_CHANGED)
    try:
        yield
    finally:
        lock.release()


def change_targets(center, uid, session, *, provider, folder_id, items, confirm=False, recover=False,
                   failure_confirmed=False):
    _operator()
    ids = [p["task_id"] for p in items]
    if (type(recover) is not bool or type(failure_confirmed) is not bool or (recover and len(ids) != 1)
            or failure_confirmed != (recover and confirm)):
        raise ValueError("请单独核实原任务的结果。")
    if (not session or not 1 <= len(ids) <= 50 or len(set(ids)) != len(ids)
            or type(confirm) is not bool or any(confirm != bool(p.get("proof")) for p in items)):
        raise ValueError("请重新选择任务。")
    pid = q.identifier(provider)
    access = center.access
    if center.dispatch.upgrades_only:
        # The restricted lane belongs to an explicitly authorised administrator.
        # Deny other profiles before even consulting connection state.
        with center.db.user_db() as c:
            _admin(c, uid)
    # List only the selected parent. Keep all receiver I/O outside the SQLite writer.
    with access.guard(uid, pid), _original_guard(center, uid, ids, recover):
        entry, selected = access.recheck_folder(uid, pid, session, folder_id)
        with center.plugins._installation_lock, center.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE" if confirm else "BEGIN")
            if center.dispatch.upgrades_only:
                _admin(c, uid)
            else:
                q.check_user(c, uid)
            key, folder = access.one_folder(c, uid, pid, session, entry, folder_id)
            bound = account(c, uid, pid)
            if (selected[:2] != (bound["account_ref"], folder) or bound["plugin_id"] != entry["plugin_id"]
                    or bound["state"] not in BOUND):
                raise PermissionError
            goal = dict(key=key, folder=folder, account=bound["account_ref"], id=folder_id,
                        provider=pid, service=q.safe_text(entry.get("name"), 48) or pid,
                        plugin_id=entry["plugin_id"], revision=entry.get("revision", ""),
                        status=q.once_state(uid, pid, bound, key, folder_id),
                        quota_left=bound.get("quota_left"), quota_total=bound.get("quota_total"))
            evidence = _current_attempt(c, uid, ids, _events(c, uid, ids))
            output = []
            for request in items:
                if confirm:
                    c.execute("SAVEPOINT target_edit")
                row = _one(center, c, uid, session, request, evidence.get(request["task_id"]), goal, confirm, recover)
                if confirm:
                    if not row["eligible"]:
                        c.execute("ROLLBACK TO target_edit")
                    c.execute("RELEASE target_edit")
                    output.append(dict(task_id=row["task_id"], changed=row["eligible"], reason=row["reason"]))
                else:
                    output.append(row)
            if confirm:
                return dict(items=output, changed=sum(row["changed"] for row in output))
            return dict(recovery=recover, service=goal["service"], folder=folder, state=bound["state"],
                        quota_left=goal["quota_left"], quota_total=goal["quota_total"],
                        items=output, eligible=sum(row["eligible"] for row in output))
