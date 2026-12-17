"""An owner's explicit receiver choice for a version-source refresh.

A preference can only narrow an existing grant. Reads, empty refreshes and
duplicates do not consume it. The first inserted task and the run it belongs
to are committed together, inside the issuer's transaction.
"""
from __future__ import annotations

import json
import secrets

from server.downloads import queue as q
from server.downloads.order_routes import choices
from server.downloads.providers import BOUND, account


def authorize(c, uid, grant, entry, routes, providers):
    """Installation only. Only expose receivers cleared for every source protocol."""
    if providers is None:
        return
    if not entry.batch_routes or type(providers) not in (list, tuple) or len(set(providers)) < 2:
        raise ValueError("请核对可选接收服务。")
    approved = {}
    for p in providers:
        found = [r for r in choices(routes) if r["provider"] == p]
        if not found or any(r["destination_key"] != found[0]["destination_key"] for r in found):
            raise ValueError("请核对已授权的文件夹。")
        approved[p] = {k: v for k, v in found[0].items() if k != "backup"}
    raw = json.dumps(approved, sort_keys=True)
    old = _get(c, uid, grant)
    if old:
        if old["allowed_json"] != raw:
            if _selected(old):
                raise ValueError("请先核对尚未使用的批次选择。")
            c.execute("UPDATE download_batch_choices SET allowed_json=?,nonce=? WHERE grant_id=?",
                      (raw, secrets.token_hex(16), grant))
        return
    c.execute("INSERT INTO download_batch_choices(grant_id,user_id,allowed_json,nonce) VALUES(?,?,?,?)",
              (grant, uid, raw, secrets.token_hex(16)))


def _get(c, uid, grant):
    return c.execute("SELECT * FROM download_batch_choices WHERE user_id=? AND grant_id=?", (uid, grant)).fetchone()


def _selected(pref, run=None):
    if pref and (pref["duration"] == "always" or not pref["last_run"] or pref["last_run"] == run):
        return pref["provider"]
    return ""


def _option(center, c, uid, route):
    pid = route["provider"]
    entry = center.plugins._download_providers.get(pid)
    ok = center.upgrades._matches(route) and q.matches(c, uid, pid, entry)
    bound = account(c, uid, pid) if ok else {}
    status = bound.get("state", "waiting_login" if ok else "unavailable")
    folder = None
    ref = bound.get("account_ref")
    if ref and status in BOUND:
        folder = c.execute("SELECT folder_id,name FROM download_destinations WHERE user_id=? AND "
                           "provider=? AND account_ref=? AND destination_key=?",
                           (uid, pid, ref, route["destination_key"])).fetchone()
    name = q.safe_text(entry.get("name"), 48) if ok else ""
    title = q.safe_text(folder["name"], 60) if folder else ""
    available = bool(title and folder["folder_id"] and name)
    reason = ("请检查原服务" if not ok else "请连接账号" if status not in BOUND else
              "请先选择文件夹" if not available else "等待额度恢复" if status == "waiting_quota" else
              "等待可用空间" if status == "waiting_space" else "")
    binding = q.digest(uid, route, ref, folder["folder_id"], title) if available else ""
    return dict(provider=pid, name=name or "原服务暂不可用", folder=title, state=status,
                available=available, reason=reason), binding


def _view(center, c, uid, row, pref):
    routes = json.loads(row["routes_json"])
    allowed = json.loads(pref["allowed_json"])
    options, bindings = {}, {}
    for pid, route in allowed.items():
        options[pid], bindings[pid] = _option(center, c, uid, route)
    selected = _selected(pref)
    disabled = selected and (not bindings.get(selected) or bindings[selected] != pref["binding"])
    def label(r):
        item = options.get(r["provider"])
        if not item:
            return "按原授权"
        if item["folder"]:
            return item["name"] + " → " + item["folder"]
        return item["name"] + " · " + item["reason"]
    defaults = {kind: label(r) for kind, r in routes.items()}
    desc = next(iter(defaults.values())) if len(set(defaults.values())) == 1 else "，".join(
        ("磁力" if k == "magnet" else "ED2K") + "用" + v for k, v in defaults.items())
    origin = c.execute("SELECT name FROM plugin_registry WHERE plugin_id=?", (row["plugin_id"],)).fetchone()
    value = dict(id=q.digest(uid, row["grant_id"]), target_mark=row["target_mark"],
                 label=q.safe_text(origin[0], 50) or "版本更新", default_text=desc,
                 selected=selected, duration=pref["duration"] if selected else "next",
                 blocked=bool(disabled), options=list(options.values()))
    if pref["last_count"]:
        value["last"] = dict(name=pref["last_name"], count=pref["last_count"])
    value["revision"] = q.digest(value, row["revision"], row["routes_json"], bindings, pref["nonce"])
    return value, bindings


def _sources(center, c, uid):
    for row in center.upgrades._for_user(c, uid):
        key = uid, row["plugin_id"], row["target_mark"]
        if not center.plugins._upgrade_targets[key].batch_routes:
            continue
        pref = _get(c, uid, row["grant_id"])
        if pref:
            yield row, pref


def listing(center, c, uid):
    return [_view(center, c, uid, r, pref)[0] for r, pref in _sources(center, c, uid)]


def change(center, uid, *, id, revision, provider, duration, confirm):
    from server.downloads.upgrades import _admin, _operator
    _operator()
    if confirm is not True or duration not in ("next", "always") or (not provider and duration != "next"):
        raise ValueError("请选择接收范围。")
    with center.plugins._installation_lock, center.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        _admin(c, uid)
        for row, pref in _sources(center, c, uid):
            draft, bindings = _view(center, c, uid, row, pref)
            if draft["id"] != id:
                continue
            if draft["revision"] != revision or (provider and not bindings.get(provider)):
                raise ValueError("接收状态有变化，请重新选择。")
            c.execute("UPDATE download_batch_choices SET provider=?,duration=?,binding=?,nonce=?,last_run='' "
                      "WHERE user_id=? AND grant_id=?", (provider, duration, bindings.get(provider, ""),
                                                        secrets.token_hex(16), uid, row["grant_id"]))
            return _view(center, c, uid, row, _get(c, uid, row["grant_id"]))[0]
    raise PermissionError("请检查来源授权。")


def override(center, c, uid, grant, run=None):
    pref = _get(c, uid, grant)
    selected = _selected(pref, run)
    if not selected:
        return None
    route = json.loads(pref["allowed_json"])[selected]
    _, binding = _option(center, c, uid, route)
    if not binding or binding != pref["binding"]:
        raise PermissionError("所选服务或文件夹有变化，请先核对本批去向。")
    return dict(route, batch=True)


def record(c, uid, grant, run, name):
    if not run:
        raise PermissionError
    c.execute("UPDATE download_batch_choices SET last_count=CASE WHEN last_run=? THEN last_count+1 ELSE 1 END,"
              "last_run=?,last_name=?,nonce=? WHERE user_id=? AND grant_id=?",
              (run, run, name, secrets.token_hex(16), uid, grant))
