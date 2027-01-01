"""M3.5 Unified `/api/v1/*` Thin Router — mounts all `server/domains/` services & M4 dependencies."""

from __future__ import annotations

import asyncio
import mimetypes
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from server.api.v1.router import assert_memory_item, client_ip_of, get_ctx, require_admin, require_user
from server.auth import AuthPrincipal
from server.ai.subtitle_access import SubtitleAccess
from server.compat.m35_compat import annotation_list, require_user_or_cast, write_annotation, stream_choice_key
from server.context import AppContext
from server.domains.query_builder import BadFilterError
from server.api.v1.personal_memory import EditNote, EditStars, NoteBaseline, personal_picture, require_pick, preview_picture
from server.rbac import assert_can_cast, assert_can_edit_meta, assert_can_use_ai, assert_item_allowed, assert_source_allowed, resolve_allowed_library_keys


def _parse_age_days_strict(body: dict[str, Any]) -> int | None:
    """Strictly parse age_days | days; NEVER silently degrade malformed non-empty input to None (all-delete)!"""
    raw = body.get("age_days") if "age_days" in body else body.get("days")
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="age_days/days 必须为非负整数")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="age_days/days 必须为非负整数")
    if val < 0:
        raise HTTPException(status_code=400, detail="age_days/days 不能为负数")
    return val


def _parse_liked_flag(body: dict[str, Any]) -> bool:
    raw = body["liked"] if "liked" in body else body.get("like", True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "")


def _sign_fn(ctx: AppContext):
    return lambda iid: ctx.sign_media_urls(iid)


def _sign_play_fn(ctx: AppContext):
    return lambda sid: ctx.sign_media_urls(0, source_id=sid)


def _subtitle_autopilot_job(ctx: AppContext) -> dict[str, Any]:
    for job in ctx.caretaker.list_jobs():
        if str(job.get("job_id") or "") == "subtitle_backfill":
            return job
    return {}


def _subtitle_autopilot_state(ctx: AppContext) -> dict[str, Any]:
    job = _subtitle_autopilot_job(ctx)
    health = ctx.subtitles.health_scan(limit=1, status="none", scope="owned", include_cooldown=False)
    raw_mode = str(job.get("schedule_mode") or "night_only")
    schedule_mode = "auto" if raw_mode == "immediate" else raw_mode
    last_run_at = str(job.get("last_run_at") or "")
    last_ok_at = str(job.get("last_ok_at") or "")
    last_error = str(job.get("last_error") or "")
    if last_error and last_run_at and last_run_at != last_ok_at:
        last_status = "failed"
    elif last_run_at:
        last_status = "ok"
    else:
        last_status = "never"
    thread = getattr(ctx, "_subtitle_autopilot_thread", None)
    return {
        "enabled": bool(job.get("enabled")),
        "schedule_mode": schedule_mode,
        "last_run_at": last_run_at,
        "last_status": str(job.get("last_status") or last_status),
        "last_summary": str(job.get("last_summary") or ""),
        "stats": job.get("stats") or {},
        "running": bool(thread is not None and thread.is_alive()),
        "actionable_missing": int(health.get("actionable_missing") or 0),
        "cooldown_count": int(health.get("cooldown_count") or 0),
        "excluded_no_source": int(health.get("excluded_no_source") or 0),
    }


