"""Creator Hub (网黄/创作者档案与自动认领) & Local Perceptual Video Dedup API router."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from server.api.v1.router import (
    AuthPrincipal,
    get_ctx,
    require_admin,
    require_admin_or_curate,
    require_user,
)
from server.context import AppContext
from server.rbac import assert_item_allowed, resolve_allowed_library_keys


def require_shared_profile_write(principal: AuthPrincipal = Depends(require_admin_or_curate)) -> AuthPrincipal:
    """Aliases can join credits from every library, including through a scoped API client."""
    if not principal.is_admin and (not principal.can_edit_meta or principal.allowed_library_ids is not None):
        raise HTTPException(status_code=403, detail="演员资料会影响整个片库，请由有全库编辑权限的账号核对。")
    return principal


class BatchClaim(BaseModel):
    package: str = Field(pattern="^[a-f0-9]{64}$")
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    creator_id: int = Field(default=0, ge=0)
    name: str = Field(min_length=1, max_length=80)
    remember: bool = False
    ids: list[int] = Field(min_length=1, max_length=1000)


class CreatorUpsertPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    creator_kind: str = Field(default="cn_selfie")
    aliases: list[str] = Field(default_factory=list)
    social_handle: str = ""
    platform: str = ""
    bio: str = ""
    auto_match_enabled: bool = True
    retroactive_claim: bool = True


class DismissSuggestionPayload(BaseModel):
    token: str = Field(min_length=1, max_length=80)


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


class CreatorPatchPayload(BaseModel):
    name: str | None = None
    aliases: list[str] | None = None
    social_handle: str | None = None
    platform: str | None = None
    bio: str | None = None
    avatar_path: str | None = None
    creator_kind: str | None = None
    tags: list[str] | None = None
    auto_match_enabled: bool | None = None
    retroactive_claim: bool = True


class CreatorMergePayload(BaseModel):
    merge_ids: list[int] = Field(..., min_length=1)


class AutoBootstrapPayload(BaseModel):
    run_external_enrich: bool = True
    run_llm_normalize: bool = True
    run_yunet_avatars: bool = True
    max_enrich_items: int = Field(default=30, ge=1, le=100)


class ReparseNonJavPayload(BaseModel):
    library_key: str = ""


class ReorganizeCnPayload(BaseModel):
    dry_run: bool = False
    use_llm: bool = True
    backfill_visuals: bool = True
    visual_limit: int = Field(default=160, ge=0, le=1000)


class ClaimFolderPayload(BaseModel):
    library_key: str = ""
    folder: str = ""
    creator_id: int | None = None
    creator_name: str = ""
    content_type: str = "cn_selfie"
    remember: bool = True


class MetadataProvidersPatchPayload(BaseModel):
    stashdb_enabled: bool | None = None
    stashdb_url: str | None = None
    stashdb_api_key: str | None = None
    fansdb_enabled: bool | None = None
    fansdb_url: str | None = None
    fansdb_api_key: str | None = None
    custom_stashbox_url: str | None = None
    custom_stashbox_api_key: str | None = None
    tpdb_enabled: bool | None = None
    tpdb_url: str | None = None
    tpdb_api_key: str | None = None
    bangumi_enabled: bool | None = None
    bangumi_token: str | None = None
    dlsite_enabled: bool | None = None
    gfriends_enabled: bool | None = None
    auto_bootstrap_creators: bool | None = None
    auto_yunet_avatar: bool | None = None


class MetadataProvidersTestPayload(BaseModel):
    provider: str = Field(default="all", pattern="^(all|stashdb|fansdb|custom_stashbox|tpdb|bangumi|dlsite|gfriends)$")
    stashdb_url: str | None = None
    stashdb_api_key: str | None = None
    fansdb_url: str | None = None
    fansdb_api_key: str | None = None
    custom_stashbox_url: str | None = None
    custom_stashbox_api_key: str | None = None
    tpdb_url: str | None = None
    tpdb_api_key: str | None = None
    bangumi_token: str | None = None


class CreatorPackImportPayload(BaseModel):
    pack_id: str = ""
    name: str = Field(..., min_length=1, max_length=80)
    pack_format: str = Field(default="auto", pattern="^(auto|avera_v1|stash_json|gfriends|csv|plain_lines)$")
    source_url: str = ""
    raw_text: str = ""
    retroactive_claim: bool = True


def build_creators_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1-creators-dedup"])

    from server.domains import creator_batches as batches

    @router.get("/creator-maintenance")
    def maintenance(user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        with ctx.db.catalog_db() as conn:
            result = batches.overview(conn, user.user_id)
        result["rules"].extend(batches.prior_rules(ctx.db))
        result["covers"] = ctx.cloud_cover_drip.report()
        return result

    @router.get("/creator-maintenance/packages/{key}")
    def package(key: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        try:
            with ctx.db.catalog_db() as conn:
                return batches.preview(conn, key)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def change(ctx, action):
        try:
            with ctx.db.catalog_db() as conn:
                result = action(conn)
            ctx.creators._invalidate_cache()
            return result
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/creator-maintenance/claim")
    def batch_claim(body: BatchClaim, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.domains.creators import load_folder_rules
        legacy = load_folder_rules(ctx.db)
        return change(ctx, lambda conn: batches.assign(conn, user.user_id, body, legacy))

    @router.post("/creator-maintenance/undo/{bid}")
    def undo_claim(bid: int, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return change(ctx, lambda conn: batches.undo(conn, user.user_id, bid))

    @router.delete("/creator-maintenance/rules/{key}")
    def forget_rule(key: str, user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        if key.startswith("legacy-"):
            try:
                return batches.forget_prior(ctx.db, key)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        with ctx.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            removed = conn.execute("DELETE FROM creator_exact_rules WHERE rule_id=?", (key,)).rowcount
            if not removed:
                raise HTTPException(409, "目录规则已变化，请刷新后再核对。")
            conn.execute("UPDATE creator_claim_batches SET rule_id='' WHERE rule_id=?", (key,))
            return {"removed": removed}

    @router.post("/creator-maintenance/covers/{mode}")
    def cover_control(mode: Literal["pause", "resume"], user: AuthPrincipal = Depends(require_admin),
                      ctx: AppContext = Depends(get_ctx)):
        return ctx.cloud_cover_drip.pause(mode == "pause")

    # --- Creator Hub (网黄 / 创作者) ---

    @router.get("/creators")
    def list_creators(
        creator_kind: str = Query(default="creators", description="creators | all | cn_selfie | cn_studio | twitter_creator | jav_actor | ..."),
        content_type: str = Query(default=""),
        owned_only: bool = Query(default=False),
        q: str = Query(default=""),
        sort: str = Query(default="count_desc"),
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creators.list_creators(
            user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            creator_kind=creator_kind,
            content_type=content_type,
            owned_only=owned_only,
            q=q,
            sort=sort,
            limit=limit,
            offset=offset,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    @router.post("/creators")
    def upsert_creator(
        payload: CreatorUpsertPayload,
        principal: AuthPrincipal = Depends(require_shared_profile_write),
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
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.creators.suggest_unclaimed_creators(
            min_count=min_count, limit=limit, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @router.post("/creators/dismiss-suggestion")
    def dismiss_suggestion(
        payload: DismissSuggestionPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.creators.dismiss_suggestion(payload.token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/creators/{creator_id}/works/{item_id}")
    def unlink_work(
        creator_id: int, item_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            result = ctx.creators.unlink_item(creator_id, item_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctx.query_builder.invalidate_catalog()
        return result

    @router.post("/creators/claim-suggestion")
    def claim_creator_suggestion(
        payload: ClaimSuggestionPayload,
        principal: AuthPrincipal = Depends(require_shared_profile_write),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        for item_id in payload.item_ids:
            assert_item_allowed(ctx, principal, item_id=item_id)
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

    @router.get("/creators/unassigned")
    def list_unassigned_creators_items(
        content_type: str = Query(default="cn_selfie"),
        q: str = Query(default=""),
        limit: int = Query(default=80, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creators.list_unassigned_items(
            show_folder=principal.role == "admin",
            content_type=content_type,
            q=q,
            limit=limit,
            offset=offset,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    @router.get("/creators/unassigned-folders")
    def list_unassigned_creator_folders(
        content_type: str = Query(default="cn_selfie"),
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creators.list_unassigned_folders(
            content_type=content_type,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.post("/creators/claim-folder")
    def claim_creator_folder(
        payload: ClaimFolderPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, principal)
        if allowed is not None and str(payload.library_key or "") not in allowed:
            raise HTTPException(status_code=403, detail="当前账号未被授权访问该媒体库。")
        try:
            return ctx.creators.claim_folder_to_creator(
                payload.library_key,
                payload.folder,
                creator_id=payload.creator_id,
                creator_name=payload.creator_name,
                content_type=payload.content_type,
                remember=payload.remember,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/creators/studios")
    def list_category_studios(
        content_type: str = Query(default="western"),
        q: str = Query(default=""),
        limit: int = Query(default=120, ge=1, le=300),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creators.list_studios(
            content_type=content_type,
            q=q,
            limit=limit,
            offset=offset,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    @router.post("/creators/{creator_id}/claim-item")
    def claim_item_to_creator_api(
        creator_id: int,
        payload: dict[str, Any],
        _admin: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        item_id = int(payload.get("item_id") or 0)
        if item_id <= 0:
            raise HTTPException(status_code=400, detail="缺少有效 item_id")
        assert_item_allowed(ctx, _admin, item_id=item_id)
        try:
            return ctx.creators.claim_item_to_creator(creator_id, item_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/creators/{creator_id:int}")
    def get_creator_detail(
        creator_id: int,
        order: Literal["default", "latest_source", "release"] = Query(default="default"),
        owned_only: bool = Query(default=False),
        limit: int = Query(default=120, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.creators.get_creator_detail(
                creator_id, order=order, owned_only=owned_only, show_folder=principal.role == "admin", user_id=principal.user_id,
                limit=limit, offset=offset,
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.patch("/creators/{creator_id}")
    def patch_creator_with_lock(
        creator_id: int,
        payload: CreatorPatchPayload,
        principal: AuthPrincipal = Depends(require_shared_profile_write),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Inline user override: updates creator fields AND permanently locks them against auto-overwrite."""
        try:
            res = ctx.creators.update_creator_with_lock(
                creator_id,
                name=payload.name,
                aliases=payload.aliases,
                social_handle=payload.social_handle,
                platform=payload.platform,
                bio=payload.bio,
                avatar_path=payload.avatar_path,
                creator_kind=payload.creator_kind,
                tags=payload.tags,
                auto_match_enabled=payload.auto_match_enabled,
                retroactive_claim=payload.retroactive_claim,
            )
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/creators/{creator_id}/merge")
    def merge_creators_api(
        creator_id: int,
        payload: CreatorMergePayload,
        principal: AuthPrincipal = Depends(require_shared_profile_write),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.creators.merge_creators(creator_id, payload.merge_ids)
            try:
                ctx.smart_groups.recompute_all(user_id=principal.user_id)
            except Exception:
                pass
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/creators/{creator_id}/dismiss")
    def dismiss_creator_api(
        creator_id: int,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Delete a bogus auto-extracted creator card and permanently block it in `creator_blocklist`."""
        try:
            return ctx.creators.dismiss_creator_and_block(creator_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/creators/{creator_id}/enrich")
    def enrich_single_creator_api(
        creator_id: int,
        _principal: AuthPrincipal = Depends(require_shared_profile_write),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.creator_enrichment.enrich_creator(creator_id)
            if not res.get("matched"):
                av = ctx.creator_enrichment.auto_extract_creator_avatar(creator_id)
                res["avatar_fallback"] = av
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/creators/{creator_id}/crop-avatar")
    def crop_actor_or_creator_avatar_api(
        creator_id: int,
        image_path: str = Query(default=""),
        _principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Smart-crop a 1:1 400x400 WebP face avatar using built-in YuNet from a full/half-body portrait or cover."""
        try:
            return ctx.creator_enrichment.crop_actor_portrait_avatar(creator_id, image_path=image_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/creators/reparse-non-jav")
    def reparse_non_jav_api(
        payload: ReparseNonJavPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creator_enrichment.reparse_non_jav_catalog((payload or ReparseNonJavPayload()).library_key)

    @router.post("/creators/auto-bootstrap")
    def auto_bootstrap_creators_api(
        payload: AutoBootstrapPayload | None = None,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Zero-Touch Auto-Bootstrap: enrich non-JAV items + auto-create creators + optional LLM alias merge + YuNet avatars."""
        body = payload or AutoBootstrapPayload()
        res = ctx.creator_enrichment.auto_bootstrap_creators(
            run_external_enrich=body.run_external_enrich,
            run_llm_normalize=body.run_llm_normalize,
            run_yunet_avatars=body.run_yunet_avatars,
            max_enrich_items=body.max_enrich_items,
        )
        try:
            ctx.smart_groups.recompute_all(user_id=principal.user_id)
        except Exception:
            pass
        return res

    @router.post("/creators/reorganize-cn")
    def reorganize_cn_influencers_api(
        payload: ReorganizeCnPayload | None = None,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Two-track CN/Influencer cleanup, long-sentence extraction, variant merge, and local visual backfill."""
        body = payload or ReorganizeCnPayload()
        res = ctx.cn_influencer.reorganize_cn_influencers(
            dry_run=body.dry_run,
            use_llm=body.use_llm,
            backfill_visuals=body.backfill_visuals,
            visual_limit=body.visual_limit,
        )
        try:
            ctx.smart_groups.recompute_all(user_id=principal.user_id)
        except Exception:
            pass
        return res

    @router.get("/creators/cn-feed")
    def list_cn_feed_api(
        scope: str = Query(default="all", pattern="^(all|unassigned|assigned)$"),
        length: str = Query(default="all", pattern="^(all|long|short)$"),
        sort: str = Query(default="latest", pattern="^(latest|duration_desc|random)$"),
        q: str = Query(default=""),
        limit: int = Query(default=48, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Dedicated visual video feed for the 国产/网黄「刷片」tab."""
        return ctx.cn_influencer.list_cn_feed(
            user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            scope=scope,
            length=length,
            sort=sort,
            q=q,
            limit=limit,
            offset=offset,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    # --- Open Non-JAV Metadata Providers Config & Community Creator Packs ---

    @router.get("/metadata/providers")
    def get_metadata_providers_config(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "config": ctx.metadata_providers_cfg.get_public_config()}

    @router.put("/metadata/providers")
    def update_metadata_providers_config(
        payload: MetadataProvidersPatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        patch = {k: v for k, v in payload.model_dump().items() if v is not None}
        cfg = ctx.metadata_providers_cfg.update_config(patch)
        ctx.creator_enrichment.clear_sweep_cooldowns()
        if any(patch.get(k) for k in ("stashdb_api_key", "fansdb_api_key", "tpdb_api_key", "custom_stashbox_api_key")):
            ctx.creator_enrichment.start_background_enrich_sweep(limit=40)
        return {"ok": True, "config": cfg}

    @router.post("/metadata/providers/test")
    def test_metadata_providers_api(
        payload: MetadataProvidersTestPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Test live connectivity & API key validity for one or all open metadata providers."""
        body = payload or MetadataProvidersTestPayload()
        ov = {k: v for k, v in body.model_dump().items() if k != "provider" and v is not None}
        res = ctx.creator_enrichment.test_provider(provider=body.provider, overrides=ov)
        if any(r.get("ok") and r.get("provider") in ("stashdb", "fansdb", "tpdb", "custom_stashbox") for r in (res.get("results") or [])):
            ctx.creator_enrichment.start_background_enrich_sweep(limit=40)
        return res

    @router.post("/metadata/gfriends/refresh")
    def refresh_builtin_gfriends_api(
        force: bool = Query(default=True),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Refresh the built-in zero-click gfriends avatar index on demand."""
        return ctx.creator_packs.ensure_gfriends_synced(force=force)

    @router.get("/metadata/creator-packs/template")
    def download_creator_pack_template(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> PlainTextResponse:
        """Download a ready-to-edit UTF-8 CSV sample template for sharing creator aliases."""
        return PlainTextResponse(
            content=ctx.creator_packs.sample_template_csv(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="avera-creator-aliases-template.csv"'},
        )

    @router.get("/metadata/creator-packs/export")
    def export_creator_aliases_csv(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> PlainTextResponse:
        """Export current user's creators and aliases as a shareable UTF-8 CSV."""
        return PlainTextResponse(
            content=ctx.creator_packs.export_creators_csv(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="avera-my-creator-aliases.csv"'},
        )

    @router.get("/metadata/creator-packs")
    def list_creator_packs(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.creator_packs.list_packs()
        return {"ok": True, "items": items, "total": len(items)}

    @router.post("/metadata/creator-packs")
    def import_or_subscribe_creator_pack(
        payload: CreatorPackImportPayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            if payload.raw_text.strip():
                res = ctx.creator_packs.import_pack_data(
                    pack_id=payload.pack_id or payload.name,
                    name=payload.name,
                    raw_text=payload.raw_text,
                    pack_format=payload.pack_format,
                    source_url=payload.source_url,
                    retroactive_claim=payload.retroactive_claim,
                )
            elif payload.source_url.strip():
                # Register then sync immediately
                pid = (payload.pack_id or payload.name).strip()
                res = ctx.creator_packs.import_pack_data(
                    pack_id=pid,
                    name=payload.name,
                    raw_text="[]" if payload.pack_format != "csv" else "name,aliases\n",
                    pack_format=payload.pack_format,
                    source_url=payload.source_url.strip(),
                    retroactive_claim=False,
                )
                res = ctx.creator_packs.sync_remote_pack(res["pack_id"])
            else:
                raise ValueError("请提供词典 JSON/CSV 文本或远程订阅链接。")
            try:
                ctx.smart_groups.recompute_all(user_id=principal.user_id)
            except Exception:
                pass
            return res
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/metadata/creator-packs/{pack_id}/sync")
    def sync_creator_pack_api(
        pack_id: str,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.creator_packs.sync_remote_pack(pack_id)
            try:
                ctx.smart_groups.recompute_all(user_id=principal.user_id)
            except Exception:
                pass
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/metadata/creator-packs/{pack_id}")
    def delete_creator_pack_api(
        pack_id: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.creator_packs.delete_pack(pack_id)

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
        _user: AuthPrincipal = Depends(require_admin),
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
