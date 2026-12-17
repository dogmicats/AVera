"""Account-local destination preferences, independent of permission to send."""
from __future__ import annotations

import hashlib
import json
import secrets

from server.db.connection import utc_now_iso
from server.downloads import queue as q
from server.downloads.providers import BOUND, Unavailable, account
from server.downloads.upgrades import _operator
from server.providers.base import MARK_ORDER

SOURCES = {"manual": "手动选片", "pool": "订阅池", "plugin": "插件清单",
           "discovery": "发现选片", "sniff": "资源嗅探", "detail": "影片详情"}
DECISIONS = {"selected": "本人确认", "authorized": "已授权自动接收"}
PURPOSES = {"first": "首次入库", "edition": "补版本", "upgrade": "洗版"}
MARKS = (*MARK_ORDER, "1080P", "720P", "HDR", "60FPS")
OPTIONS = {"source": SOURCES, "decision": DECISIONS, "purpose": PURPOSES}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def source_code(label):
    return next((k for k, v in SOURCES.items() if label == v), "manual")


def matches(rule, facts):
    return (all(not rule.get(k) or rule[k] == facts[k] for k in OPTIONS)
            and set(rule["marks"]).issubset(facts["marks"]))


def validate(rules, choices):
    # A priority order is meaningful, but two copies of the same condition
    # targeting different folders cannot be distinguished in a preview.
    used = set()
    result = []
    for rule in rules:
        if (rule["key"] not in choices or any(rule.get(k) and rule[k] not in v for k, v in OPTIONS.items())
                or set(rule["marks"]) - set(MARKS)):
            raise ValueError("条件或目录已变化，请重新选择。")
        marks = sorted(set(rule["marks"]))
        if (len(set(marks) & {"流出", "LTX", "破解", "无码"}) > 1 or
                len(set(marks) & {"4K", "1080P", "720P"}) > 1):
            raise ValueError("请选择同一份资源能满足的条件。")
        condition = tuple(rule.get(k, "") for k in OPTIONS) + tuple(marks)
        if condition in used or not any(condition):
            raise ValueError("请去掉重复条件或使用默认目录。")
        used.add(condition)
        result.append({**rule, "marks": marks})
    return result


