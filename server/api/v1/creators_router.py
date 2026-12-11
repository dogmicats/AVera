"""Creator Hub (网黄/创作者档案与自动认领) & Local Perceptual Video Dedup API router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from server.api.v1.router import (
    AuthPrincipal,
    get_ctx,
    require_admin,
    require_admin_or_curate,
    require_user,
)
from server.context import AppContext


class CreatorUpsertPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    creator_kind: str = Field(default="cn_selfie")
    aliases: list[str] = Field(default_factory=list)
    social_handle: str = ""
    platform: str = ""
    bio: str = ""
    auto_match_enabled: bool = True
    retroactive_claim: bool = True


class ClaimSuggestionPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    item_ids: list[int] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    creator_kind: str = Field(default="cn_selfie")
    social_handle: str = ""
    platform: str = ""


class DedupIndexPayload(BaseModel):
    content_types: list[str] | None = None
    creator_id: int | None = None
    limit: int = Field(default=100, ge=1, le=500)
    force: bool = False


class DedupScanPayload(BaseModel):
    content_types: list[str] | None = None
    creator_id: int | None = None


class DedupResolvePayload(BaseModel):
    action: str = Field(..., pattern="^(merge_fold|dismiss)$")
    keep_side: str = Field(default="", pattern="^(|a|b)$")
    recycle_loser: bool = False
    confirmed: bool = False


def build_creators_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1-creators-dedup"])

    # --- Creator Hub (网黄 / 创作者) ---

    @router.get("/creators")
    def list_creators(
        creator_kind: str = Query(default="creators", description="creators | all | cn_selfie | cn_studio | twitter_creator | jav_actor | ..."),
        content_type: str = Query(default=""),
        q: str = Query(default=""),
        sort: str = Query(default="count"),
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creators.list_creators(
            creator_kind=creator_kind,
            content_type=content_type,
            q=q,
            sort=sort,
            limit=limit,
            offset=offset,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    @router.post("/creators")
    def upsert_creator(
        payload: CreatorUpsertPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.creators.create_or_update_creator(
                name=payload.name,
                creator_kind=payload.creator_kind,
                aliases=payload.aliases,
                social_handle=payload.social_handle,
                platform=payload.platform,
                bio=payload.bio,
                auto_match_enabled=payload.auto_match_enabled,
                retroactive_claim=payload.retroactive_claim,
            )
            if res.get("claimed_count"):
                try:
                    ctx.smart_groups.recompute_all(user_id=principal.user_id)
                except Exception:
                    pass
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/creators/suggestions")
    def suggest_creators(
        min_count: int = Query(default=2, ge=2, le=20),
        limit: int = Query(default=20, ge=1, le=60),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.creators.suggest_unclaimed_creators(min_count=min_count, limit=limit)
        return {"ok": True, "items": items, "total": len(items)}

    @router.post("/creators/claim-suggestion")
    def claim_creator_suggestion(
        payload: ClaimSuggestionPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.creators.create_or_update_creator(
                name=payload.name,
                creator_kind=payload.creator_kind,
                aliases=payload.aliases,
                social_handle=payload.social_handle,
                platform=payload.platform,
                auto_match_enabled=True,
                retroactive_claim=True,
                explicit_item_ids=payload.item_ids,
            )
            try:
                ctx.smart_groups.recompute_all(user_id=principal.user_id)
            except Exception:
                pass
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/creators/{creator_id}")
    def get_creator_detail(
        creator_id: int,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.creators.get_creator_detail(
                creator_id,
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Local Perceptual Video Dedup (抗重编码 / 广告片头 / 单集撞合集) ---

    @router.post("/dedup/index")
    def dedup_index_local(
        payload: DedupIndexPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = payload or DedupIndexPayload()
        return ctx.perceptual_dedup.index_local_fingerprints(
            content_types=body.content_types,
            creator_id=body.creator_id,
            limit=body.limit,
            force=body.force,
        )

    @router.post("/dedup/scan")
    def dedup_scan_candidates(
        payload: DedupScanPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = payload or DedupScanPayload()
        return ctx.perceptual_dedup.scan_duplicates(
            content_types=body.content_types,
            creator_id=body.creator_id,
        )

    @router.get("/dedup/candidates")
    def dedup_list_candidates(
        status: str = Query(default="open"),
        limit: int = Query(default=50, ge=1, le=200),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.perceptual_dedup.list_candidates(status=status, limit=limit)
        return {"ok": True, "items": items, "total": len(items)}

    @router.post("/dedup/candidates/{cand_id}/resolve")
    def dedup_resolve_candidate(
        cand_id: int,
        payload: DedupResolvePayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.perceptual_dedup.resolve_candidate(
                cand_id,
                action=payload.action,
                keep_side=payload.keep_side,
                recycle_loser=payload.recycle_loser,
                confirmed=payload.confirmed,
            )
            if res.get("status") == "merged":
                try:
                    ctx.smart_groups.recompute_all(user_id=principal.user_id)
                except Exception:
                    pass
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
