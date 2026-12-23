"""A per-order release never switches the waiting queue to a different service."""
from __future__ import annotations

import hashlib
import json
import re
import time
import secrets

from server.downloads import observation as obs, order_routes, queue as q, remote_cancel
from server.downloads.providers import account, BOUND, destination
from server.downloads.upgrades import _admin, _operator

ZERO_WINDOW = 3600
WINDOW = 120
PROBE = 180
LIMIT = 2


def _pin(c, uid, pid, entry):
    record = account(c, uid, pid)
    if (not entry or not entry.get("revision") or not entry.get("supports_cancel")
            or entry.get("cancel_scope") != "intermediate" or entry.get("queue_stage") != "intermediate"
            or not entry.get("queue_scope") or not entry.get("rotation")
            or not q.matches(c, uid, pid, entry) or record.get("state") not in BOUND
            or not record.get("account_ref")):
        return ""
    return obs._scope(uid, pid, entry, record["account_ref"])


def _rule(c, uid, pid):
    return c.execute("SELECT * FROM download_rotation_rules WHERE user_id=? AND provider=?", (uid, pid)).fetchone()


def _sample(c, uid, pid):
    return c.execute("SELECT * FROM download_lane_samples WHERE user_id=? AND provider=?", (uid,pid)).fetchone()


def policy(c, uid, pid, entry):
    pin = _pin(c, uid, pid, entry)
    rule = _rule(c,uid,pid)
    valid = bool(rule and pin and rule["pin"] == pin and rule["enabled"])
    return dict(provider=pid, name=entry.get("name") or pid, available=bool(pin), enabled=valid,
                backup=bool(valid and rule["backup"]), halted=bool(valid and rule["strikes"] >= LIMIT),
                revision=q.digest(uid,pid,pin,list(rule) if rule else []))


def configure(center, uid, provider, revision, enabled, backup):
    _operator()
    with center.plugins._installation_lock, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        _admin(c,uid)
        entry = center.plugins._download_providers.get(provider)
        if not entry or not entry.get("rotation") or not center.dispatch.upgrades_only:
            raise PermissionError
        old = policy(c,uid,provider,entry)
        if old["revision"] != revision or enabled and not old["available"]:
            raise ValueError("服务或授权已变化，请刷新后再操作。")
        if enabled and old["enabled"] and old["backup"] == backup:
            return old
        pin = _pin(c,uid,provider,entry)
        last = c.execute("SELECT coalesce(max(id),0) FROM download_tasks").fetchone()[0]
        c.execute("INSERT OR REPLACE INTO download_rotation_rules(user_id,provider,pin,after_id,backup,enabled,token) "
                  "VALUES(?,?,?,?,?,?,?)",(uid,provider,pin,last,int(enabled and backup),int(enabled),secrets.token_hex(16)))
        return policy(c,uid,provider,entry)


