"""Owner-only preferences and reusable queries. No URLs or media in this document."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time

from fastapi import HTTPException

from server.db.connection import utc_now_iso
from .match import Query
from .terms import TERMS, FIXED


def _key(uid):
    return f"visual_gallery_v1:{uid}"


def read(c, uid):
    row = c.execute("SELECT value_json,is_secret FROM app_settings WHERE key=?", (_key(uid),)).fetchone()
    try:
        state = json.loads(row[0]) if row else {}
        if not isinstance(state, dict) or row and (row[1] != 1 or state["owner"] != uid):
            raise ValueError
        for field in ("saved", "pins", "hidden", "marks", "corrections", "visits", "recent", "reduced", "prefs"):
            if not isinstance(state.setdefault(field, {}), dict):
                raise ValueError
    except (ValueError, TypeError, KeyError) as ex:
        raise HTTPException(409, "画廊里的个人选择暂时无法核对，已保留原记录。") from ex
    state["owner"] = uid
    for name, default in (("recent", True), ("paused", False), ("personalized", True)):
        state["prefs"].setdefault(name, default)
    return state


def _write(c, uid, data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(raw.encode()) > 4*1024*1024:
        raise HTTPException(409, "个人画廊空间已满，请先整理保存的条件。")
    # Exclude this private document from the plaintext backup manifest.
    c.execute("INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?) "
              "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
              (_key(uid), raw, utc_now_iso()))


def card_id(q: Query):
    raw = json.dumps(q.data(), separators=(",", ":")).encode()
    return "pick-" + hashlib.sha256(raw).hexdigest()[:24]


def _check(ok, message="选择已变化，请重新打开画廊。"):
    if not ok:
        raise HTTPException(409, message)


def validate(q: Query, photos, *, persist=False):
    _check(not (q.included & q.exclude), "所选的条件也在排除项中，请保留其中一种。")
    _check(not (q.actor and q.exclude_actor and q.actor == q.exclude_actor),
           "不能同时要求并排除同一位演员。")
    _check(not re.search(r"[\x00-\x1f]|://|[/\\]{2}", q.actor), "请输入演员名称。")
    _check(not re.search(r"[\x00-\x1f]|://|[/\\]{2}", q.exclude_actor), "请输入演员名称。")
    _check(q.words <= TERMS.keys(), "有个条件已经更名或不再可用，请重新选择。")
    _check(all(ref in photos and photos[ref].current() for ref in q.refs),
           "参考图已移除或无权查看，请更换后再试。")
    if persist:
        _check(q.included or q.refs or q.text or q.actor, "请选择画面特征或参考图。")
        _check(not re.search(r"[\x00-\x1f]|://|[/\\]{2}", q.text), "请输入画面描述。")


def _trim(mapping, maximum):
    for key in sorted(mapping, key=lambda k: mapping[k]["at"], reverse=True)[maximum:]:
        del mapping[key]


def _visit(state, action, card, query):
    prefs = state["prefs"]
    if action.incognito or prefs["paused"] or not (prefs["personalized"] or prefs["recent"]):
        return False
    _check(action.event)
    seen = state.setdefault("seen", [])
    event = hashlib.sha256(action.event.encode()).hexdigest()[:32]
    if event in seen:
        return False
    state["seen"] = (seen + [event])[-256:]
    now = int(time.time())
    if prefs["recent"]:
        state["recent"][card] = {"query": query.data(), "at": now}
        _trim(state["recent"], 48)
    if prefs["personalized"]:
        # A return, a double tap or browsing several adjacent cards once is not a habit.
        visits = state["visits"]
        record = visits.get(card)
        if not record or now - int(record["at"]) >= 1800:
            visits[card] = {"query": query.data(), "at": now,
                            "times": min(32, 1 + (record or {}).get("times", 0))}
            _trim(visits, 120)
    return True


def _label(name):
    display = (name or "").strip()
    _check(display and not re.search(r"[\x00-\x1f]|://|[/\\]{2}", display), "请给这组画面起个简短的名称。")
    return display[:60]


def _change(state, action, photos):
    op, term, ref = action.op, action.term, action.photo
    card, value = action.card, action.value
    saved = state["saved"]
    q = Query.read(action.query.model_dump() if action.query else {})
    if op in {"personalized", "paused", "recent", "mark", "pin", "hide", "reduce"}:
        _check(type(value) is bool)
    if op in {"positive", "negative", "mark", "undo", "reset", "reduce"}:
        _check(term in TERMS)
    if op in {"positive", "negative", "mark"}:
        _check(term not in FIXED, "这项由文件或连续画面确定，请选择其他条件。")
        _check(ref in photos and photos[ref].current(), "这张图当前不可用，请刷新后重新选。")
    if op in {"save", "label", "visit"} or op == "pin" and value:
        validate(q, photos, persist=True)
        effective, _ = q.expand()
        validate(effective, photos)
    if op == "visit" or op == "pin" and value:
        _check(card == card_id(q) or card in saved and Query.read(saved[card]["query"]) == q)
    if op == "visit":
        # An unsaved "not this time" is transient, not a reusable preference.
        if (q.exclude or q.exclude_actor) and card not in saved:
            return False, "", None
        return _visit(state, action, card, q), "", None
    if op in state["prefs"] and op in ("personalized", "paused", "recent"):
        state["prefs"][op] = value
        msg = "已更新画廊偏好。"
    elif op == "clear_preferences":
        state["visits"].clear()
        state["reduced"].clear()
        state["cleared_at"] = utc_now_iso()
        msg = "已清除推荐偏好，保留你收藏的剧照和保存的频道。"
    elif op == "clear_recent":
        state["recent"].clear()
        msg = "已清除最近浏览。"
    elif op == "mark":
        row = state["marks"].setdefault(ref, {})
        _check(not TERMS[term].person or action.subject >= 1, "请选择画面里要标记的人。")
        who = "mine-" + str(action.subject if TERMS[term].person else 0)
        tags = set(row.get(who, ()))
        if value:
            _check(len(tags) < 36 or term in tags, "这个人的标记已满。")
            tags.add(term)
            row[who] = sorted(tags)
        else:
            tags.discard(term)
            if tags:
                row[who] = sorted(tags)
            else:
                row.pop(who, None)
            if not row:
                state["marks"].pop(ref)
        msg = "已标记这张图。" if value else "已移除本人的标记。"
    elif op in {"positive", "negative", "undo", "reset"}:
        edits = state["corrections"].setdefault(term, [])
        if op == "reset":
            edits.clear()
            msg = "已恢复这个标签的默认判断。"
        elif op == "undo":
            if edits:
                edits.pop()
            msg = "已撤销上一次修正。"
        else:
            if next((flag for pid, flag in reversed(edits) if pid == ref), None) != (op == "positive"):
                edits.append([ref, op == "positive"])
            del edits[:-128]
            msg = "只调整了你在这个标签下看到的结果。"
        if not edits:
            state["corrections"].pop(term)
    elif op == "reduce":
        if value:
            state["reduced"][term] = True
        else:
            state["reduced"].pop(term, None)
        msg = "会少推荐这类画面，仍可主动查找。" if value else "已恢复推荐。"
    elif op in {"save", "label"}:
        name = _label(action.name or q.name)
        if card is not None:
            _check(op == "save" and card in saved)
        else:
            card = next((k for k, v in saved.items() if v["query"] == q.data()
                         and v["name"] == name and v["kind"] == op), None)
            if not card:
                card = "my-" + secrets.token_hex(12)
        _check(card in saved or len(saved) < 512, "已保存的组合较多，请先整理。")
        saved[card] = {"query": q.data(), "name": name, "kind": op}
        for bucket in ("pins", "recent", "visits"):
            if card in state[bucket]:
                state[bucket][card]["query"] = q.data()
        return True, "已保存，可在画廊的“我的”里找到。", card
    elif op == "rename":
        _check(card in saved)
        saved[card]["name"] = _label(action.name)
        msg = "名称已更新。"
    elif op == "delete":
        _check(card in saved)
        for bucket in ("saved", "pins", "hidden", "recent", "visits"):
            state[bucket].pop(card, None)
        msg = "已移除这个私人组合，原图和收藏仍在。"
    elif op == "hide":
        _check(card and (card in saved or re.fullmatch(r"pick-[0-9a-f]{24}", card)))
        if value:
            state["hidden"][card] = {"query": q.data()} if action.query and card == card_id(q) else {}
        else:
            state["hidden"].pop(card, None)
        msg = "已隐藏，可在“我的”里恢复。" if value else "已恢复显示。"
    elif op == "pin":
        if value:
            state["pins"][card] = {"query": q.data()}
        else:
            state["pins"].pop(card, None)
        msg = "已固定到画廊。" if value else "已取消固定。"
    else:
        raise HTTPException(400, "不支持这个操作。")
    return True, msg, None


def manage(ctx, user, action, photos):
    uid = user.user_id
    if action.op == "like":
        p = photos.get(action.photo)
        _check(p and p.current() and type(action.value) is bool, "请重新打开这张剧照。")
        _check(len(p.original) <= 2048, "此图暂时无法收藏。")
        ctx.media_exp.set_still_like(p.key, p.original, user_id=uid, liked=action.value)
        return {"ok": True, "message": "已收藏剧照。" if action.value else "已取消收藏。"}
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        state = read(c, uid)
        changed, message, new_id = _change(state, action, photos)
        if changed:
            _write(c, uid, state)
    return dict(ok=True, message=message, **({"id": new_id} if new_id else {}))
