"""Authenticated still discovery. Nothing in a URL grants access to an image."""
from __future__ import annotations

from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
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
    focus: Picture | None = None
    offset: int = Field(default=0, ge=0, le=10000000)
    limit: int = Field(default=36, ge=1, le=1500)
    incognito: StrictBool = False


class TagExistingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=1000, ge=1, le=5000)
    force: StrictBool = False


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

    @router.get("/status")
    def status(user: AuthPrincipal = Depends(_owner)):
        return {"available": True}

    @router.post("/browse")
    def browse(body: Browse, user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        return explorer.Gallery(ctx, user, incognito=body.incognito).browse(body)

    @router.post("/manage")
    def manage(body: Action, user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        needs_pictures = body.photo or (body.query and body.query.refs)
        photos = library.visible(ctx, user) if needs_pictures else {}
        return personal.manage(ctx, user, body, photos)

    @router.post("/tag-existing")
    def tag_existing(body: TagExistingRequest | None = None, user: AuthPrincipal = Depends(_owner),
                     ctx: AppContext = Depends(get_ctx)):
        if user.role != "admin":
            raise HTTPException(403, "只有管理员可以执行此操作。")
        limit = body.limit if body is not None else 1000
        force = body.force if body is not None else False
        return tagger.tag_existing_stills(ctx, limit=limit, force=force)

    @router.get("/images/{iid}/{pid}")
    def image(iid: Annotated[int, Path(gt=0, le=2**53-1)], pid: Picture, v: int = Query(0),
              user: AuthPrincipal = Depends(_owner), ctx: AppContext = Depends(get_ctx)):
        if v != library.ART_VERSION:
            raise HTTPException(404, "请刷新后重新查看。")
        p = library.allowed_picture(ctx, user, iid, pid)
        try:
            payload = p.read()
        except OSError as exc:
            raise HTTPException(404, "图片已变化，请刷新后重新查看。") from exc
        return Response(payload, media_type=media_type_for_path(p.path),
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    return router