def record(c, task, entry, reply):
    """An account-only window is a lower bound. It is never a global capacity claim."""
    if not entry.get("rotation"):
        return
    uid, pid = task["user_id"], task["provider"]
    pin = _pin(c,uid,pid,entry)
    data = reply.get("lane")
    now = int(time.time())
    if not pin or not obs.linked(c,task,entry) or not isinstance(data,dict) or data.get("account_ref") != task["account_ref"]:
        return
    stamp = data.get("observed_at")
    if (type(stamp) is not int or not 0 <= now-stamp <= obs.FRESH or data.get("complete_for_owner") is not True
            or not remote_cancel.exact(task,reply)):
        return
    last = _sample(c,uid,pid)
    if last and last["pin"] == pin and last["sampled"] > stamp:
        return
    try:
        busy, waiting = data["running"], data["pending"]
        if not isinstance(busy,list) or not isinstance(waiting,list) or len(busy)+len(waiting)>500:
            return
        units = {q.remote_identifier(i) for i in busy+waiting}
        if len(units) != len(busy)+len(waiting):
            return
    except (ValueError, KeyError, TypeError):
        return
    flow = q.digest(pin, sorted(busy))
    if last and last["pin"] == pin and last["sampled"] == stamp:
        return (last["flow"]==flow and sorted(last_ids(last, "waiting"))==sorted(waiting))
    members = {}
    roles = {r:"running" for r in busy}
    roles.update({r:"waiting" for r in waiting})
    for row in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND provider=? AND account_ref=? "
                         "AND state IN ('running','submitted') AND remote_id IN (SELECT value FROM json_each(?))",
                         (uid,pid,task["account_ref"],json.dumps(list(units)))):
        if obs.linked(c,row,entry):
            members[row["task_id"]] = [roles[row["remote_id"]],obs.binding(row,entry)]
    # A-B, B-C, C-D is not one continuously waiting order. Scope the
    # observation to each locally identifiable request and its binding.
    continuous = {}
    prior = {}
    if (last and last["pin"] == pin and last["flow"] == flow
            and 0 < stamp-last["sampled"] <= obs.FRESH):
        prior = json.loads(last["members"])
    for tid, (role, binding) in members.items():
        if role == "waiting":
            since = stamp
            if prior.get("tasks", {}).get(tid) == [role, binding]:
                since = prior.get("continuous", {}).get(tid, stamp)
            continuous[tid] = since
    since = min(continuous.values(), default=stamp)
    c.execute("INSERT OR REPLACE INTO download_lane_samples VALUES(?,?,?,?,?,?,?,?,?)",
              (uid,pid,pin,stamp,since,flow,len(busy),len(waiting),
               json.dumps({"tasks":members,"waiting":waiting,"continuous":continuous})))
    rule = _rule(c,uid,pid)
    if not rule or not rule["enabled"] or rule["pin"] != pin:
        return True
    original=c.execute("SELECT original_id FROM download_rotations WHERE task_id=? AND user_id=?",
                       (rule["last_task"],uid)).fetchone()
    successors = set(json.loads(rule["successors"]))
    if (original and rule["last_flow"] != flow and original[0] not in units
            and successors.intersection(busy)):
        # A disappearing worker can also be a disconnect. Only an observed
        # successor may unlock the next release, never a lower headcount.
        c.execute("UPDATE download_rotation_rules SET last_task='', next_check=? WHERE user_id=? AND provider=?",
                  (stamp+PROBE,uid,pid))
    if (rule["strikes"] and task["remote_id"] in successors and task["remote_id"] in busy and reply.get("state") == "running"
            and (obs.percent(reply.get("progress")) or 0)>0 and rule["last_flow"] != flow and not original):
        c.execute("UPDATE download_rotation_rules SET strikes=0 WHERE user_id=? AND provider=?", (uid,pid))
    return True


def last_ids(sample,key):
    return json.loads(sample["members"])[key]


def _candidates(c,uid,pid,entry,now):
    rule, lane = _rule(c,uid,pid), _sample(c,uid,pid)
    if (not rule or not lane or not rule["enabled"] or rule["pin"]!=lane["pin"]
            or rule["pin"]!=_pin(c,uid,pid,entry) or not 0<=now-lane["sampled"]<=obs.FRESH
            or rule["strikes"]>=LIMIT or rule["last_task"] or now < rule["next_check"]
            or lane["sampled"]-lane["since"]<WINDOW or not lane["waiting"] or not lane["busy"]):
        return []
    # At least one other identifiable order has continuously waited in this same lane.
    members = last_ids(lane,"tasks")
    continuous = json.loads(lane["members"]).get("continuous", {})
    choices = []
    waiting = False
    for row in c.execute("SELECT * FROM download_tasks WHERE user_id=? AND provider=? AND "
                         "state IN ('submitted','running') AND paused=0 AND migration_hold=0 AND issue=''",
                         (uid,pid)):
        task=dict(row)
        role, binding=members.get(task["task_id"],("", ""))
        if not role or obs.binding(task,entry)!=binding or not obs.linked(c,task,entry):
            continue
        if (role=="waiting" and task["state"]=="submitted"
                and lane["sampled"]-continuous.get(task["task_id"], lane["sampled"]) >= WINDOW):
            waiting=True
        if task["id"]<=rule["after_id"] or role!="running" or task["state"]!="running":
            continue
        last=obs.previous(c,task,entry)
        if (last.get("status")=="stalled" and obs._valid(last,now) and last.get("phase") in ("running","downloading")
                and last["sampled"]-last["baseline"]>=ZERO_WINDOW and last["baseline"]>0
                and last["percent"]==0 and task["progress"]==0 and not last.get("received")
                and task["legacy_order"] is None and last.get("advanced", 0) <= last["baseline"]
                and not c.execute("SELECT 1 FROM download_rotations WHERE task_id=?",(task["task_id"],)).fetchone()):
            choices.append((last["baseline"],task["id"],task))
    return [v[2] for v in sorted(choices)] if waiting else []