class Directories:
    def __init__(self, center):
        self.center = center

    def snapshot(self, c, uid, pid, entry):
        if not q.matches(c, uid, pid, entry):
            raise Unavailable
        status = self.center.access.describe(c, uid, pid, entry, private=True)
        if status["state"] == "unavailable":
            raise Unavailable
        bound = account(c, uid, pid)
        ref = bound.get("account_ref", "")
        bound_dirs = dict(c.execute(
            "SELECT destination_key,folder_id FROM download_destinations WHERE user_id=? AND provider=? "
            "AND account_ref=?", (uid, pid, ref),
        ))
        record = c.execute(
            "SELECT * FROM download_folder_rules WHERE user_id=? AND provider=? AND account_ref=?", (uid, pid, ref),
        ).fetchone()
        rules = json.loads(record["rules_json"]) if record else []
        invalid = bool(record and (entry["plugin_id"] != record["plugin_id"] or
                                   record["revision"] != entry.get("revision", "")))
        if any(r["key"] not in {d["key"] for d in status["destinations"] if d["name"]} for r in rules):
            invalid = True
        # The client only sees a revision. No folder ID, account reference or
        # service credentials leave this boundary.
        revision = digest(uid, pid, entry["plugin_id"], entry.get("revision"), ref, bound_dirs, rules,
                          invalid, [{k:v for k,v in d.items() if k not in ("waiting_count", "waiting_revision")}
                                    for d in status["destinations"]])
        return dict(revision=revision, rules=rules, needs_review=invalid,
                    connected=bool(ref and bound.get("state") in BOUND),
                    destinations=status["destinations"], options={**OPTIONS, "marks": list(MARKS)})

    def preferences(self, uid, pid, *, operation=None, session=None):
        _operator()
        access = self.center.access
        with access.guard(uid, pid):
            entry, bound = access._entry(uid, pid)
            with self.center.db.user_db() as c:
                c.execute("BEGIN IMMEDIATE" if operation else "BEGIN")
                q.check_user(c, uid)
                current = self.snapshot(c, uid, pid, entry)
                if not operation:
                    return current
                if not current["connected"] or current["revision"] != operation["revision"]:
                    raise ValueError("设置有变化，请确认绑定后再保存。")
                ref = bound["account_ref"]
                keys = {d["key"] for d in current["destinations"] if d["name"]}
                if operation["action"] == "rules":
                    rules = validate(operation["rules"], keys)
                    c.execute(
                        "INSERT OR REPLACE INTO download_folder_rules(user_id,provider,account_ref,plugin_id,"
                        "revision,rules_json,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (uid, pid, ref, entry["plugin_id"], entry.get("revision", ""),
                         json.dumps(rules), utc_now_iso()),
                    )
                elif operation["action"] == "add":
                    selected = access._session(uid, pid, session, entry)["folders"].get(operation["folder_id"])
                    label = q.safe_text(operation["label"], 36)
                    if (not selected or selected[0] != ref or not label or len(keys) >= 50 or
                            any(label == d["label"] for d in current["destinations"])):
                        raise ValueError("请重新选择目录和名称。")
                    key = "place-" + secrets.token_hex(8)
                    c.execute(
                        "INSERT INTO download_destinations(user_id,provider,account_ref,destination_key,folder_id,"
                        "name) VALUES(?,?,?,?,?,?)", (uid, pid, ref, key, operation["folder_id"], selected[1]),
                    )
                    c.execute("INSERT INTO download_places VALUES(?,?,?,?,?)", (uid, pid, ref, key, label))
                elif operation["action"] == "remove":
                    key = operation["key"]
                    if (not any(d["key"] == key and d.get("custom") for d in current["destinations"])
                            or any(rule["key"] == key for rule in current["rules"])
                            or c.execute(
                                "SELECT 1 FROM download_tasks t LEFT JOIN download_intents i ON i.task_id=t.task_id "
                                "WHERE t.user_id=? AND t.provider=? AND (i.folder_key=? OR t.destination_key=?) "
                                "AND t.state NOT IN ('cancelled','completed')", (uid, pid, key, key),
                            ).fetchone()):
                        raise ValueError("请保留仍在使用的目录。")
                    c.execute(
                        "DELETE FROM download_destinations WHERE user_id=? AND provider=? AND account_ref=? "
                        "AND destination_key=?", (uid, pid, ref, key),
                    )
                else:
                    raise ValueError
                return self.snapshot(c, uid, pid, entry)

    def choose(self, c, uid, pid, entry, facts, key, *, override="", allow_missing=False):
        if not entry and allow_missing:
            return dict(service=pid, destinations=[], folder_key=key, folder="", destination_label=key,
                        rule="原服务暂未连接", revision="", needs_review=False)
        snapshot = self.snapshot(c, uid, pid, entry)
        places = {d["key"]: d for d in snapshot["destinations"]}
        name = q.safe_text(entry["name"], 48) or pid
        reason = "对应的默认目录"
        conflict = snapshot["needs_review"]
        if override:
            if not places.get(override, {}).get("name"):
                raise ValueError("请选择该账号已经绑定的目录。")
            key, reason, conflict = override, "仅本次指定", False
        elif not conflict:
            for n, rule in enumerate(snapshot["rules"], 1):
                if matches(rule, facts):
                    key = rule["key"]
                    reason = f"目录规则 {n}"
                    break
        # A default can be awaiting its first connection. A missing rule
        # target, however, must never be silently replaced with a default.
        place = places.get(key, {})
        if conflict:
            reason = "请先核对保存规则或单独指定目录"
        return dict(service=name, destinations=[{k: d[k] for k in ("key", "label", "name")}
                                                for d in places.values() if d["name"]],
                    folder_key=key, folder=place.get("name", ""), destination_label=place.get("label", key),
                    rule=reason, revision=snapshot["revision"], needs_review=conflict)
