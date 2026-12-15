"""User-authored records only. Nothing here starts a scrape, scan or recommendation."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from server.api.v1.personal_updates import Id, _private_view
from server.api.v1.router import get_ctx
from server.auth import AuthPrincipal
from server.context import AppContext
from server.domains import personal_memory, personal_tags
from server.rbac import resolve_allowed_library_keys, assert_source_allowed

ItemId = Annotated[int, Path(gt=0, le=2**53 - 1)]


class NoteBaseline(BaseModel):
    previous_body: str | None = None


class EditNote(NoteBaseline):
    body: str


class EditStars(BaseModel):
    score: int = 0
    previous_score: int | None = Field(default=None, ge=0, le=5)


class TagChange(BaseModel):
    name: str = Field(max_length=4096)
    present: bool = Field(strict=True)


class SearchMemories(BaseModel):
    q: str = Field(default="", max_length=140)
    offset: int = Field(default=0, ge=0, le=2**31 - 1)


class SaveBookmark(BaseModel):
    kind: Literal["chapter", "segment"]
    source_id: Id
    start_ms: int = Field(strict=True, ge=0, le=2**53 - 1)
    end_ms: int = Field(strict=True, gt=0, le=2**53 - 1)


class RepeatMoment(BaseModel):
    kind: Literal["pick", "annotation", "chapter", "segment"]
    id: int = Field(strict=True, ge=0, le=2**53 - 1)
    source_id: Id
    ms: int = Field(strict=True, ge=0, le=2**53 - 1)


def require_pick(ctx, user, fid, ms):
    if user.auth_mode in ("cast", "scoped_token"):
        raise HTTPException(403, "请登录自己的账号查看截帧。")
    assert_source_allowed(ctx, user, fid)
    with ctx.db.catalog_db() as conn:
        work = conn.execute("SELECT ci.canonical_key FROM catalog_sources cs JOIN catalog_items ci "
                            "ON ci.id=cs.item_id WHERE cs.id=?", (fid,)).fetchone()
    with ctx.db.user_db() as conn:
        owned = work and conn.execute(
            "SELECT 1 FROM frame_picks WHERE user_id=? AND file_id=? AND ms=? AND canonical_key=?",
            (user.user_id, fid, ms, work[0]),
        ).fetchone()
    if not owned:
        raise HTTPException(404, "这张截帧已不可用。")


def personal_picture(path, mime: str, inline: bool):
    headers = {"Cache-Control": "private, no-store"}
    if inline:
        # Desktop's authenticated JSON transport never puts credentials in an image URL.
        import base64
        from fastapi.responses import JSONResponse
        if path.stat().st_size > 12 * 1024 * 1024:
            raise HTTPException(413, "画面过大，请在浏览器中查看。")
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return JSONResponse({"url": f"data:{mime};base64,{data}"}, headers=headers)
    return FileResponse(path, media_type=mime, headers=headers)

def preview_picture(ctx, user, fid, ms, version, revision):
    assert_source_allowed(ctx, user, fid)
    path = ctx.media_exp.preview_asset(fid, ms, version, revision)
    if not path:
        raise HTTPException(404, "这张预览已过期，请重新打开影片。")
    return personal_picture(path, "image/jpeg", False)


class PreviewMoment(BaseModel):
    source_id: Id
    ms: int = Field(strict=True, ge=0, le=2**53 - 1)
    revision: str = Field(pattern=r"^[a-f0-9]{24}$")


def build_personal_memory_router():
    router = APIRouter(prefix="/api/v1/memories", tags=["Personal"])

    @router.get("")
    def recent(offset: int = Query(0, ge=0, le=2**31 - 1),
               user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        return personal_memory.browse(ctx, user.user_id, resolve_allowed_library_keys(ctx, user), "", offset)

    @router.post("/search")
    def search(body: SearchMemories, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        # A private sentence must not be part of the URL in access logs.
        return personal_memory.browse(
            ctx, user.user_id, resolve_allowed_library_keys(ctx, user), body.q.strip(), body.offset,
        )

    @router.get("/{item_id}")
    def work(item_id: ItemId, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        return {"item": personal_memory.one(ctx, user.user_id, resolve_allowed_library_keys(ctx, user), item_id)}

    @router.get("/{item_id}/tags")
    def item_labels(item_id: ItemId, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        result = personal_tags.labels(ctx, user.user_id, resolve_allowed_library_keys(ctx, user), item_id)
        if result is None:
            raise HTTPException(404, "这部作品暂不可见，请刷新片库。")
        return result

    @router.post("/{item_id}/tags")
    def change_label(item_id: ItemId, body: TagChange, user: AuthPrincipal = Depends(_private_view),
                     ctx: AppContext = Depends(get_ctx)):
        try:
            result = personal_tags.labels(
                ctx, user.user_id, resolve_allowed_library_keys(ctx, user), item_id, change=(body.name, body.present),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "这部作品暂不可见，请刷新片库。")
        return result

    @router.get("/{item_id}/chapter-target")
    def chapter_target(item_id: ItemId, user: AuthPrincipal = Depends(_private_view), ctx: AppContext = Depends(get_ctx)):
        # Imported chapter offsets are normally work-level. A missing second
        # edition does not prove that an available edit carries the same timeline.
        allowed = resolve_allowed_library_keys(ctx, user)
        with ctx.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id,library_key,is_online FROM catalog_sources WHERE item_id=? LIMIT 2", (item_id,),
            ).fetchall()
        if len(rows) == 1 and rows[0]["is_online"] and (allowed is None or rows[0]["library_key"] in allowed):
            return {"file_key": f'f{rows[0]["id"]}'}
        return {"file_key": ""}

    @router.post("/{item_id}/preview")
    def preview(item_id: ItemId, body: PreviewMoment, user: AuthPrincipal = Depends(_private_view),
                ctx: AppContext = Depends(get_ctx)):
        assert_source_allowed(ctx, user, body.source_id)
        if personal_memory.verify_edition(ctx.db, item_id, body.source_id, body.ms, "", body.revision):
            return {"ok": True}
        return {"ok": False}

    @router.post("/{item_id}/bookmarks")
    def save_range(item_id: ItemId, body: SaveBookmark, user: AuthPrincipal = Depends(_private_view),
                   ctx: AppContext = Depends(get_ctx)):
        assert_source_allowed(ctx, user, body.source_id)
        try:
            return personal_memory.save_bookmark(
                ctx, user.user_id, resolve_allowed_library_keys(ctx, user), item_id,
                sid=body.source_id, kind=body.kind, start_ms=body.start_ms, end_ms=body.end_ms,
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/{item_id}/play")
    def play(item_id: ItemId, body: RepeatMoment, user: AuthPrincipal = Depends(_private_view),
             ctx: AppContext = Depends(get_ctx)):
        return personal_memory.verified_play(
            ctx, user.user_id, resolve_allowed_library_keys(ctx, user), item_id,
            kind=body.kind, record_id=body.id, source_id=body.source_id, ms=body.ms,
        ) or {"ok": False, "reason": "找不到当时的片源或标记。请刷新记录，或在文件里查看已有版本。"}

    return router
