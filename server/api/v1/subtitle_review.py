"""Interactive search, body checks and an administrator's temporary, off-library workspace."""
from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from server.ai.avsubtitles_site import _canonical_number
from server.api.v1.router import get_ctx, require_user
from server.db.canonical import codes_equivalent
from server.domains.file_facts import details
from server.rbac import assert_item_allowed, resolve_allowed_library_keys


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    item_id: int | None = Field(None, gt=0)
    canonical_key: str = Field("", max_length=200)
    q: str = Field("", max_length=120)
    lab: bool = False
    lang: Literal["all", "zh", "ja", "en"] = "all"


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: Literal["retry", "check", "save", "quick_save"]
    key: str = Field(min_length=1, max_length=100)


def _actor(response: Response, user=Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    if user.auth_mode not in {"bearer", "cookie"} or not user.session_id:
        raise HTTPException(403, "请用本人账号登录。")
    return user


def _scope(ctx, actor, review):
    if review.lab:
        if not actor.is_admin:
            raise HTTPException(403, "只有管理员可以临时试查。")
        return
    meta = review.meta
    assert_item_allowed(ctx, actor, item_id=meta["id"])
    with ctx.db.catalog_for_user(actor.user_id) as c:
        record = c.execute("SELECT canonical_key,number FROM catalog_items WHERE id=?", (meta["id"],)).fetchone()
        if not record or record[0] != meta["canonical_key"] or record[1] != meta["source_number"]:
            raise HTTPException(409, "影片资料已变更，请重新搜索。")


def _meta(ctx, user, query):
    q, key = query.q.strip(), query.canonical_key.strip()
    if any(ch in q for ch in ("\r", "\n", "\0")):
        raise ValueError("请填写单个影片编号或片名。")
    if query.lab:
        if not user.is_admin:
            raise HTTPException(403, "临时试查仅供管理员使用。")
        if query.item_id or key:
            raise ValueError("临时试查不能关联片库作品。")
        return dict(number=_canonical_number(q), title="", runtime_sec=0), q
    if not query.item_id and not key:
        raise ValueError("请先选择作品。")
    assert_item_allowed(ctx, user, item_id=query.item_id, canonical_key=key)
    allowed = resolve_allowed_library_keys(ctx, user)
    with ctx.db.catalog_for_user(user.user_id) as c:
        item = c.execute("SELECT id,canonical_key,number,title,content_type FROM catalog_items WHERE " +
                         ("id=?" if query.item_id else "canonical_key=?"), (query.item_id or key,)).fetchone()
        if not item or key and item["canonical_key"] != key:
            raise HTTPException(404, "找不到这部影片。")
        meta = dict(item)
        meta["source_number"] = meta["number"]
        meta["number"] = str(meta["number"] or meta["canonical_key"])
        sources = [s for s in c.execute("SELECT * FROM catalog_sources WHERE item_id=?", (item["id"],))
                   if allowed is None or s["library_key"] in allowed]
        evidence = details(c, item["id"], sources, allowed)
        durations = {e.get("seconds") for e in evidence.values()}
        meta["runtime_sec"] = (next(iter(durations)) or 0) if (
            len(durations) == 1 and not any(e.get("part_number") for e in evidence.values())) else 0
    q = q or meta["number"]
    if (re.fullmatch(r"(?i)[a-z0-9]{2,16}(?:[-_]\w+)*[-_]\d{2,10}", meta["number"])
            and not codes_equivalent(q, meta["number"])):
        raise ValueError("这个编号与当前作品不同。请切换影片，或在字幕工作台临时试查。")
    return meta, q


def _error(exc):
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, KeyError):
        return HTTPException(404, "这次搜索已过期或不可见，请重新搜索。")
    if isinstance(exc, ValueError) and re.match(r"^[\u4e00-\u9fff]", str(exc)):
        return HTTPException(409, str(exc)[:90])
    return HTTPException(503, "暂时无法处理这次字幕请求，已保留原有字幕。")


def build_subtitle_review_router():
    router = APIRouter(prefix="/api/v1/subtitles/explore", tags=["subtitles"])

    @router.post("")
    def start(query: Query, user=Depends(_actor), ctx=Depends(get_ctx)):
        try:
            meta, q = _meta(ctx, user, query)
            return ctx.subtitles.review.start(user.user_id, meta, q, query.lang, query.lab)
        except Exception as exc:
            raise _error(exc) from None

    @router.get("/trials")
    def trials(user=Depends(_actor), ctx=Depends(get_ctx)):
        if not user.is_admin:
            raise HTTPException(403, "临时试查仅供管理员使用。")
        return {"items": ctx.subtitles.review.saved_trials(user.user_id)}

    @router.get("/{key}")
    def view(key: str, user=Depends(_actor), ctx=Depends(get_ctx)):
        try:
            book = ctx.subtitles.review
            review = book.get(user.user_id, key)
            _scope(ctx, user, review)
            with book.lock:
                return review.public()
        except Exception as exc:
            raise _error(exc) from None

    @router.post("/{session}/action")
    def action(session: str, body: Action, user=Depends(_actor), ctx=Depends(get_ctx)):
        try:
            book = ctx.subtitles.review
            review = book.get(user.user_id, session)
            _scope(ctx, user, review)
            def authorize():
                actor = ctx.auth._resolve_session(user.session_id, user.auth_mode, touch=False)
                if actor is None or actor.user_id != user.user_id or actor.session_id != user.session_id:
                    raise HTTPException(403, "登录已变更，请重新打开字幕管理。")
                _scope(ctx, actor, review)
            return book.action(user.user_id, session, body.op, body.key, authorize)
        except Exception as exc:
            raise _error(exc) from None

    @router.delete("/{key}")
    def clear(key: str, user=Depends(_actor), ctx=Depends(get_ctx)):
        if not user.is_admin:
            raise HTTPException(403, "临时试查仅供管理员使用。")
        try:
            ctx.subtitles.review.erase(user.user_id, key)
            return {"ok": True}
        except Exception as exc:
            raise _error(exc) from None

    return router