def arm(center,c,task,entry,reply):
    uid,pid,tid=task["user_id"],task["provider"],task["task_id"]
    now=int(time.time())
    _admin(c,uid)
    if not center.dispatch.upgrades_only:
        raise PermissionError
    if (not record(c,task,entry,reply) or reply.get("phase","running") not in ("running","downloading")
            or reply.get("retry_after") or reply.get("error")):
        raise ValueError("队列未能核实。")
    options=_candidates(c,uid,pid,entry,now)
    lane=reply.get("lane") or {}
    if (not options or options[0]["task_id"]!=tid or task["remote_id"] not in lane.get("running",[])
            or not lane.get("pending") or lane.get("observed_at")!=_sample(c,uid,pid)["sampled"]
            or not 0<=now-lane.get("observed_at",0)<=15 or obs.percent(reply.get("progress"))!=0
            or ("bytes_done" in reply and obs.counter(reply["bytes_done"]) != 0)
            or (obs.previous(c,task,entry).get("received") is not None and "bytes_done" not in reply)
            or reply.get("state")!="running"):
        raise ValueError("原队列已有变化。")
    rule=_rule(c,uid,pid)
    route=c.execute("SELECT * FROM download_order_routes WHERE task_id=? AND user_id=?",(tid,uid)).fetchone()
    if not route or route["rejected_digest"] or json.loads(route["primary_json"])["provider"]!=pid:
        raise PermissionError
    can_fallback=rule["backup"] and bool(json.loads(route["backup_json"]))
    c.execute("INSERT INTO download_rotations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
              (tid,uid,pid,obs.binding(task,entry),rule["pin"],now,"checking",int(can_fallback),
               q.digest(task["request_id"],task["resource_id"]),q.digest(task["remote_id"]),
               task["remote_id"],task["request_id"],task["folder_id"]))
    c.execute("UPDATE download_rotation_rules SET last_flow=?,last_task=?,strikes=strikes+1,next_check=?,successors=? "
              "WHERE user_id=? AND provider=?",(_sample(c,uid,pid)["flow"],tid,now+PROBE,json.dumps(lane["pending"]),uid,pid))


def authorized(c,task,entry):
    uid,pid=task["user_id"],task["provider"]
    r=_rule(c,uid,pid)
    return bool(r and r["enabled"] and r["pin"]==_pin(c,uid,pid,entry)
                and r["last_task"]==task["task_id"] and task["id"]>r["after_id"])


def _proof_key(task, row, digest, observed):
    return q.digest(row["binding"], row["requested"], task["remote_id"], task["request_id"],
                    task["folder_id"], task["resource_id"], digest, observed)


def _bind_stop(c, task, row, reply):
    """Accept evidence only from the pinned receiver, never from a browser payload."""
    proof = reply.get("terminal")
    if (not isinstance(proof, dict) or not remote_cancel.exact(task, reply)
            or reply.get("scope") != "intermediate" or reply.get("confirmed") is not True
            or reply.get("cloud_stopped") is not True or proof.get("final") is not True
            or proof.get("outcome") not in ("cancelled", "failed")
            or proof.get("file_created") is not False or proof.get("retry_pending") is not False
            or any(proof.get(k) != task[k] or not task[k]
                   for k in ("request_id", "resource_id", "account_ref", "remote_id", "task_id"))
            or row["original_folder"] != task["folder_id"]
            or row["original_request"] != task["request_id"] or row["original_id"] != task["remote_id"]
            or row["previous_attempt"] != q.digest(task["request_id"],task["resource_id"])):
        return False
    digest = proof.get("cloud_digest")
    observed = proof.get("observed")
    if (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or type(observed) is not int or not row["requested"] <= observed <= int(time.time())):
        return False
    values = (task["task_id"], digest, observed, _proof_key(task, row, digest, observed))
    c.execute("INSERT OR IGNORE INTO download_stop_evidence VALUES(?,?,?,?)", values)
    return c.execute("SELECT 1 FROM download_stop_evidence WHERE task_id=? AND cloud_digest=? "
                     "AND observed=? AND receipt_digest=?", values).fetchone() is not None