def build_m35_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["m35-domains"])

    # --- M4 Strong Dependencies: Cloud User Preferences & Mobile QR Short-Code Login ---

    @router.get("/user/preferences")
    def v1_get_preferences(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.prefs_qr.get_preferences(user_id=principal.user_id)

    @router.put("/user/preferences")
    async def v1_put_preferences(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.prefs_qr.update_preferences(body if isinstance(body, dict) else {}, user_id=principal.user_id)

    @router.post("/auth/qr/create")
    async def v1_qr_create(request: Request, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        dev = str(body.get("device_name") or "Mobile App") if isinstance(body, dict) else "Mobile App"
        try:
            return await asyncio.to_thread(ctx.prefs_qr.create_qr_session, device_name=dev, ip=client_ip_of(request))
        except PermissionError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc

    @router.post("/auth/qr/approve")
    async def v1_qr_approve(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        code = str((body or {}).get("code") or "") if isinstance(body, dict) else ""
        try:
            return await asyncio.to_thread(
                ctx.prefs_qr.approve_qr_session,
                code,
                user_id=principal.user_id,
                role=principal.role,
                ip=client_ip_of(request),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/auth/qr/poll")
    def v1_qr_poll(
        request: Request,
        code: str = Query(default=""),
        poll_secret: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.prefs_qr.poll_qr_session(code, poll_secret=poll_secret, ip=client_ip_of(request))
        except PermissionError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc

    # --- M3.5a: Unified Query, Top-20 Facet Suggestions, Facets, Virtual Facets, Actors, Relations, Curation ---

    @router.get("/facets/top")
    def v1_top_facets(
        kind: str = Query(default="tag"),
        q: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            page = ctx.query_builder.top_facet_suggestions(
                kind,
                q=q,
                limit=limit,
                offset=offset,
                user_id=principal.user_id,
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                return_meta=True,
            )
            return {"ok": True, "kind": kind, **page}
        except BadFilterError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/facets/series/by-tags")
    def v1_series_by_tags(
        tags: str = Query(default=""),
        limit: int = Query(default=40, ge=1, le=80),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.discovery.series_by_tags(tags, limit=limit, sign_fn=_sign_fn(ctx), user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/facets/{kind}")
    def v1_list_facets(
        kind: str,
        group_key: str = "",
        sort_by: str = "",
        sort: str = "",
        order: str = "desc",
        search: str = "",
        q: str = "",
        favorite: str = "",
        include_hidden: bool = False,
        rating: str = "",
        offset: int = 0,
        limit: int = 40,
        seed: int = 0,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        fav_flag = True if favorite.lower() in ("1", "true") else (False if favorite.lower() in ("0", "false") else None)
        eff_sort = (sort_by or sort or "count").strip()
        eff_search = (search or q or "").strip()
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        try:
            return ctx.discovery.list_facets(
                kind,
                sort_by=eff_sort,
                order=order,
                search=eff_search,
                favorite=fav_flag,
                include_hidden=include_hidden,
                rating=rating,
                offset=offset,
                limit=limit,
                seed=seed,
                user_id=principal.user_id,
                sign_fn=_sign_fn(ctx),
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                group_item_ids=group_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/facets/{kind}/{facet_id}/media")
    def v1_facet_media(
        kind: str,
        facet_id: int,
        request: Request,
        name: str = "",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.discovery.get_facet_media(
            kind,
            facet_id,
            name=name,
            params=dict(request.query_params),
            user_id=principal.user_id,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/facets/{kind}/{facet_id}/tags")
    def v1_facet_co_tags(
        kind: str,
        facet_id: int,
        name: str = "",
        limit: int = 16,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.discovery.get_facet_co_tags(
            kind, facet_id, name=name, limit=limit, user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.post("/facets/{kind}/{facet_id}/favorite")
    async def v1_facet_favorite(
        kind: str,
        facet_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        fav = str(body.get("favorite", True)).lower() not in ("0", "false", "no")
        allowed = resolve_allowed_library_keys(ctx, principal)
        name = ctx.discovery.resolve_facet_name(kind, facet_id, user_id=principal.user_id, allowed_library_keys=allowed)
        if not name:
            name = ctx.discovery.resolve_facet_name(kind, facet_id, explicit_name=str(body.get("name") or ""), user_id=principal.user_id, allowed_library_keys=allowed)
        if not name:
            raise HTTPException(status_code=404, detail="分类不存在")
        return ctx.discovery.set_facet_favorite(kind, facet_id, fav, name=name, user_id=principal.user_id)

    @router.post("/facets/{kind}/{facet_id}/rating")
    async def v1_facet_rating(
        kind: str,
        facet_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.set_facet_rating(kind, facet_id, int(body.get("stars") or 0), name=str(body.get("name") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/facets/{kind}/{facet_id}/hide")
    async def v1_facet_hide(
        kind: str,
        facet_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        hid = str(body.get("hidden", True)).lower() not in ("0", "false", "no")
        return ctx.discovery.set_facet_hidden(kind, facet_id, hid, name=str(body.get("name") or ""), user_id=principal.user_id)

    @router.get("/virtual-facets")
    def v1_virtual_facets(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": ctx.discovery.list_virtual_facets(user_id=principal.user_id, sign_fn=_sign_fn(ctx), allowed_library_keys=resolve_allowed_library_keys(ctx, principal))}

    @router.post("/virtual-facets/create")
    async def v1_virtual_facet_create(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.create_virtual_facet(str(body.get("kind") or ""), str(body.get("name") or ""), user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))}
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/virtual-facets/rename")
    async def v1_virtual_facet_rename(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.rename_virtual_facet(str(body.get("kind") or ""), str(body.get("from") or ""), str(body.get("to") or ""), user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/virtual-facets/delete")
    async def v1_virtual_facet_delete(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.delete_virtual_facet(str(body.get("kind") or ""), str(body.get("name") or ""), user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Actors ---

    @router.get("/actors")
    def v1_list_actors(
        group_key: str = "",
        offset: int = 0,
        limit: int = 30,
        sort_by: str = "",
        sort: str = "",
        order: str = "desc",
        search: str = "",
        q: str = "",
        gender: str = "",
        has_image: bool | None = None,
        has_person: bool | None = None,
        birthday_min: str = "",
        birthday_max: str = "",
        height_min: int | None = None,
        height_max: int | None = None,
        bust_min: int | None = None,
        bust_max: int | None = None,
        waist_min: int | None = None,
        waist_max: int | None = None,
        hip_min: int | None = None,
        hip_max: int | None = None,
        cup_min: str = "",
        cup_max: str = "",
        birthplace: str = "",
        favorite: bool = False,
        rating: str = "",
        content_type: str = "",
        ct: str = "",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        return ctx.discovery.list_actors(
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            group_item_ids=group_ids,
            offset=offset, limit=limit, sort_by=(sort_by or sort or "count"), order=order, search=(search or q),
            has_image=has_image, has_person=has_person, birthday_min=birthday_min, birthday_max=birthday_max,
            height_min=height_min, height_max=height_max, bust_min=bust_min, bust_max=bust_max,
            waist_min=waist_min, waist_max=waist_max, hip_min=hip_min, hip_max=hip_max,
            cup_min=cup_min, cup_max=cup_max, birthplace=birthplace,
            gender=gender, favorite=favorite, rating=rating, content_type=(content_type or ct),
            user_id=principal.user_id, sign_fn=_sign_fn(ctx),
        )

    @router.get("/actors/lookup")
    def v1_actor_lookup(name: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.lookup_actor(name, user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/actors/{actor_id}")
    def v1_actor_detail(actor_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.discovery.get_actor_detail(
                actor_id, user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/actors/{actor_id}/favorite")
    async def v1_actor_fav(actor_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        fav = str(body.get("favorite", True)).lower() not in ("0", "false", "no")
        return ctx.discovery.set_actor_favorite(actor_id, fav, user_id=principal.user_id)

    @router.get("/actors/{actor_id}/stills")
    def v1_actor_stills(actor_id: int, limit: int = 12, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, _user)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=_user.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.get_actor_stills(
            actor_id, limit=limit, allowed_library_keys=resolve_allowed_library_keys(ctx, _user), ctx=ctx,
        )

    @router.get("/actors/{actor_id}/series")
    def v1_actor_series(actor_id: int, limit: int = 24, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_actor_series(actor_id, user_id=_user.user_id, limit=limit, sign_fn=_sign_fn(ctx), allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/actors/{actor_id}/co-actors")
    def v1_actor_co(actor_id: int, limit: int = 24, offset: int = 0, search: str = "", gender: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_actor_co_actors(actor_id, user_id=_user.user_id, limit=limit, offset=offset, search=search, gender=gender, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/actors/{actor_id}/gallery")
    def v1_actor_gallery(actor_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.list_actor_gallery(actor_id, user_id=principal.user_id)

    @router.post("/actors/{actor_id}/gallery")
    async def v1_actor_gallery_add(actor_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        try:
            return ctx.discovery.add_actor_gallery_url(actor_id, str(body.get("url") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/actors/{actor_id}/gallery/upload")
    async def v1_actor_gallery_upload(actor_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        try:
            return ctx.discovery.upload_actor_gallery_photo(actor_id, str(body.get("data") or ""), str(body.get("ext") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/actors/{actor_id}/gallery")
    def v1_actor_gallery_del(actor_id: int, url: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(actor_id, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.delete_actor_gallery_url(actor_id, url, user_id=principal.user_id)

    # --- Item Relations, Collections, Watch Later, Ratings, Daily & Banners ---

    @router.get("/catalog/items/{canonical_key}/similar")
    def v1_item_similar(canonical_key: str, limit: int = 12, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.discovery.get_item_similar(
            canonical_key, limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/catalog/items/{canonical_key}/siblings")
    def v1_item_siblings(canonical_key: str, limit: int = 40, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.discovery.get_item_siblings(
            canonical_key, limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/catalog/items/{canonical_key}/facets")
    def v1_item_facets(canonical_key: str, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, _user, canonical_key=canonical_key)
        try:
            owner = _user.user_id if _user.auth_mode not in ("scoped_token", "cast") else 0
            return ctx.discovery.get_item_facets(canonical_key, user_id=owner, sign_fn=_sign_fn(ctx))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/catalog/items/{canonical_key}/cast")
    def v1_item_cast(canonical_key: str, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, _user, canonical_key=canonical_key)
        return ctx.discovery.get_item_cast(canonical_key, user_id=_user.user_id)

    @router.get("/collections")
    def v1_list_collections(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_collections(
            user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal)
        )

    @router.post("/collections")
    async def v1_create_collection(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.create_collection(str(body.get("name") or ""), user_id=principal.user_id)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/collections/{cid}")
    async def v1_rename_collection(cid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.rename_collection(cid, str(body.get("name") or ""), user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/collections/{cid}")
    def v1_delete_collection(cid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.delete_collection(cid, user_id=principal.user_id)

    @router.get("/collections/of/{canonical_key}")
    def v1_item_collections(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.get_item_collections(canonical_key, user_id=principal.user_id)

    @router.put("/collections/of/{canonical_key}")
    def v1_set_item_collections(canonical_key: str, body: dict[str, Any], principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        ids, previous = body.get("ids"), body.get("previous_ids")
        if any(not isinstance(group, list) or not all(str(v).isdecimal() for v in group)
               for group in ([ids] if previous is None else [ids, previous])):
            raise HTTPException(400, "没能读取清单选择，请重新打开后再试。")
        return ctx.discovery.set_item_collections(canonical_key, ids, user_id=principal.user_id, previous_ids=previous)

    @router.get("/watch-later")
    def v1_watch_later(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_watch_later(user_id=principal.user_id)

    @router.post("/watch-later/{canonical_key}")
    def v1_add_watch_later(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.add_watch_later(canonical_key, user_id=principal.user_id)

    @router.delete("/watch-later/{canonical_key}")
    def v1_del_watch_later(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.remove_watch_later(canonical_key, user_id=principal.user_id)

    @router.get("/ratings")
    def v1_list_ratings(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_ratings(user_id=principal.user_id)

    @router.get("/ratings/{canonical_key}")
    def v1_get_rating(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.get_rating(canonical_key, user_id=principal.user_id)

    @router.put("/ratings/{canonical_key}")
    def v1_put_rating(canonical_key: str, body: EditStars, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.set_rating(canonical_key, body.score, user_id=principal.user_id, previous_score=body.previous_score)

    @router.delete("/ratings/{canonical_key}")
    def v1_del_rating(canonical_key: str, previous_score: int | None = Query(None, ge=0, le=5), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.set_rating(canonical_key, 0, user_id=principal.user_id, previous_score=previous_score)

    @router.get("/satisfaction/{canonical_key}")
    def v1_get_satisfaction(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.search_stats_tier.get_satisfaction(canonical_key, user_id=principal.user_id)

    @router.post("/satisfaction/{canonical_key}")
    async def v1_post_satisfaction(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        body: dict[str, Any] = {}
        try:
            raw = await request.body()
            if raw:
                body = await request.json()
        except Exception:
            body = {}
        try:
            return ctx.search_stats_tier.record_satisfaction(
                canonical_key,
                user_id=principal.user_id,
                position_sec=float(body.get("position_sec") or 0.0),
                duration_sec=float(body.get("duration_sec") or 0.0),
                source_id=int(body.get("source_id") or 0),
                local_hour=int(body["local_hour"]) if body.get("local_hour") is not None else -1,
                marked_date=str(body.get("marked_date") or ""),
                note=str(body.get("note") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/satisfaction/{canonical_key}/latest")
    def v1_undo_latest_satisfaction(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.search_stats_tier.undo_satisfaction(canonical_key, user_id=principal.user_id)

    @router.delete("/satisfaction/events/{event_id}")
    def v1_undo_satisfaction_event(event_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.undo_satisfaction(event_id=event_id, user_id=principal.user_id)

    @router.delete("/satisfaction/{canonical_key}")
    def v1_clear_item_satisfaction(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.search_stats_tier.clear_satisfaction(canonical_key, user_id=principal.user_id)

    @router.delete("/satisfaction")
    def v1_clear_all_satisfaction(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.clear_satisfaction(user_id=principal.user_id)

    @router.get("/daily")
    def v1_get_daily(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_daily_config(user_id=principal.user_id)

    @router.put("/daily")
    @router.post("/daily")
    async def v1_set_daily(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.set_daily_config(
                preset=body.get("preset"),
                explore_ratio=body.get("explore_ratio"),
                user_id=principal.user_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/banners")
    def v1_banners(limit: int = 12, day: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.build_banners(
            limit=limit,
            day=day,
            user_id=principal.user_id,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    # --- M3.5b: Highlights, Preview, Annotations, Comments, Stills, Covers, Streams & Subtitle Workbench ---

    @router.get("/highlights/picks")
    def v1_picks(limit: int = 200, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_picks(limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/highlights/{canonical_key}")
    def v1_highlights(canonical_key: str, n: int = 6, seed: int | None = None, source_id: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        return ctx.media_exp.get_highlights(canonical_key, n=n, seed=seed, source_id=source_id, user_id=principal.user_id)

    @router.post("/highlights/{canonical_key}/snap")
    async def v1_snap(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        if "t" in body and body["t"] is not None:
            t_sec = float(body["t"])
        elif "ms" in body and body["ms"] is not None:
            t_sec = float(body["ms"]) / 1000.0
        else:
            t_sec = 0.0
        source_id = body.get("source_id", 0)
        if type(source_id) is not int or source_id < 0:
            raise HTTPException(400, "请重新选择片源")
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        return ctx.media_exp.snap_highlight(canonical_key, t_sec=t_sec, source_id=source_id, user_id=principal.user_id)

    @router.put("/highlights/{canonical_key}/snap/{ms}")
    async def v1_snap_still(canonical_key: str, ms: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            assert_item_allowed(ctx, principal, canonical_key=canonical_key)
            sid = body.get("source_id", 0)
            if type(sid) is not int or not 0 <= sid <= 2**53 - 1:
                raise HTTPException(400, "请重新选择片源")
            if sid:
                assert_source_allowed(ctx, principal, sid)
            return ctx.media_exp.set_snap_still(canonical_key, ms, body.get("still") is True,
                                                source_id=sid, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/highlights/{canonical_key}/snap/{ms}")
    def v1_snap_del(canonical_key: str, ms: int, source_id: int = Query(0, ge=0, le=2**53-1), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        try:
            return ctx.media_exp.delete_snap(canonical_key, ms, user_id=principal.user_id, source_id=source_id)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.get("/preview/settings")
    def v1_preview_settings(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.get_preview_settings()

    @router.post("/preview/settings")
    async def v1_preview_settings_set(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.update_preview_settings(await request.json())

    @router.post("/preview/purge")
    def v1_preview_purge(what: str = "sprite", _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.purge_preview_cache(what=what)

    @router.get("/preview/{canonical_key}")
    def v1_preview(canonical_key: str, source_id: int = Query(0, ge=0), _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, _user, canonical_key=canonical_key)
        return ctx.media_exp.get_preview_meta(canonical_key, source_id=source_id, user_id=_user.user_id)

    @router.get("/comments/mine")
    def v1_my_comments(limit: int = 200, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_my_comments(limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.post("/comments/{canonical_key}")
    async def v1_add_comment(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        body = await request.json()
        try:
            return ctx.media_exp.add_comment(
                canonical_key, str(body.get("body") or ""), user_id=principal.user_id, client_id=str(body.get("client_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/comments/{canonical_key}/{cid}")
    def v1_put_comment(canonical_key: str, cid: int, body: EditNote, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        try:
            return ctx.media_exp.update_comment(canonical_key, cid, body.body, user_id=principal.user_id, previous_body=body.previous_body)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/comments/{canonical_key}/{cid}")
    def v1_del_comment(canonical_key: str, cid: int, baseline: NoteBaseline | None = None, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.media_exp.delete_comment(canonical_key, cid, user_id=principal.user_id,
                                            previous_body=baseline.previous_body if baseline else None)

    @router.get("/annotations")
    def v1_all_annotations(limit: int = 300, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_all_annotations(
            limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/annotations/{canonical_key}")
    def v1_item_annotations(canonical_key: str, file: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return annotation_list(ctx, principal, canonical_key, file)

    @router.post("/annotations/{canonical_key}")
    async def v1_add_annotation(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return await write_annotation(ctx, principal, canonical_key, request)

    @router.patch("/annotations/{canonical_key}/{aid}")
    async def v1_assign_annotation(
        canonical_key: str, aid: int, request: Request,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return await write_annotation(ctx, principal, canonical_key, request, aid)

    @router.delete("/annotations/{canonical_key}/{aid}")
    def v1_del_annotation(canonical_key: str, aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.media_exp.delete_annotation(canonical_key, aid, user_id=principal.user_id)

    @router.get("/stills")
    def v1_stills(
        request: Request,
        scope: str = "all",
        id: int = 0,
        name: str = "",
        limit: int = 10,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.media_experience import resolve_stills_filter_scope
        from server.domains.query_builder import BadFilterError

        try:
            allowed_ids, exclude_ids = resolve_stills_filter_scope(
                ctx, principal, dict(request.query_params), scope=scope, scope_id=id, scope_name=name,
            )
        except BadFilterError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ctx.media_exp.get_stills_gacha(
            scope=scope,
            scope_id=id,
            scope_name=name,
            limit=limit,
            user_id=principal.user_id,
            allowed_item_ids=allowed_ids,
            exclude_item_ids=exclude_ids,
        )

    @router.get("/stills/liked")
    def v1_liked_stills(limit: int = 200, offset: int = 0, order: str = "recent", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_liked_stills(
            limit=limit, offset=offset, order=order, user_id=principal.user_id,
            hidden_items=ctx.vision.hidden_gallery_items(principal.user_id),
        )

    @router.post("/stills/like")
    async def v1_like_still(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        ck = str(body.get("canonical_key") or "").strip()
        raw_id = body.get("id") if body.get("id") is not None else body.get("metadata_id")
        if not ck and raw_id:
            with ctx.db.catalog_db() as cconn:
                r = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (int(raw_id),)).fetchone()
                ck = str(r["canonical_key"]) if r else ""
        if not ck:
            raise HTTPException(status_code=400, detail="canonical_key 或 id/metadata_id 必填")
        assert_item_allowed(ctx, principal, canonical_key=ck)
        liked = _parse_liked_flag(body)
        try:
            return ctx.media_exp.set_still_like(ck, str(body.get("url") or ""), ratio=float(body.get("ratio") or 0), liked=liked, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/cover/{canonical_key}")
    async def v1_upload_cover(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        body = await request.json()
        try:
            picture = ctx.media_exp.upload_item_cover(
                canonical_key, str(body.get("data") or ""), str(body.get("ext") or ""),
                user_id=principal.user_id, selected_frame=body.get("selected_frame") is True,
            )
            return {"ok": True, "data": picture}
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail="已有自选封面，保留原来的图片。") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/cover/{canonical_key}")
    def v1_delete_cover(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return {"ok": True, "data": ctx.media_exp.delete_item_cover(canonical_key, user_id=principal.user_id)}

    @router.post("/cover/{canonical_key}/gif")
    async def v1_cover_gif(canonical_key: str, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        try:
            data = await asyncio.to_thread(
                ctx.media_exp.build_item_cover_gif,
                canonical_key,
                count=int(body.get("count") or 6),
                duration=int(body.get("duration") or 700),
                width=int(body.get("width") or 320),
                user_id=principal.user_id,
            )
            return {"ok": True, "data": data}
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cover-any/{kind}/{key:path}")
    def v1_get_cover_any(kind: str, key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return {"ok": True, "data": ctx.media_exp.get_cover_any(kind, key, user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/cover-any/{kind}/{key:path}")
    async def v1_post_cover_any(kind: str, key: str, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.media_exp.upload_cover_any(kind, key, str(body.get("data") or ""), str(body.get("ext") or ""), user_id=_admin.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/cover-any/{kind}/{key:path}")
    def v1_del_cover_any(kind: str, key: str, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return {"ok": True, "data": ctx.media_exp.delete_cover_any(kind, key, user_id=_admin.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/streams/{canonical_key}")
    def v1_streams(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.media_exp.list_streams(
            canonical_key, sign_play_fn=_sign_play_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/stream-choice/{canonical_key}")
    def v1_get_stream_choice(canonical_key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        res = ctx.media_exp.get_stream_choice(canonical_key, user_id=principal.user_id)
        key = stream_choice_key(ctx, principal, canonical_key, res["file_key"], hide_invalid=True)
        return {**res, "file_key": key, "key": key}

    @router.put("/stream-choice/{canonical_key}")
    def v1_put_stream_choice(canonical_key: str, body: dict[str, Any], principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        raw = str((body or {}).get("file_key") or (body or {}).get("key") or "").strip()
        key = stream_choice_key(ctx, principal, canonical_key, raw)
        res = ctx.media_exp.set_stream_choice(canonical_key, key, user_id=principal.user_id)
        key = stream_choice_key(ctx, principal, canonical_key, res["file_key"], hide_invalid=True)
        return {**res, "file_key": key, "key": key}

    @router.get("/playcache")
    def v1_playcache(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.get_playcache_status()

    @router.post("/playcache/settings")
    async def v1_playcache_settings(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.media_exp.update_playcache_settings(int(body.get("remote_mb") or 0))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/playcache/clear")
    def v1_playcache_clear(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.clear_playcache()

    # --- M3.5b Subtitle Workbench (merged into SubtitlePlotService) ---

    @router.get("/subtitles/providers")
    def v1_sub_providers(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.list_providers()

    @router.get("/subtitles/search")
    def v1_sub_search(q: str = "", canonical_key: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        if canonical_key:
            assert_item_allowed(ctx, _user, canonical_key=canonical_key)
        return ctx.subtitles.search_online(query=q, canonical_key=canonical_key)

    @router.post("/subtitles/score")
    async def v1_sub_score(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.score_candidates, list(body.get("items") or []),
                                       canonical_key=ck, owner=_user.user_id)

    @router.post("/subtitles/save")
    async def v1_sub_save(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        try:
            return await asyncio.to_thread(
                ctx.subtitles.save_online_subtitle, canonical_key=ck, _owner=_user.user_id,
                provider=str(body.get("provider") or ""),
                ref=str(body.get("ref") or ""),
                lang=str(body.get("lang") or ""),
                name=str(body.get("name") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def translation_access(ctx, principal, iid):
        if principal.auth_mode in ("cast", "scoped_token") or not principal.effective_can_use_ai:
            raise HTTPException(status_code=403, detail="需要本人登录并获准使用 AI。")
        assert_item_allowed(ctx, principal, item_id=iid)
        with ctx.db.catalog_for_user(principal.user_id) as c:
            row = c.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (iid,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到作品。")
        return row[0]

    def translation_check(ctx, principal, iid, ck):
        def check():
            fresh = ctx.auth.get_user(principal.user_id)
            if not fresh or fresh.get("is_disabled") or (fresh.get("role") != "admin" and not fresh.get("can_use_ai")):
                raise HTTPException(status_code=403, detail="翻译权限不可用。")
            if translation_access(ctx, principal, iid) != ck:
                raise HTTPException(status_code=409, detail="原作品已变动。")
            assert_can_use_ai(ctx, principal)
        return check

    @router.get("/subtitles/translation/{item_id}")
    def translation_status(item_id: int, response: Response,
                           principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ai.subtitle_translation import status
        ck = translation_access(ctx, principal, item_id)
        response.headers["Cache-Control"] = "private, no-store"
        return status(ctx.subtitles,principal.user_id,ck,local=principal.is_admin)

    @router.post("/subtitles/translation/{item_id}")
    def start_translation(item_id: int, body: dict[str, Any], response: Response,
                          principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ai.subtitle_translation import translate
        ck = translation_access(ctx, principal, item_id)
        try:
            translate(ctx.subtitles,ck,principal.user_id,str(body.get("source_sid") or ""),
                      str(body.get("mode") or "zh"),allow_retry=body.get("auto_retry") is True,revision=body.get("revision"),
                      authorize=translation_check(ctx,principal,item_id,ck),local=principal.is_admin)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return translation_status(item_id,response,principal,ctx)

    @router.post("/subtitles/translate")
    async def v1_sub_translate(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """On-demand AI subtitle translation (`zh` or `bilingual`) with permanent sha256 cache."""
        body = await request.json()
        ck = str((body or {}).get("canonical_key") or "").strip()
        if not ck:
            raise HTTPException(status_code=400, detail="请提供 canonical_key")
        from server.ai.subtitle_translation import translate
        with ctx.db.catalog_for_user(principal.user_id) as c:
            row = c.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到作品。")
        try:
            return await asyncio.to_thread(
                translate,ctx.subtitles,ck,principal.user_id,str(body.get("source_sid") or ""),
                str(body.get("mode") or "zh"),background=False,local=principal.is_admin,
                authorize=translation_check(ctx,principal,row[0],ck),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/subtitles/health")
    def v1_sub_health(
        limit: int = 100,
        offset: int = 0,
        q: str = "",
        status: str = "",
        content_type: str = "",
        scope: str = "all",
        include_cooldown: bool = True,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.subtitles.health_scan(
            limit=limit, offset=offset, q=q, status=status, content_type=content_type,
            scope=scope, include_cooldown=include_cooldown,
        )

    @router.get("/subtitles/autopilot")
    def v1_sub_autopilot(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return _subtitle_autopilot_state(ctx)

    @router.post("/subtitles/autopilot")
    async def v1_sub_autopilot_update(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        updates: dict[str, Any] = {}
        if body.get("enabled") is not None:
            updates["enabled"] = bool(body.get("enabled"))
        raw_mode = str(body.get("schedule_mode") or "").strip().lower()
        if raw_mode in ("auto", "immediate", "night_only", "manual"):
            updates["schedule_mode"] = raw_mode
        if updates:
            try:
                ctx.caretaker.update_job_config("subtitle_backfill", **updates)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        cooldown_cleared = 0
        if bool(body.get("reset_cooldown")):
            cooldown_cleared = ctx.subtitles.clear_subtitle_cooldown()
        run_started = False
        if bool(body.get("run_now")):
            existing = getattr(ctx, "_subtitle_autopilot_thread", None)
            if existing is None or not existing.is_alive():
                def _run_backfill() -> None:
                    try:
                        ctx.caretaker.run_job("subtitle_backfill")
                    except Exception:
                        pass

                thread = threading.Thread(target=_run_backfill, name="avera-subtitle-autopilot", daemon=True)
                setattr(ctx, "_subtitle_autopilot_thread", thread)
                thread.start()
                run_started = True
        state = _subtitle_autopilot_state(ctx)
        state["cooldown_cleared"] = int(cooldown_cleared)
        state["run_started"] = run_started
        return state

    @router.get("/subtitles/queue")
    def v1_sub_queue(state: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.queue_list(state=state)

    @router.post("/subtitles/queue/add")
    async def v1_sub_queue_add(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        keys = list(body.get("canonical_keys") or [])
        for ck in keys:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        return ctx.subtitles.queue_add(keys, lang=str(body.get("lang") or "chs"))

    @router.get("/subtitles/javzimu/status")
    def v1_javzimu_status(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.javzimu_provider().status()

    # --- M3.5c: Search Intelligence, 14-Report Watch Stats, Tier Lists, Storage, Cast & Radar Poll ---

    @router.get("/suggest")
    def v1_suggest(q: str = "", types: str = "film", per: int = 6, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        tlist = [t.strip() for t in types.split(",") if t.strip()]
        return ctx.search_stats_tier.suggest(
            q,
            types=tlist,
            per=per,
            user_id=principal.user_id,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/search/history")
    def v1_shist_get(limit: int = 20, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_history(limit=limit, user_id=principal.user_id)

    @router.post("/search/history")
    async def v1_shist_add(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.add_search_history(str(body.get("q") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/search/history")
    def v1_shist_del(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.delete_search_history(q=q, user_id=principal.user_id)

    @router.get("/search/aliases")
    def v1_aliases_get(target: str = "", source: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_aliases(target=target, source=source, user_id=principal.user_id)

    @router.post("/search/aliases")
    async def v1_aliases_add(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.add_search_aliases(body, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/search/aliases")
    def v1_aliases_del(alias: str = "", target: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.delete_search_aliases(alias, target=target, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/search/reindex")
    def v1_reindex_status(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.reindex_status()

    @router.post("/search/reindex")
    def v1_reindex_run(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.reindex_pinyin(user_id=principal.user_id)

    @router.post("/names/check")
    async def v1_names_check(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        return {"ok": True, "data": ctx.search_stats_tier.check_names(list(body.get("items") or []), user_id=principal.user_id)}

    @router.get("/stats")
    def v1_stats(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.summary_stats(user_id=principal.user_id)

    @router.post("/stats/sample")
    async def v1_stats_sample(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        ck = str(body.get("canonical_key") or "").strip()
        if not ck:
            raise HTTPException(status_code=422, detail="canonical_key 必填")
        return ctx.search_stats_tier.add_play_sample(
            ck,
            position=float(body.get("position") or 0),
            duration=float(body.get("duration") or 0),
            src=str(body.get("src") or "app"),
            local_date=str(body.get("local_date") or ""),
            local_hour=int(body.get("local_hour") if body.get("local_hour") is not None else -1),
            at=str(body.get("at") or ""),
            user_id=principal.user_id,
        )

    @router.get("/stats/overview")
    def v1_stats_overview(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_overview(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/trend")
    def v1_stats_trend(weeks: int = 12, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_trend(weeks=weeks, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/when")
    def v1_stats_when(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_when(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/heat")
    def v1_stats_heat(canonical_key: str = "ALL", from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_heat(canonical_key=canonical_key, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/calendar")
    def v1_stats_calendar(days: int = 371, scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_calendar(days=days, scope=scope, user_id=principal.user_id)

    @router.get("/stats/annual")
    def v1_stats_annual(year: int = 0, scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_annual(year=year, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/stats/top")
    def v1_stats_top(kind: str = "actor", limit: int = 10, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_top(kind=kind, limit=limit, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/stats/tag-hygiene")
    def v1_stats_tag_hygiene(limit: int = 12, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_tag_hygiene(limit=limit, user_id=principal.user_id)

    @router.get("/stats/dropoff")
    def v1_stats_dropoff(kind: str = "actor", limit: int = 10, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_dropoff(kind=kind, limit=limit, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/stats/dropcurve")
    def v1_stats_dropcurve(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_dropcurve(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/idle")
    def v1_stats_idle(days: int = 30, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_idle(days=days, user_id=principal.user_id)

    @router.get("/stats/funnel")
    def v1_stats_funnel(days: int = 90, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_funnel(days=days, user_id=principal.user_id)

    @router.get("/stats/conflict")
    def v1_stats_conflict(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_conflict(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/satisfaction")
    def v1_stats_satisfaction(
        from_: str = Query(default="", alias="from"),
        to: str = "",
        year: int = 0,
        limit: int = 12,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, principal)
        return ctx.search_stats_tier.stats_satisfaction(
            date_from=from_,
            date_to=to,
            year=year,
            limit=limit,
            user_id=principal.user_id,
            allowed_library_keys=allowed,
        )

    @router.post("/stats/rebuild")
    def v1_stats_rebuild(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "version": 2, "data": ctx.search_stats_tier.rebuild_stats(user_id=principal.user_id)}

    @router.post("/stats/purge")
    async def v1_stats_purge(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.stats_purge(date_from=str(body.get("from") or ""), date_to=str(body.get("to") or ""), scope=str(body.get("scope") or "test"), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/stats/testdata")
    async def v1_stats_testdata(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.stats_testdata(films=int(body.get("films") or 6), days=int(body.get("days") or 28), user_id=_admin.user_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # --- Tier Lists ---

    @router.post("/tier/generate")
    async def v1_tier_gen(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_generate(await request.json(), user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/tier/current")
    def v1_tier_cur(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_current(user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/tier/snapshots")
    def v1_tier_snaps(limit: int = 20, offset: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_snapshots(limit=limit, offset=offset, user_id=principal.user_id)

    @router.get("/tier/snapshots/{sid}")
    def v1_tier_snap_detail(sid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.tier_snapshot_detail(sid, user_id=principal.user_id, sign_fn=_sign_fn(ctx))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/tier/snapshots/{sid}")
    def v1_tier_snap_del(sid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_snapshot_delete(sid, user_id=principal.user_id)

    @router.post("/tier/pick")
    async def v1_tier_pick(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.tier_pick(int(body.get("id") or 0), user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Storage, Cast Tokens, Crash, Update Manifest, Radar Poll ---

    @router.get("/storage")
    def v1_storage(refresh: bool = False, background: bool = False, _user: AuthPrincipal = Depends(require_user),
                   ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        if background:
            try:
                return ctx.search_stats_tier.storage_preview(force_refresh=refresh)
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail="空间统计暂时不可用，请稍后重新统计") from exc
        return ctx.search_stats_tier.storage_report(force_refresh=refresh)

    @router.put("/storage")
    async def v1_storage_put(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.update_storage_budget(str(body.get("key") or ""), int(body.get("mb")))
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/storage/clean")
    async def v1_storage_clean(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        age_int = _parse_age_days_strict(body)
        try:
            return await asyncio.to_thread(ctx.search_stats_tier.clean_storage, str(body.get("key") or ""), age_days=age_int)
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/storage/slim/start")
    def v1_storage_slim_start(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Start background refresh-proof lossless local media slimming (orphan/dup removal + WebP transcode)."""
        return ctx.media_slimmer.start_async(on_done=ctx.search_stats_tier.invalidate_storage_cache)

    @router.get("/storage/slim/progress")
    def v1_storage_slim_progress(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "progress": ctx.media_slimmer.get_progress()}

    @router.post("/storage/slim/cancel")
    def v1_storage_slim_cancel(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.media_slimmer.cancel()

    @router.get("/cast/tokens")
    def v1_cast_tokens(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": {"items": ctx.search_stats_tier.list_cast_tokens(user_id=principal.user_id)}}

    @router.post("/cast/tokens")
    async def v1_cast_token_create(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_cast(principal)
        try:
            body = await request.json()
        except Exception:
            body = {}
        base = f"{request.url.scheme}://{request.headers.get('host', '127.0.0.1:8780')}"
        return {"ok": True, "data": ctx.search_stats_tier.create_cast_token(hours=int((body or {}).get("hours") or 12), user_id=principal.user_id, base_url=base)}

    @router.delete("/cast/tokens/{token}")
    def v1_cast_token_del(token: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": {"removed": ctx.search_stats_tier.delete_cast_token(token, user_id=principal.user_id)}}

    @router.post("/crash")
    async def v1_crash(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        return ctx.search_stats_tier.record_crash_report(str(body.get("text") or ""))

    @router.get("/update/manifest")
    def v1_update_manifest(
        request: Request,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip()
        origin = ctx.search_stats_tier.safe_request_origin(
            xf_proto or request.url.scheme,
            request.headers.get("host", ""),
            str(request.base_url),
        )
        return ctx.search_stats_tier.get_update_manifest(origin=origin, signer=ctx.signer)

    @router.post("/radar/poll")
    def v1_radar_poll(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_curate.poll_followed_actors(pool_service=ctx.pool, user_id=principal.user_id)

    # ==================================================================
    # P1-7 & P0-3: Complete /api/v1 Superset (Signed Media, Cast Cover,
    # Facet GIF, Search Misses/Expand & Full Online Subtitle Workbench)
    # ==================================================================

    @router.get("/media/photo/{filename}")
    @router.head("/media/photo/{filename}", include_in_schema=False)
    def v1_media_photo(filename: str, _u: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        p = ctx.media_exp.resolve_photo_path(filename)
        if not p:
            raise HTTPException(status_code=404, detail="Photo not found")
        mt = mimetypes.guess_type(str(p))[0] or "image/jpeg"
        return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=604800"})

    @router.get("/media/highlights/pick/{file_id}/{ms}.jpg")
    def v1_media_hl_pick(file_id: int, ms: int, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> Response:
        require_pick(ctx, _u, file_id, ms)
        p = ctx.media_exp.picks_dir / str(file_id) / f"{ms}.jpg"
        if not p.is_file():
            raise HTTPException(status_code=404, detail="这张截帧的图片暂时不可用。")
        return personal_picture(p, "image/jpeg", False)

    @router.get("/media/highlights/{file_id}/{ms}.jpg")
    def v1_media_hl_frame(file_id: int, ms: int, v: int = 0, rev: str = "",
                          _u: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return preview_picture(ctx, _u, file_id, ms, v, rev)

    @router.get("/media/preview/{file_id}/sprite.jpg")
    def v1_media_prev_sprite(file_id: int, v: int = 0, rev: str = "",
                             _u: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return preview_picture(ctx, _u, file_id, None, v, rev)

    @router.get("/media/tempcover/{canonical_key}.jpg")
    def v1_media_tempcover(canonical_key: str, principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        p = ctx.media_exp.get_temp_cover_path(canonical_key, user_id=principal.user_id)
        if not p:
            raise HTTPException(status_code=404, detail="Temp cover not ready")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

    @router.post("/media/tempcover/{item_id}/capture")
    async def v1_media_tempcover_capture(
        item_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Save a zero-extra-cloud-cost frame captured from the user's player as fallback cover."""
        with ctx.db.catalog_db() as cconn:
            row = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item not found")
        ck = str(row["canonical_key"])
        assert_item_allowed(ctx, principal, canonical_key=ck)
        raw = await request.body()
        return ctx.media_exp.save_captured_temp_cover(ck, raw, user_id=principal.user_id)

    @router.get("/media/studio-logo/{fid}")
    def v1_media_studio_logo(fid: int, _u: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        for ext in (".png", ".jpg", ".gif", ".svg"):
            p = ctx.discovery.photos_dir / f"studio-{fid}{ext}"
            if p.is_file():
                mt = mimetypes.guess_type(str(p))[0] or "image/png"
                return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=604800"})
        raise HTTPException(status_code=404, detail="Studio logo not found")

    @router.post("/facet-gif/{kind}/{key:path}")
    async def v1_facet_gif(kind: str, key: str, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        try:
            data = await asyncio.to_thread(
                ctx.media_exp.build_facet_cover_gif,
                kind,
                key,
                count=int(body.get("count") or 6),
                duration=int(body.get("duration") or 700),
                width=int(body.get("width") or 320),
                user_id=_admin.user_id,
            )
            return {"ok": True, "data": data}
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cast/cover/{canonical_key}")
    def v1_cast_cover(canonical_key: str, principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        if principal.auth_mode != "signed":
            assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        with ctx.db.catalog_db() as cconn:
            row = cconn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item not found")
        raw = str(row["poster_path"] or row["fanart_path"] or "")
        if not raw:
            raise HTTPException(status_code=404, detail="No cover image")
        if raw.startswith(("http://", "https://")):
            from server.media.image_proxy import fetch_remote_image_cached
            res = fetch_remote_image_cached(raw, ctx)
            if not res:
                raise HTTPException(status_code=404, detail="Cover image unavailable")
            p = res[0]
        else:
            p = ctx.resolve_local_media_path(raw)
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Cover file not found")
        rendered = ctx.thumbs.get_or_create(p, tier="thumb_md")
        return FileResponse(rendered.path, media_type=rendered.media_type, headers={"Cache-Control": "public, max-age=604800"})

    @router.get("/search/misses")
    def v1_search_misses(limit: int = 50, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_misses(limit=limit, user_id=principal.user_id)

    @router.delete("/search/misses")
    def v1_search_misses_del(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.delete_search_miss(q, user_id=principal.user_id)

    @router.get("/search/expand")
    def v1_search_expand(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.expand_search(
            q,
            user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    # Full /api/v1/subtitles/* parity (P1-7)
    @router.get("/subtitles/captcha")
    def v1_sub_captcha_get(_u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.javzimu_provider().fetch_captcha()

    @router.post("/subtitles/captcha")
    async def v1_sub_captcha_post(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        cid = str(body.get("captchaId") or "").strip()
        ans = str(body.get("answer") or body.get("code") or "").strip()
        try:
            return await asyncio.to_thread(ctx.subtitles.submit_javzimu_captcha, cid, ans)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="验证码提交失败，请重试") from exc

    @router.post("/subtitles/auto")
    async def v1_sub_auto(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        cks = [str(x).strip() for x in (body.get("canonical_keys") or []) if str(x).strip()]
        if not cks and body.get("canonical_key"):
            cks = [str(body["canonical_key"]).strip()]
        if not cks and body.get("ids"):
            with ctx.db.catalog_db() as cconn:
                for iid in body["ids"]:
                    r = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (int(iid),)).fetchone()
                    if r:
                        cks.append(str(r["canonical_key"]))
        if not cks:
            raise HTTPException(status_code=400, detail="canonical_keys 或 canonical_key 必填")
        for ck in cks:
            assert_item_allowed(ctx, _u, canonical_key=ck)
        return await asyncio.to_thread(
            ctx.subtitles.auto_create_task, cks, min_score=int(body.get("min_score") or 60), lang=str(body.get("lang") or "chs")
        )

    @router.get("/subtitles/auto/tasks")
    def v1_sub_auto_tasks(limit: int = 50, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.auto_list_tasks(limit=limit)

    @router.post("/subtitles/auto/tasks/clear")
    def v1_sub_auto_clear(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.auto_clear_tasks()

    @router.get("/subtitles/auto/task")
    def v1_sub_auto_task(id: int = Query(...), _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.subtitles.auto_get_task(id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/subtitles/auto/task/cancel")
    async def v1_sub_auto_cancel(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        return await asyncio.to_thread(ctx.subtitles.auto_cancel_task, int(body.get("id") or 0))

    @router.get("/subtitles/owned")
    def v1_sub_owned(
        canonical_key: str = "",
        q: str = "",
        limit: int = 200,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return SubtitleAccess(ctx, principal).owned(canonical_key, q=q, limit=limit)

    @router.delete("/subtitles/owned")
    def v1_sub_owned_del(canonical_key: str = Query(...), filename: str = "", sid: str = "", _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_item_allowed(ctx, _u, canonical_key=canonical_key)
        assert_can_edit_meta(_u)
        try:
            return ctx.subtitles.delete_owned(canonical_key, filename, sid=sid)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.post("/subtitles/queue/set")
    async def v1_sub_q_set(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _u, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.queue_set, ck, str(body.get("action") or body.get("state") or "pending"))

    @router.post("/subtitles/queue/clear-dead")
    def v1_sub_q_clear_dead(_u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        return ctx.subtitles.queue_clear_dead()

    @router.post("/subtitles/queue/match")
    async def v1_sub_q_match(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        ck = str(body.get("canonical_key") or "")
        assert_item_allowed(ctx, _u, canonical_key=ck)
        items = body.get("items")
        if not isinstance(items, list):
            search = await asyncio.to_thread(ctx.subtitles.search_online, canonical_key=ck, query=str(body.get("q") or ""))
            items = search.get("items", [])
        return await asyncio.to_thread(ctx.subtitles.queue_match, ck, items)

    @router.post("/subtitles/queue/confirm")
    async def v1_sub_q_confirm(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _u, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.queue_confirm, ck, chosen=body.get("chosen"), version=str(body.get("version") or ""))

    @router.get("/subtitles/versions")
    def v1_sub_versions(canonical_key: str = "", _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return SubtitleAccess(ctx, _u).versions(canonical_key)

    @router.post("/subtitles/local")
    async def v1_sub_local(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        source = str(body.get("source_id", 0))
        if not source.isdecimal() or len(source) > 18:
            raise HTTPException(422, "请重新选择播放版本。")
        return await asyncio.to_thread(
            SubtitleAccess(ctx, _u).load,
            str(body.get("canonical_key") or ""), str(body.get("filename") or ""), int(source),
        )

    @router.post("/subtitles/import")
    async def v1_sub_import(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _u, canonical_key=ck)
        try:
            return await asyncio.to_thread(
                ctx.subtitles.import_subtitle_base64,
                content_b64=str(body.get("content") or body.get("data") or ""),
                filename=str(body.get("filename") or body.get("name") or "subtitle.srt"),
                canonical_key=ck,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail="字幕导入失败，请检查文件格式") from exc

    @router.post("/subtitles/url")
    async def v1_sub_url(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_u)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        ck = str(body.get("canonical_key") or "")
        if ck:
            assert_item_allowed(ctx, _u, canonical_key=ck)
        try:
            return await asyncio.to_thread(
                ctx.subtitles.import_subtitle_url,
                url=str(body.get("url") or ""),
                canonical_key=ck,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="字幕链接拉取失败，请检查地址后重试") from exc

    @router.get("/subtitles/choice")
    def v1_sub_choice_get(canonical_key: str = Query(...), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return SubtitleAccess(ctx, principal).choice(canonical_key)

    @router.put("/subtitles/choice")
    async def v1_sub_choice_put(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        return SubtitleAccess(ctx, principal).select(
            str(body.get("canonical_key") or ""), str(body.get("subtitle_id") or ""),
            disabled=body.get("disabled") is True,
        )

    @router.get("/subtitle/{sid}")
    @router.head("/subtitle/{sid}", include_in_schema=False)
    def v1_sub_content(sid: str, format: str = "", _u: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return SubtitleAccess(ctx, _u).content(sid, format)

    return router
