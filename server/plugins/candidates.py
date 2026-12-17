"""First-party views of opt-in, trusted Python plugin lists.

Manifests cannot send an executable page to the client. A list callback is
trusted server code, not sandboxed Python. The host limits what the screen can
invoke, sends no user-selected URI to a provider and returns no raw links.
"""
from __future__ import annotations

import hashlib
import re
import secrets

from server.downloads import action_scope, queue, review_scope

ACTIONS = {"overview", "browse", "decide", "manage", "check"}
STATES = {"review", "want", "ignore", "later"}
FORBIDDEN = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]{1,16}://|(?:magnet|ed2k|file|data):|[a-z]:\\|[/\\]{2}|"
                       r"(?:^|\s)[/\\]\S+|[a-f0-9]{32,}|(?:cookie|authorization|bearer|token)[ :=])")


def safe(value, limit=140):
    if not isinstance(value, str) or FORBIDDEN.search(value):
        return ""
    return " ".join(value.split())[:limit]


def declaration(data):
    if "review" not in data:
        return None
    raw = data["review"]
    if (not isinstance(raw, dict) or not set(raw) <= {"mode", "label", "forward_wanted", "links"}
            or raw.get("mode") not in ("shadow", "selection") or data.get("default_enabled") is not False):
        raise ValueError("候选清单仅支持只读或逐项选择，安装后由管理员启用。")
    label = safe(raw.get("label"), 40)
    if not label or label != raw["label"] or any(x in label for x in "<>/\\"):
        raise ValueError("请为候选清单提供不含地址的短名称。")
    for key in ("forward_wanted", "links"):
        flag = raw.get(key, False)
        if type(flag) is not bool or (flag and raw["mode"] != "selection"):
            raise ValueError("只读清单不能开启后续核对或收藏来源。")
    actions = data.get("actions")
    if not isinstance(actions, list):
        raise ValueError("缺少本人清单的操作声明。")
    required = ACTIONS if raw["mode"] == "selection" else {"overview", "browse"}
    for name in ACTIONS:
        matches = [s for s in actions if isinstance(s, dict) and s.get("id") == name]
        if not matches and name not in required:
            continue
        if (len(matches) != 1 or matches[0].get("requires_admin") is not True
                or any(matches[0].get(k) for k in ("mount", "placement", "delivery"))):
            raise ValueError("本人清单需声明独立的管理操作，不可同时挂载为下载动作。")
    return dict(mode=raw["mode"], label=label, forward_wanted=raw.get("forward_wanted", False),
                links=raw.get("links", False))


def bind(host, manifest):
    pid = manifest["id"]
    review = manifest["review"]
    required = ACTIONS if review["mode"] == "selection" else {"overview", "browse"}
    handlers = {}
    for action in ACTIONS:
        entry = host._action_handlers.get(f"{pid}:{action}")
        if entry is None and action not in required:
            continue
        if (not entry or not entry["requires_admin"] or entry["delivery"] or not callable(entry["fn"])
                or entry["version"] != manifest["version"]):
            raise ValueError("清单的本人操作尚未准备好。")
        entry["review_only"] = True
        handlers[action] = entry["fn"]
    # Do not resume a selection after disable/upgrade/reinstall, even for
    # identical version strings. This is a generation marker, not a grant.
    host._review_pages[pid] = dict(id=pid, revision=secrets.token_hex(16), version=manifest["version"],
                                   handlers=handlers, **review)


def _invoke(page, uid, action, data):
    try:
        with action_scope(page["id"], uid), review_scope():
            result = page["handlers"][action]({**data, "user_id":uid})
    except Exception:
        raise ValueError("清单状态未确认，请刷新核对。") from None
    if not isinstance(result, dict):
        raise ValueError("清单响应不完整。")
    return result


def _assert_owner(result, page, uid):
    if (type(result.get("owner")) is not int or result["owner"] != uid or result.get("ready") is not True
            or result.get("version") != page["version"] or result.get("mode") != page["mode"]
            or result.get("forward_wanted", False) is not page["forward_wanted"]
            or result.get("dispatch", None if page["mode"] == "selection" else False) is not False):
        raise PermissionError


def _describe(page, uid):
    result = _invoke(page, uid, "overview", {})
    _assert_owner(result, page, uid)
    total = result.get("total", 0)
    if type(total) is not int or not 0 <= total <= 10_000_000:
        raise ValueError
    return {k:page[k] for k in ("id","revision","mode","forward_wanted","label")} | {"owner":uid,"total":total}


def visible(host, uid):
    items = []
    with host._installation_lock:
        for page in tuple(host._review_pages.values()):
            try:
                items.append(_describe(page, uid))
            except (ValueError, PermissionError):
                continue
    return {"items":items}


def _key(value):
    if not isinstance(value, str) or not safe(value) or value != safe(value) or any(c in value for c in "\\/<>?#="):
        raise ValueError
    return queue.work_key(value)


