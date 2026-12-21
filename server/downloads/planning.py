"""Preview an exact selection, then recompute it under the reservation transaction."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import time

from server.db.connection import utc_now_iso
from server.downloads import editions, order_routes, queue as q
from server.downloads.directories import DECISIONS, PURPOSES, digest, source_code
from server.downloads.links import Resource, pool_resource, filename, file_marks
from server.downloads.providers import BOUND, DEFAULT_DIRECTORY, Unavailable, account, destination
from server.downloads.selections import protocol
from server.downloads.upgrades import _operator
from server.ingest.pool import _RADAR_CHANNELS


@dataclass(frozen=True)
class Choice:
    resource: Resource
    provider: str
    plugin_id: str
    slot: str
    proof: str
    original: int | None
    result: dict
    exception: bool
    source_ref: str
    approval: dict | None
    backup: dict | None


def explain(purpose, marks, rule, protocol_name, *, automatic=False, history=False):
    kind = "ED2K" if protocol_name == "ed2k" else "磁力链接" if protocol_name == "magnet" else ""
    version = "、".join(marks)
    if purpose == "首次入库":
        reason = (("提交时选择首次入库" + (f"（{version}）" if version else "")) if history else
                  "片库里还没有正片，首次收录" + (version + "版" if version else "这部作品"))
    elif purpose == "洗版":
        reason = "已有其他版本，" + ("按授权" if automatic else "本次") + "补入" + (version or "目标版本") + "，保留原片"
    else:
        reason = "保留原片，另存" + (version or "所选版本")
    where = ("只对这一笔生效" if rule == "仅本次指定" else
             "按本批指定的网盘保存" if rule == "本人指定本批去向" else
             "按文件夹偏好保存" if rule.startswith("目录规则") else
             "使用默认文件夹" if rule == "对应的默认目录" else "")
    return "。".join(v for v in (f"{kind} · {reason}" if kind else reason, where) if v) + "。"


def visible_intent(row):
    return dict(source=row["source"], purpose=row["purpose"], decision=row["decision"],
                library=row["library"], marks=json.loads(row["marks_json"]), folder=row["folder_name"],
                destination_label=row["label"], rule=row["rule"], service=row["service"])


def display(c, uid, tasks):
    if not tasks:
        return
    index = {t["task_id"]: t for t in tasks}
    for row in c.execute(
        "SELECT i.*,CASE WHEN lower(t.uri) LIKE 'ed2k:%' THEN 'ed2k' "
        "WHEN lower(t.uri) LIKE 'magnet:%' THEN 'magnet' ELSE '' END AS protocol,"
        "t.folder_id='' AND t.request_id='' AND t.remote_id='' AND t.state='waiting_destination' "
        "AND t.issue='' AND t.migration_hold=0 AND i.folder_name='' AS vacant, r.backup_json, r.rejected_digest "
        "FROM download_intents i JOIN download_tasks t ON t.user_id=i.user_id AND t.task_id=i.task_id "
        "LEFT JOIN download_order_routes r ON r.user_id=i.user_id AND r.task_id=i.task_id "
        "WHERE i.user_id=? AND i.task_id IN (SELECT value FROM json_each(?))",
        (uid, json.dumps(list(index))),
    ):
        task = index[row["task_id"]]
        intent = task["intent"] = visible_intent(row)
        intent.update(protocol=row["protocol"], explanation=explain(
            row["purpose"], intent["marks"], row["rule"], row["protocol"],
            automatic=row["decision"] == DECISIONS["authorized"], history=True))
        if row["rejected_digest"]:
            intent["fallback"] = "首选服务发送前已明确拒收，现由备用服务接收。"
        elif row["backup_json"] and task["state"] in q.WAIT and row["backup_json"] != "{}":
            intent["fallback"] = order_routes.backup_note(json.loads(row["backup_json"]))
        if row["vacant"] and row["decision"] == DECISIONS["selected"]:
            task["can_choose_folder"] = True


def record(c, uid, tid, data, original, once_folder_id=""):
    """Capture where the user intended this to go, not just the rule that happened to match."""
    c.execute(
        "INSERT INTO download_intents(task_id,user_id,source,decision,purpose,marks_json,library,original_id,"
        "folder_key,folder_name,label,rule,service,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, uid, data["source"], data["decision"], data["purpose"], json.dumps(data["marks"]),
         data["library"], original, data["folder_key"], data["folder"], data["destination_label"],
         data["rule"], data["service"], utc_now_iso()),
    )
    task = q.get_task(c, uid, tid)
    pid, key = task["provider"], data["folder_key"]
    ref = account(c, uid, pid).get("account_ref") or ""
    folder = once_folder_id or (destination(c, uid, pid, ref, key) if ref else "")
    if task["state"] in q.WAIT:
        state = (q.once_state(uid, pid, account(c, uid, pid), key, folder) if once_folder_id
                 else q.prerequisite(c, uid, pid, key))
        if ref or state != task["state"]:
            q.update(c, task, "location", state=state, account_ref=ref, folder_id=folder or "")


class Planning:
    def __init__(self, center):
        self.center = center
        self.db = center.db

    def _service(self, c, uid, pid, res, use_route, revision, entries):
        restricted = self.center.dispatch.upgrades_only
        if restricted != bool(revision):
            raise PermissionError
        proof = ""
        route = None
        slot = DEFAULT_DIRECTORY
        entry = entries.get(pid)
        if restricted:
            if use_route or not (res.item_id or res.sniff_verified):
                raise PermissionError
            proof, route = self.center.selections.prepare(c, uid, pid, res.uri, revision)
            slot = route["destination_key"]
        elif use_route:
            saved = c.execute(
                "SELECT provider,plugin_id FROM download_routes WHERE user_id=? AND protocol=?",
                (uid, protocol(res.uri)),
            ).fetchone()
            if not saved or saved[0] != pid:
                raise ValueError
            if not entry or entry["plugin_id"] != saved[1]:
                raise Unavailable
        if not q.matches(c, uid, pid, entry):
            raise Unavailable
        if "protocols" in entry and protocol(res.uri) not in entry["protocols"]:
            raise ValueError("当前服务不支持此链接类型，请选择兼容服务。")
        if entry.get("authorization") == "account":
            from server.downloads.upgrades import _admin
            _admin(c, uid)
        return proof, slot, entry, route

    def _prior(self, uid, picks):
        """Consult a caller's adapter outside the order transaction, never during a write lock."""
        history = getattr(self.center.plugins, "review_history", None)
        if not history:
            return {}
        ids = [p["item_id"] for p in picks if p.get("item_id")]
        saved = [p["link_id"] for p in picks if p.get("link_id")]
        with self.db.user_db() as c:
            keys = [r[0] for r in c.execute(
                "SELECT canonical_key FROM subscription_pool_items WHERE user_id=? AND id IN "
                "(SELECT value FROM json_each(?)) UNION SELECT canonical_key FROM download_saved_links "
                "WHERE user_id=? AND id IN (SELECT value FROM json_each(?))",
                (uid, json.dumps(ids), uid, json.dumps(saved)))]
        return history(uid, keys)

    def plan(self, c, uid, entries, *, provider, item_id=None, selected_uri="", link_id="", prior=None,
             use_route=False, selection_revision="", folder_key="", once_folder_id="", session=None):
        _operator()
        if link_id:
            if selected_uri or item_id is not None:
                raise ValueError
            res = self.center.links.resolve(c, uid, link_id, self.center.dispatch.upgrades_only)
        else:
            if not item_id or not selected_uri:
                raise ValueError
            res = pool_resource(c, uid, item_id, selected_uri, sending=True)
        from server.ingest.work_index import guard_history
        guard_history(c, uid, res.key, prior)
        self.center.links.check(uid, res)
        proof, slot, entry, approval = self._service(c, uid, provider, res, use_route, selection_revision, entries)
        seen = editions.inspect(self.center, uid, res.key, res.marks)
        # An explicit upgrade target is evidence of purpose only for an owned
        # work. It never grants the right to use a background upgrade route.
        upgrades = set()
        if seen.item_id:
            upgrades = {r["target_mark"] for r in self.center.upgrades._for_user(c, uid)}
        purpose = "first" if not seen.item_id else "upgrade" if upgrades.intersection(res.marks) else "edition"
        facts = dict(source=source_code(res.source), purpose=purpose, decision="selected", marks=res.marks)
        route = self.center.directories.choose(c, uid, provider, entry, facts, slot, override=folder_key)
        state = account(c, uid, provider).get("state", "waiting_login")
        if once_folder_id:
            if folder_key:
                raise ValueError("本次文件夹不能与预设位置同时选择。")
            token, label = self.center.access.one_folder(c, uid, provider, session, entry, once_folder_id)
            route.update(folder_key="", folder=label, destination_label="本次文件夹", rule="仅本次指定",
                         revision=digest(route["revision"], token), needs_review=False)
        rk = q.resource_key(res.uri)
        ref = f"pool:{res.item_id}" if res.item_id else "saved:" + link_id
        backup = order_routes.backup_for(self.center, c, uid, approval, facts) if (
            proof and not once_folder_id and not folder_key and route["folder"]) else None
        status = ""
        if not res.key:
            status = "无法确认所属作品。可先复制到其他工具，或从影片、订阅池选择带作品编号的链接。"
        elif res.conflict or seen.ambiguous:
            status = "作品或文件版本有冲突，请先核实原链接。"
        elif seen.present:
            status = seen.description + "，不会重复提交。"
        elif route["needs_review"]:
            status = route["rule"]
        elif c.execute("SELECT 1 FROM tombstone_ledger WHERE user_id=? AND canonical_key=?",
                       (uid, res.key)).fetchone():
            status = "请先核对之前的忽略记录。"
        elif q.old_receipt(c, uid, q.work_key(res.key), rk):
            status = "已有接收记录，请先核对原回执。"
        existing = False
        if res.key:
            for old in c.execute(
                "SELECT * FROM download_tasks WHERE user_id=? AND state!='cancelled' AND "
                "(work_key=? OR resource_id=? OR (origin=? AND source_ref=?))",
                (uid, q.work_key(res.key), rk, "pool" if res.item_id else "saved", ref),
            ):
                if (old["state"] == "completed" and seen.item_id and old["item_id"] == seen.item_id and
                        old["work_key"] == q.work_key(res.key) and old["resource_id"] != rk and
                        old["source_ref"] != ref and not old["migration_hold"]):
                    continue
                existing = True
                status = "已有关联任务，请到下载中心核对。不会改投或重复发送。"
        result = dict(source=res.source, decision=DECISIONS["selected"], purpose=PURPOSES[purpose],
                      marks=list(res.marks), library=seen.description, title=res.title, number=res.key,
                      provider=provider, existing=existing or seen.present, can_confirm=not status, **route)
        result.update(protocol=protocol(res.uri), service_state=state,
                      can_choose_folder=state in BOUND and (not status or route["needs_review"]) and not existing,
                      auto_submit=bool(self.center.dispatch.enabled or proof))
        result["explanation"] = explain(result["purpose"], result["marks"], result["rule"], result["protocol"])
        if not result["folder"]:
            result["explanation"] = result["explanation"].removesuffix("使用默认文件夹。")
        if backup and not status:
            result["fallback"] = order_routes.backup_note(backup)
        if status:
            result["note"] = status
        elif not (self.center.dispatch.enabled or proof):
            result["note"] = "当前仅排队。开启派发后会按此次确认的目标执行。"
        elif state == "waiting_login":
            result["note"] = "账号尚未连接。确认后先排队，连接账号并选好文件夹后才会提交。"
        elif not route["folder"]:
            result["note"] = "尚未指定目录。可只为这次选文件夹，也可先排队，选好后才提交。"
        elif state == "waiting_quota":
            result["note"] = "暂无可用额度。确认后先排队，额度恢复后按本次去向自动提交。"
        elif state == "waiting_space":
            result["note"] = "剩余空间不足。确认后先排队，有空间后按本次去向自动提交。"
        else:
            result["note"] = "确认后可在一分钟内撤回。"
        # An explicit client may echo the resolved key. Treat this as the
        # original choice unless the user actually requested another location.
        result["revision"] = digest(uid, res.key, res.item_id, link_id, res.catalog_id, ref,
                                    hashlib.sha256(res.uri.encode()).hexdigest(), proof, slot, use_route,
                                    selection_revision, seen.item_id, result, backup)
        return Choice(res, provider, entry["plugin_id"], slot, proof, seen.item_id, result,
                      bool(link_id or folder_key or once_folder_id or seen.item_id or backup or route["rule"] != "对应的默认目录"), ref, approval, backup)

    def preview(self, uid, picks, *, session=None):
        output = []
        groups = Counter()
        prior = self._prior(uid, picks)
        entries = self.center.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN")
            q.check_user(c, uid)
            for pick in picks:
                try:
                    data = self.plan(c, uid, entries, session=session, prior=prior, **pick).result
                except (ValueError, PermissionError, Unavailable) as error:
                    if len(picks) == 1 and not pick.get("link_id"):
                        raise
                    note = "原服务暂不可用，请检查已连接的工具。"
                    if isinstance(error, PermissionError):
                        note = "此账号只可从订阅池或资源嗅探确认发送。链接仍可在收藏中管理。"
                    elif isinstance(error, ValueError):
                        note = "原资源或目录已变化，请重新选择。"
                    saved_meta = {}
                    if pick.get("link_id"):
                        try:
                            row = self.center.links._rows(c, uid, [pick["link_id"]])[0]
                            saved_meta = dict(
                                title=row["title"] or "",
                                number=row["canonical_key"] or "",
                                source=row["source"] or "",
                                marks=json.loads(row["marks_json"] or "[]"),
                                protocol=row["protocol"] or "",
                            )
                        except (ValueError, PermissionError, KeyError):
                            saved_meta = {}
                    data = dict(source=saved_meta.get("source", ""), decision="", purpose="",
                                marks=saved_meta.get("marks", []), library="", folder="",
                                destination_label="", rule="", service="", revision="", can_confirm=False,
                                note=note, title=saved_meta.get("title", ""), number=saved_meta.get("number", ""),
                                provider="", folder_key="", existing=False, destinations=[])
                    if saved_meta.get("protocol"):
                        data["protocol"] = saved_meta["protocol"]
                if data["can_confirm"]:
                    groups[(data["service"], data["folder"])] += 1
                output.append(data)
        return dict(items=output, groups=[dict(service=s, folder=f, count=n) for (s, f), n in groups.items()])

    def select(self, uid, *, plan_revision="", **pick):
        prior = self._prior(uid, [pick])
        entries = self.center.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            if pick.get("once_folder_id") and (not plan_revision or pick.get("folder_key")):
                raise ValueError("请核对所选文件夹。")
            if plan_revision and pick.get("folder_key"):
                normal = self.plan(c, uid, entries, prior=prior, **{**pick, "folder_key": ""})
                if (normal.result["folder_key"] == pick["folder_key"]
                        and normal.result["revision"] == plan_revision):
                    pick["folder_key"] = ""
            choice = self.plan(c, uid, entries, prior=prior, **pick)
            result = choice.result
            if plan_revision:
                if result["revision"] != plan_revision or not result["can_confirm"]:
                    raise ValueError("预览已变化，请重新确认。")
            elif choice.exception or (not result["can_confirm"] and not result["existing"]):
                raise ValueError("请先预览并确认本次选片。")
            res = choice.resource
            if choice.original and not plan_revision:
                raise ValueError
            origin = "pool" if res.item_id else "saved"
            accepted = q.enqueue(c, dict(
                user_id=uid, canonical_key=res.key, title=res.title, source=origin, source_ref=choice.source_ref,
                uri=res.uri, provider=choice.provider, destination_key=choice.slot,
            ), origin=origin, confirm_new=True, provider_plugin=choice.plugin_id, additional_copy=choice.original,
               provider_revision=entries[choice.provider].get("revision", ""))
            tid = accepted["task_id"]
            work_revision = ""
            if accepted["created"]:
                if choice.proof:
                    self.center.selections.confirm(c, q.get_task(c, uid, tid), res.item_id or 0, res.uri, choice.proof)
                one = pick.get("once_folder_id", "")
                if one:
                    ref = account(c, uid, choice.provider)["account_ref"]
                    result = dict(result, folder_key=q.once_key(uid, choice.provider, ref, one))
                record(c, uid, tid, result, choice.original, one)
                order_routes.stamp(c, q.get_task(c, uid, tid), choice.proof, choice.approval, choice.backup)
                if res.item_id:
                    from server.ingest import work_index
                    previous = work_index.before_choice(c, uid, res.key)
                    row = c.execute("SELECT channel FROM subscription_pool_items WHERE id=? AND user_id=?",
                                    (res.item_id, uid)).fetchone()
                    now = utc_now_iso()
                    if row["channel"] in _RADAR_CHANNELS:
                        c.execute(
                            "UPDATE radar_items SET state='wanted',updated_at=? WHERE user_id=? AND canonical_key=? "
                            "AND state NOT IN ('ignored','folded_compilation')", (now, uid, res.key),
                        )
                    c.execute("UPDATE subscription_pool_items SET decision='wanted',updated_at=? WHERE id=? AND user_id=?",
                              (now, res.item_id, uid))
                    work_index.record(c, uid, res.key, res.item_id, "wanted", now, previous=previous)
                    work_revision = work_index.current_revision(c, uid, res.key)
            task = q.present(q.get_task(c, uid, tid))
            display(c, uid, [task])
            out = {"task": task, "created": accepted["created"]}
            if work_revision:
                out["work_revision"] = work_revision
            return out

    def assign(self, uid, tid, revision, folder_id, session):
        """Set a missing location for exactly one never-sent, explicitly selected order."""
        _operator()
        with self.db.user_db() as c:
            q.check_user(c, uid)
            pid = q.get_task(c, uid, tid)["provider"]
        with self.center.access.guard(uid, pid):
            entry, _ = self.center.access._entry(uid, pid)
            with self.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                q.check_user(c, uid)
                task = q.get_task(c, uid, tid)
                view = q.present(task)
                display(c, uid, [view])
                if (task["provider"] != pid or task["revision"] != revision or not view.get("can_choose_folder")
                        or q.receiver_changed(c, task, entry) or task["provider_plugin"] != entry["plugin_id"]):
                    raise ValueError("请刷新并核对任务状态。")
                if self.center.dispatch.upgrades_only and not self.center.dispatch._can_send(task, c):
                    raise PermissionError
                if task["target_mark"]:
                    if self.center.upgrades.check(c, task):
                        raise PermissionError
                elif self.center.dispatch.upgrades_only and self.center.selections.check(c, task):
                    raise PermissionError
                elif not self.center.dispatch.upgrades_only and c.execute(
                    "SELECT 1 FROM download_confirmations WHERE task_id=?", (tid,),
                ).fetchone():
                    raise PermissionError
                key, name = self.center.access.one_folder(c, uid, pid, session, entry, folder_id)
                bound = account(c, uid, pid)
                ref = bound["account_ref"]
                if task["account_ref"] and task["account_ref"] != ref:
                    raise PermissionError
                c.execute("UPDATE download_intents SET folder_key=?,folder_name=?,label=?,rule=? "
                          "WHERE user_id=? AND task_id=?", (key, name, "本次文件夹", "仅本次指定", uid, tid))
                state = q.once_state(uid, pid, bound, key, folder_id)
                data = q.update(c, task, "folder", account_ref=ref, folder_id=folder_id, state=state,
                                not_before=max(task["not_before"], int(time.time()) + 60))
                out = q.present(data)
                display(c, uid, [out])
                return out

    def upgrade(self, c, data, mark, original, entry, origin, grant, approval=None):
        """The verified issuer fixes service and scope. A folder rule cannot alter these."""
        uid, pid = data["user_id"], data["provider"]
        mode = data.get("decision_mode", "authorized")
        if mode not in DECISIONS:
            raise ValueError
        marks = set(file_marks(filename(data["uri"])))
        if mark in {"LTX", "破解", "流出"} and (marks & {"LTX", "破解", "流出"}) - {mark}:
            raise ValueError("文件版本与已核对的来源冲突。")
        marks.add(mark)
        facts = dict(source="plugin", decision=mode, purpose="upgrade", marks=sorted(marks))
        batch = approval and approval.get("batch")
        route = self.center.directories.choose(c, uid, pid, entry, facts, data["destination_key"],
                                               override=data["destination_key"] if batch else "", allow_missing=True)
        if batch:
            route["rule"] = "本人指定本批去向"
        if route["needs_review"]:
            raise ValueError("请先核对接收目录。")
        result = q.enqueue(c, data, origin=origin, provider_plugin=entry.get("plugin_id", ""),
                           provider_revision=entry.get("revision", ""), upgrade=(mark, grant, original))
        if result["created"]:
            tid = result["task_id"]
            record(c, uid, tid, dict(source="插件清单", decision=DECISIONS[mode], purpose="洗版",
                                   marks=sorted(marks), library="已有其他版本，原片保留", **route), original)
            task = q.get_task(c, uid, tid)
            backup = order_routes.backup_for(self.center, c, uid, approval, facts) if route["folder"] else None
            order_routes.stamp(c, task, grant, approval, backup)
            result.update(q.present(task, internal=True))
        return result