def resolve(c,task,entry,reply,changes):
    """Never translate an intermediate cancellation into proof of cloud termination."""
    if not entry.get("rotation") or not changes:
        return changes
    tid=task["task_id"]
    row=c.execute("SELECT * FROM download_rotations WHERE task_id=?",(tid,)).fetchone()
    if not row or row["binding"]!=obs.binding(task,entry):
        return changes
    if (row["outcome"]=="checking" and changes.get("issue")=="cancel_pending"
            and reply.get("state")=="cancelling" and reply.get("intermediate_released") is True
            and reply.get("scope")=="intermediate" and remote_cancel.exact(task,reply)):
        # This receipt only describes the intermediary. The original still
        # owns the deduplication reservation until independent settlement.
        c.execute("UPDATE download_rotations SET outcome='parked' WHERE task_id=?", (tid,))
    if changes.get("state")!="cancelled":
        return changes
    if not _bind_stop(c, task, row, reply):
        c.execute("UPDATE download_cancel_requests SET status='unknown' WHERE task_id=?",(tid,))
        return dict(issue="cancel_unknown")
    c.execute("UPDATE download_rotations SET outcome='stopped' WHERE task_id=?",(tid,))
    return dict(state="needs_review",issue="stopped_verified")


def advance(center,uid,tid):
    """Commit handoff on the same order. A later dispatch revalidates stock and approval."""
    with center.plugins._installation_lock, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        task=q.get_task(c,uid,tid)
        row=c.execute("SELECT * FROM download_rotations WHERE task_id=? AND user_id=?",(tid,uid)).fetchone()
        if not row or row["outcome"]!="stopped" or not row["backup"] or task["issue"]!="stopped_verified":
            return
        c.execute("UPDATE download_rotations SET checked=? WHERE task_id=?",(int(time.time()),tid))
        evidence = c.execute("SELECT * FROM download_stop_evidence WHERE task_id=?", (tid,)).fetchone()
        if not evidence or evidence["receipt_digest"] != _proof_key(
                task, row, evidence["cloud_digest"], evidence["observed"]):
            return
        pid=task["provider"]
        entry=center.plugins._download_providers.get(pid)
        rule=_rule(c,uid,pid)
        if (not entry or not rule or not rule["enabled"] or not rule["backup"] or rule["pin"]!=row["pin"]
                or rule["pin"]!=_pin(c,uid,pid,entry) or task["id"]<=rule["after_id"]
                or row["binding"]!=obs.binding(task,entry) or not remote_cancel._authorized(center,c,task)
                or not obs.linked(c,task,entry) or not center.dispatch.upgrades_only):
            return
        _admin(c,uid)
        from server.downloads.retarget import _conflict
        plan=c.execute("SELECT * FROM download_intents WHERE user_id=? AND task_id=?",(uid,tid)).fetchone()
        if not plan or _conflict(c,task,plan):
            return
        moved=order_routes._move_to_backup(center,c,task,"confirmed_stop",terminated=True)
        if moved:
            c.execute("UPDATE download_rotations SET outcome='backup' WHERE task_id=?",(tid,))
            c.execute("DELETE FROM download_observations WHERE task_id=?",(tid,))


