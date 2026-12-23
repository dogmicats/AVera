"""Smart Groups, Privacy Isolation & Multi-Type Media Classification API router."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from server.api.v1.router import (
    AuthPrincipal,
    get_ctx,
    require_admin,
    require_admin_or_curate,
    require_user,
    resolve_allowed_library_keys,
)
from server.context import AppContext
from server.media.classifier import get_all_content_type_meta, normalize_content_type


class SmartGroupCreatePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    group_key: str = ""
    icon: str = "📁"
    pinned: bool = True
    sort_order: int = 0
    visibility_mode: str = Field(default="normal", pattern="^(normal|hide_home|private)$")
    view_mode: str = Field(default="auto", pattern="^(auto|poster_2x3|landscape_16x9|shorts_9x16)$")
    default_sort: str = "recent"
    filter: dict[str, Any] = Field(default_factory=dict)
    include_keys: list[str] = Field(default_factory=list)
    exclude_keys: list[str] = Field(default_factory=list)


class SmartGroupUpdatePayload(BaseModel):
    name: str | None = None
    icon: str | None = None
    pinned: bool | None = None
    sort_order: int | None = None
    visibility_mode: str | None = None
    view_mode: str | None = None
    default_sort: str | None = None
    filter: dict[str, Any] | None = None
    include_keys: list[str] | None = None
    exclude_keys: list[str] | None = None


class GroupPreviewPayload(BaseModel):
    filter: dict[str, Any] = Field(default_factory=dict)


class GroupItemMemberPayload(BaseModel):
    canonical_key: str = Field(..., min_length=1)
    remove: bool = False


class ApplyRecommendationsPayload(BaseModel):
    group_keys: list[str] = Field(default_factory=list)


class BatchReclassifyPayload(BaseModel):
    canonical_keys: list[str] = Field(..., min_length=1)
    content_type: str = Field(..., min_length=1)
    lock: bool = True


class PromoteItemPayload(BaseModel):
    target_number: str = Field(..., min_length=2, max_length=64)
    scrape_now: bool = False


class FileAssignment(BaseModel):
    source_id: int = Field(gt=0)
    target: str = Field(min_length=1, max_length=512)
    version: str = Field(pattern=r"^[a-f0-9]{24}$")
    undo: bool = False


class SourceCorrectionPreviewPayload(BaseModel):
    term: str = Field(max_length=512)
    include_siblings: bool = False
    replace_creator_id: int | None = None


class SourceCorrectionApplyPayload(BaseModel):
    action: Literal["move_to_work", "set_creator"]
    source_version: str = Field(pattern=r"^[a-f0-9]{24}$")
    item_stamp: str = Field(default="", max_length=64)
    target_item_id: int | None = None
    target_creator_id: int | None = None
    create_creator_name: str = ""
    replace_creator_id: int | None = None
    extra_item_ids: list[int] = Field(default_factory=list, max_length=200)
    extra_item_stamps: dict[str, str] = Field(default_factory=dict)
    save_folder_rule: bool = False


def build_groups_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1-smart-groups"])

    @router.get("/catalog/items/{item_id}/files")
    def search_files(item_id: int, q: str = Query("", max_length=128), offset: int = Query(0, ge=0),
                     principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_assignment import files_for
        try:
            return files_for(ctx, item_id, resolve_allowed_library_keys(ctx, principal), q, offset)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/catalog/items/{item_id}/files")
    def specify_file(item_id: int, payload: FileAssignment, principal: AuthPrincipal = Depends(require_admin),
                     ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_assignment import assign
        try:
            return assign(ctx, principal.user_id, resolve_allowed_library_keys(ctx, principal), item_id,
                          source_id=payload.source_id, target=payload.target, version=payload.version, undo=payload.undo)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def correct(fn, ctx, principal, *args):
        allowed = resolve_allowed_library_keys(ctx, principal)
        try:
            return fn(ctx, allowed, *args)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/catalog/sources/{source_id}/correction-context")
    def correction_context(source_id: int, principal: AuthPrincipal = Depends(require_admin),
                           ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_correction import context
        return correct(context, ctx, principal, source_id)

    @router.post("/catalog/sources/{source_id}/correction-preview")
    def correction_preview(source_id: int, payload: SourceCorrectionPreviewPayload,
                           principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_correction import preview
        return correct(preview, ctx, principal, source_id, payload)

    @router.post("/catalog/sources/{source_id}/correction-apply")
    def correction_apply(source_id: int, payload: SourceCorrectionApplyPayload,
                         principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_correction import apply
        return correct(apply, ctx, principal, source_id, principal.user_id, payload)

    @router.post("/catalog/corrections/{op_id}/undo")
    def correction_undo(op_id: int, principal: AuthPrincipal = Depends(require_admin),
                        ctx: AppContext = Depends(get_ctx)):
        from server.domains.source_correction import undo
        return correct(undo, ctx, principal, op_id, principal.user_id)

    @router.get("/catalog/content-types")
    def list_content_types(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Return the 7 canonical content types with live counts (respecting private isolation & RBAC)."""
        hidden_ids = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        all_meta = get_all_content_type_meta()
        all_meta.pop("cn_studio", None)  # The existing `cn` UI entry includes this precise storage type.
        counts: dict[str, int] = {k: 0 for k in all_meta}
        with ctx.db.catalog_db() as cconn:
            allowed_iids: set[int] | None = None
            if allowed_libs is not None:
                if not allowed_libs:
                    allowed_iids = set()
                else:
                    lks = sorted(allowed_libs)
                    ph = ",".join("?" * len(lks))
                    allowed_iids = {
                        int(r["item_id"])
                        for r in cconn.execute(
                            f"SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN ({ph})",
                            tuple(lks),
                        ).fetchall()
                    }
            for r in cconn.execute("SELECT id, content_type FROM catalog_items").fetchall():
                iid = int(r["id"])
                if iid in hidden_ids:
                    continue
                if allowed_iids is not None and iid not in allowed_iids:
                    continue
                ct = normalize_content_type(r["content_type"] or "") or "jav"
                if ct == "cn_studio":
                    ct = "cn"  # Compatibility: keep the existing studio category and its count.
                counts[ct] = counts.get(ct, 0) + 1
        items = [
            {
                "key": k,
                **meta,
                "count": int(counts.get(k, 0)),
            }
            for k, meta in all_meta.items()
        ]
        return {"items": items, "total": sum(counts.values())}

    @router.get("/groups")
    def list_groups(
        include_previews: bool = Query(default=True),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        items = ctx.smart_groups.list_groups(
            include_previews=include_previews, user_id=principal.user_id,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
            allowed_library_keys=allowed_libs,
        )
        return {"items": items, "total": len(items)}

    @router.post("/groups")
    def create_group(
        payload: SmartGroupCreatePayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            g = ctx.smart_groups.create_group(
                name=payload.name,
                group_key=payload.group_key,
                icon=payload.icon,
                pinned=payload.pinned,
                sort_order=payload.sort_order,
                visibility_mode=payload.visibility_mode,
                view_mode=payload.view_mode,
                default_sort=payload.default_sort,
                filter_spec=payload.filter,
                include_keys=payload.include_keys,
                exclude_keys=payload.exclude_keys,
                user_id=principal.user_id,
            )
            return {"ok": True, "group": g}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/groups/preview")
    def preview_group_filter(
        payload: GroupPreviewPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        try:
            return ctx.smart_groups.preview_filter(
                payload.filter,
                user_id=principal.user_id,
                sign_fn=lambda iid: ctx.sign_media_urls(iid),
                allowed_library_keys=allowed_libs,
            )
        except ValueError as exc:
            raise HTTPException(400, "条件有误，请检查年份、片源与筛选范围。") from exc

    @router.get("/groups/recommendations")
    def recommend_groups(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        recs = ctx.smart_groups.recommend_starter_groups(
            user_id=principal.user_id,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )
        return {"items": recs, "total": len(recs)}

    @router.post("/groups/apply-recommendations")
    def apply_group_recommendations(
        payload: ApplyRecommendationsPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.smart_groups.apply_recommendations(payload.group_keys, user_id=principal.user_id)

    @router.post("/groups/recompute")
    def recompute_all_groups(
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.smart_groups.recompute_all(user_id=principal.user_id)

    @router.put("/groups/{group_key}")
    def update_group(
        group_key: str,
        payload: SmartGroupUpdatePayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            g = ctx.smart_groups.update_group(
                group_key,
                name=payload.name,
                icon=payload.icon,
                pinned=payload.pinned,
                sort_order=payload.sort_order,
                visibility_mode=payload.visibility_mode,
                view_mode=payload.view_mode,
                default_sort=payload.default_sort,
                filter_spec=payload.filter,
                include_keys=payload.include_keys,
                exclude_keys=payload.exclude_keys,
                user_id=principal.user_id,
            )
            return {"ok": True, "group": g}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/groups/{group_key}")
    def delete_group(
        group_key: str,
        _admin: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.smart_groups.delete_group(group_key)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/groups/{group_key}/pin-item")
    def pin_item_to_group(
        group_key: str,
        payload: GroupItemMemberPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.smart_groups.pin_or_exclude_item(
                group_key,
                payload.canonical_key,
                mode="unpin" if payload.remove else "pin",
                user_id=principal.user_id,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/groups/{group_key}/exclude-item")
    def exclude_item_from_group(
        group_key: str,
        payload: GroupItemMemberPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.smart_groups.pin_or_exclude_item(
                group_key,
                payload.canonical_key,
                mode="unexclude" if payload.remove else "exclude",
                user_id=principal.user_id,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/catalog/reclassify-auto")
    def reclassify_catalog_auto(
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Auto-classify all unlocked items into the 7 canonical content types & backfill rel_path."""
        return ctx.smart_groups.reclassify_auto(user_id=principal.user_id)

    @router.post("/catalog/items/batch-reclassify")
    def batch_reclassify_items(
        payload: BatchReclassifyPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.smart_groups.batch_reclassify(
                payload.canonical_keys,
                payload.content_type,
                lock=payload.lock,
                user_id=principal.user_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/catalog/items/{canonical_key}/promote")
    def promote_catalog_item(
        canonical_key: str,
        payload: PromoteItemPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Promote a non-standard clip/item into a normalized JAV number (merges cleanly if already owned)."""
        try:
            res = ctx.smart_groups.promote_item_to_number(
                canonical_key,
                payload.target_number,
                user_id=principal.user_id,
            )
            if payload.scrape_now and res.get("ok") and not res.get("merged"):
                try:
                    res["scrape_result"] = ctx.scraper.scrape_number(res["canonical_key"], persist=True)
                except Exception as exc:
                    res["scrape_error"] = str(exc)[:200]
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/catalog/items/{canonical_key}/episodes")
    def get_item_episodes(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.smart_groups.list_episodes(
            canonical_key,
            user_id=principal.user_id,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
        )

    return router