def _resource_options(page, uid, k, raw):
    if not page["links"] or raw.get("locked") or not isinstance(raw.get("links"), list):
        return
    seen = set()
    for entry in raw["links"][:24]:
        uri = entry.get("uri") if isinstance(entry, dict) else None
        if not isinstance(uri, str) or len(uri) > 8192:
            continue
        try:
            identity = queue.resource_key(uri)
        except (ValueError, TypeError):
            continue
        if identity in seen:
            continue
        seen.add(identity)
        token = hashlib.sha256(f"{page['revision']}|{uid}|{k}|{uri}".encode()).hexdigest()[:32]
        label = safe(entry.get("label"), 96)
        protocol = "磁力" if uri.lower().startswith("magnet:") else "电驴"
        yield {"ref":token, "label":label or f"{protocol} {len(seen)}", "protocol":protocol}, uri


def _read(page, uid, payload, hidden):
    shadow = page["mode"] == "shadow"
    if shadow:
        state = payload.get("state", "all")
        q, offset = payload.get("q", ""), payload.get("offset", 0)
        if (state not in ("all","review","history","ignored","queue") or not isinstance(q,str)
                or type(offset) is not int or not 0 <= offset <= 10_000_000
                or not set(payload) <= {"q","offset","limit","state"}):
            raise ValueError
        payload = dict(q=q[:100], offset=offset, limit=40, state=state)
    elif payload:
        raise ValueError
    result = _invoke(page, uid, "browse", payload)
    _assert_owner(result, page, uid)
    data = result.get("items")
    if not isinstance(data, list) or len(data) > (40 if shadow else 10_000):
        raise ValueError
    total = result.get("total", len(data))
    if type(total) is not int or total < len(data) or total > 10_000_000 or (not shadow and total != len(data)):
        raise ValueError
    items, resources, keys = [], {}, set()
    for raw in data:
        if not isinstance(raw, dict):
            raise ValueError
        k, rev, state = raw.get("k"), raw.get("rev",0 if shadow else None), raw.get("state")
        code = _key(k)
        if code in hidden:
            continue
        if (type(rev) is not int or not 0 <= rev < 2**53 or k in keys or
                not isinstance(state, str) or not re.fullmatch(r"[a-z_]{1,30}", state) or
                (not shadow and state not in STATES)):
            raise ValueError
        keys.add(k)
        actors = raw.get("actors") or []
        if isinstance(actors, str):
            actors = [actors]
        if not isinstance(actors, list):
            actors = []
        options = []
        for offer, uri in _resource_options(page, uid, k, raw):
            options.append(offer)
            resources[k,offer["ref"]] = uri
        items.append(dict(k=k,rev=rev,state=state,title=safe(raw.get("title"),200) or k,
                          actors=[v for a in actors[:24] if (v := safe(a,80))],
                          date=safe(raw.get("date"),24), kind=safe(raw.get("kind"),64),
                          locked=shadow or raw.get("locked", False) is not False,
                          canUndo=not shadow and raw.get("canUndo") is True, links=options))
    return {"total":total if shadow else len(items), "items":items}, resources


def run(ctx, plugin_id, uid, revision, action, payload):
    host = ctx.plugins
    with host._installation_lock:
        page = host._review_pages.get(plugin_id)
        if not page or page["revision"] != revision:
            raise ValueError
        _describe(page, uid)
        private = ctx.smart_groups.get_hidden_canonical_keys(scope="catalog")
        hidden = {queue.work_key(k) for k in private if k and safe(k) == k and any(c.isalnum() for c in k)}
        if action == "browse":
            return _read(page, uid, payload, hidden)[0]
        if page["mode"] != "selection":
            raise PermissionError
        k, rev = payload.get("k"), payload.get("rev")
        if (type(rev) is not int or _key(k) in hidden or
                set(payload) != {"k","rev","ref" if action == "save" else "op"}):
            raise ValueError
        # Re-check the current row, including withdrawal of a resource or another
        # device's decision. Plugin write actions also compare the revision in SQL.
        snapshot, resources = _read(page, uid, {}, hidden)
        row = next((i for i in snapshot["items"] if i["k"] == k and i["rev"] == rev), None)
        if not row or row["locked"]:
            raise ValueError
        if action == "save":
            ref = payload.get("ref")
            if not isinstance(ref,str) or (k,ref) not in resources:
                raise ValueError
            return ctx.downloads.links.save(uid, selected_uri=resources[k,ref], canonical_key=k,
                                            title=row["title"], origin="candidate")
        op = payload["op"]
        valid = (action == "decide" and op in ("want","ignore","later")
                 and row["state"] in ("review","later") and row["state"] != op)
        valid |= action == "manage" and ((op == "undo" and row["canUndo"]) or
                                         (op == "restore" and row["state"] != "review"))
        if not valid:
            raise ValueError
        reply = _invoke(page, uid, action, payload)
        version, state = reply.get("rev"), reply.get("state")
        if (reply.get("submitted") is not False or reply.get("k") != k or type(version) is not int or
                not rev < version < 2**53 or not isinstance(state,str) or state not in STATES or
                action == "decide" and state != op or op == "restore" and state != "review"):
            raise ValueError
        return dict(k=k, rev=version, state=state, submitted=False, canUndo=reply.get("canUndo") is True)