def service(center):
    if not center.dispatch.upgrades_only or center.dispatch._stop.is_set():
        return
    with center.db.user_db() as c:
        routes=list(c.execute("SELECT user_id,provider FROM download_rotation_rules WHERE enabled=1"))
        ready=list(c.execute("SELECT user_id,task_id FROM download_rotations WHERE outcome='stopped' AND backup=1 "
                             "ORDER BY checked,requested LIMIT 24"))
    for uid,tid in ready:
        try:
            advance(center,uid,tid)
        except (ValueError,PermissionError):
            continue
    for uid,pid in routes:
        try:
            entry=center.plugins.download_providers().get(pid)
            if not entry:
                continue
            with center.db.user_db() as c:
                c.execute("BEGIN")
                candidates=_candidates(c,uid,pid,entry,int(time.time()))
                if not candidates:
                    continue
                task=candidates[0]
                target=remote_cancel.option(center,c,task,entry)
            if target:
                remote_cancel.request(center,uid,task["task_id"],revision=task["revision"],confirm=True,
                                      confirmation=target["confirmation"],automatic=True)
        except (PermissionError,ValueError):
            continue



def throttle(c,task,entry):
    uid,pid = task["user_id"],task["provider"]
    rule, lane = _rule(c,uid,pid), _sample(c,uid,pid)
    return bool(rule and rule["enabled"] and lane and task["id"]>rule["after_id"]
                and rule["pin"]==lane["pin"]==_pin(c,uid,pid,entry)
                and 0<=time.time()-lane["sampled"]<=obs.FRESH and lane["waiting"]>=2)

# One partition for the panel, its paginated filters and the action badge.
GROUP = f"""CASE
    WHEN state IN ('completed','cancelled') THEN NULL
    WHEN migration_hold OR paused THEN 'held'
    WHEN issue='cancel_unknown' THEN 'action'
    WHEN issue='cancel_pending' OR ({q.REVIEW_KIND})='waiting' THEN 'checking'
    WHEN issue IN ('waiting_login','unavailable','folder_changed','receiver_changed','access')
         OR state IN ('waiting_login','waiting_destination','waiting_resource','waiting_space',
                      'needs_review','failed') THEN 'action'
    WHEN state='waiting_quota' THEN 'quota'
    WHEN state='downloaded' THEN 'import'
    WHEN state='submitted' THEN 'waiting'
    WHEN state='running' AND EXISTS (
        SELECT 1 FROM download_observations o WHERE o.task_id=download_tasks.task_id
        AND o.status='stalled' AND o.sampled BETWEEN unixepoch()-480 AND unixepoch()
    ) THEN 'stalled'
    WHEN state='running' THEN 'running'
    ELSE 'local' END"""
GROUPS = ("action","local","waiting","running","stalled","checking","quota","import","held")


def overview(c, uid, entries, editable, channels):
    counts = dict(c.execute("SELECT "+GROUP+" AS section,count(*) FROM download_tasks "
                            "WHERE user_id=? AND state NOT IN ('completed','cancelled') GROUP BY section", (uid,)))
    lanes = []
    for service in channels:
        pid = service["id"]
        entry = entries.get(pid)
        # Channel visibility does not grant permission to configure rotation.
        if editable and entry and entry.get("rotation") and not service.get("status_only"):
            view = policy(c, uid, pid, entry)
            lane = _sample(c, uid, pid)
            if (view["available"] and lane and lane["pin"] == _pin(c, uid, pid, entry)
                    and 0 <= time.time() - lane["sampled"] <= obs.FRESH):
                view.update(busy=lane["busy"], waiting=lane["waiting"], sampled=lane["sampled"])
            rule = _rule(c, uid, pid)
            view["checking"] = bool(rule and rule["last_task"] and view["enabled"])
        else:
            view = dict(provider=pid, available=False, enabled=False, backup=False, halted=False,
                        checking=False, unsupported=True, revision="")
        states = service["task_counts"]
        if service["state"] in BOUND and view.get("busy") is None:
            view.update(busy=states.get("running", 0),
                        waiting=sum(states.get(s, 0) for s in ("queued", "waiting_quota", "submitted")))
        view.update(name=service["name"], state=service["state"],
                    task_counts=states, waiting_quota=states.get("waiting_quota", 0))
        lanes.append(view)
    return dict(groups=counts,lanes=lanes)


