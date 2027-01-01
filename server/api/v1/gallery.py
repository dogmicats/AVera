"""Authenticated still discovery. Nothing in a URL grants access to an image."""
from __future__ import annotations

from typing import Annotated, Literal
from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from server.ai.gallery import explorer, library, personal, tagger
from server.api.v1.personal_updates import _private_view
from server.api.v1.router import get_ctx
from server.auth import AuthPrincipal
from server.context import AppContext
from server.media.image_proxy import media_type_for_path

Concept = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
Picture = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
AnyOf = Annotated[list[Concept], Field(min_length=1, max_length=32)]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[AnyOf] = Field(default_factory=list, max_length=32)
    exclude: list[Concept] = Field(default_factory=list, max_length=64)
    refs: list[Picture] = Field(default_factory=list, max_length=5)
    text: str = Field(default="", max_length=160)
    actor: str = Field(default="", max_length=80)
    exclude_actor: str = Field(default="", max_length=80)


class Browse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["featured", "mine", "scene", "outfit", "look", "state", "action", "angle"] = "featured"
    query: Selection = Field(default_factory=Selection)
    seed: int = Field(default=0, ge=0, le=999999)
    focus: Picture | None = None
    offset: int = Field(default=0, ge=0, le=10000000)
    limit: int = Field(default=36, ge=1, le=1500)
    incognito: StrictBool = False


class ActorBrowse(Browse):
    sort: Literal["works", "favorite", "fresh"] = "works"


class MaintenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["status", "start", "pause", "resume", "cancel", "undo"]
    allow_new: StrictBool = False
    incognito: StrictBool = False


class FirstPicturesRequest(BaseModel):
    # A separate, explicit action. Its work and byte limits are server-owned.
    model_config = ConfigDict(extra="forbid")


class TagExistingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=1000, ge=1, le=5000)
    force: StrictBool = False
    review: StrictBool = False


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["visit", "save", "label", "rename", "delete", "pin", "hide", "reduce", "mark",
                "positive", "negative", "undo", "reset", "like", "personalized", "paused", "recent",
                "clear_preferences", "clear_recent"]
    term: Concept | None = None
    photo: Picture | None = None
    card: str | None = Field(default=None, pattern=r"^(pick|my)-[a-f0-9]{24}$")
    name: str | None = Field(default=None, max_length=100)
    query: Selection | None = None
    subject: int = Field(default=1, ge=0, le=12, strict=True)
    event: str | None = Field(default=None, max_length=180)
    value: StrictBool | None = None
    incognito: StrictBool = False


def _owner(user: AuthPrincipal = Depends(_private_view)):
    library._allowed(user)
    return user


def build_gallery_router():
    router = APIRouter(prefix="/api/v1/gallery", tags=["gallery"])

    # Keep queued full-album work off the shared FastAPI worker budget.
    gallery_workers = CapacityLimiter(2)

    @router.get("/status")
    def status(user: AuthPrincipal = Depends(_owner)):
        return {"available": True}

    def load(body, user, ctx):
        gallery = explorer.Gallery(ctx, user, incognito=body.incognito)
        if isinstance(body, ActorBrowse):
            return gallery.actors(body)
        result = gallery.browse(body)
        if user.role == "admin" and not body.incognito:
            result["can_review"] = True
        return result

    @router.post("/browse")
    async def browse(body: Browse, user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        return await to_thread.run_sync(load, body, user, ctx, limiter=gallery_workers)

    @router.post("/actors")
    async def actors(body: ActorBrowse, user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        return await to_thread.run_sync(load, body, user, ctx, limiter=gallery_workers)

    @router.post("/manage")
    def manage(body: Action, user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        needs_pictures = body.photo or (body.query and body.query.refs)
        photos = library.visible(ctx, user) if needs_pictures else {}
        result = personal.manage(ctx, user, body, photos)
        # Preferences are re-read per request. Corrections and marks already
        # participate in the derived index key. Only removing a like can evict
        # a picture visible solely via the favourites overlay.
        if body.op == "like" and body.value is False:
            library.invalidate_cache(ctx)
        return result

    @router.post("/maintenance")
    def maintain(body: MaintenanceRequest, user: AuthPrincipal = Depends(_owner),
                 ctx: AppContext = Depends(get_ctx)):
        if body.incognito or (body.allow_new and body.op != "start"):
            raise HTTPException(403, "请在普通浏览中确认补齐范围。")
        result = ctx.gallery_maintenance.action(user, body.op, body.allow_new)
        if body.op != "status":
            library.invalidate_cache(ctx)
        return result

    @router.post("/first-pictures")
    def first_pictures(body: FirstPicturesRequest, user: AuthPrincipal = Depends(_owner),
                       ctx: AppContext = Depends(get_ctx)):
        if user.role != "admin":
            raise HTTPException(403, "只有管理员可以执行此操作。")
        from server.ai.gallery import supplement
        result = supplement.first_pictures(ctx, user)
        library.invalidate_cache(ctx)
        return result

    @router.post("/tag-existing")
    def tag_existing(body: TagExistingRequest | None = None, user: AuthPrincipal = Depends(_owner),
                     ctx: AppContext = Depends(get_ctx)):
        if user.role != "admin":
            raise HTTPException(403, "只有管理员可以执行此操作。")
        limit = body.limit if body is not None else 1000
        force = body.force if body is not None else False
        if body is not None and body.review:
            if force:
                raise HTTPException(400, "补充主题不能与强制重算一起使用。")
            result = tagger.review_existing(ctx, user, limit)
        else:
            result = tagger.tag_existing_stills(ctx, limit=limit, force=force)
        library.invalidate_cache(ctx)
        return result

    @router.get("/images/{iid}/{pid}")
    def image(iid: Annotated[int, Path(gt=0, le=2**53-1)], pid: Picture, request: Request, v: int = Query(0),
              w: int = Query(default=0, ge=0, le=1920), user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        if v != library.ART_VERSION:
            raise HTTPException(404, "请刷新后重新查看。")
        p = library.allowed_picture(ctx, user, iid, pid)
        etag = f'"{p.stamp[2]:x}-{p.stamp[3]:x}-w{w}"'
        headers = {"Cache-Control": "private, no-cache" if w else "private, no-store", "X-Content-Type-Options": "nosniff", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        try:
            if 0 < w <= 1280:
                import io, os, tempfile
                from PIL import Image
                thumb = ctx.settings.assets_dir / "thumbs" / f"gallery_w{w}" / pid[:2] / f"{pid}_{p.stamp[2]:x}_{p.stamp[3]:x}.webp"
                if thumb.is_file():
                    payload = thumb.read_bytes()
                else:
                    raw = p.read()
                    with Image.open(io.BytesIO(raw)) as image:
                        if image.width > w:
                            image.thumbnail((w, image.height))
                        output = io.BytesIO()
                        image.save(output, format="WEBP", quality=80)
                    payload = output.getvalue()
                    thumb.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(dir=thumb.parent, delete=False) as tmp:
                        name = tmp.name
                        tmp.write(payload)
                    try:
                        os.replace(name, thumb)
                    finally:
                        if os.path.exists(name):
                            os.unlink(name)
                return Response(payload, media_type="image/webp", headers=headers)
            payload = p.read()
        except OSError as exc:
            raise HTTPException(404, "图片已变化，请刷新后重新查看。") from exc
        return Response(payload, media_type=media_type_for_path(p.path),
                        headers=headers)

    return router
