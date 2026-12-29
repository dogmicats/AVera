"""Transactional download reservations. No network call is made under a writer lock."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from urllib.parse import parse_qsl

from server.db.connection import utc_now_iso

WAIT = {"queued", "waiting_login", "waiting_destination", "waiting_quota", "waiting_space", "waiting_resource"}
SUBMITTED = {"sending", "submitted", "running", "downloaded"}
REVIEW = {"needs_review", "failed"}
FINISHED = {"completed", "cancelled"}
REASONS = {
    "queue_full": "云端并发通道已满，正在 AVera 队列等待空位",
    "remote_failed": "云盘端下载失败，可清理或更换资源重试",
    "remote_timeout": "云盘连接超时，无法添加到云盘，可清理或更换资源重试",
    "remote_deleted": "云盘端任务已被删除，可清理或重新提交",
    "stopped_verified": "原任务已确认终止，请核对本单备用去向。",
    "waiting_login": "请先连接原来的账号",
    "waiting_destination": "请选择保存目录",
    "waiting_quota": "等待可用额度",
    "waiting_space": "可用空间不足",
    "waiting_resource": "等待可以使用的资源",
    "sending": "正在提交，请勿重复操作",
    "submitted": "已提交，等待确认",
    "running": "正在下载",
    "downloaded": "已下载到云盘。等待片库识别目标文件与版本。",
    "library_missing": "云盘已回报完成超过 2 小时，但挂载目录中未发现对应文件（可能被网盘屏蔽或未落盘），可核对后移出或转备用网盘",
    "needs_review": "结果未确定，请在接收端核对，暂不重发",
    "failed": "接收工具明确未接受，请检查设置",
    "completed": "已确认片库中有可用片源",
    "cancelled": "已取消，未投递",
    "stopped_tracking": "已停止跟踪（移出队列），云盘原有文件未改动",
    "queued": "等待处理",
    "unavailable": "等待原接收服务恢复，其他服务不会自动接手",
    "receiver_changed": "接收插件或配置已更换。原任务已停下，请核对原服务和回执，不会交给新服务。",
    "folder_changed": "原保存目录已变更，请先核对原任务",
    "unsupported_protocol": "所选网盘不支持此链接类型，请核对接收服务。",
    "already_owned": "片库已有对应片源，未重复提交",
    "unmapped": "云端下载完成。选择对应片库后，同一文件夹会自动核对。",
    "check_library": "云端下载完成。等待对应网盘库识别文件与版本。",
    "match_changed": "绑定的网盘库已有变化，请先核对原位置。",
    "intent_changed": "原作品或目录已变化，请先核对，不会自动改投",
    "query_later": "已收到回执，等原服务恢复后再核对",
    "access": "下载权限已暂停，保留原选择",
    "selection_permission": "本次手动下载的授权已变化，请核对原选择，未转交其他服务",
    "selection_changed": "原选择或资源已变化，请回到订阅池核对，未提交",
    "selection_wait": "正在等本人选定的服务恢复，不会改投",
    "upgrade_permission": "版本更新授权已失效，未提交。核对来源后可取消此任务",
    "upgrade_changed": "原作品或目标版本有变化，未提交。请核对片源",
    "upgrade_owned": "已收录目标版本，无需再次下载",
    "upgrade_offline": "已收录目标版本，暂时离线。请检查原片源",
    "upgrade_wait": "版本来源暂不可用，恢复后会重新核对，未提交",
    "upgrade_unverified": "无法确认这份资源的版本，未提交。请核对来源",
    "owned_unconfirmed": "目标片库已有所需版本，可能来自其他渠道。本次网盘回执仍未知，未重新提交",
    "upgrade_recheck": "暂时无法确认这份资源的版本，等来源刷新后再次核对。尚未提交",
    "remote_queued": "已提交，等待确认",
    "remote_stalled": "已提交，等待确认",
    "running_stalled": "最近进度待核实",
    "cancel_pending": "已申请取消，等待原服务确认。可核对状态，不会重复申请。",
    "backup_refused": "备用服务也明确拒收。已停止发送，可检查其他同版资源。",
    "cancel_unknown": "暂时无法确认取消结果，请核对原任务。不会重复申请。",
    "remote_cancelled": "原服务已确认取消此任务。是否已有空位需重新核实。",
}
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}\Z")
_SOURCE_NAMES = {"companion": "浏览器伴侣", "creator": "创作者", "drama": "短剧", "pool": "订阅池",
                 "radar": "追更", "manual": "手动选择", "bridge": "下载桥", "saved": "链接收藏"}
_ED = re.compile(r"ed2k://\|file\|[^|\r\n]{1,2048}\|([0-9]{1,20})\|([0-9a-f]{32})\|(?:[^|\s]{1,2048}\|)*/?", re.I)


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def safe_text(raw, limit=100):
    if not isinstance(raw, str) or re.search(
        r"(?i)(?:[a-z]+://|magnet:|[\\/]|bearer\s+|(?:user_?id|password|cookie|token|secret|auth|key|sign)\s*[:=])", raw
    ):
        return ""
    return " ".join(raw.split())[:limit]


def remote_identifier(value):
    """Opaque receiver IDs may start with a URL-safe punctuation character."""
    if isinstance(value, str) and re.fullmatch(r"[-_][A-Za-z0-9_-]{20}", value):
        return value
    return identifier(value)


def identifier(value):
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ValueError("请检查来源或任务标识。")
    return value


def work_key(value: str) -> str:
    """Fold only punctuation in explicit numbers, never a partial number inside a title."""
    code = unicodedata.normalize("NFKC", value.strip()).upper()
    if not code or len(code) > 180 or not safe_text(code, 180) or not any(ch.isalnum() for ch in code):
        raise ValueError("请提供可识别的作品编号。")
    if re.fullmatch(r"[0-9A-Z]+(?:[- _]+[0-9A-Z]+)*", code) and any(c.isdigit() for c in code):
        return re.sub("[- _]+", "", code)
    return code


def resource_identity(link: str) -> str:
    if not isinstance(link, str) or not link or len(link) > 8192 or any(ord(c) < 32 for c in link):
        return ""
    m = _ED.fullmatch(link)
    if m and int(m[1]) > 0:
        return "ed:" + str(int(m[1])) + ":" + m[2].lower()
    if not link.lower().startswith("magnet:?"):
        return ""
    try:
        parts = parse_qsl(link[8:].split("#", 1)[0], keep_blank_values=True, max_num_fields=96)
    except ValueError:
        return ""
    keys = set()
    for k, value in parts:
        if k.lower() != "xt" or not value.lower().startswith("urn:btih:"):
            continue
        raw = value[9:]
        if re.fullmatch("[A-Za-z2-7]{32}", raw):
            try:
                raw = base64.b32decode(raw.upper()).hex()
            except (binascii.Error, ValueError):
                return ""
        if not re.fullmatch("[A-Fa-f0-9]{40}", raw):
            return ""
        keys.add(raw.lower())
    return "bt:" + next(iter(keys)) if len(keys) == 1 else ""


def resource_key(link: str) -> str:
    ident = resource_identity(link)
    if not ident:
        raise ValueError("资源格式无效或包含不同的内容标识，请重新选择。")
    return hashlib.sha256(ident.encode()).hexdigest()


def check_user(c, user_id, *, write=True):
    if type(user_id) is not int or user_id <= 0:
        raise PermissionError("请使用自己的账号。")
    row = c.execute("SELECT role,is_disabled,can_download FROM users WHERE id=?", (user_id,)).fetchone()
    if not row or row[1] or (write and row[0] != "admin" and not row[2]):
        raise PermissionError("当前账号无权操作下载任务。")


def require_write(c):
    if not c.in_transaction:
        raise ValueError("下载记录须与选择在同一事务处理。")


def get_task(c, user_id: int, task_id: str):
    row = c.execute("SELECT * FROM download_tasks WHERE user_id=? AND task_id=?", (user_id, task_id)).fetchone()
    if not row:
        raise ValueError("任务不可用，请重新打开列表。")
    return dict(row)


def event(c, task: dict, label: str):
    c.execute("INSERT INTO download_receipts(user_id,task_id,revision,state,event,occurred_at) VALUES(?,?,?,?,?,?)",
              (task["user_id"], task["task_id"], task["revision"], task["state"], label, task["updated_at"]))


def update(c, task, label, **changes):
    require_write(c)
    allowed = {"state", "progress", "priority", "paused", "not_before", "checked_at", "request_id", "provider",
               "remote_id", "account_ref", "folder_id", "resource_id", "uri", "sources_json", "item_id", "issue", "provider_plugin", "destination_key"}
    if not changes or not set(changes) <= allowed:
        raise ValueError("任务更新不合法。")
    delta = {**changes, "revision": task["revision"] + 1, "updated_at": utc_now_iso()}
    result = c.execute("UPDATE download_tasks SET " + ",".join(k + "=?" for k in delta)
                       + " WHERE task_id=? AND user_id=? AND revision=?",
                       (*delta.values(), task["task_id"], task["user_id"], task["revision"]))
    if not result.rowcount:
        raise ValueError("任务已有变化，请先刷新核对。")
    if (changes.get("state") == "cancelled" and task["origin"] == "pool"
            and task["source_ref"].startswith("pool:")):
        # Cancel the grant that produced this order in the same transaction.
        # Keep the wish, its target and other sources intact for manual selection.
        c.execute("UPDATE subscription_pool_items SET meta_json=json_remove(meta_json,'$.auto_download') "
                  "WHERE id=? AND user_id=? AND canonical_key=? AND decision='wanted' "
                  "AND json_valid(meta_json) AND json_type(meta_json,'$.auto_download')='true'",
                  (task["source_ref"][5:], task["user_id"], task["canonical_key"]))
    fresh = {**task, **delta}
    event(c, fresh, label)
    return fresh


def actions(row):
    if row["migration_hold"] or row["issue"]=="stopped_verified":
        return []
    if row["issue"] in ("cancel_pending", "cancel_unknown"):
        return ["check"]
    if row["state"] == "failed" and row["provider"] != "bridge":
        return ["dismiss"] if row["remote_id"] else ["cancel"]
    if row["state"] in WAIT and row["remote_id"]:
        return []
    state = row["state"]
    if state in WAIT:
        return ["resume" if row["paused"] else "pause", "cancel",
                "normalize" if row["priority"] else "prioritize"]
    if state == "downloaded":
        return ["check", "dismiss", "mark_arrived"]
    if state in ("submitted", "running", "needs_review"):
        return ["check", "dismiss"]
    return []


def reason(row):
    if not row["issue"] and row["state"] == "waiting_login" and not row["account_ref"]:
        return "请连接下载账号，选择保存目录"
    return REASONS.get(row["issue"], REASONS.get(row["state"], ""))


def present(row, *, internal=False):
    out = {k: row[k] for k in ("task_id", "provider", "canonical_key", "title", "state", "destination_key",
                               "priority", "progress", "legacy_order", "revision", "created_at", "updated_at")}
    out.update(paused=bool(row["paused"]), migration_hold=bool(row["migration_hold"]),
               actions=actions(row), reason=reason(row), sources=json.loads(row["sources_json"]))
    if row.get("review_kind"):
        out["review_kind"] = row["review_kind"]
        if row["state"] == "needs_review":
            out["has_remote_receipt"] = bool(row["remote_id"])
    if row["issue"] == "owned_unconfirmed":
        out.update(receipt_uncertain=True, progress=None)
    if row["issue"] == "upgrade_recheck":
        out["awaiting_version_check"] = True
    if row["issue"] in ("cancel_pending", "cancel_unknown", "remote_cancelled"):
        out["cancel_status"] = {"cancel_pending": "pending", "cancel_unknown": "unknown",
                                "remote_cancelled": "confirmed"}[row["issue"]]
    if row["target_mark"]:
        out["target_mark"] = row["target_mark"]
    if internal:
        out.update(resource_id=row["resource_id"], source_ref=row["source_ref"])
    else:
        out["sources"] = list(dict.fromkeys(_SOURCE_NAMES.get(x, "订阅插件") for x in out["sources"]))
    return out


def prerequisite(c, uid, provider, key):
    row = c.execute(
        "SELECT a.state,d.folder_id FROM download_accounts a LEFT JOIN download_destinations d "
        "ON a.user_id=d.user_id AND a.provider=d.provider AND d.account_ref=a.account_ref AND d.destination_key=? "
        "WHERE a.user_id=? AND a.provider=?", (key, uid, provider),
    ).fetchone()
    if not row or row[0] == "waiting_login":
        return "waiting_login"
    if not row[1]:
        return "waiting_destination"
    return row[0] if row[0] in ("waiting_space", "waiting_quota") else "queued"


def storage_key(c, task):
    row = c.execute("SELECT folder_key FROM download_intents WHERE task_id=? AND user_id=?",
                    (task["task_id"], task["user_id"])).fetchone()
    return row[0] if row else task["destination_key"]


def once_key(uid, provider, account_ref, folder_id):
    """A task-local folder can never be configured as a service default."""
    raw = json.dumps([uid, provider, account_ref, folder_id], separators=(",", ":"))
    return "!" + hashlib.sha256(raw.encode()).hexdigest()


def once_state(uid, provider, account, key, folder_id):
    if not account or account["state"] == "waiting_login":
        return "waiting_login"
    if not folder_id or key != once_key(uid, provider, account["account_ref"], folder_id):
        return "waiting_destination"
    return "queued" if account["state"] == "ready" else account["state"]


def ready_after_change(c, uid, provider, key=None, *, restricted=False):
    # A settings change never reassigns an accepted task or unlocks a migration.
    rows = c.execute(
        "SELECT t.*,i.folder_key AS chosen_key FROM download_tasks t LEFT JOIN download_intents i "
        "ON i.task_id=t.task_id AND i.user_id=t.user_id WHERE t.user_id=? AND t.provider=? "
        "AND t.migration_hold=0 AND t.state IN ('queued','waiting_login','waiting_destination',"
        "'waiting_quota','waiting_space') AND (? IS NULL OR COALESCE(i.folder_key,t.destination_key)=?)",
        (uid, provider, key, key),
    ).fetchall()
    states = {}
    scoped_manual = restricted and c.execute(
        "SELECT 1 FROM download_selection_permissions WHERE user_id=?", (uid,),
    ).fetchone() is not None
    for r in rows:
        if scoped_manual and not r["target_mark"]:
            if not c.execute(
                "SELECT 1 FROM download_confirmations x JOIN download_selection_permissions g "
                "ON g.user_id=x.user_id AND g.grant_id=x.grant_id WHERE x.user_id=? AND x.task_id=?",
                (uid, r["task_id"]),
            ).fetchone():
                continue
        target = r["chosen_key"] or r["destination_key"]
        if target.startswith("!"):
            # Never borrow a newly configured default or let a rebind move an order.
            bound = c.execute("SELECT state, account_ref FROM download_accounts WHERE user_id=? AND provider=?",
                              (uid, provider)).fetchone()
            state = once_state(uid, provider, bound, target, r["folder_id"])
        else:
            if target not in states:
                states[target] = prerequisite(c, uid, provider, target)
            state = states[target]
        binding = {}
        if (r["chosen_key"] or scoped_manual and not r["target_mark"]) and key is not None:
            dest = c.execute(
                "SELECT account_ref,folder_id FROM download_destinations WHERE user_id=? AND provider=? "
                "AND destination_key=?", (uid, provider, key),
            ).fetchone()
            if dest:
                if ((r["account_ref"] and r["account_ref"] != dest[0]) or
                        (r["folder_id"] and r["folder_id"] != dest[1])):
                    update(c, dict(r), "settings", state="waiting_destination", issue="folder_changed")
                    continue
                if not r["folder_id"]:
                    binding = dict(account_ref=dest[0], folder_id=dest[1])
                    c.execute(
                        "UPDATE download_intents SET folder_name=(SELECT name FROM download_destinations "
                        "WHERE user_id=? AND provider=? AND account_ref=? AND destination_key=?) "
                        "WHERE user_id=? AND task_id=? AND folder_name=''",
                        (uid, provider, dest[0], key, uid, r["task_id"]),
                    )
        elif r["issue"] == "folder_changed":
            continue
        issue = r["issue"] if r["issue"] == "upgrade_recheck" else ""
        if r["state"] != state or r["issue"] != issue or binding:
            # Never shorten the user's original undo window or release a pending proof.
            update(c, dict(r), "settings", state=state, issue=issue, **binding)


def old_receipt(c, uid, wk, rk):
    """Protect existing delivery receipts, including those issued before this queue existed."""
    if c.execute("SELECT 1 FROM download_tasks WHERE user_id=? AND state='cancelled' "
                 "AND issue='stopped_tracking' AND (work_key=? OR (resource_id<>'' AND resource_id=?)) LIMIT 1",
                 (uid, wk, rk)).fetchone():
        return "unknown"
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='pool_deliveries'").fetchone():
        return None
    for key, blob, state in c.execute(
        "SELECT i.canonical_key,i.meta_json,d.state FROM pool_deliveries d JOIN subscription_pool_items i "
        "ON i.id=d.item_id AND i.user_id=d.user_id WHERE d.user_id=? AND d.state IN ('sending','unknown','sent')",
        (uid,),
    ):
        try:
            from server.db.number_alias import sibling
            if work_key(key) in (wk, sibling(wk).replace("-", "")):
                return state
        except (ValueError, AttributeError):
            pass
        if not rk:
            continue
        try:
            meta = json.loads(blob)
        except (TypeError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        chosen = meta.get("delivery_link_digest")
        links = meta.get("links")
        candidates = list(links) if isinstance(links, list) else []
        if chosen:
            # Earlier bridge versions only recorded a digest. The user may
            # have picked a scoped sniff result absent from the pool metadata.
            candidates.extend(r[0] for r in c.execute(
                "SELECT uri FROM sniff_scoped WHERE user_id=? AND canonical_key=?", (uid, key)))
        for uri in candidates:
            if not resource_identity(uri) or chosen and hashlib.sha256(uri.encode()).hexdigest() != chosen:
                continue
            if resource_key(uri) == rk:
                return state
    return None


def pinned(c, uid, provider):
    # Bind the service implementation when selected, even before the first login.
    # A disabled provider may later be advertised by another plugin under the same name.
    return {r[0] for r in c.execute(
        "SELECT plugin_id FROM download_accounts WHERE user_id=? AND provider=? "
        "UNION SELECT plugin_id FROM download_routes WHERE user_id=? AND provider=? "
        "UNION SELECT provider_plugin FROM download_tasks WHERE user_id=? AND provider=? "
        "AND provider_plugin<>'' AND state NOT IN ('completed','cancelled')", (uid, provider) * 3,
    )}


def matches(c, uid, provider, entry):
    return bool(entry and not (pinned(c, uid, provider) - {entry["plugin_id"]}))


def _pin_receiver(c, task, revision):
    if revision and task["provider"] not in ("pending", "bridge"):
        c.execute("INSERT OR IGNORE INTO download_receiver_pins(task_id,provider,revision) VALUES(?,?,?)",
                  (task["task_id"], task["provider"], revision))


def receiver_changed(c, task, entry):
    """Pre-migration orders keep the earlier authority checks."""
    if not entry:
        return False
    pin = c.execute("SELECT provider,revision FROM download_receiver_pins WHERE task_id=?",
                    (task["task_id"],)).fetchone()
    return pin is not None and tuple(pin) != (task["provider"], entry.get("revision"))


def enqueue(c, payload: dict, *, origin: str, legacy=False, provider_plugin="", upgrade=None, confirm_new=False,
            additional_copy=None, provider_revision=""):
    require_write(c)
    uid = payload["user_id"]
    check_user(c, uid)
    if {"target_mark", "upgrade_grant", "original_item_id"}.intersection(payload):
        raise ValueError("请通过本人已授权的版本来源添加任务。")
    mark, grant, original = upgrade or ("", "", None)
    if upgrade and (legacy or not mark or not grant or not original):
        raise PermissionError("旧记录不能变更下载版本。")
    value = payload.get("canonical_key")
    ck = value.strip() if isinstance(value, str) else ""
    wk = work_key(ck)
    from server.db.number_alias import protect_receipts
    protect_receipts(c, uid, wk, additional_copy=additional_copy)
    provider = identifier(payload.get("provider"))
    if provider == "bridge" and origin != "bridge":
        raise ValueError("请通过原接收工具交付。")
    if provider not in ("pending", "bridge"):
        saved = pinned(c, uid, provider)
        if len(saved) > 1 or saved and provider_plugin and provider_plugin not in saved:
            raise ValueError("原服务已更换，请核对之前的下载设置。")
        provider_plugin = provider_plugin or next(iter(saved), "")
    dest = identifier(payload.get("destination_key"))
    dest_label = safe_text(payload.get("destination_label"), 36) if dest != "default" else ""
    uri = payload.get("uri") or ""
    rk = resource_key(uri) if uri else ""
    if provider == "pending" and rk:
        raise ValueError("补充资源时请明确选择接收服务。")
    src = identifier(payload.get("source"))
    ref = identifier(payload["source_ref"]) if payload.get("source_ref") else ""
    others = payload.get("sources", [])
    if not isinstance(others, list) or len(others) > 32:
        raise ValueError("来源数量超出限制。")
    sources = list(dict.fromkeys([src, *(identifier(i) for i in others)]))
    priority = payload.get("priority", 0)
    if type(priority) is not int or not 0 <= priority <= 100:
        raise ValueError("优先级应为 0 到 100 的整数。")
    legacy_state = payload.get("legacy_state")
    order = payload.get("legacy_order")
    if legacy:
        if legacy_state not in ("queued", "needs_review") or not ref:
            raise ValueError("旧任务须注明状态和原记录标识。")
        if (legacy_state == "queued" or order is not None) and (type(order) is not int or not 0 < order <= 2**31):
            raise ValueError("旧任务缺少可核对的顺序。")
    elif legacy_state is not None or order is not None or payload.get("remote_id"):
        raise PermissionError("旧队列只可通过离线核对流程导入。")

    matches = c.execute(
        "SELECT * FROM download_tasks WHERE user_id=? AND state!='cancelled' AND "
        "(work_key=? OR (resource_id<>'' AND resource_id=?) OR (origin=? AND source_ref<>'' AND source_ref=?))",
        (uid, wk, rk, origin, ref),
    ).fetchall()
    if upgrade or additional_copy:
        # The sole exception to the work lock is a *completed* older copy of
        # this very item. Never relax resource, source, receipt or migration locks.
        matches = [r for r in matches if not (
            r["state"] == "completed" and r["item_id"] == (original or additional_copy) and r["work_key"] == wk
            and r["resource_id"] != rk and (not upgrade or r["target_mark"] != mark) and not r["migration_hold"]
            and (r["origin"], r["source_ref"]) != (origin, ref)
        )]
    if len(matches) > 1 or matches and matches[0]["work_key"] != wk:
        raise ValueError("作品编号与原有资源不一致，请保留原任务并核对来源。")
    if matches:
        task = dict(matches[0])
        if task["target_mark"] or upgrade:
            if (not upgrade or task["target_mark"] != mark or task["upgrade_grant"] != grant
                    or task["original_item_id"] != original or task["migration_hold"]
                    or (task["resource_id"], task["origin"], task["source_ref"], task["provider"],
                        task["canonical_key"], task["destination_key"]) != (rk, origin, ref, provider, ck, dest)):
                raise ValueError("作品已有选择或待核实的回执，请保留原任务。")
            return dict(present(task, internal=True), created=False, resource_added=False)
        assigning = bool(task["provider"] == "pending" and not task["resource_id"] and rk
                         and not task["migration_hold"] and not legacy)
        same = task["origin"] == origin and task["source_ref"] == ref and (
            task["provider"] == provider or assigning
        )
        if legacy and (not same or task["legacy_order"] != order or not task["migration_hold"] or
                       (task["state"] == "needs_review") != (legacy_state == "needs_review")):
            raise ValueError("旧队列顺序或决定有变化，请先核对。")
        if rk and task["resource_id"] and task["resource_id"] != rk:
            raise ValueError("此作品已有另一份资源，未更换原选择。")
        if confirm_new:
            # A scoped confirmation may never complete, relabel or re-authorize an old reservation.
            return dict(present(task, internal=True), created=False, resource_added=False)
        changed = {}
        if rk and not task["resource_id"]:
            if not (ref and same and task["state"] == "waiting_resource" and
                    task["destination_key"] == dest and not task["request_id"]):
                raise ValueError("请从原任务补充资源。")
            changed.update(resource_id=rk, uri=uri, provider=provider,
                           provider_plugin=task["provider_plugin"] or provider_plugin,
                           state="waiting_destination" if legacy else prerequisite(c, uid, provider, dest))
        merged = list(dict.fromkeys(json.loads(task["sources_json"]) + sources))[:32]
        if merged != json.loads(task["sources_json"]):
            changed["sources_json"] = json.dumps(merged)
        if changed:
            task = update(c, task, "resource" if "uri" in changed else "source", **changed)
            if "uri" in changed:
                _pin_receiver(c, task, provider_revision)
        return dict(present(task, internal=True), created=False, resource_added="uri" in changed)

    if legacy and order is not None:
        prev = c.execute("SELECT MAX(legacy_order) FROM download_tasks WHERE user_id=? AND provider=?",
                         (uid, provider)).fetchone()[0]
        if prev is not None and prev >= order:
            raise ValueError("请按旧队列顺序导入。")
    state = "waiting_resource"
    if rk:
        state = "waiting_destination" if legacy else prerequisite(c, uid, provider, dest)
    if legacy_state == "needs_review" or old_receipt(c, uid, wk, rk):
        state = "needs_review"
    if upgrade and state == "needs_review":
        raise ValueError("已有接收记录，请先核实原回执。")
    if legacy_state == "queued" and state == "needs_review":
        raise ValueError("旧任务存在已提交记录，请先核实原回执。")
    now = utc_now_iso()
    tid = secrets.token_hex(16)
    c.execute(
        "INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,resource_id,uri,provider,destination_key,"
        "origin,source_ref,sources_json,title,state,priority,paused,migration_hold,legacy_order,created_at,updated_at,"
        "not_before,remote_id,provider_plugin,destination_label,target_mark,upgrade_grant,original_item_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, tid, wk, ck, rk, uri, provider, dest, origin, ref, json.dumps(sources), safe_text(payload.get("title"), 220),
         state, priority, int(bool(legacy or payload.get("paused"))), int(legacy), order, now, now,
         int(time.time()) + 60, remote_identifier(payload["remote_id"]) if payload.get("remote_id") else "", provider_plugin,
         dest_label, mark, grant, original),
    )
    task = get_task(c, uid, tid)
    _pin_receiver(c, task, provider_revision)
    event(c, task, "import" if legacy else "selected")
    return dict(present(task, internal=True), created=True, resource_added=False)


# Scope, revision and state must match before an old review can clear an alert.
REVIEW_KIND = """CASE
    WHEN state='failed' THEN 'failed'
    WHEN state!='needs_review' THEN NULL
    WHEN migration_hold OR paused OR issue IN ('cancel_unknown','stopped_verified','library_missing') THEN 'manual'
    WHEN EXISTS (SELECT 1 FROM download_inventory_reviews r
        WHERE r.task_id=download_tasks.task_id AND r.user_id=download_tasks.user_id
        AND r.revision=download_tasks.revision AND (r.status='pending' OR
        (r.status='waiting' AND r.reason IN ('missing','offline','retry')))) THEN 'waiting'
    ELSE 'manual' END"""
REVIEW_FILTERS = ("waiting", "manual", "failed")


def review_counts(c, where, args):
    rows = c.execute("SELECT " + REVIEW_KIND + " AS kind,count(*) FROM download_tasks WHERE "
                     + where + " AND state IN ('needs_review','failed') GROUP BY kind", args)
    return {**dict.fromkeys(REVIEW_FILTERS, 0), **dict(rows)}


def fetch(c, *, user_id: int, task_ids=None, limit=100, offset=0, tab="all", internal=True, section=None,
          review_filter=""):
    check_user(c, user_id, write=False)
    groups = {"active": WAIT | SUBMITTED, "review": REVIEW, "completed": {"completed"}}
    if tab not in ("all", *groups):
        raise ValueError("请选择有效的任务列表。")
    where, args = "user_id=?", [user_id]
    if task_ids is not None:
        if not isinstance(task_ids, (list, tuple)) or len(task_ids) > 500:
            raise ValueError("一次最多查看 500 条任务。")
        where += " AND task_id IN (" + (",".join("?" * len(task_ids)) or "NULL") + ")"
        args += list(task_ids)
    counts = dict(c.execute("SELECT state,count(*) FROM download_tasks WHERE " + where + " GROUP BY state", args))
    by_tab = {k: sum(counts.get(state, 0) for state in states) for k, states in groups.items()}
    by_tab["all"] = sum(counts.values())
    breakdown = review_counts(c, where, args)
    if tab != "all":
        states = sorted(groups[tab])
        where += " AND state IN (" + ",".join("?" * len(states)) + ")"
        args += states
    total = by_tab[tab]
    if review_filter:
        if tab != "review" or review_filter not in REVIEW_FILTERS or section:
            raise ValueError("请选择有效的核对分组。")
        where += " AND (" + REVIEW_KIND + ")=?"
        args.append(review_filter)
        total = breakdown[review_filter]
    if section:
        from server.downloads.rotation import GROUP, GROUPS
        if section not in GROUPS:
            raise ValueError("请选择有效分组。")
        where += " AND (" + GROUP + ")=?"
        args.append(section)
        total = c.execute("SELECT count(*) FROM download_tasks WHERE "+where,args).fetchone()[0]
    order = "priority DESC,legacy_order IS NULL,legacy_order,id"
    if tab == "active" or section:
        order = "state='downloaded'," + order
    rows = c.execute(
        "SELECT *, " + REVIEW_KIND + " AS review_kind FROM download_tasks WHERE " + where +
        " ORDER BY " + order + " LIMIT ? OFFSET ?",
        (*args, max(1, min(500, int(limit))), max(0, int(offset))),
    )
    return {"items": [present(dict(r), internal=internal) for r in rows], "total": total, "counts": by_tab,
            "review_counts": breakdown}


def mutate(c, *, user_id: int, task_id: str, action: str, revision=None):
    require_write(c)
    check_user(c, user_id)
    task = get_task(c, user_id, task_id)
    if revision is not None and revision != task["revision"]:
        raise ValueError("任务已更新，请刷新后核对。")
    delta = {"resume": {"paused": 0}, "pause": {"paused": 1}, "cancel": {"state": "cancelled", "paused": 0, "issue": ""},
             "dismiss": {"state": "cancelled", "paused": 0, "issue": "stopped_tracking"},
             "prioritize": {"priority": 100}, "normalize": {"priority": 0}}
    if action not in delta or action not in actions(task):
        raise ValueError("原任务受保护或已投递，请先核对结果。")
    return present(update(c, task, action, **delta[action]), internal=True)


def reserve_bridge(c, *, user_id, item_id, canonical_key, title, links, action, retry):
    """Use the same durable reservation for two pool channels and all other entry points."""
    wk = work_key(canonical_key)
    from server.db.number_alias import protect_receipts
    try:
        protect_receipts(c, user_id, wk)
    except ValueError:
        return None, "unknown"
    valid = tuple(dict.fromkeys(resource_key(uri) for uri in links if resource_identity(uri)))
    # This bridge admits a single, explicitly selected resource. Other tools can
    # accept an unstructured recommendation, in which case the work still locks.
    rk = valid[0] if len(valid) == 1 else ""
    label = "bridge:" + str(item_id)
    existing = c.execute(
        "SELECT * FROM download_tasks WHERE user_id=? AND state!='cancelled' AND "
        "(work_key=? OR (resource_id<>'' AND resource_id=?)) ORDER BY id", (user_id, wk, rk)
    ).fetchall()
    if existing:
        task = dict(existing[0])
        if len(existing) != 1 or task["work_key"] != wk:
            raise ValueError("这份资源已有其他作品的记录，请先到下载中心核对。")
        if task["target_mark"]:
            raise ValueError("已有版本更新任务，请到下载中心核对。")
        if rk and task["resource_id"] and rk != task["resource_id"]:
            raise ValueError("此作品已选定另一份资源，请先到下载中心核对。")
        if task["state"] in ("submitted", "running", "downloaded", "completed"):
            return None, "sent"
        if task["state"] in ("needs_review", "sending"):
            return None, "unknown" if task["state"] == "needs_review" else "sending"
        if task["provider"] != "bridge" or task["state"] != "failed" or task["source_ref"] != label:
            raise ValueError("作品已在下载中心，保留原任务和顺序。")
        if not retry or task["resource_id"] != rk or task["destination_key"] != action:
            return None, "failed"
    else:
        known = old_receipt(c, user_id, wk, rk)
        if known:
            return None, "sent" if known == "sent" else "unknown"
        picked = next((link for link in links if rk and resource_identity(link)), "")
        created = enqueue(c, {"user_id": user_id, "canonical_key": canonical_key, "title": title,
                               "source_ref": label, "source": "bridge", "provider": "bridge",
                               "destination_key": action, "uri": picked}, origin="bridge")
        task = get_task(c, user_id, created["task_id"])
    return update(c, task, "bridge", state="sending", request_id=task["request_id"] or secrets.token_hex(16)), ""


def finish_bridge(c, task, status):
    row = get_task(c, task["user_id"], task["task_id"])
    if row["state"] == "sending" and row["request_id"] == task["request_id"]:
        update(c, row, "receipt", state={"sent": "submitted", "failed": "failed", "unknown": "needs_review"}[status])