def annotate(c,uid,items,entries):
    if not items:
        return
    ids=json.dumps([i["task_id"] for i in items])
    moves={r["task_id"]:r for r in c.execute("SELECT * FROM download_rotations WHERE user_id=? "
          "AND task_id IN (SELECT value FROM json_each(?))",(uid,ids))}
    for item in items:
        pid=item["provider"]
        entry=entries.get(pid)
        if entry and entry.get("rotation") and item["state"] in obs.LIVE and not item.get("cancel_status"):
            item["intermediate"]=True
            if (item.get("observation") or {}).get("status")=="stalled":
                rule=_rule(c,uid,pid)
                opted=rule and rule["enabled"] and rule["pin"]==_pin(c,uid,pid,entry)
                if not opted:
                    item["reason"]="尚未看到新进度，系统会继续核对。自动让位未开启，请勿重复提交。"
                elif c.execute("SELECT 1 FROM download_tasks WHERE task_id=? AND id<=?",
                               (item["task_id"],rule["after_id"])).fetchone():
                    item["reason"]="这是开启自动让位前的原单。系统只核对进度，不会自动取消或改投。"
                elif rule["strikes"]>=LIMIT:
                    item["reason"]="连续让位后仍未见递补进展，已暂停让位。请核对原服务。"
                else:
                    item["reason"]="系统将复查零进度时长和后续排队情况。满足条件后才会逐笔让位。"
            if item["state"]=="submitted" and (item.get("observation") or {}).get("status")!="unknown":
                item["reason"]="中转服务已排队，尚未确认网盘开始下载。无需重复提交。"
        move=moves.get(item["task_id"])
        if not move or item["state"] in ("completed","cancelled","downloaded"):
            continue
        if (move["outcome"]=="declined" and item["state"]=="failed" and not item.get("target_mark")
                and c.execute("SELECT 1 FROM download_tasks t JOIN download_intents i ON t.task_id=i.task_id "
                              "WHERE t.task_id=? AND t.user_id=? AND t.origin='pool' AND i.original_id IS NULL "
                              "AND t.issue='backup_refused'",(item["task_id"],uid)).fetchone()):
            item["can_compare"]=True
        if move["outcome"]=="parked" and item.get("cancel_status"):
            item["intermediate_released"]=True
            item["reason"]="中转服务已让位，原网盘结果仍未确认。系统保留原单，不会改投或重发。"
        elif move["outcome"]=="checking" and item.get("cancel_status"):
            item["reason"]="正在核对原任务是否已停止。未确认前不会改投或重发。"
        elif move["outcome"]=="stopped" and item["state"]=="needs_review" and pid==move["provider"]:
            item["reason"]=("原任务已确认停止，正在核对备用服务的授权、目录和库存。"
                            if move["backup"] else "原任务已停止，未授权自动改投。可核对后选择其他去向。")



def backup_refused(c,task):
    # Called only after the same strict, explicit non-acceptance checks as the first route.
    if c.execute("UPDATE download_rotations SET outcome='declined' WHERE task_id=? AND user_id=? "
                 "AND outcome='backup' AND provider<>?",(task["task_id"],task["user_id"],task["provider"])).rowcount:
        return q.update(c,task,"backup_refused",state="failed",issue="backup_refused")
    return None


