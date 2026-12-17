"""Preview an exact selection, then recompute it under the reservation transaction."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json

from server.db.connection import utc_now_iso
from server.downloads import editions, queue as q
from server.downloads.directories import DECISIONS, PURPOSES, digest, source_code
from server.downloads.links import Resource, pool_resource, filename, file_marks
from server.downloads.providers import DEFAULT_DIRECTORY, Unavailable, account, destination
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


def visible_intent(row):
    return dict(source=row["source"], purpose=row["purpose"], decision=row["decision"],
                library=row["library"], marks=json.loads(row["marks_json"]), folder=row["folder_name"],
                destination_label=row["label"], rule=row["rule"], service=row["service"])


def display(c, uid, tasks):
    if not tasks:
        return
    index = {t["task_id"]: t for t in tasks}
    for row in c.execute(
        "SELECT * FROM download_intents WHERE user_id=? AND task_id IN (SELECT value FROM json_each(?))",
        (uid, json.dumps(list(index))),
    ):
        index[row["task_id"]]["intent"] = visible_intent(row)


def record(c, uid, tid, data, original):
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
    folder = destination(c, uid, pid, ref, key) if ref else ""
    if task["state"] in q.WAIT:
        state = q.prerequisite(c, uid, pid, key)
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
        slot = DEFAULT_DIRECTORY
        entry = entries.get(pid)
        if restricted:
            if use_route or not res.item_id:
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
        if entry.get("authorization") == "account":
            from server.downloads.upgrades import _admin
            _admin(c, uid)
        return proof, slot, entry

    def plan(self, c, uid, entries, *, provider, item_id=None, selected_uri="", link_id="",
             use_route=False, selection_revision="", folder_key=""):
        _operator()
        if link_id:
            if selected_uri or item_id is not None:
                raise ValueError
            res = self.center.links.resolve(c, uid, link_id, self.center.dispatch.upgrades_only)
        else:
            if not item_id or not selected_uri:
                raise ValueError
            res = pool_resource(c, uid, item_id, selected_uri, sending=True)
        self.center.links.check(uid, res)
        proof, slot, entry = self._service(c, uid, provider, res, use_route, selection_revision, entries)
        seen = editions.inspect(self.center, uid, res.key, res.marks)
        # An explicit upgrade target is evidence of purpose only for an owned
        # work. It never grants the right to use a background upgrade route.
        upgrades = set()
        if seen.item_id:
            upgrades = {r["target_mark"] for r in self.center.upgrades._for_user(c, uid)}
        purpose = "first" if not seen.item_id else "upgrade" if upgrades.intersection(res.marks) else "edition"
        facts = dict(source=source_code(res.source), purpose=purpose, decision="selected", marks=res.marks)
        route = self.center.directories.choose(c, uid, provider, entry, facts, slot, override=folder_key)
        rk = q.resource_key(res.uri)
        ref = f"pool:{res.item_id}" if res.item_id else "saved:" + link_id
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
        if status:
            result["note"] = status
        elif not (self.center.dispatch.enabled or proof):
            result["note"] = "当前仅排队。开启派发后会按此次确认的目标执行。"
        elif not route["folder"]:
            result["note"] = "尚未指定目录。确认后会等待连接账号并设置对应目录，不会猜测根目录。"
        else:
            result["note"] = "确认后可在一分钟内撤回。"
        # An explicit client may echo the resolved key. Treat this as the
        # original choice unless the user actually requested another location.
        result["revision"] = digest(uid, res.key, res.item_id, link_id, res.catalog_id, ref,
                                    hashlib.sha256(res.uri.encode()).hexdigest(), proof, slot, use_route,
                                    selection_revision, seen.item_id, result)
        return Choice(res, provider, entry["plugin_id"], slot, proof, seen.item_id, result,
                      bool(link_id or folder_key or seen.item_id or route["rule"] != "对应的默认目录"), ref)

    def preview(self, uid, picks):
        output = []
        groups = Counter()
        entries = self.center.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN")
            q.check_user(c, uid)
            for pick in picks:
                try:
                    data = self.plan(c, uid, entries, **pick).result
                except (ValueError, PermissionError, Unavailable) as error:
                    if len(picks) == 1 and not pick.get("link_id"):
                        raise
                    note = "原服务暂不可用，请检查已连接的工具。"
                    if isinstance(error, PermissionError):
                        note = "此账号只可从获准的来源选片。链接仍可在收藏中管理。"
                    elif isinstance(error, ValueError):
                        note = "原资源或目录已变化，请重新选择。"
                    data = dict(source="", decision="", purpose="", marks=[], library="", folder="",
                                destination_label="", rule="", service="", revision="", can_confirm=False,
                                note=note, title="", number="", provider="", folder_key="", existing=False,
                                destinations=[])
                if data["can_confirm"]:
                    groups[(data["service"], data["folder"])] += 1
                output.append(data)
        return dict(items=output, groups=[dict(service=s, folder=f, count=n) for (s, f), n in groups.items()])

    def select(self, uid, *, plan_revision="", **pick):
        entries = self.center.plugins.download_providers()
        with self.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            q.check_user(c, uid)
            if plan_revision and pick.get("folder_key"):
                normal = self.plan(c, uid, entries, **{**pick, "folder_key": ""})
                if (normal.result["folder_key"] == pick["folder_key"]
                        and normal.result["revision"] == plan_revision):
                    pick["folder_key"] = ""
            choice = self.plan(c, uid, entries, **pick)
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
            if accepted["created"]:
                if choice.proof:
                    self.center.selections.confirm(c, q.get_task(c, uid, tid), res.item_id, res.uri, choice.proof)
                record(c, uid, tid, result, choice.original)
                if res.item_id:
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
            task = q.present(q.get_task(c, uid, tid))
            display(c, uid, [task])
            return {"task": task, "created": accepted["created"]}

    def upgrade(self, c, data, mark, original, entry, origin, grant):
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
        route = self.center.directories.choose(c, uid, pid, entry, facts, data["destination_key"], allow_missing=True)
        if route["needs_review"]:
            raise ValueError("请先核对接收目录。")
        result = q.enqueue(c, data, origin=origin, provider_plugin=entry.get("plugin_id", ""),
                           provider_revision=entry.get("revision", ""), upgrade=(mark, grant, original))
        if result["created"]:
            tid = result["task_id"]
            record(c, uid, tid, dict(source="插件清单", decision=DECISIONS[mode], purpose="洗版",
                                   marks=sorted(marks), library="已有其他版本，原片保留", **route), original)
            result.update(q.present(q.get_task(c, uid, tid), internal=True))
        return result
