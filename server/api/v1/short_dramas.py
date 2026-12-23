"""Explicitly sourced short dramas. Only the current account can see or retain its selections."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool

from server.api.v1.personal_updates import Id, _private_view
from server.api.v1.router import get_ctx
from server.auth import AuthPrincipal
from server.context import AppContext
from server.ingest import short_dramas as dramas
from server.ingest.drama_library import enrich
from server.domains import drama_watching


class SourceInput(BaseModel):
    name: str = Field(default="", max_length=100)
    content: str = Field(min_length=1, max_length=dramas.BODY_LIMIT)


class FollowInput(BaseModel):
    key: str = Field(pattern=r"^[a-f0-9]{24}$")
    enabled: StrictBool


class Selection(BaseModel):
    id: Id


class FeedAction(Selection):
    action: Literal["retry", "preview", "replace", "undo"]
    address: str = Field(default="", max_length=1800)
    receipt: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")


class CatalogKey(BaseModel):
    key: str = Field(pattern=r"^[a-f0-9]{24}$")


class InspectInput(CatalogKey):
    refresh: StrictBool = False


class RenameInput(CatalogKey):
    new_title: str = Field(min_length=1, max_length=80)


class BoardInput(BaseModel):
    covers_only: bool = False
    cover_key: str = Field(default="", pattern=r"^(?:[0-9a-f]{24})?$")
    source: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")


class SeenInput(CatalogKey):
    revision: Id


class LibrarySeenInput(CatalogKey):
    revision: str = Field(pattern=r"^[a-f0-9]{24}$")


class ToggleInput(BaseModel):
    enabled: StrictBool


class DramaSniffInput(BaseModel):
    public_sources: list[str] | None = Field(default=None, max_length=5)
    title: str = Field(min_length=1, max_length=120)
    series_key: str = Field(default="", pattern=r"^(?:[a-f0-9]{24})?$")
    limit: int = Field(default=16, ge=1, le=50)


class LocalDramaSniffInput(BaseModel):
    key: str = Field(pattern=r"^[a-f0-9]{24}$")
    title: str = Field(default="", max_length=120)
    public_sources: list[str] | None = Field(default=None, max_length=5)
    limit: int = Field(default=20, ge=1, le=50)


def build_short_drama_router():
    router = APIRouter(prefix="/api/v1/short-dramas", tags=["short-dramas"])

    def update(ctx, user, fn, *args):
        try:
            message = fn(ctx, user, *args)
        except PermissionError as exc:
            raise HTTPException(403, "只有管理员可拉取外部榜单。你可以直接粘贴剧名和链接。") from exc
        except dramas.DramaError as exc:
            raise HTTPException(409, str(exc)) from exc
        return enrich(ctx, user, dramas.read(ctx, user, message))

    @router.get("/library")
    def owned_series(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return drama_watching.library(ctx, user)

    @router.get("/hub")
    def hub(filter: Literal["all", "serial", "complete", "following", "owned"] = "all",
            sort: Literal["hot", "recent", "random"] = "hot", q: str = "",
            ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return drama_watching.hub(ctx, user, filter=filter, sort=sort, q=q)

    @router.post("/library/rename")
    def rename(body: RenameInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return drama_watching.rename_series(ctx, user, body.key, body.new_title)

    @router.post("/library/follow")
    def follow_local(body: FollowInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return drama_watching.library(ctx, user, target=body.key, enabled=body.enabled)

    @router.post("/library/seen")
    def acknowledge_local(body: LibrarySeenInput, ctx: AppContext = Depends(get_ctx),
                          user: AuthPrincipal = Depends(_private_view)):
        return drama_watching.library(ctx, user, target=body.key, revision=body.revision)

    @router.post("/library/sniff")
    def sniff_local_drama(
        body: LocalDramaSniffInput,
        ctx: AppContext = Depends(get_ctx),
        user: AuthPrincipal = Depends(_private_view),
    ):
        return drama_watching.sniff_local(
            ctx,
            user,
            body.key,
            title=body.title,
            public_sources=body.public_sources,
            limit=body.limit,
        )

    @router.get("")
    def browse(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return enrich(ctx, user, dramas.read(ctx, user))

    @router.post("/import")
    def add(body: SourceInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return update(ctx, user, dramas.add, body.name, body.content)

    @router.post("/sniff")
    def sniff(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return update(ctx, user, dramas.sniff)

    @router.post("/feed")
    def repair(body: FeedAction, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        try:
            return enrich(ctx, user, ctx.feed_repair.run(ctx, user, **body.model_dump()))
        except PermissionError as exc:
            raise HTTPException(403, "只有管理员可以重查或更换榜单地址。") from exc
        except dramas.DramaError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/remove")
    def remove(body: Selection, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return update(ctx, user, dramas.remove, body.id)

    @router.post("/follow")
    def follow(body: FollowInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return update(ctx, user, dramas.follow, body.key, body.enabled)

    @router.post("/keep")
    def keep(body: Selection, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return update(ctx, user, dramas.keep, body.id)

    def public_action(ctx, user, action, **kwargs):
        try:
            message = action(user, **kwargs)
        except PermissionError as exc:
            raise HTTPException(403, "只有管理员能管理站外查新。") from exc
        except dramas.DramaError as exc:
            raise HTTPException(409, str(exc)) from exc
        return enrich(ctx, user, ctx.drama_tracker.read(user, message=message))

    @router.get("/catalog")
    def catalog(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return enrich(ctx, user, ctx.drama_tracker.read(user))

    @router.post("/catalog/visit")
    def visit(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.visit)

    @router.post("/catalog/more")
    def older(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.more)

    @router.post("/catalog/refresh")
    def refresh(ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.visit, refresh=True)

    @router.post("/catalog/retry")
    def retry(body: BoardInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.retry, source=body.source,
                             covers_only=body.covers_only, cover_key=body.cover_key)

    @router.post("/catalog/repair")
    def repair(body: CatalogKey, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.select, key=body.key, repair=True)

    @router.post("/catalog/setting")
    def toggle(body: ToggleInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.visit, enabled=body.enabled)

    @router.post("/catalog/sniff")
    def sniff_drama_resources(
        body: DramaSniffInput,
        ctx: AppContext = Depends(get_ctx),
        user: AuthPrincipal = Depends(_private_view),
    ):
        title = body.title.strip()
        if not title:
            raise HTTPException(422, "请提供短剧名称")
        result = ctx.sniffer.sniff_creator_resources(
            title,
            kind="short_drama",
            limit=body.limit,
            plugin_manager=ctx.plugins,
            allow_public_fallback=True, user_id=user.user_id, public_sources=body.public_sources,
        )
        # The offer service annotates rows in place. Never share a ticket with
        # another request if a discovery provider reuses a cached result.
        if "items" in result:
            result = {**result, "items": [dict(item) for item in result["items"]]}
            for item in result["items"]:
                item.pop("download_ticket", None)
        if user.role == "admin" or user.can_download is not False:
            result = ctx.downloads.links.offer_discovery(user.user_id, result)
        if body.series_key:
            return drama_watching.annotate_local_sniff(ctx, user, body.series_key, result)
        return result

    @router.post("/catalog/episodes")
    def inspect(body: InspectInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.select, key=body.key, refresh=body.refresh)

    @router.post("/catalog/follow")
    def track(body: FollowInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.select, key=body.key, following=body.enabled)

    @router.post("/catalog/seen")
    def seen(body: SeenInput, ctx: AppContext = Depends(get_ctx), user: AuthPrincipal = Depends(_private_view)):
        return public_action(ctx, user, ctx.drama_tracker.seen, key=body.key, revision=body.revision)

    return router