def compare(center,uid,tid,revision,choice=""):
    # A different link needs a fresh decision. The client can never supply a URI or destination.
    from server.downloads import links, editions, retarget
    from server.downloads.selections import protocol
    from server.db.connection import utc_now_iso
    _operator()
    with center.plugins._installation_lock,center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE" if choice else "BEGIN")
        _admin(c,uid)
        task=q.get_task(c,uid,tid)
        pid=task["provider"]
        plan=c.execute("SELECT * FROM download_intents WHERE user_id=? AND task_id=?",(uid,tid)).fetchone()
        if (task["revision"]!=revision or task["state"]!="failed" or task["issue"]!="backup_refused"
                or task["remote_id"] or task["origin"]!="pool" or task["target_mark"] or task["paused"]
                or not plan or plan["original_id"] or not center.dispatch.upgrades_only
                or not center.dispatch._can_send(task,c) or center.selections.check(c,task)
                or retarget._conflict(c,task,plan) or not c.execute(
                    "SELECT 1 FROM download_rotations WHERE task_id=? AND user_id=? AND outcome='declined'",
                    (tid,uid)).fetchone()):
            raise ValueError("原单或来源已变化，请重新核对。")
        proof=c.execute("SELECT * FROM download_confirmations WHERE user_id=? AND task_id=?",(uid,tid)).fetchone()
        route=order_routes.order_record(c,task,proof["grant_id"])
        bound=account(c,uid,pid)
        entry=center.plugins._download_providers.get(pid)
        if (not route or not route["rejected_digest"] or not entry or not q.matches(c,uid,pid,entry)
                or q.receiver_changed(c,task,entry) or task["account_ref"]!=bound.get("account_ref")
                or bound.get("state") not in BOUND or not task["folder_id"]
                or task["folder_id"]!=destination(c,uid,pid,task["account_ref"],plan["folder_key"])):
            raise ValueError("备用账号或目录已变化。")
        seen=editions.for_task(center,c,task)
        if not seen or seen.ambiguous or seen.present:
            raise ValueError("请先核对片库中的版本。")
        key=task["canonical_key"]
        pool_id=proof["pool_item_id"]
        raw=c.execute("SELECT meta_json FROM subscription_pool_items WHERE id=? AND user_id=?",(pool_id,uid)).fetchone()
        candidates=list((json.loads(raw[0] or "{}").get("links") or [])[:32])
        candidates.extend(r[0] for r in c.execute("SELECT uri FROM sniff_scoped WHERE user_id=? AND canonical_key=? "
                                                "LIMIT 32",(uid,key)))
        for row in c.execute("SELECT resources_json FROM work_origins WHERE user_id=? AND canonical_key=? "
                             "LIMIT 12",(uid,key)):
            candidates.extend(json.loads(row[0] or "[]")[:8])
        ids=set()
        items=[]
        for uri in candidates:
            if not isinstance(uri,str) or len(uri)>8192:
                continue
            try:
                rk=q.resource_key(uri)
                if (rk in ids or rk==task["resource_id"] or protocol(uri)!=protocol(task["uri"])
                        or retarget._conflict(c,{**task,"uri":uri,"resource_id":rk},plan)
                        or c.execute("SELECT 1 FROM download_recoveries WHERE user_id=? AND resource_id=?",(uid,rk)).fetchone()):
                    continue
                source=links.pool_resource(c,uid,pool_id,uri,sending=True)
                center.links.check(uid,source)
                name=links.filename(uri)
                if (not name or source.conflict or key!=source.key
                        or sorted(source.marks)!=sorted(json.loads(plan["marks_json"]))
                        or [q.work_key(k) for k in links.extract_all_numbers(name)]!=[task["work_key"]]):
                    continue
            except (ValueError,PermissionError):
                continue
            ids.add(rk)
            token=q.digest(uid,tid,revision,uri,route["signature"],route["rejected_digest"],task["folder_id"])
            items.append(dict(name=name,choice=token))
            if choice==token:
                now=utc_now_iso()
                c.execute("INSERT INTO download_recoveries VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (uid,tid,revision+1,pid,task["request_id"],"",obs.binding(task,entry),task["resource_id"],
                           task["progress"],None,None,now))
                c.execute("DELETE FROM download_matches WHERE user_id=? AND task_id=?",(uid,tid))
                c.execute("UPDATE download_confirmations SET link_digest=?,confirmed_at=? WHERE user_id=? AND task_id=?",
                          (hashlib.sha256(uri.encode()).hexdigest(),now,uid,tid))
                fresh=q.update(c,task,"replacement",uri=uri,resource_id=rk,state=q.prerequisite(c,uid,pid,plan["folder_key"]),
                               issue="",request_id="",progress=None,not_before=int(time.time())+60)
                c.execute("UPDATE download_order_routes SET signature=?,changed_at=? WHERE task_id=? AND user_id=?",
                          (order_routes._fingerprint(fresh,proof["grant_id"]),now,tid,uid))
                if center.selections.check(c,fresh):
                    raise ValueError("来源已变化。")
                c.execute("UPDATE download_rotations SET outcome='replaced' WHERE task_id=?",(tid,))
                return dict(items=[],confirmed=True)
            if len(items)>=6:
                break
        if choice:
            raise ValueError("备选资源已变化，请重新核对。")
        return dict(items=items,service=plan["service"],folder=plan["folder_name"],confirmed=False)
