"""M3.5 Thin `/api/user/*` Compatibility Router for Legacy HarmonyOS (`amane-hap`) & Desktop Clients.

All logic delegates directly to `server/domains/*` & `server/ai/subtitles.py` (zero duplicate business logic).
Security invariants enforced:
  - NEVER opens URL `?token=` auth.
  - Streams return short-lived HMAC signed AVera playback URLs.
  - Only explicit read-only `CAST_PATHS` accept `?ct=<32hex>` cast tokens for DLNA/external players.
"""

from __future__ import annotations

import asyncio

import datetime as dt
import json as _json
import mimetypes

import httpx
from PIL import Image
import re
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import parse_qsl, unquote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, StrictBool

from server.api.v1.m3_router import RadarSyncPayload, mount_ai_routes
from server.api.v1.router import assert_memory_item, get_ctx, require_admin, require_user
from server.ai import chapter_voice, story_shelf
from server.ai.subtitle_access import SubtitleAccess
from server.auth import AuthPrincipal, SESSION_COOKIE_NAME
from server.config import VERSION
from server.context import AppContext
from server.db.connection import utc_now_iso
from server.domains.discovery import stable_facet_id
from server.domains.query_builder import BadFilterError
from server.ingest.inventory import owned_condition
from server.media import scene_art, story_art
from server.media.cloud_guard import get_cloud_mount_scope, is_library_cloud_mount
from server.media.streaming import direct_play_response
from server.api.v1.personal_memory import EditNote, EditStars, NoteBaseline, personal_picture, require_pick, preview_picture
from server.rbac import assert_can_cast, assert_can_download, assert_can_edit_meta, assert_can_use_ai, assert_item_allowed, assert_source_allowed, resolve_allowed_library_keys


class VisualChannelEdit(BaseModel, extra="forbid"):
    name: str
    prompt_text: str


class VisualChannelVisibility(BaseModel, extra="forbid"):
    hidden: StrictBool


def _sign_fn(ctx: AppContext):
    return lambda iid: ctx.sign_media_urls(iid)


def _sign_play_fn(ctx: AppContext):
    return lambda sid: ctx.sign_media_urls(0, source_id=sid)


def stream_choice_key(ctx: AppContext, principal: AuthPrincipal, ck: str, raw: str, *, hide_invalid: bool = False) -> str:
    from server.domains import playback_history

    if not raw:
        return ""
    try:
        return playback_history.check_source(ctx.db, ck, raw, resolve_allowed_library_keys(ctx, principal))[0]
    except ValueError as exc:
        if hide_invalid:
            return ""
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def resolve_ck_by_id(ctx: AppContext, item_id: int, user_id: int | None = None) -> tuple[int, str]:
    """Resolve item_id -> (canonical catalog_items.id, canonical_key) safely without dual-ID collision.

    Exact `catalog_items.id` match always takes priority; `legacy_metadata_id` fallback is used
    ONLY when no row has `id == item_id`, preventing newly created items from colliding with migrated IDs.
    """
    from server.domains.catalog_removal import retired
    from server.db.personal_catalog import FIRST_PERSONAL_ID, resolve_id
    if item_id >= FIRST_PERSONAL_ID:
        if user_id is None:
            raise HTTPException(404, "当前操作需要实际片源。")
        with ctx.db.catalog_for_user(user_id) as cconn:
            row = cconn.execute("SELECT id,canonical_key FROM catalog_items WHERE id=?",
                                (resolve_id(cconn, user_id, item_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "未找到这部作品。")
        return int(row["id"]), str(row["canonical_key"])
    with ctx.db.catalog_db() as cconn:
        row = cconn.execute("SELECT id, canonical_key FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
        if row is None and retired(cconn, item_id):
            raise HTTPException(404, "这条资料已删除，请返回片库刷新。")
        if row is None:
            row = cconn.execute(
                "SELECT id, canonical_key FROM catalog_items WHERE legacy_metadata_id = ? ORDER BY id ASC LIMIT 1",
                (item_id,),
            ).fetchone()
    if row is None:
        return item_id, f"LEGACY-ID-{item_id}"
    return int(row["id"]), str(row["canonical_key"])


def require_user_or_cast(request: Request, ctx: AppContext = Depends(get_ctx)) -> AuthPrincipal:
    """Allow HMAC ?exp=&sig=, valid ?ct=<32hex> cast token, or standard auth on read-only media GET/HEAD paths."""
    if "token" in request.query_params:
        raise HTTPException(status_code=401, detail="URL query ?token= authentication is disabled")
    if request.method.upper() in ("GET", "HEAD"):
        exp_raw = request.query_params.get("exp", "").strip()
        sig = request.query_params.get("sig", "").strip()
        if exp_raw.isdigit() and sig:
            kept = [
                (k, v)
                for k, v in parse_qsl(request.url.query, keep_blank_values=True)
                if k not in ("exp", "sig")
            ]
            res_path = request.url.path + (f"?{urlencode(kept)}" if kept else "")
            if ctx.signer.verify(res_path, int(exp_raw), sig):
                if "reader" in request.query_params and (
                    request.headers.get("authorization") or request.cookies.get(SESSION_COOKIE_NAME)
                ):
                    caller = ctx.auth.authenticate_request(request, enforce_csrf=False)
                    if request.query_params["reader"] != str(caller.user_id):
                        raise HTTPException(403, "账号已切换，请重新打开这一章。")
                    return caller
                return AuthPrincipal(user_id=1, username="signed_media", role="viewer", auth_mode="signed", scope="read")
            raise HTTPException(status_code=403, detail="Media URL signature expired or invalid")
        ct = request.query_params.get("ct", "").strip()
        if ct:
            token = ctx.search_stats_tier.validate_cast_token(ct)
            if not token:
                raise HTTPException(status_code=401, detail="Cast token expired or invalid")
            with ctx.db.user_db() as uconn:
                owner = uconn.execute("SELECT * FROM users WHERE id = ?", (token["user_id"],)).fetchone()
            if not owner or owner["is_disabled"]:
                raise HTTPException(status_code=401, detail="Cast token owner is unavailable")
            if not owner["can_cast"]:
                raise HTTPException(status_code=403, detail="Cast permission revoked")
            principal = ctx.auth._row_to_principal(owner, auth_mode="cast", scope="read")
            principal.cast_canonical_key = str(token.get("canonical_key") or "")
            principal.cast_item_id = int(token["item_id"]) if token.get("item_id") else None
            return principal
    return ctx.auth.authenticate_request(request, enforce_csrf=False)


class _Reading(NamedTuple):
    uid: int
    allowed: set[str] | None
    edition: story_art.LocalEdition | None

    @property
    def revision(self) -> str:
        return self.edition.revision if self.edition else "still"

    @property
    def binding(self) -> str:
        return f"reader={self.uid}&rev={self.revision}"


def _reading(ctx, principal, cid, ck, reader=0, revision="") -> _Reading:
    # A signed media URL can omit the session, but never grants a permanent library scope.
    if principal.auth_mode == "signed":
        if not revision or not 0 < reader < 2**63:
            raise HTTPException(403, "插图链接已更新，请重新打开这一章。")
        uid = reader
    else:
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        uid = principal.user_id
    with ctx.db.user_db() as db:
        owner = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not owner or owner["is_disabled"] or (principal.auth_mode == "cast" and not owner["can_cast"]):
        raise HTTPException(403, "当前账号已无法查看，请重新登录。")
    current = ctx.auth._row_to_principal(owner, auth_mode="read", scope="read")
    assert_item_allowed(ctx, current, item_id=cid, canonical_key=ck)
    allowed = resolve_allowed_library_keys(ctx, current)
    scope = _Reading(uid, allowed, story_art.local_edition(ctx, cid, ck, allowed, uid))
    if revision and scope.revision != revision:
        raise HTTPException(409, "片源已变化，请重新打开这一章。")
    return scope


def _recheck(ctx, principal, cid, ck, old: _Reading) -> None:
    if _reading(ctx, principal, cid, ck, old.uid, old.revision) != old:
        raise HTTPException(409, "可用片源已变化，请重新打开这一章。")


def annotation_list(ctx: AppContext, principal: AuthPrincipal, ck: str, file: str) -> dict[str, Any]:
    assert_item_allowed(ctx, principal, canonical_key=ck)
    try:
        return ctx.media_exp.list_annotations(
            ck, file_key=file, user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def write_annotation(
    ctx: AppContext, principal: AuthPrincipal, ck: str, request: Request, aid: int | None = None,
) -> dict[str, Any]:
    assert_item_allowed(ctx, principal, canonical_key=ck)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="弹幕参数格式无效") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="弹幕参数格式无效")
    allowed = resolve_allowed_library_keys(ctx, principal)
    fk = body.get("file_key", "")
    try:
        if aid is not None:
            return ctx.media_exp.assign_annotation_version(
                ck, aid, file_key=fk, user_id=principal.user_id, allowed_library_keys=allowed,
            )
        return ctx.media_exp.add_annotation(
            ck, body=body.get("body"), text=body.get("text"),
            t_ms=body.get("t_ms"), t=body.get("t"), time_sec=body.get("time_sec"),
            file_key=fk, user_id=principal.user_id, allowed_library_keys=allowed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def mount_m35_compat_routes(router: APIRouter) -> None:
    """Attach all M3.5a / M3.5b / M3.5c `/api/user/*` compat routes onto the `/api/user` APIRouter."""
    mount_ai_routes(router, compat=True)

    # ==================================================================
    # High-Priority Public Endpoints (`ping`, `upstream`, `extensions`, `daily`, `banners`, `shorts`)
    # ==================================================================

    @router.get("/ping")
    def compat_ping() -> dict[str, Any]:
        """Unauthenticated LAN/WAN connectivity probe required by HarmonyOS `amane-hap` Store.ets."""
        return {"ok": True, "version": VERSION, "time": utc_now_iso(), "engine": "avera"}

    @router.get("/upstream")
    def compat_upstream(_user: AuthPrincipal = Depends(require_user)) -> dict[str, Any]:
        """Healthy standalone compat stub (AVera has zero dependency on legacy :8000 upstream)."""
        return {
            "base": "avera.local",
            "data_dir": "",
            "config": True,
            "reachable": True,
            "version": VERSION,
            "caps": {"trailer": False, "actor_alias": True, "mosaic": True, "resources": True},
            "degraded": [],
            "checked_at": utc_now_iso(),
        }

    @router.get("/extensions")
    def compat_extensions(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        loaded = [p["plugin_id"] for p in ctx.plugins.list_plugins() if p.get("enabled")]
        builtin_ext = ["actors", "collections", "facets", "highlights", "ratings", "stills", "subtitles", "watch_later"]
        return {"items": list(dict.fromkeys(builtin_ext + loaded)), "version": VERSION}

    @router.get("/daily")
    def compat_daily_get(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cfg = ctx.discovery.get_daily_config(user_id=principal.user_id)
        return {**cfg, "profile": {"seeds": 0, "actors": 0, "tags": 0}}

    @router.put("/daily")
    @router.post("/daily")
    async def compat_daily_set(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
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
    def compat_banners(
        limit: int = Query(default=12, ge=1, le=24),
        day: str = "",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.discovery.build_banners(
            limit=limit,
            day=day,
            user_id=principal.user_id,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/recommend")
    def compat_recommend(
        limit: int = Query(default=20, ge=1, le=60),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        recs = ctx.search_curate.build_daily_recommendations(
            limit=limit,
            user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        return {"items": recs}

    @router.get("/shorts")
    def compat_shorts(
        limit: int = Query(default=20, ge=1, le=60),
        dur: int = Query(default=15, ge=5, le=60000),
        seed: int = Query(default=0),
        group_key: str = Query(default=""),
        content_type: str = Query(default=""),
        mode: str = Query(default="highlights"),
        creator_id: int = Query(default=0, ge=0),
        play_full: bool = Query(default=False),
        max_dur_sec: int = Query(default=0, ge=0),
        allow_cloud: bool = Query(default=False),
        pool: str = Query(default=""),
        plib: str = Query(default=""),
        ptag: str = Query(default=""),
        pactor: str = Query(default=""),
        pyear_from: int = Query(default=0),
        pyear_to: int = Query(default=0),
        pmin_score: float = Query(default=0.0),
        pstate: str = Query(default=""),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        # Legacy clients use seconds (5..60); if ms >= 1000 is passed, auto-convert to seconds (P0-7)
        dur_sec = max(5, min(60, int(round(dur / 1000.0)) if dur >= 1000 else int(dur)))
        group_ids = None
        if group_key.strip():
            from server.domains.group_scope import resolve_group_scope
            group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        feed = ctx.shorts.build_feed(
            limit=limit,
            dur_sec=dur_sec,
            seed=seed,
            group_key=group_key,
            group_item_ids=group_ids,
            content_type=content_type,
            mode=mode,
            creator_id=creator_id,
            play_full=play_full,
            max_dur_sec=max_dur_sec,
            user_id=principal.user_id,
            allow_cloud=allow_cloud,
            pool=pool,
            plib=plib,
            ptag=ptag,
            pactor=pactor,
            pyear_from=pyear_from,
            pyear_to=pyear_to,
            pmin_score=pmin_score,
            pstate=pstate,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        items = []
        for it in feed.get("items") or []:
            iid = int(it.get("id") or 0)
            sid = int(it.get("source_id") or 0)
            start_sec = int(it.get("start_sec") if it.get("start_sec") is not None else round(int(it.get("start_ms") or 0) / 1000.0))
            items.append({
                "meta_id": iid,
                "canonical_key": it.get("canonical_key", ""),
                "file_id": sid,
                "file_key": f"f{sid}" if sid > 0 else "",
                "start": start_sec,
                "dur": int(it.get("duration_sec", dur_sec)),
                "content_type": str(it.get("content_type") or ""),
                "full_play": bool(it.get("full_play", False)),
                "play_direct": it.get("play_direct", ""),
                "play_remux": it.get("play_remux", ""),
                "cover": it.get("cover", ""),
                "score": float(it.get("score") or 0.8),
                "skin": 0.0,
                "scored": 1,
                "pref": float(it.get("pref") or 0.5),
                "number": it.get("number", ""),
                "title": it.get("title", ""),
                "chapter_title": it.get("chapter_title", ""),
                "runtime": int(it.get("runtime_sec") or 0),
                "runtime_sec": int(it.get("runtime_sec") or 0),
                "poster": it.get("poster", ""),
                "actor": it.get("actor", ""),
                "actor_id": int(it.get("actor_id") or 0),
                "actor_img": it.get("actor_img", ""),
                "cues": it.get("cues") or [],
                "palette": it.get("palette") or None,
                "wave_slot": it.get("wave_slot", "mid"),
                "hardsub": bool(it.get("hardsub", False)),
            })
        return {"ok": True, "items": items, "pending": 0, "scan_version": 2}

    # ==================================================================
    # M3.5a: History Delete, Item Relations, Meta Override, Facets, Virtual Facets, Actors, Curation
    # ==================================================================

    @router.delete("/history")
    def compat_history_clear(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.clear_history(user_id=principal.user_id)

    @router.delete("/history/{item_id}")
    def compat_history_del(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return ctx.discovery.delete_history(ck, user_id=principal.user_id)

    @router.get("/item/{item_id}/similar")
    def compat_item_similar(item_id: int, limit: int = 12, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.discovery.get_item_similar(
            ck, limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/item/{item_id}/siblings")
    def compat_item_siblings(item_id: int, limit: int = 40, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.discovery.get_item_siblings(
            ck, limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/item/{item_id}/facets")
    def compat_item_facets(item_id: int, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, _user.user_id)
        assert_item_allowed(ctx, _user, item_id=item_id, canonical_key=ck)
        try:
            owner = _user.user_id if _user.auth_mode not in ("scoped_token", "cast") else 0
            return ctx.discovery.get_item_facets(ck, user_id=owner, sign_fn=_sign_fn(ctx))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/item/{item_id}/cast")
    def compat_item_cast(item_id: int, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, _user.user_id)
        assert_item_allowed(ctx, _user, item_id=item_id, canonical_key=ck)
        return ctx.discovery.get_item_cast(ck, user_id=_user.user_id)

    def _chapter_frame_response(ctx, cid, ck, idx, principal, reader, rev, t_ms, slot, still) -> Response:
        """A cached image needs the same library and edition checks as a fresh one."""
        scope = _reading(ctx, principal, cid, ck, reader, rev)
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        target_ms = max(0, min(86_400_000, t_ms))
        if not target_ms and not rev:
            chapters = (ctx.subtitles.get_chapters(ck, user_id=scope.uid) or {}).get("chapters") or []
            hit = next((c for c in chapters if int(c.get("idx") or 0) == idx), None)
            if hit is None and 1 <= idx <= len(chapters):
                hit = chapters[idx - 1]
            if hit:
                target_ms = int(hit.get("thumb_ms") or hit.get("quote_ms") or hit.get("start_ms") or 0)
        if scope.edition and not still:
            frame = scene_art.snap_local_frame(ctx, cid, target_ms, edition=scope.edition)
            _recheck(ctx, principal, cid, ck, scope)
            if frame:
                return FileResponse(frame, media_type="image/jpeg", headers=headers)
        with ctx.db.catalog_db() as db:
            item = db.execute("SELECT poster_path,fanart_path,extrafanart_json FROM catalog_items WHERE id=?",
                              (cid,)).fetchone()
        if item:
            try:
                _, roots = get_cloud_mount_scope(ctx.db)
            except (TypeError, ValueError, AttributeError) as exc:
                raise HTTPException(404, "无法核对片库位置，可继续阅读或检查片库设置。") from exc
            stills = scene_art.still_refs(item["extrafanart_json"])
            if stills:
                pos = (max(0, idx - 1) * 3 + max(0, slot)) % len(stills)
                stills = [stills[pos], stills[0]]
            for raw in dict.fromkeys([*stills, item["fanart_path"], item["poster_path"]]):
                if not raw:
                    continue
                if raw.startswith(("http://", "https://")):
                    _recheck(ctx, principal, cid, ck, scope)
                    return RedirectResponse(ctx.public_image_url(raw), status_code=302, headers=headers)
                path = story_art.local_art(ctx, raw, roots, scope.allowed)
                if path:
                    _recheck(ctx, principal, cid, ck, scope)
                    return FileResponse(path, media_type=mimetypes.guess_type(str(path))[0] or "image/jpeg",
                                        headers=headers)
        raise HTTPException(404, "本章暂无可用画面，可继续阅读或稍后重试。")

    @router.get("/chapters/{item_id}/thumb/{idx}")
    def compat_chapter_thumb(
        item_id: int,
        idx: int,
        t: int = 0,
        scene: bool = False,
        still: bool = False,
        reader: int = 0,
        rev: str = "",
        principal: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        if scene:
            if principal.auth_mode != "signed":
                assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
            hit = scene_art.scene_image(ctx, cid, idx, t)
            if not hit:
                raise HTTPException(status_code=404, detail="此桥段暂时没有可用画面")
            return FileResponse(hit[0], media_type=hit[1], headers={"Cache-Control": "private, max-age=86400"})
        return _chapter_frame_response(ctx, cid, ck, idx, principal, reader, rev, t, 0, still)

    @router.get("/chapters/{item_id}/frame/{idx}")
    def compat_chapter_frame(
        item_id: int,
        idx: int,
        slot: int = 0,
        t: int = 0,
        still: bool = False,
        reader: int = 0,
        rev: str = "",
        principal: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        return _chapter_frame_response(ctx, cid, ck, idx, principal, reader, rev, t, slot, still)

    @router.get("/palette/{item_id}")
    def compat_item_palette(item_id: int, response: Response, principal: AuthPrincipal = Depends(require_user),
                            ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        if not 0 < item_id < 2**63:
            raise HTTPException(404, "未找到这部作品。")
        cid, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        # A missing legacy ID can resolve to a synthetic key that still has cached data.
        with ctx.db.catalog_for_user(principal.user_id) as db:
            if not db.execute("SELECT 1 FROM catalog_items WHERE id=? AND canonical_key=?", (cid, ck)).fetchone():
                raise HTTPException(404, "未找到这部作品。")
        assert_item_allowed(ctx, principal, canonical_key=ck)
        palette = ctx.palettes.get_or_extract(ck)
        # A cache miss with no local artwork returns an undated service default.
        if not (palette.get("cached") or palette.get("updated_at")) or not re.fullmatch(
                r"#[0-9a-fA-F]{6}", palette.get("dominant") or ""):
            return {"palette": None}
        return {"palette": palette}

    @router.get("/chapters/{item_id}")
    def compat_get_chapters(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        res = ctx.subtitles.get_chapters(ck, user_id=principal.user_id)
        llm_cfg = ctx.llm.is_configured("plot_split")
        if not res:
            return {
                "ok": True,
                "metadata_id": cid,
                "canonical_key": ck,
                "status": "none",
                "summary": "",
                "tags": [],
                "ai_tags": [],
                "chapters": [],
                "llm_configured": llm_cfg,
                "error": "",
            }
        raw_tags = [str(t) for t in (res.get("ai_tags") or []) if str(t).strip()]
        status = str(res.get("status") or "ok")
        err_msg = "有效中文字幕不足，暂无法生成剧情章节" if status == "no_plot" else ""
        from server.ai.subtitles import filter_non_story_edge_chapters

        raw_chapters = filter_non_story_edge_chapters(list(res.get("chapters") or []), re_index=False)
        enriched_chapters: list[dict[str, Any]] = []
        scope = _reading(ctx, principal, cid, ck)
        for pos, raw_ch in enumerate(raw_chapters, 1):
            ch = dict(raw_ch)
            ch_idx = int(ch.get("idx") or pos)
            ch["idx"] = ch_idx
            tms = int(ch.get("thumb_ms") or ch.get("quote_ms") or ch.get("start_ms") or 0)
            ch["thumb"] = ctx.public_image_url(
                f"/api/user/chapters/{cid}/thumb/{ch_idx}?t={tms}&v={story_art.FRAME_VERSION}&{scope.binding}"
            )
            enriched_chapters.append(ch)
        return {
            "ok": True,
            "metadata_id": cid,
            "canonical_key": ck,
            "status": status,
            "summary": str(res.get("summary") or ""),
            "tags": [{"id": idx, "name": t} for idx, t in enumerate(raw_tags, 1)],
            "ai_tags": raw_tags,
            "chapters": enriched_chapters,
            "llm_configured": llm_cfg,
            "updated_at": str(res.get("updated_at") or ""),
            "error": err_msg,
        }

    @router.get("/writing")
    def writing_activity(response: Response, principal: AuthPrincipal = Depends(require_user),
                         ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        return {"items": ctx.writing_activity.list(ctx, principal)}

    @router.post("/writing/seen-all")
    def read_all_writing_notices(response: Response, principal: AuthPrincipal = Depends(require_user),
                                 ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        return ctx.writing_activity.acknowledge_all(ctx, principal)

    @router.post("/writing/{ticket}/seen")
    def read_writing_notice(ticket: str, response: Response, principal: AuthPrincipal = Depends(require_user),
                            ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        return ctx.writing_activity.acknowledge(ctx, principal, ticket)

    @router.get("/story/{item_id}")
    def compat_get_story(
        item_id: int,
        style: str = "ultimate",
        regen: int = 0,
        auto: int = 0,
        previous: bool = False,
        alongside: bool = False,
        voices: bool = False,
        read_only: bool = False,
        revision: str = "",
        deferred: bool = False,
        resume_job: str = "",
        wait_for: str = "",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        eff_style = style.strip() or "ultimate"
        if (previous or read_only) and regen:
            raise HTTPException(status_code=400, detail="阅读旧稿时不能发起重写。")
        if resume_job:
            if regen or previous or wait_for or not read_only:
                raise HTTPException(400, "从写作记录打开时只能阅读这一稿。")
            res = ctx.writing_activity.open(ctx, principal, resume_job, cid, ck, alongside)
        elif wait_for:
            if regen or previous:
                raise HTTPException(status_code=400, detail="查询写作进度不能同时重写或切换稿件。")
            res = ctx.subtitles.story_jobs.poll(wait_for, ck, principal.user_id)
            if res.get("reopen"):
                saved = ctx.subtitles.read_story(ck, style=res["reopen"], alongside=alongside)
                res = {**saved, "cached": res["cached"], "warning": res["warning"],
                       "rewrite_failed": res["rewrite_failed"]}
        else:
            res = ctx.subtitles.read_story(
                ck, style=eff_style, auto_prefer_cached=bool(auto), previous=previous, alongside=alongside
            )
            if (deferred and not regen and not res.get("ok") and not read_only and not previous
                    and ctx.writing_activity.needs_confirmation(principal.user_id, ck, eff_style)):
                res = dict(ok=False, detail="近期写作未留下可用的这一稿。请在写作记录中核对，再次生成会使用模型额度。")
            elif regen or (not res.get("ok") and not (read_only or previous)):
                assert_can_use_ai(ctx, principal)
                res = ctx.subtitles.get_or_generate_story(
                    ck, style=eff_style, regenerate=bool(regen), auto_prefer_cached=bool(auto),
                    user_id=principal.user_id, alongside=alongside, revision=revision, deferred=deferred,
                )
        def _normalize_story_pages(
            raw_pages_in: list[dict[str, Any]],
            init_title: str,
            init_epigraph: str,
            *,
            attach_clips: bool = False,
        ) -> tuple[list[dict[str, Any]], str, str]:
            clip_positions: set[int] = set()
            clip_ver = 1
            pick_clip_ms = None
            scope = _reading(ctx, principal, cid, ck)
            missing, untimed = story_art.story_timing(ctx, ck, raw_pages_in, scope)
            if missing or untimed:
                note = story_art.TIMING_WARNING
                res["warning"] = " ".join(filter(None, [res.get("warning"), note]))
            if attach_clips and raw_pages_in and scope.edition and not untimed:
                from server.media.live_portrait import (
                    STORY_CLIP_VERSION,
                    pick_story_clip_ms,
                    select_story_clip_positions,
                )
                clip_ver = STORY_CLIP_VERSION
                pick_clip_ms = pick_story_clip_ms
                clip_positions = select_story_clip_positions(raw_pages_in)
            out_pages: list[dict[str, Any]] = []
            st_title = init_title
            st_epi = init_epigraph
            for pos, raw_pg in enumerate(raw_pages_in, 1):
                pg = dict(raw_pg)
                p_idx = int(pg.get("idx") or pg.get("page") or pos)
                s_ms, e_ms = story_art.chapter_range(pg)
                if not st_title and pg.get("_story_title"):
                    st_title = str(pg.get("_story_title"))
                if not st_epi and (pg.get("_epigraph") or pg.get("epigraph")):
                    st_epi = str(pg.get("_epigraph") or pg.get("epigraph"))
                times = story_art.frame_slots(pg, s_ms, e_ms) if scope.edition else (s_ms,) * 3
                if scope.edition and scope.edition.duration and max(times) >= scope.edition.duration * 1000:
                    times = (s_ms,) * 3
                if pos in missing or untimed:
                    times = (0,) * 3
                pg["idx"] = p_idx
                pg["start_ms"] = s_ms
                pg["end_ms"] = e_ms or (s_ms + 60000)
                pg["title"] = str(pg.get("title") or f"第 {p_idx} 幕")
                pg["quote"] = str(pg.get("quote") or pg.get("quote_text") or "")
                suffix = f"v={story_art.FRAME_VERSION}&{scope.binding}"
                if pos in missing:
                    suffix += "&still=1"
                if untimed:
                    # All slots share the same non-chapter preview of the selected film.
                    pg["thumb"] = ctx.public_image_url(f"/api/user/chapters/{cid}/thumb/0?t=0&{suffix}")
                    pg["frames"] = [pg["thumb"]] * 3
                else:
                    pg["thumb"] = ctx.public_image_url(f"/api/user/chapters/{cid}/thumb/{p_idx}?t={times[0]}&{suffix}")
                    pg["frames"] = [
                        ctx.public_image_url(f"/api/user/chapters/{cid}/frame/{p_idx}?slot={i}&t={ms}&{suffix}")
                        for i, ms in enumerate(times)
                    ]
                if pos not in missing and pick_clip_ms is not None:
                    hero_clip_ms = pick_clip_ms(pg, times, float(scope.edition.duration or 0))
                    clip_slots = [hero_clip_ms, *times[1:]]
                    pg["frame_clips"] = [
                        ctx.public_image_url(
                            f"/api/user/story/{cid}/clip/{p_idx}?t={ms}&v={clip_ver}&{scope.binding}"
                        )
                        if (not scope.edition.duration or ms < scope.edition.duration * 1000)
                        else ""
                        for ms in clip_slots
                    ]
                    if (pos - 1) in clip_positions and pg["frame_clips"][0]:
                        pg["clip"] = pg["frame_clips"][0]
                        pg["clip_ms"] = hero_clip_ms
                    else:
                        pg.pop("clip", None)
                        pg.pop("clip_ms", None)
                else:
                    pg.pop("clip", None)
                    pg.pop("clip_ms", None)
                    pg.pop("frame_clips", None)
                out_pages.append(pg)
            return out_pages, st_title, st_epi

        if res.get("pending"):
            raw_pending = list(res.get("pages") or [])
            if raw_pending:
                norm_pending, pend_title, pend_epi = _normalize_story_pages(
                    raw_pending, str(res.get("story_title") or ""), str(res.get("epigraph") or "")
                )
                return {
                    **res,
                    "metadata_id": cid,
                    "title": pend_title,
                    "story_title": pend_title,
                    "epigraph": pend_epi,
                    "pages": norm_pending,
                }
            return {**res, "metadata_id": cid}
        if not res.get("ok"):
            return {
                "ok": False,
                "metadata_id": cid,
                "canonical_key": ck,
                "style": str(res.get("style") or style),
                "title": "",
                "pages": [],
                "error": str(res.get("detail") or "暂无可用视觉轻小说章节"),
                **({"state": res["state"]} if resume_job and res.get("state") else {}),
                "llm_configured": ctx.llm.is_configured("story"),
            }
        if voices and not previous:
            chapter_voice.decorate(ctx.db, res, principal.user_id)
        norm_pages, story_title, epigraph = _normalize_story_pages(
            list(res.get("pages") or []),
            str(res.get("story_title") or ""),
            str(res.get("epigraph") or ""),
            attach_clips=True,
        )
        return {
            "ok": True,
            "metadata_id": cid,
            "canonical_key": ck,
            "style": str(res.get("style") or style),
            "title": story_title,
            "story_title": story_title,
            **({"resume_chapter": res["resume_chapter"]} if res.get("resume_chapter") else {}),
            "epigraph": epigraph,
            "word_count": (sum(len("".join(str(p.get("narration") or "").split())) for p in norm_pages)
                           if res.get("voice_revision") else int(res.get("word_count") or 0)),
            **({"voice_revision": res["voice_revision"]} if res.get("voice_revision") else {}),
            "novelized": bool(res.get("novelized", True)),
            **({"warning": res["warning"]} if res.get("warning") else {}),
            "available_styles": list(res.get("available_styles") or []),
            "reading": res.get("reading") or "",
            "active_revision": res.get("active_revision") or "",
            "previous_revision": res.get("previous_revision") or "",
            "previous": bool(res.get("previous")),
            "can_swap": bool(principal.effective_can_edit_meta),
            "rewrite_failed": bool(res.get("rewrite_failed")),
            "cached": bool(res.get("cached", False)),
            "pages": norm_pages,
            "updated_at": str(res.get("updated_at") or ""),
            "llm_configured": ctx.llm.is_configured("story"),
        }

    @router.post("/story/{item_id}/voice")
    def compat_chapter_voice(
        item_id: int, body: dict[str, Any], principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        position = body.get("position")
        if type(position) is not int or not 1 <= position <= 10000:
            raise HTTPException(status_code=400, detail="请从正在阅读的章节选择视角。")
        reader = chapter_voice.Reading(principal.user_id, ck, str(body.get("style")), str(body.get("revision")))
        try:
            return chapter_voice.change(
                ctx.subtitles, reader, position, str(body.get("pov")), str(body.get("voice_revision")),
                write=body.get("write") is True, permit=lambda: assert_can_use_ai(ctx, principal),
            )
        except chapter_voice.Changed as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except chapter_voice.Missing as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/story/{item_id}/voice")
    def compat_chapter_progress(
        item_id: int, wait_for: str, principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        return ctx.subtitles.story_jobs.poll(wait_for, "@voice/" + ck, principal.user_id)

    @router.post("/story/{item_id}/swap")
    def compat_story_swap(
        item_id: int, body: dict[str, str], principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        assert_can_edit_meta(principal)
        with ctx.db.user_db() as conn:
            swapped = story_shelf.swap(conn, ck, body.get("style", ""), body.get("active_revision", ""),
                                       body.get("previous_revision", ""))
        if not swapped:
            raise HTTPException(status_code=409, detail="两稿已经变动，请重新打开对照。")
        return {"ok": True}

    @router.get("/story/{item_id}/export")
    def compat_export_story(
        item_id: int,
        style: str = "ultimate",
        format: str = "html",
        illustrated: bool = False,
        plot_only: int = 0,
        previous: bool = False,
        revision: str = "",
        voice_revision: str = "",
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)

        def artwork(pages):
            scope = _reading(ctx, principal, cid, ck)
            missing, untimed = story_art.story_timing(ctx, ck, pages, scope)
            art = story_art.collect(ctx, cid, pages, scope.allowed, edition=scope.edition, skip=missing, untimed=untimed)
            _recheck(ctx, principal, cid, ck, scope)
            return art

        try:
            body, mime, filename = ctx.subtitles.export_story(
                ck,
                style=style.strip() or "ultimate",
                fmt=format,
                plot_only=bool(plot_only),
                previous=previous,
                revision=revision,
                voice_revision=voice_revision,
                user_id=principal.user_id,
                illustrated=illustrated,
                artwork=artwork,
            )
        except story_art.NoIllustration as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except chapter_voice.Changed as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(
            content=body.encode("utf-8"),
            media_type=mime,
            headers={"Content-Disposition": f'attachment; filename="{filename}"',
                     "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/story/{item_id}/clip/{idx}")
    @router.head("/story/{item_id}/clip/{idx}", include_in_schema=False)
    def compat_story_clip(
        item_id: int,
        idx: int,
        t: int = 0,
        v: int = 1,
        reader: int = 0,
        rev: str = "",
        principal: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.live_portrait import generate_story_clip

        cid, ck = resolve_ck_by_id(ctx, item_id)
        scope = _reading(ctx, principal, cid, ck, reader, rev)
        if not scope.edition:
            raise HTTPException(404, "本章没有可用的本地片源，请使用静态插图。")
        # Reject previously issued preview links when there is no longer a timeline.
        from server.ai.chapter_scope import chapter_row
        with ctx.db.user_db() as db:
            row, ambiguous = chapter_row(ctx.db, db, ck, scope.uid, source_id=scope.edition.sid, allowed=scope.allowed)
        if ambiguous and (not row or row["status"] != "ok"):
            raise HTTPException(404, "本章动图暂不可用，请使用静态插图。")
        safe_ms = max(0, min(86_400_000, int(t)))
        res = generate_story_clip(ctx.db, ctx.discovery.assets_dir, cid, safe_ms, allowed_keys=scope.allowed,
                                  source_id=scope.edition.sid, expected_revision=scope.revision)
        _recheck(ctx, principal, cid, ck, scope)
        if not res.get("ok"):
            if res.get("reason") == "busy":
                return Response(status_code=503, headers={"Cache-Control": "no-store", "Retry-After": "3"})
            raise HTTPException(404, "本章动图暂不可用，请使用静态插图。")
        clip_path = Path(res["path"])
        media_type = str(res.get("media_type") or ("video/mp4" if clip_path.suffix.lower() == ".mp4" else "image/webp"))
        return FileResponse(
            clip_path,
            media_type=media_type,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.post("/chapters/analyze")
    async def compat_analyze_chapters(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_use_ai(ctx, principal)
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        raw_ck = str(body.get("canonical_key") or "").strip()
        raw_id = int(body.get("metadata_id") or body.get("id") or 0)
        force = bool(body.get("force", False))
        if raw_ck and raw_id > 0:
            cid, ck = raw_id, raw_ck
        elif raw_ck:
            ck = raw_ck
            cid = 0
        elif raw_id > 0:
            cid, ck = resolve_ck_by_id(ctx, raw_id)
        else:
            raise HTTPException(status_code=400, detail="请提供影片编号或 metadata_id")
        assert_item_allowed(ctx, principal, item_id=cid or None, canonical_key=ck)
        res = await asyncio.to_thread(ctx.subtitles.analyze_chapters, ck, force=force, user_id=principal.user_id)
        if not res.get("ok", True):
            raise HTTPException(status_code=422, detail=str(res.get("detail") or res.get("note") or "AI 章节拆解失败"))
        raw_tags = [str(t) for t in (res.get("ai_tags") or []) if str(t).strip()]
        return {
            "ok": True,
            "metadata_id": cid,
            "canonical_key": ck,
            "status": str(res.get("status") or "ok"),
            "summary": str(res.get("summary") or ""),
            "tags": [{"id": idx, "name": t} for idx, t in enumerate(raw_tags, 1)],
            "ai_tags": raw_tags,
            "chapters": list(res.get("chapters") or []),
            "error": str(res.get("note") or "") if str(res.get("status") or "") == "no_plot" else "",
            "llm_configured": ctx.llm.is_configured("plot_split"),
        }

    @router.post("/meta_override/clear")
    async def compat_meta_clear(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.clear_meta_overrides(confirm=bool((body or {}).get("confirm")), user_id=_admin.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/meta_override/{item_id}")
    def compat_meta_get(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        res = ctx.discovery.get_meta_override(ck, user_id=principal.user_id)
        return {"ok": True, "data": {"id": cid, "fields": res["fields"], "cover": res["cover"]}}

    @router.put("/meta_override/{item_id}")
    async def compat_meta_put(item_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        cid, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        res = ctx.discovery.put_meta_override(ck, await request.json(), user_id=principal.user_id)
        return {"ok": True, "data": {"id": cid, "fields": res["fields"], "cover": res["cover"]}}

    @router.delete("/meta_override/{item_id}")
    def compat_meta_del(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return {"ok": True, "data": ctx.discovery.delete_meta_override(ck, user_id=principal.user_id)}

    # --- Facets & Virtual Facets ---

    @router.get("/facets/series/by-tags")
    def compat_series_by_tags(tags: str = "", limit: int = 40, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.series_by_tags(tags, limit=limit, sign_fn=_sign_fn(ctx), user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/facets/studio/{fid}/logo")
    def compat_studio_logo_meta(fid: int, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        nm = ctx.discovery.resolve_facet_name("studio", fid)
        return {"id": fid, "name": nm, "url": ctx.public_image_url(f"/api/user/studio-logo/{fid}")}

    @router.get("/studio-logo/{fid}")
    def compat_studio_logo_bin(fid: int, _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        for ext in (".png", ".jpg", ".gif", ".svg"):
            p = ctx.discovery.photos_dir / f"studio-{fid}{ext}"
            if p.is_file():
                mt = mimetypes.guess_type(str(p))[0] or "image/png"
                return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=604800"})
        raise HTTPException(status_code=404, detail="Studio logo not cached")

    @router.get("/facets/{kind}")
    def compat_facets(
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
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        try:
            return ctx.discovery.list_facets(
                kind, sort_by=(sort_by or sort or "count"), order=order, search=(search or q), favorite=fav_flag,
                include_hidden=include_hidden, rating=rating, offset=offset, limit=limit, seed=seed,
                user_id=principal.user_id, sign_fn=_sign_fn(ctx),
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                group_item_ids=group_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/facets/{kind}/{fid}/media")
    def compat_facet_media(kind: str, fid: int, request: Request, name: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_facet_media(
            kind, fid, name=name, params=dict(request.query_params), user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/facets/{kind}/{fid}/tags")
    def compat_facet_tags(kind: str, fid: int, name: str = "", limit: int = 16, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_facet_co_tags(
            kind, fid, name=name, limit=limit, user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.post("/facets/{kind}/{fid}/favorite")
    async def compat_facet_fav(kind: str, fid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        fav = str(body.get("favorite", True)).lower() not in ("0", "false", "no")
        allowed = resolve_allowed_library_keys(ctx, principal)
        name = ctx.discovery.resolve_facet_name(kind, fid, user_id=principal.user_id, allowed_library_keys=allowed)
        if not name:
            name = ctx.discovery.resolve_facet_name(kind, fid, explicit_name=str(body.get("name") or ""), user_id=principal.user_id, allowed_library_keys=allowed)
        if not name:
            raise HTTPException(status_code=404, detail="分类不存在")
        return ctx.discovery.set_facet_favorite(kind, fid, fav, name=name, user_id=principal.user_id)

    @router.post("/facets/{kind}/{fid}/rating")
    async def compat_facet_rating(kind: str, fid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.set_facet_rating(kind, fid, int(body.get("stars") or 0), name=str(body.get("name") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/facets/{kind}/{fid}/hide")
    async def compat_facet_hide(kind: str, fid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        hid = str(body.get("hidden", True)).lower() not in ("0", "false", "no")
        return ctx.discovery.set_facet_hidden(kind, fid, hid, name=str(body.get("name") or ""), user_id=principal.user_id)

    @router.get("/virtual_facets")
    def compat_vf_list(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": ctx.discovery.list_virtual_facets(user_id=principal.user_id, sign_fn=_sign_fn(ctx), allowed_library_keys=resolve_allowed_library_keys(ctx, principal))}

    @router.post("/virtual_facets/create")
    async def compat_vf_create(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.create_virtual_facet(str(body.get("kind") or ""), str(body.get("name") or ""), user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))}
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/virtual_facets/rename")
    async def compat_vf_rename(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.rename_virtual_facet(str(body.get("kind") or ""), str(body.get("from") or ""), str(body.get("to") or ""), user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/virtual_facets/delete")
    async def compat_vf_delete(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return {"ok": True, "data": ctx.discovery.delete_virtual_facet(str(body.get("kind") or ""), str(body.get("name") or ""), user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Actors & Cast Finder ---

    @router.get("/actors")
    def compat_actors(
        offset: int = 0, limit: int = 30, sort_by: str = "", sort: str = "", order: str = "desc",
        group_key: str = "",
        search: str = "", q: str = "", gender: str = "", favorite: bool = False, rating: str = "",
        content_type: str = "", ct: str = "",
        has_image: bool | None = None, has_person: bool | None = None,
        birthday_min: str = "", birthday_max: str = "",
        height_min: int | None = None, height_max: int | None = None,
        bust_min: int | None = None, bust_max: int | None = None,
        waist_min: int | None = None, waist_max: int | None = None,
        hip_min: int | None = None, hip_max: int | None = None,
        cup_min: str = "", cup_max: str = "", birthplace: str = "",
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        return ctx.discovery.list_actors(
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            group_item_ids=group_ids,
            offset=offset, limit=limit, sort_by=(sort_by or sort or "count"), order=order, search=(search or q),
            gender=gender, favorite=favorite, rating=rating, content_type=(content_type or ct),
            has_image=has_image, has_person=has_person, birthday_min=birthday_min, birthday_max=birthday_max,
            height_min=height_min, height_max=height_max, bust_min=bust_min, bust_max=bust_max,
            waist_min=waist_min, waist_max=waist_max, hip_min=hip_min, hip_max=hip_max,
            cup_min=cup_min, cup_max=cup_max, birthplace=birthplace,
            user_id=principal.user_id, sign_fn=_sign_fn(ctx),
        )

    @router.get("/actors/lookup")
    def compat_actor_lookup(name: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.lookup_actor(name, user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/actors/{aid}")
    def compat_actor_detail(aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.discovery.get_actor_detail(
                aid, user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/actors/{aid}/favorite")
    async def compat_actor_fav(aid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        fav = str(body.get("favorite", True)).lower() not in ("0", "false", "no")
        return ctx.discovery.set_actor_favorite(aid, fav, user_id=principal.user_id)

    @router.get("/actors/{aid}/media")
    def compat_actor_media(aid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        qp = dict(request.query_params)
        qp["actor_id"] = ",".join(filter(None, [str(aid), qp.get("co_actor_id", "")]))
        qp.setdefault("sort_by", "release")
        qp.setdefault("limit", "24")
        return ctx.query_builder.query_items(qp, user_id=principal.user_id, sign_fn=_sign_fn(ctx), card_style="compat", allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.get("/actors/{aid}/stills")
    def compat_actor_stills(aid: int, limit: int = 12, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, _user)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=_user.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.get_actor_stills(
            aid, limit=limit, allowed_library_keys=resolve_allowed_library_keys(ctx, _user), ctx=ctx,
        )

    @router.get("/items/{item_id}/still/{key}")
    def compat_actor_scene_image(
        item_id: int, key: str, principal: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.cloud_guard import get_cloud_mount_scope
        from server.media.scene_art import actor_image, still_id, still_refs

        if principal.auth_mode != "signed":
            assert_item_allowed(ctx, principal, item_id=item_id)
        with ctx.db.catalog_db() as conn:
            row = conn.execute("SELECT extrafanart_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
        raw = next((u for u in still_refs(row[0]) if still_id(u) == key), "") if row else ""
        if raw:
            _, roots = get_cloud_mount_scope(ctx.db)
            hit = actor_image(ctx, raw, roots)
            if hit:
                return FileResponse(hit[0], media_type=hit[1], headers={"Cache-Control": "private, max-age=86400"})
        raise HTTPException(status_code=404, detail="该剧照暂不可用")

    @router.get("/actors/{aid}/series")
    def compat_actor_series(aid: int, limit: int = 24, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_actor_series(aid, user_id=_user.user_id, limit=limit, sign_fn=_sign_fn(ctx), allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/actors/{aid}/co-actors")
    def compat_actor_co(aid: int, limit: int = 24, offset: int = 0, search: str = "", gender: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.get_actor_co_actors(aid, user_id=_user.user_id, limit=limit, offset=offset, search=search, gender=gender, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))

    @router.get("/vision/portrait")
    def portrait(src: str, box: str = "", mode: str = "crop", actor_id: int = 0, item_id: int = 0,
                 principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)):
        if mode in ("wardrobe", "wardrobe-full"):
            if not (0 < actor_id < 2**63 and 0 < item_id < 2**63):
                raise HTTPException(400, "请从演员衣橱重新打开这张图")
            assert_item_allowed(ctx, principal, item_id=item_id)
        try:
            if mode == "wardrobe-full":
                if not src.strip():
                    raise PermissionError("请从造型相册查看原图")
                original, _ = ctx.vision.wardrobe_image(src.strip(), actor_id, item_id)
                path = ctx.vision.local_image_path(original)
                return FileResponse(path, headers={"Cache-Control": "private, max-age=86400",
                                                   "X-Content-Type-Options": "nosniff"})
            data = ctx.vision.render_portrait(src.strip(), box.strip(), mode, actor_id=actor_id, item_id=item_id)
        except PermissionError as exc:
            raise HTTPException(403, "请使用公开图片或媒体库内的图片") from exc
        except (OSError, httpx.HTTPError) as exc:
            raise HTTPException(404, "原图暂不可读，请检查挂载和代理") from exc
        except (ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise HTTPException(400, "图片格式、尺寸或裁切范围无效") from exc
        cache = "private, max-age=86400" if mode == "wardrobe" else "public, max-age=604800"
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": cache})

    @router.get("/actors/{aid}/wardrobe")
    def compat_actor_wardrobe(aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.vision.build_actor_wardrobe(aid, user_id=principal.user_id,
                                              allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.get("/actors/{aid}/wardrobe/peers")
    def compat_wardrobe_peers(aid: int, group: str = "outfit", term_ids: str = "", name: str = "",
                              limit: int = 16, principal: AuthPrincipal = Depends(require_user),
                              ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.vision.find_wardrobe_peers(aid, group=group,
            term_ids=tuple(t.strip() for t in term_ids.split(",") if t.strip()), name=name,
            user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal), limit=limit)

    @router.get("/actors/{aid}/plot-tags")
    def compat_actor_plot_tags(aid: int, limit: int = 12, principal: AuthPrincipal = Depends(require_user),
                               ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.subtitles.list_actor_plot_tags(aid, limit=limit, user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.get("/actors/{aid}/contrast-box")
    def compat_actor_contrast_box(
        aid: int,
        count: int = 12,
        refresh: int = 0,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, _user)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=_user.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        nm = ctx.discovery._resolve_actor_name_by_id(aid)
        if not nm:
            return {"ok": True, "pairs": [], "items": []}
        res = ctx.vision.build_contrast_blindbox(
            limit=max(1, min(24, count)), actor=nm, refresh=bool(refresh), ctx=ctx, user_id=_user.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, _user),
        )
        pairs = []
        for idx, it in enumerate(res.get("items") or [], 1):
            front_obj = it.get("front") if isinstance(it.get("front"), dict) else {}
            back_obj = it.get("back") if isinstance(it.get("back"), dict) else {}
            front_dims, back_dims = front_obj.get("dims"), back_obj.get("dims")
            pairs.append({
                "id": f"{aid}-{it.get('id')}-{idx}",
                "metadata_id": int(it.get("id") or 0),
                "number": str(it.get("number") or ""),
                "title": str(it.get("title") or ""),
                "front": str(front_obj.get("url") or ""),
                "back": str(back_obj.get("url") or ""),
                "front_kind": str(front_obj.get("kind") or "sfw_photo"),
                "front_source": str(front_obj.get("kind") or "sfw_photo"),
                "ratio": round(front_dims[0] / front_dims[1], 3) if front_dims else 0.,
                "back_ratio": round(back_dims[0] / back_dims[1], 3) if back_dims else 0.,
                **{k: it[k] for k in ("live_cover_wide", "live_cover") if it.get(k)},
                "aspect_ratio": float(it.get("aspect_ratio") or 1.5),
            })
        return {"ok": True, "pairs": pairs, "items": pairs, "total": len(pairs)}

    @router.get("/actors/{aid}/sns")
    def compat_actor_sns(aid: int, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, _user)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=_user.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.actor_sns(aid)

    @router.post("/actors/{aid}/sns")
    def bind_actor_sns(aid: int, payload: dict[str, str], principal: AuthPrincipal = Depends(require_user),
                       ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        assert_can_edit_meta(principal)
        try:
            return ctx.discovery.save_actor_sns(aid, payload.get("platform", ""), payload.get("url", ""),
                                                payload.get("handle", ""))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/actors/{aid}/gallery")
    def compat_actor_gallery(aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.list_actor_gallery(aid, user_id=principal.user_id)

    @router.post("/actors/{aid}/gallery")
    async def compat_actor_gallery_add(aid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        try:
            return ctx.discovery.add_actor_gallery_url(aid, str(body.get("url") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/actors/{aid}/gallery/upload")
    async def compat_actor_gallery_upload(aid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        body = await request.json()
        try:
            return ctx.discovery.upload_actor_gallery_photo(aid, str(body.get("data") or ""), str(body.get("ext") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/actors/{aid}/gallery/fetch")
    def compat_actor_gallery_fetch(aid: int, payload: dict[str, int] | None = None, limit: int = 36,
                                   principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.gallery_fetch(aid, (payload or {}).get("limit", limit), user_id=principal.user_id)

    @router.delete("/actors/{aid}/gallery")
    def compat_actor_gallery_del(aid: int, url: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(principal)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        return ctx.discovery.delete_actor_gallery_url(aid, url, user_id=principal.user_id)

    @router.post("/actors/gallery/audit")
    def compat_actor_gallery_audit(
        payload: dict[str, Any] | None = None,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = payload or {}
        return ctx.discovery.audit_actor_galleries(
            actor_id=int(body.get("actor_id") or 0),
            user_id=principal.user_id,
            max_actors=int(body.get("max_actors") or 0),
        )

    def check_local_portrait(aid: int, principal: AuthPrincipal, ctx: AppContext) -> None:
        from server.media.live_portrait import allowed_portrait_ids

        libraries = resolve_allowed_library_keys(ctx, principal)
        if aid not in allowed_portrait_ids(ctx.db, [aid], libraries):
            raise HTTPException(status_code=403, detail="当前账号不能使用这位演员的本地作品肖像。")

    @router.get("/actors/{aid}/live-portrait")
    @router.head("/actors/{aid}/live-portrait", include_in_schema=False)
    def compat_actor_live_portrait(
        aid: int,
        still: int = 0,
        _user: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.live_portrait import PORTRAIT_STILL_VERSION, get_live_portrait_path, static_portrait

        check_local_portrait(aid, _user, ctx)
        p = get_live_portrait_path(ctx.discovery.assets_dir, aid)
        if not p:
            raise HTTPException(status_code=404, detail="Live portrait not found")
        if still:
            data = static_portrait(p) if still == PORTRAIT_STILL_VERSION else None
            if not data:
                raise HTTPException(status_code=404, detail="暂时没有可用的静态肖像。")
            return Response(content=data, media_type="image/webp",
                            headers={"Cache-Control": "private, max-age=604800"})
        return FileResponse(
            path=str(p),
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=604800"},
        )

    @router.post("/actors/{aid}/live-portrait")
    def compat_actor_live_portrait_gen(
        aid: int,
        payload: dict[str, Any] | None = None,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = payload or {}
        check_local_portrait(aid, _user, ctx)
        if body.get("background") is True:
            try:
                ctx.discovery._actor_row(aid)
            except FileNotFoundError:
                raise HTTPException(404, "演员资料已变动，请刷新演员列表。") from None
            job = ctx.discovery.warmup.enqueue(aid, regenerate=bool(body.get("regenerate")), requester=_user.user_id)
            return {"ok": job["state"] not in ("full", "error"), **job}
        return ctx.discovery.generate_live_portrait(aid, regenerate=bool(body.get("regenerate")), requester=_user.user_id)

    @router.get("/actors/{aid}/live-portrait/task")
    def actor_portrait_task(
        aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ):
        check_local_portrait(aid, principal, ctx)
        return {"ok": True, **ctx.discovery.warmup.get(aid)}

    @router.post("/actors/{aid}/live-portrait/task")
    def actor_portrait_task_control(
        aid: int, payload: dict[str, Any], principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ):
        check_local_portrait(aid, principal, ctx)
        action = payload.get("action")
        if action not in ("pause", "resume", "stop"):
            raise HTTPException(400, "请选择暂停、继续或停止本次制作。")
        return {"ok": True, **ctx.discovery.warmup.control(aid, action, requester=principal.user_id)}

    def portrait_capacity(ctx, principal, payload=None):
        from server.media import portrait_storage
        if (principal.auth_mode not in ("cookie", "bearer") or
                resolve_allowed_library_keys(ctx, principal) is not None):
            raise HTTPException(403, "需要有完整片库权限的管理员才能查看或调整肖像空间。")
        try:
            return portrait_storage.capacity(ctx.db, ctx.discovery.assets_dir, payload)
        except portrait_storage.Conflict:
            raise HTTPException(409, "肖像或容量有变化，请刷新后重新查看影响。")
        except TypeError:
            raise HTTPException(400, "请选择有效的容量再查看影响。")
        except (OSError, ValueError, AttributeError):
            raise HTTPException(503, "暂时读不到肖像空间。请检查缓存目录和存储设备后刷新。")

    @router.get("/warmup/portrait-storage")
    def portrait_storage_status(
        response: Response, principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ):
        response.headers["Cache-Control"] = "private, no-store"
        return portrait_capacity(ctx, principal)

    @router.post("/warmup/portrait-storage")
    def portrait_storage_setting(
        payload: dict[str, Any], response: Response,
        principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ):
        response.headers["Cache-Control"] = "private, no-store"
        return portrait_capacity(ctx, principal, payload)

    @router.get("/warmup")
    def media_warmup(
        principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ):
        overview = ctx.discovery.warmup.overview()
        jobs = overview["jobs"]
        if jobs:
            from server.media.live_portrait import allowed_portrait_ids
            allowed = allowed_portrait_ids(ctx.db, [r["actor_id"] for r in jobs],
                                           resolve_allowed_library_keys(ctx, principal))
            with ctx.db.catalog_db() as conn:
                names = dict(conn.execute(
                    "SELECT id, canonical_name FROM actors WHERE id IN (SELECT value FROM json_each(?))",
                    (_json.dumps(sorted(allowed)),),
                ))
            overview["jobs"] = [dict(r, name=names[r["actor_id"]]) for r in jobs if r["actor_id"] in names]
        lanes = overview["lanes"]
        lanes["creators"]["pending"] = ctx.creator_visuals.warming_count()
        lanes["vision"] = ctx.vision.warmup_status()
        policy = ctx.subtitles.get_chapters_policy()
        overview["chapters"] = {k: policy.get(k) for k in ("warm_mode", "offpeak_only")}
        return {"ok": True, **overview}

    @router.post("/warmup")
    def media_warmup_control(
        payload: dict[str, Any], principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ):
        from server.domains.actor_warmup import LANES

        lane, paused = payload.get("lane"), payload.get("paused")
        if lane not in (*LANES, "vision") or type(paused) is not bool:
            raise HTTPException(400, "请选择一种预热任务及暂停或开启。")
        if lane == "vision":
            ctx.vision.set_vision_engine_settings(idle_warmup=not paused)
        else:
            ctx.discovery.warmup.set_paused(lane, paused)
        return media_warmup(principal, ctx)

    @router.delete("/actors/{aid}/live-portrait")
    def compat_actor_live_portrait_del(
        aid: int,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        check_local_portrait(aid, _user, ctx)
        return ctx.discovery.delete_live_portrait(aid)

    # --- Living Motion: Item Living Covers, Live Highlights & Player GIF/Clip 4-Way Capture ---

    @router.get("/items/{item_id}/home-preview")
    @router.head("/items/{item_id}/home-preview", include_in_schema=False)
    def home_preview(
        item_id: int, v: int, rev: str = Query(pattern=r"^[0-9a-f]{24}$"),
        viewer: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.hero_preview import VERSION, preview_path
        from server.rbac import assert_item_allowed

        assert_item_allowed(ctx, viewer, item_id=item_id)
        path = preview_path(ctx.discovery.assets_dir, item_id, rev)
        if v != VERSION or not path.is_file():
            raise HTTPException(404, "预览已更新，重新打开即可。")
        return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})

    @router.get("/items/{item_id}/live-cover")
    @router.head("/items/{item_id}/live-cover", include_in_schema=False)
    def compat_item_live_cover(
        item_id: int,
        variant: str = Query(default="poster"),
        once: bool = False,
        _user: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.live_portrait import get_live_cover_path

        cid, _ck = resolve_ck_by_id(ctx, item_id)
        if _user.auth_mode != "signed":
            assert_item_allowed(ctx, _user, item_id=cid)
        is_wide = variant.strip().lower() == "wide"
        p = get_live_cover_path(ctx.discovery.assets_dir, cid, wide=is_wide)
        if not p and is_wide:
            p = get_live_cover_path(ctx.discovery.assets_dir, cid, wide=False)
        if not p:
            raise HTTPException(status_code=404, detail="Live cover not found")
        if once:
            from server.media.live_portrait import single_play_bytes

            if view := single_play_bytes(p):
                return Response(content=view, media_type="image/webp",
                                headers={"Cache-Control": "private, max-age=604800"})
        return FileResponse(
            path=str(p),
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=604800"},
        )

    @router.post("/items/{item_id}/live-cover/ensure")
    def compat_item_live_cover_ensure(
        item_id: int,
        payload: dict[str, Any] | None = None,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.media.live_portrait import generate_item_live_cover, get_live_cover_path, poster_revision
        from server.rbac import assert_item_allowed

        cid, _ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid)
        body = payload or {}
        if body.get("variant") == "stage":
            from server.media.hero_preview import VERSION, prepare_preview

            result = prepare_preview(ctx.db, ctx.discovery.assets_dir, cid, resolve_allowed_library_keys(ctx, principal))
            if result["ok"]:
                result["url"] = ctx.signer.signed_image_url(
                    f"/api/user/items/{cid}/home-preview?v={VERSION}&rev={result['revision']}"
                )
            return result
        is_wide = str(body.get("variant") or "poster").strip().lower() == "wide"
        regen = bool(body.get("regenerate"))
        seed_offset = int(body.get("seed_offset") or 0)
        res = generate_item_live_cover(
            ctx.db,
            ctx.discovery.assets_dir,
            cid,
            wide=is_wide,
            regenerate=regen,
            seed_offset=seed_offset,
            allowed_keys=resolve_allowed_library_keys(ctx, principal),
        )
        for internal in ("path", "wide_path"):
            res.pop(internal, None)
        if res.get("ok"):
            p = get_live_cover_path(ctx.discovery.assets_dir, cid, wide=is_wide)
            if p:
                qs = f"variant=wide&v={int(p.stat().st_mtime)}" if is_wide else f"v={poster_revision(p)}"
                if body.get("once") is True:
                    qs += "&once=1"
                res["url"] = ctx.signer.signed_image_url(f"/api/user/items/{cid}/live-cover?{qs}")
        return res

    @router.delete("/items/{item_id}/live-cover")
    def compat_item_live_cover_delete(
        item_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.media.live_portrait import delete_item_live_cover
        from server.rbac import assert_item_allowed

        cid, _ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid)
        return {"ok": True, "deleted": delete_item_live_cover(ctx.discovery.assets_dir, cid)}

    @router.get("/highlights/live/{fid}/{ms}.webp")
    @router.head("/highlights/live/{fid}/{ms}.webp", include_in_schema=False)
    def compat_highlight_live_clip(
        fid: int,
        ms: int,
        inline: bool = False,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.live_portrait import get_live_highlight_path

        require_pick(ctx, _user, fid, ms)
        p = get_live_highlight_path(ctx.discovery.assets_dir, fid, ms)
        if not p:
            raise HTTPException(status_code=404, detail="Live highlight clip not found")
        return personal_picture(Path(p), "image/webp", inline)

    @router.post("/clips/{item_id}/export-gif")
    def compat_clip_export_gif(
        item_id: int,
        payload: dict[str, Any] | None = None,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.media.live_portrait import resolve_local_item_video
        from server.media.streaming import export_gif_clip
        from server.rbac import assert_item_allowed

        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_can_download(principal)
        assert_item_allowed(ctx, principal, item_id=cid)
        body = payload or {}
        source_id = int(body.get("source_id") or 0)
        if source_id > 0:
            assert_source_allowed(ctx, principal, source_id)
        resolved = resolve_local_item_video(ctx.db, cid, source_id=source_id, exact=bool(source_id > 0),
                                            allowed_keys=resolve_allowed_library_keys(ctx, principal))
        if not resolved:
            raise HTTPException(
                status_code=400,
                detail="仅支持本地在线影片导出高清 GIF（网盘片源已自动拦截防风控）。",
            )
        _sid, local_path, _dur = resolved
        start_sec = max(0.0, float(body.get("start_sec") or 0.0))
        if _dur and _dur > 0 and start_sec >= float(_dur):
            raise HTTPException(status_code=400, detail="起始时间超出当前可播片源时长，请重新选择片段起点。")
        duration_sec = max(2, min(8, int(body.get("duration_sec") or 3)))
        height = max(360, min(720, int(body.get("height") or 720)))
        gifs_dir = ctx.discovery.assets_dir / "gifs"
        try:
            res = export_gif_clip(
                local_path,
                gifs_dir,
                start_sec=start_sec,
                duration_sec=duration_sec,
                height=height,
                fps=14,
                max_cached_gifs=50,
                tag=ck,
            )
        except RuntimeError as exc:
            from server.media.ffmpeg_guard import FFmpegBusyError

            if isinstance(exc, FFmpegBusyError) or isinstance(exc.__cause__, FFmpegBusyError):
                raise HTTPException(status_code=503, detail="当前后台视频任务正忙，请稍候 3 秒再截取 GIF。") from exc
            raise HTTPException(status_code=500, detail="导出动图失败，请稍后重试") from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail="导出动图失败，请稍后重试") from exc
        fname = str(res["filename"])
        preview_url = ctx.signer.signed_image_url(f"/api/user/clips/gif/{fname}")
        download_url = ctx.signer.signed_image_url(f"/api/user/clips/gif/{fname}?download=1")
        res.pop("path", None)
        return {
            **res,
            "url": preview_url,
            "download_url": download_url,
        }

    @router.get("/clips/gif/{filename}")
    def compat_clip_serve_gif(
        filename: str,
        download: int = Query(default=0),
        _user: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        if _user.auth_mode != "signed" and _user.role != "admin":
            raise HTTPException(status_code=403, detail="请通过播放器导出的签名链接访问动图")
        safe = Path(filename).name
        if not safe.startswith("gif_") or not safe.endswith(".gif") or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="非法 GIF 文件名")
        target = (ctx.discovery.assets_dir / "gifs" / safe).resolve()
        root = (ctx.discovery.assets_dir / "gifs").resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="GIF 文件不存在或已过期")
        headers = {"Cache-Control": "private, max-age=3600"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{safe}"'
        return FileResponse(path=str(target), media_type="image/gif", headers=headers)

    @router.post("/clips/{item_id}/apply")
    def compat_clip_apply(
        item_id: int,
        payload: dict[str, Any] | None = None,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.media.live_portrait import (
            generate_actor_live_portrait_at,
            generate_item_live_cover,
            poster_revision,
            get_live_cover_path,
            get_live_portrait_path,
        )
        from server.rbac import assert_item_allowed

        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid)
        body = payload or {}
        target = str(body.get("target") or "").strip().lower()
        start_sec = max(0.0, float(body.get("start_sec") or 0.0))
        duration_sec = max(2.0, min(6.0, float(body.get("duration_sec") or 3.0)))
        source_id = int(body.get("source_id") or 0)
        if source_id > 0:
            assert_source_allowed(ctx, principal, source_id)

        if target == "item_cover":
            assert_can_edit_meta(principal)
            res = generate_item_live_cover(
                ctx.db,
                ctx.discovery.assets_dir,
                cid,
                start_sec=start_sec,
                duration_sec=duration_sec,
                both=True,
                source_id=source_id,
                allowed_keys=resolve_allowed_library_keys(ctx, principal),
            )
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=str(res.get("error") or "生成动态封面失败"))
            p = get_live_cover_path(ctx.discovery.assets_dir, cid, wide=False)
            pw = get_live_cover_path(ctx.discovery.assets_dir, cid, wide=True)
            v_p = poster_revision(p) if p else 1
            v_w = int(pw.stat().st_mtime) if pw else 1
            return {
                "ok": True,
                "target": "item_cover",
                "item_id": cid,
                "url": ctx.signer.signed_image_url(f"/api/user/items/{cid}/live-cover?v={v_p}"),
                "wide_url": ctx.signer.signed_image_url(
                    f"/api/user/items/{cid}/live-cover?variant=wide&v={v_w}"
                ),
            }

        if target == "actor_portrait":
            assert_can_edit_meta(principal)
            actor_id = int(body.get("actor_id") or 0)
            if actor_id <= 0:
                with ctx.db.catalog_db() as cconn:
                    arow = cconn.execute(
                        "SELECT a.id FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
                        "WHERE ia.item_id=? ORDER BY (lower(coalesce(a.gender,''))!='male') DESC, ia.ord ASC LIMIT 1",
                        (cid,),
                    ).fetchone()
                    if arow:
                        actor_id = int(arow["id"])
            if actor_id <= 0:
                raise HTTPException(status_code=400, detail="本片暂无关联演员，请先刮削或指定演员。")
            check_local_portrait(actor_id, principal, ctx)
            with ctx.db.catalog_db() as conn:
                if not conn.execute(
                    "SELECT 1 FROM item_actors WHERE item_id=? AND actor_id=?", (cid, actor_id),
                ).fetchone():
                    raise HTTPException(400, "请在这部影片的参演名单里选择演员。")
            res = generate_actor_live_portrait_at(
                ctx.db,
                ctx.discovery.assets_dir,
                cid,
                actor_id,
                start_sec=start_sec,
                duration_sec=min(3.5, duration_sec),
                source_id=source_id,
                allowed_keys=resolve_allowed_library_keys(ctx, principal),
            )
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=str(res.get("error") or "设为演员动态肖像失败"))
            ctx.discovery.protect_portrait(actor_id)
            lp = get_live_portrait_path(ctx.discovery.assets_dir, actor_id)
            v_lp = int(lp.stat().st_mtime) if lp else 1
            return {
                "ok": True,
                "target": "actor_portrait",
                "actor_id": actor_id,
                "url": ctx.signer.signed_image_url(f"/api/user/actors/{actor_id}/live-portrait?v={v_lp}"),
            }

        if target == "highlight":
            res = ctx.media_exp.snap_highlight(
                ck,
                t_sec=start_sec,
                duration_sec=duration_sec,
                source_id=source_id,
                user_id=principal.user_id,
            )
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=str(res.get("reason") or "存入高光片段墙失败"))
            return {"ok": True, "target": "highlight", **res}

        raise HTTPException(status_code=400, detail=f"未知目标类型：{target}")

    @router.get("/cast/find")
    def compat_cast_find(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        qp = dict(request.query_params)
        qp.setdefault("sort_by", "release")
        qp.setdefault("limit", "30")
        try:
            return ctx.query_builder.query_items(
                qp,
                user_id=principal.user_id,
                sign_fn=_sign_fn(ctx),
                card_style="compat",
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            )
        except BadFilterError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Static Collections, Watch Later, Ratings ---

    @router.get("/collections")
    def compat_colls(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_collections(user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.post("/collections")
    async def compat_coll_create(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.discovery.create_collection(str(body.get("name") or ""), user_id=principal.user_id)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/collections/{cid}")
    async def compat_coll_rename(cid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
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
    def compat_coll_del(cid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.delete_collection(cid, user_id=principal.user_id)

    @router.get("/collections/of/{item_id}")
    def compat_coll_of(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.discovery.get_item_collections(ck, user_id=principal.user_id)

    @router.put("/collections/of/{item_id}")
    async def compat_coll_of_set(item_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        body = await request.json()
        assert_item_allowed(ctx, principal, canonical_key=ck)
        ids = body.get("ids") if isinstance(body, dict) else None
        previous = body.get("previous_ids") if isinstance(body, dict) else None
        if any(not isinstance(group, list) or not all(str(v).isdecimal() for v in group)
               for group in ([ids] if previous is None else [ids, previous])):
            raise HTTPException(400, "没能读取清单选择，请重新打开后再试。")
        return ctx.discovery.set_item_collections(ck, ids, user_id=principal.user_id, previous_ids=previous)

    @router.get("/watch_later")
    def compat_wl_list(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_watch_later(user_id=principal.user_id)

    @router.post("/watch_later/{item_id}")
    def compat_wl_add(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_memory_item(ctx, principal, ck)
        res = ctx.discovery.add_watch_later(ck, user_id=principal.user_id)
        return {**res, "id": cid}

    @router.delete("/watch_later/{item_id}")
    def compat_wl_del(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_memory_item(ctx, principal, ck)
        res = ctx.discovery.remove_watch_later(ck, user_id=principal.user_id)
        return {**res, "id": cid}

    @router.get("/ratings")
    def compat_ratings_list(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.discovery.list_ratings(user_id=principal.user_id)

    @router.get("/ratings/{item_id}")
    def compat_rating_get(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_memory_item(ctx, principal, ck)
        return ctx.discovery.get_rating(ck, user_id=principal.user_id)

    @router.put("/ratings/{item_id}")
    def compat_rating_put(item_id: int, body: EditStars, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_memory_item(ctx, principal, ck)
        return ctx.discovery.set_rating(ck, body.score, user_id=principal.user_id, previous_score=body.previous_score)

    @router.delete("/ratings/{item_id}")
    def compat_rating_del(item_id: int, previous_score: int | None = Query(None, ge=0, le=5), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id, principal.user_id)
        assert_memory_item(ctx, principal, ck)
        return ctx.discovery.set_rating(ck, 0, user_id=principal.user_id, previous_score=previous_score)

    # ==================================================================
    # M3.5b: Highlights, Preview, TempCover, Annotations, Comments, Stills, Covers, Streams & Subtitles
    # ==================================================================

    @router.get("/photo/{filename}")
    @router.head("/photo/{filename}", include_in_schema=False)
    def compat_photo(filename: str, _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        p = ctx.media_exp.resolve_photo_path(filename)
        if not p:
            raise HTTPException(status_code=404, detail="Photo not found")
        mt = mimetypes.guess_type(str(p))[0] or "image/jpeg"
        return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=604800"})

    @router.get("/tempcover/{item_id}.jpg")
    def compat_tempcover(item_id: int, principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        p = ctx.media_exp.get_temp_cover_path(ck, user_id=principal.user_id)
        if not p:
            raise HTTPException(status_code=404, detail="Temp cover not ready")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})

    @router.get("/highlights/picks")
    def compat_hl_picks(limit: int = 200, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_picks(limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/highlights/pick/{file_id}/{ms}.jpg")
    def compat_hl_pick_img(file_id: int, ms: int, inline: bool = False, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> Response:
        require_pick(ctx, _user, file_id, ms)
        p = ctx.media_exp.picks_dir / str(file_id) / f"{ms}.jpg"
        if not p.is_file():
            raise HTTPException(status_code=404, detail="这张截帧的图片暂时不可用。")
        return personal_picture(p, "image/jpeg", inline)

    @router.get("/highlights/{file_id}/{ms}.jpg")
    def compat_hl_frame_img(file_id: int, ms: int, v: int = 0, rev: str = "",
                            _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return preview_picture(ctx, _user, file_id, ms, v, rev)

    @router.get("/highlights/{item_id}")
    def compat_hl_get(item_id: int, n: int = 6, seed: int | None = None, source_id: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=item_id, canonical_key=ck)
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        return ctx.media_exp.get_highlights(ck, n=n, seed=seed, source_id=source_id, user_id=principal.user_id)

    @router.post("/highlights/{item_id}/snap")
    async def compat_hl_snap(item_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=item_id, canonical_key=ck)
        body = await request.json()
        if "t" in body and body["t"] is not None:
            t_sec = float(body["t"])
        elif "ms" in body and body["ms"] is not None:
            t_sec = float(body["ms"]) / 1000.0
        else:
            t_sec = 0.0
        source_id = body.get("source_id", 0)
        file_key = str(body.get("file_key") or request.query_params.get("file") or "").strip()
        if file_key:
            if not re.fullmatch("f?[1-9][0-9]{0,15}", file_key):
                raise HTTPException(400, "请重新选择片源")
            file_id = int(file_key.removeprefix("f"))
            if source_id and source_id != file_id:
                raise HTTPException(409, "版本已变化，请重新选择。")
            source_id = file_id
        if type(source_id) is not int or source_id < 0 or source_id > 2**53 - 1:
            raise HTTPException(400, "请重新选择片源")
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        return ctx.media_exp.snap_highlight(ck, t_sec=t_sec, source_id=source_id, user_id=principal.user_id)

    @router.put("/highlights/{item_id}/snap/{ms}")
    async def compat_hl_snap_put(item_id: int, ms: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        body = await request.json()
        assert_item_allowed(ctx, principal, item_id=item_id, canonical_key=ck)
        source_id = body.get("source_id", 0)
        if type(source_id) is not int or not 0 <= source_id <= 2**53 - 1:
            raise HTTPException(400, "请重新选择片源")
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        try:
            return ctx.media_exp.set_snap_still(ck, ms, body.get("still") is True,
                                                user_id=principal.user_id, source_id=source_id)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/highlights/{item_id}/snap/{ms}")
    def compat_hl_snap_del(item_id: int, ms: int, source_id: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=item_id, canonical_key=ck)
        if not 0 <= source_id <= 2**53 - 1:
            raise HTTPException(400, "请重新选择片源")
        if source_id:
            assert_source_allowed(ctx, principal, source_id)
        try:
            return ctx.media_exp.delete_snap(ck, ms, user_id=principal.user_id, source_id=source_id)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.get("/preview/settings")
    def compat_prev_settings(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.get_preview_settings()

    @router.post("/preview/settings")
    async def compat_prev_settings_set(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.update_preview_settings(await request.json())

    @router.post("/preview/purge")
    def compat_prev_purge(what: str = "sprite", _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.purge_preview_cache(what=what)

    @router.get("/preview/{file_id}/sprite.jpg")
    def compat_prev_sprite(file_id: int, v: int = 0, rev: str = "",
                           _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return preview_picture(ctx, _user, file_id, None, v, rev)

    @router.get("/preview/{item_id}")
    def compat_prev_meta(item_id: int, source_id: int = Query(0, ge=0), _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, _user, canonical_key=ck)
        if source_id > 0:
            assert_source_allowed(ctx, _user, source_id)
        return ctx.media_exp.get_preview_meta(ck, source_id=source_id, user_id=_user.user_id)

    # --- Comments & Annotations ---

    @router.get("/mycomments")
    def compat_mycomments(limit: int = 200, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_my_comments(limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.post("/item/{item_id}/comment")
    async def compat_comment_add(item_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        body = await request.json()
        try:
            return ctx.media_exp.add_comment(
                ck, str(body.get("body") or ""), user_id=principal.user_id, client_id=str(body.get("client_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/item/{item_id}/comment/{cid}")
    def compat_comment_put(item_id: int, cid: int, body: EditNote, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        try:
            return ctx.media_exp.update_comment(ck, cid, body.body, user_id=principal.user_id, previous_body=body.previous_body)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/item/{item_id}/comment/{cid}")
    def compat_comment_del_one(item_id: int, cid: int, baseline: NoteBaseline | None = None, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.media_exp.delete_comment(ck, cid, user_id=principal.user_id,
                                            previous_body=baseline.previous_body if baseline else None)

    @router.delete("/item/{item_id}/comment")
    def compat_comment_del_all(item_id: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.media_exp.delete_comment(ck, None, user_id=principal.user_id)

    @router.get("/annotations")
    def compat_ann_all(limit: int = 300, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_all_annotations(
            limit=limit, user_id=principal.user_id, sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/annotations/{item_id}")
    def compat_ann_item(item_id: int, file: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return annotation_list(ctx, principal, ck, file)

    @router.post("/annotations/{item_id}")
    async def compat_ann_add(item_id: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return await write_annotation(ctx, principal, ck, request)

    @router.patch("/annotations/{item_id}/{aid}")
    async def compat_ann_assign(item_id: int, aid: int, request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return await write_annotation(ctx, principal, ck, request, aid)

    @router.delete("/annotations/{item_id}/{aid}")
    def compat_ann_del(item_id: int, aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        return ctx.media_exp.delete_annotation(ck, aid, user_id=principal.user_id)

    # --- Stills & Covers ---

    @router.get("/stills")
    def compat_stills(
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

        scope_name = (
            ctx.discovery.resolve_facet_name(scope, id)
            if (id > 0 and scope in ("tag", "series", "studio", "publisher", "director"))
            else name
        )
        try:
            allowed_ids, exclude_ids = resolve_stills_filter_scope(
                ctx, principal, dict(request.query_params), scope=scope, scope_id=id, scope_name=scope_name,
            )
        except BadFilterError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ctx.media_exp.get_stills_gacha(
            scope=scope,
            scope_id=id,
            scope_name=scope_name,
            limit=limit,
            user_id=principal.user_id,
            allowed_item_ids=allowed_ids,
            exclude_item_ids=exclude_ids,
        )

    @router.get("/stills/liked")
    def compat_stills_liked(limit: int = 200, offset: int = 0, order: str = "recent", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.list_liked_stills(
            limit=limit, offset=offset, order=order, user_id=principal.user_id,
            hidden_items=ctx.vision.hidden_gallery_items(principal.user_id),
        )

    @router.post("/stills/like")
    async def compat_stills_like(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        ck = str(body.get("canonical_key") or "").strip()
        if not ck:
            raw_id = body.get("id") if body.get("id") is not None else body.get("metadata_id")
            iid = int(raw_id or 0)
            if iid <= 0:
                raise HTTPException(status_code=400, detail="canonical_key 或 id/metadata_id 必填")
            _, ck = resolve_ck_by_id(ctx, iid)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        raw_liked = body["liked"] if "liked" in body else body.get("like", True)
        liked = raw_liked if isinstance(raw_liked, bool) else str(raw_liked).strip().lower() not in ("0", "false", "no", "")
        try:
            return ctx.media_exp.set_still_like(ck, str(body.get("url") or ""), ratio=float(body.get("ratio") or 0), liked=liked, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/cover/{item_id}")
    async def compat_cover_up(item_id: int, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        body = await request.json()
        try:
            res = ctx.media_exp.upload_item_cover(ck, str(body.get("data") or ""), str(body.get("ext") or ""), user_id=_admin.user_id)
            return {"ok": True, "data": {"id": cid, "url": res["url"], "wide": res["wide"]}}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/cover/{item_id}")
    def compat_cover_del(item_id: int, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        ctx.media_exp.delete_item_cover(ck, user_id=_admin.user_id)
        return {"ok": True, "data": {"id": cid, "cover": ""}}

    @router.post("/cover/{item_id}/gif")
    async def compat_cover_gif(item_id: int, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            return {"ok": True, "data": ctx.media_exp.build_item_cover_gif(ck, count=int(body.get("count") or 6), duration=int(body.get("duration") or 700), width=int(body.get("width") or 320), user_id=_admin.user_id)}
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/facet-gif/{kind}/{key:path}")
    async def compat_facet_gif(kind: str, key: str, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            data = ctx.media_exp.build_facet_cover_gif(kind, unquote(key), count=int(body.get("count") or 6), duration=int(body.get("duration") or 900), width=int(body.get("width") or 320), user_id=_admin.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _admin))
            if hasattr(ctx, "_home_snapshot_cache") and isinstance(ctx._home_snapshot_cache, dict):
                ctx._home_snapshot_cache.clear()
            return {"ok": True, "data": data}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/cover-any/{kind}/{key:path}")
    def compat_cover_any_get(kind: str, key: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return {"ok": True, "data": ctx.media_exp.get_cover_any(kind, unquote(key), user_id=principal.user_id)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/cover-any/{kind}/{key:path}")
    async def compat_cover_any_post(kind: str, key: str, request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            data = ctx.media_exp.upload_cover_any(kind, unquote(key), str(body.get("data") or ""), str(body.get("ext") or ""), user_id=_admin.user_id)
            if hasattr(ctx, "_home_snapshot_cache") and isinstance(ctx._home_snapshot_cache, dict):
                ctx._home_snapshot_cache.clear()
            return {"ok": True, "data": data}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/cover-any/{kind}/{key:path}")
    def compat_cover_any_del(kind: str, key: str, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            data = ctx.media_exp.delete_cover_any(kind, unquote(key), user_id=_admin.user_id)
            if hasattr(ctx, "_home_snapshot_cache") and isinstance(ctx._home_snapshot_cache, dict):
                ctx._home_snapshot_cache.clear()
            return {"ok": True, "data": data}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Streams, Play (HMAC / Cast Token), Stream Choice & PlayCache ---

    @router.get("/streams/{source}/{item_id}")
    def compat_streams(source: str, item_id: int, principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        if principal.auth_mode != "signed":
            assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        from server.ingest.inventory import heal_item_offline_sources
        heal_item_offline_sources(ctx, int(cid))
        return ctx.media_exp.list_streams(
            ck, source_label=source, sign_play_fn=_sign_play_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/play/{source}/{item_id}")
    @router.head("/play/{source}/{item_id}", include_in_schema=False)
    def compat_play(
        source: str,
        item_id: int,
        request: Request,
        key: str = "",
        principal: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        sid = int(key[1:]) if (key.startswith("f") and key[1:].isdigit()) else 0
        if principal.auth_mode != "signed":
            assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
            if sid > 0:
                assert_source_allowed(ctx, principal, sid)
        with ctx.db.catalog_db() as cconn:
            if sid > 0:
                src = cconn.execute("SELECT * FROM catalog_sources WHERE id = ?", (sid,)).fetchone()
            else:
                allowed = resolve_allowed_library_keys(ctx, principal)
                src = next((s for s in cconn.execute(
                    "SELECT * FROM catalog_sources WHERE item_id = ? AND is_online = 1 ORDER BY is_strm ASC, file_size DESC",
                    (cid,),
                ) if allowed is None or str(s["library_key"] or "") in allowed), None)
        if not src:
            raise HTTPException(status_code=404, detail="Media source not found")
        if principal.auth_mode != "signed":
            assert_source_allowed(ctx, principal, int(src["id"]))
        if int(src["item_id"]) != cid:
            raise HTTPException(status_code=403, detail="Source does not belong to the requested item")
        if src["is_strm"]:
            from server.providers.strm import refresh_link
            if src["provider"] in ("emby", "jellyfin"):
                return RedirectResponse(url=_sign_play_fn(ctx)(src["id"])["play_direct"], status_code=302)
            link = refresh_link(ctx, src)
            if not link:
                raise HTTPException(status_code=409, detail="这份云端来源暂不可用，请检查链接后重试，或选择其他版本。")
            return RedirectResponse(url=link, status_code=302, headers={"Cache-Control": "private, no-store"})
        fp = ctx.resolve_local_media_path(str(src["file_path"]))
        is_cloud = is_library_cloud_mount(ctx.db, str(src["library_key"] or ""))
        return direct_play_response(fp, request, cloud_cache=ctx.play_cache if is_cloud else None)

    @router.get("/stream-choice")
    def compat_sc_get(item_id: int = Query(default=0), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        if item_id <= 0:
            raise HTTPException(status_code=422, detail="item_id 必填")
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        res = ctx.media_exp.get_stream_choice(ck, user_id=principal.user_id)
        key = stream_choice_key(ctx, principal, ck, res["file_key"], hide_invalid=True)
        return {"item_id": cid, "file_key": key, "key": key, "updated_at": res["updated_at"]}

    @router.put("/stream-choice")
    def compat_sc_put(body: dict[str, Any], principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        iid = int((body or {}).get("item_id") or 0)
        if iid <= 0:
            raise HTTPException(status_code=422, detail="item_id 必填")
        cid, ck = resolve_ck_by_id(ctx, iid)
        assert_item_allowed(ctx, principal, item_id=cid, canonical_key=ck)
        raw = str((body or {}).get("file_key") or (body or {}).get("key") or "").strip()
        key = stream_choice_key(ctx, principal, ck, raw)
        res = ctx.media_exp.set_stream_choice(ck, key, user_id=principal.user_id)
        key = stream_choice_key(ctx, principal, ck, res["file_key"], hide_invalid=True)
        return {"ok": True, "item_id": cid, "file_key": key, "key": key}

    @router.get("/playcache")
    def compat_pc_get(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.get_playcache_status()

    @router.post("/playcache/settings")
    async def compat_pc_set(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.media_exp.update_playcache_settings(int(body.get("remote_mb") or 0))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/playcache/clear")
    def compat_pc_clear(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.media_exp.clear_playcache()

    # --- Online Subtitle Workbench Compat (29 routes delegating to SubtitlePlotService) ---

    @router.get("/subtitles/providers")
    def compat_sub_providers(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.list_providers()

    @router.get("/subtitles/search")
    def compat_sub_search(q: str = "", item_id: int = 0, sources: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        ck = resolve_ck_by_id(ctx, item_id)[1] if item_id > 0 else ""
        if item_id > 0:
            assert_item_allowed(ctx, _user, item_id=item_id)
        return ctx.subtitles.search_online(query=q, canonical_key=ck, sources=[s.strip() for s in sources.split(",") if s.strip()] or None)

    @router.post("/subtitles/score")
    async def compat_sub_score(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        iid = int(body.get("item_id") or 0)
        ck = resolve_ck_by_id(ctx, iid)[1] if iid > 0 else ""
        if ck:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.score_candidates, list(body.get("items") or []),
                                       canonical_key=ck, owner=_user.user_id)

    @router.get("/subtitles/captcha")
    def compat_sub_captcha_get(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.subtitles.javzimu_provider().fetch_captcha()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.post("/subtitles/captcha")
    async def compat_sub_captcha_post(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        try:
            answer = str(body.get("answer") or body.get("code") or "").strip()
            cid = str(body.get("captchaId") or body.get("captcha_id") or "").strip()
            return await asyncio.to_thread(ctx.subtitles.submit_javzimu_captcha, cid, answer)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="验证码提交失败，请重试") from exc

    @router.get("/subtitles/javzimu/status")
    def compat_sub_javzimu_status(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.javzimu_provider().status()

    @router.post("/subtitles/save")
    async def compat_sub_save(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        iid = int(body.get("item_id") or 0)
        if iid <= 0:
            raise HTTPException(status_code=422, detail="item_id 必填")
        _, ck = resolve_ck_by_id(ctx, iid)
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

    @router.post("/subtitles/auto")
    async def compat_sub_auto(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        ids = list(body.get("item_ids") or [])
        if body.get("item_id"):
            ids.append(int(body["item_id"]))
        cks = [resolve_ck_by_id(ctx, int(i))[1] for i in ids]
        for ck in cks:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.auto_create_task, cks, min_score=int(body.get("min_score") or 60), lang=str(body.get("lang") or "chs"))

    @router.get("/subtitles/auto/tasks")
    def compat_sub_auto_tasks(limit: int = 50, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.auto_list_tasks(limit=limit)

    @router.get("/subtitles/auto/task")
    def compat_sub_auto_task(id: int = Query(default=0), _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.subtitles.auto_get_task(id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/subtitles/auto/task/cancel")
    async def compat_sub_auto_cancel(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        return await asyncio.to_thread(ctx.subtitles.auto_cancel_task, int(body.get("task_id") or 0))

    @router.get("/subtitles/owned")
    def compat_sub_owned(item_id: int = Query(default=0), _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        if item_id <= 0:
            raise HTTPException(status_code=422, detail="item_id 必填")
        cid, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, _user, canonical_key=ck)
        res = SubtitleAccess(ctx, _user).owned(ck)
        return {**res, "item_id": cid}

    @router.delete("/subtitles/owned")
    def compat_sub_owned_del(item_id: int = Query(default=0), name: str = "", sid: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, _user, canonical_key=ck)
        assert_can_edit_meta(_user)
        try:
            return ctx.subtitles.delete_owned(ck, name, sid=sid)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get("/subtitles/health")
    def compat_sub_health(
        limit: int = 500, offset: int = 0, q: str = "", status: str = "", content_type: str = "",
        scope: str = "all", include_cooldown: bool = True,
        _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        res = ctx.subtitles.health_scan(
            limit=limit, offset=offset, q=q, status=status, content_type=content_type,
            scope=scope, include_cooldown=include_cooldown,
        )
        allowed = resolve_allowed_library_keys(ctx, _user)
        if allowed is not None and isinstance(res.get("items"), list):
            with ctx.db.catalog_db() as cconn:
                ph = ",".join("?" for _ in allowed) if allowed else ""
                ok_cks = {
                    str(r["canonical_key"])
                    for r in cconn.execute(
                        f"SELECT DISTINCT i.canonical_key FROM catalog_items i "
                        f"JOIN catalog_sources s ON s.item_id = i.id WHERE s.library_key IN ({ph})",
                        tuple(allowed),
                    ).fetchall()
                } if ph else set()
            res["items"] = [it for it in res["items"] if str(it.get("canonical_key") or "") in ok_cks]
        return res

    @router.get("/subtitles/queue")
    def compat_sub_q(state: str = "", _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.subtitles.queue_list(state=state)

    @router.post("/subtitles/queue/add")
    async def compat_sub_q_add(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        cks = [resolve_ck_by_id(ctx, int(i))[1] for i in (body.get("ids") or [])]
        for ck in cks:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.queue_add, cks, lang=str(body.get("lang") or "chs"))

    @router.post("/subtitles/queue/set")
    async def compat_sub_q_set(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        _, ck = resolve_ck_by_id(ctx, int(body.get("metadata_id") or 0))
        assert_item_allowed(ctx, _user, canonical_key=ck)
        try:
            return await asyncio.to_thread(ctx.subtitles.queue_set, ck, str(body.get("action") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/subtitles/queue/clear-dead")
    async def compat_sub_q_clear(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        return await asyncio.to_thread(ctx.subtitles.queue_clear_dead, body.get("states"))

    @router.post("/subtitles/queue/match")
    async def compat_sub_q_match(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        _, ck = resolve_ck_by_id(ctx, int(body.get("metadata_id") or 0))
        assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.queue_match, ck, list(body.get("items") or []))

    @router.post("/subtitles/queue/confirm")
    async def compat_sub_q_confirm(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        _, ck = resolve_ck_by_id(ctx, int(body.get("metadata_id") or 0))
        assert_item_allowed(ctx, _user, canonical_key=ck)
        return await asyncio.to_thread(ctx.subtitles.queue_confirm, ck, chosen=body.get("chosen"), version=str(body.get("version") or ""))

    @router.get("/subtitles/versions")
    def compat_sub_vers(item_id: int = 0, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        ck = resolve_ck_by_id(ctx, item_id)[1] if item_id > 0 else ""
        return SubtitleAccess(ctx, _user).versions(ck)

    @router.get("/subtitles/local")
    def compat_sub_local(item_id: int = 0, name: str = "", source_id: int = 0,
                         _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return SubtitleAccess(ctx, _user).load(ck, name, source_id)

    @router.post("/subtitles/import")
    async def compat_sub_import(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        iid = int(body.get("item_id") or 0)
        ck = resolve_ck_by_id(ctx, iid)[1] if iid > 0 else ""
        if ck:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        try:
            return await asyncio.to_thread(
                ctx.subtitles.import_subtitle_base64,
                content_b64=str(body.get("content") or ""),
                filename=str(body.get("filename") or "subtitle.srt"),
                canonical_key=ck,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail="字幕导入失败，请检查文件格式") from exc

    @router.post("/subtitles/url")
    async def compat_sub_url(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_edit_meta(_user)
        body = await request.json()
        body = body if isinstance(body, dict) else {}
        iid = int(body.get("item_id") or 0)
        ck = resolve_ck_by_id(ctx, iid)[1] if iid > 0 else ""
        if ck:
            assert_item_allowed(ctx, _user, canonical_key=ck)
        try:
            return await asyncio.to_thread(ctx.subtitles.import_subtitle_url, url=str(body.get("url") or ""), canonical_key=ck)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="字幕链接拉取失败，请检查地址后重试") from exc

    @router.get("/subtitles/choice")
    def compat_sub_choice_get(item_id: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        res = SubtitleAccess(ctx, principal).choice(ck)
        return {**res, "item_id": cid} if res else {}

    @router.put("/subtitles/choice")
    async def compat_sub_choice_put(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        _, ck = resolve_ck_by_id(ctx, int(body.get("item_id") or 0))
        return SubtitleAccess(ctx, principal).select(
            ck, str(body.get("subtitle_id") or ""), disabled=body.get("disabled") is True
        )

    @router.get("/subtitles")
    def compat_sub_list(item_id: int = 0, source_id: int = 0,
                        principal: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        _, ck = resolve_ck_by_id(ctx, item_id)
        return SubtitleAccess(ctx, principal).inventory(ck, source_id)

    @router.get("/subtitle/{sid}")
    @router.head("/subtitle/{sid}", include_in_schema=False)
    def compat_sub_get(sid: str, format: str = "", _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        return SubtitleAccess(ctx, _user).content(sid, format)

    # ==================================================================
    # M3.5c: Search Intelligence, 14-Report Watch Stats, Tier Lists, Storage, Cast & Ops
    # ==================================================================

    @router.get("/suggest")
    def compat_suggest(q: str = "", types: str = "film", per: int = 6, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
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
    def compat_sh_get(limit: int = 20, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_history(limit=limit, user_id=principal.user_id)

    @router.post("/search/history")
    async def compat_sh_add(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.add_search_history(str(body.get("q") or ""), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/search/history")
    def compat_sh_del(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.delete_search_history(q=q, user_id=principal.user_id)

    @router.get("/search/reindex")
    def compat_reindex_get(_user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.reindex_status()

    @router.post("/search/reindex")
    def compat_reindex_post(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.reindex_pinyin(user_id=principal.user_id)

    @router.get("/search/misses")
    def compat_misses_get(limit: int = 40, todo: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_misses(limit=limit, todo=todo in ("1", "true"), user_id=principal.user_id)

    @router.delete("/search/misses")
    def compat_misses_del(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.delete_search_misses(q=q, user_id=principal.user_id)

    @router.get("/search/aliases")
    def compat_aliases_get(target: str = "", source: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.list_search_aliases(target=target, source=source, user_id=principal.user_id)

    @router.post("/search/aliases")
    async def compat_aliases_post(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.add_search_aliases(await request.json(), user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/search/aliases")
    def compat_aliases_del(alias: str = "", target: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.delete_search_aliases(alias, target=target, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/search/expand")
    def compat_expand(q: str = "", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.expand_search(
            q,
            user_id=principal.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.post("/names/check")
    async def compat_names_check(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        return {"ok": True, "data": ctx.search_stats_tier.check_names(list(body.get("items") or []), user_id=principal.user_id)}

    # --- Watch Stats (18 routes) ---

    @router.get("/stats")
    def compat_stats(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.summary_stats(user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.post("/stats/sample")
    async def compat_stats_sample(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            mid = int(body.get("metadata_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="metadata_id 必填")
        _, ck = resolve_ck_by_id(ctx, mid)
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
    def compat_st_overview(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_overview(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/trend")
    def compat_st_trend(weeks: int = 12, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_trend(weeks=weeks, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/when")
    def compat_st_when(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_when(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/heat")
    def compat_st_heat(mid: int = 0, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        ck = resolve_ck_by_id(ctx, mid)[1] if mid > 0 else "ALL"
        return ctx.search_stats_tier.stats_heat(canonical_key=ck, mid=mid if mid > 0 else None, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/calendar")
    def compat_st_cal(days: int = 371, scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_calendar(days=days, scope=scope, user_id=principal.user_id)

    @router.get("/stats/annual")
    def compat_st_annual(year: int = 0, scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_annual(year=year, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/stats/top")
    def compat_st_top(kind: str = "actor", limit: int = 10, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_top(kind=kind, limit=limit, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/stats/rebuild")
    def compat_st_rebuild(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "version": 2, "data": ctx.search_stats_tier.rebuild_stats(user_id=principal.user_id)}

    @router.post("/stats/purge")
    async def compat_st_purge(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.stats_purge(date_from=str(body.get("from") or ""), date_to=str(body.get("to") or ""), scope=str(body.get("scope") or "test"), user_id=_admin.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/stats/testdata")
    async def compat_st_testdata(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.stats_testdata(films=int(body.get("films") or 6), days=int(body.get("days") or 28), user_id=_admin.user_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/stats/tag-hygiene")
    def compat_st_th(limit: int = 12, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_tag_hygiene(limit=limit, user_id=principal.user_id)

    @router.get("/stats/dropoff")
    def compat_st_drop(kind: str = "actor", limit: int = 10, from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.stats_dropoff(kind=kind, limit=limit, date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/stats/dropcurve")
    def compat_st_dc(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_dropcurve(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    @router.get("/stats/idle")
    def compat_st_idle(days: int = 30, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_idle(days=days, user_id=principal.user_id)

    @router.get("/stats/funnel")
    def compat_st_funnel(days: int = 90, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_funnel(days=days, user_id=principal.user_id)

    @router.get("/stats/conflict")
    def compat_st_conflict(from_: str = Query(default="", alias="from"), to: str = "", scope: str = "real", principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.stats_conflict(date_from=from_, date_to=to, scope=scope, user_id=principal.user_id)

    # --- Tier, Storage, Cast, Crash & Update Manifest ---

    @router.post("/tier/generate")
    async def compat_tier_gen(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_generate(await request.json(), user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/tier/current")
    def compat_tier_cur(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_current(user_id=principal.user_id, sign_fn=_sign_fn(ctx))

    @router.get("/tier/snapshots")
    def compat_tier_snaps(limit: int = 20, offset: int = 0, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_snapshots(limit=limit, offset=offset, user_id=principal.user_id)

    @router.get("/tier/snapshots/{sid}")
    def compat_tier_snap_one(sid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.search_stats_tier.tier_snapshot_detail(sid, user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/tier/snapshots/{sid}")
    def compat_tier_snap_del(sid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.tier_snapshot_delete(sid, user_id=principal.user_id)

    @router.post("/tier/pick")
    async def compat_tier_pick(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.tier_pick(int(body.get("id") or 0), user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/storage")
    def compat_storage(refresh: bool = False, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.search_stats_tier.storage_report(force_refresh=refresh)

    @router.put("/storage")
    async def compat_storage_put(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_stats_tier.update_storage_budget(str(body.get("key") or ""), int(body.get("mb")))
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/storage/clean")
    async def compat_storage_clean(request: Request, _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        raw_age = body.get("age_days") if "age_days" in body else body.get("days")
        age_int: int | None = None
        if raw_age is not None and not (isinstance(raw_age, str) and raw_age.strip() == ""):
            if isinstance(raw_age, bool):
                raise HTTPException(status_code=400, detail="age_days/days 必须为非负整数")
            try:
                age_int = int(raw_age)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="age_days/days 必须为非负整数")
            if age_int < 0:
                raise HTTPException(status_code=400, detail="age_days/days 不能为负数")
        try:
            return await asyncio.to_thread(ctx.search_stats_tier.clean_storage, str(body.get("key") or ""), age_days=age_int,
                                           confirm_delete_all=body.get("confirm_delete_all") is True)
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/cast/token")
    def compat_cast_toks(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": {"items": ctx.search_stats_tier.list_cast_tokens(user_id=principal.user_id)}}

    @router.post("/cast/token")
    async def compat_cast_tok_create(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_cast(principal)
        try:
            body = await request.json()
        except Exception:
            body = {}
        base = f"{request.url.scheme}://{request.headers.get('host', '127.0.0.1:8780')}"
        return {"ok": True, "data": ctx.search_stats_tier.create_cast_token(hours=int((body or {}).get("hours") or 12), user_id=principal.user_id, base_url=base)}

    @router.delete("/cast/token/{token}")
    def compat_cast_tok_del(token: str, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"ok": True, "data": {"removed": ctx.search_stats_tier.delete_cast_token(token, user_id=principal.user_id)}}

    @router.post("/cast/link")
    async def compat_cast_link(request: Request, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        assert_can_cast(principal)
        body = await request.json()
        mid = int((body or {}).get("mid") or 0)
        if mid <= 0:
            raise HTTPException(status_code=422, detail="mid 必填")
        cid, ck = resolve_ck_by_id(ctx, mid)
        assert_item_allowed(ctx, principal, canonical_key=ck)
        with ctx.db.catalog_db() as cconn:
            row = cconn.execute("SELECT number, title FROM catalog_items WHERE id = ?", (cid,)).fetchone()
        source = str(body.get("source") or "avera.local")[:32]
        key = str(body.get("key") or "")[:64]
        base = f"{request.url.scheme}://{request.headers.get('host', '127.0.0.1:8780')}"
        existing = [
            t for t in ctx.search_stats_tier.list_cast_tokens(user_id=principal.user_id)
            if str(t.get("canonical_key") or "*") in ("*", ck)
        ]
        if existing and not body.get("regenerate"):
            tok_info = existing[0]
        else:
            tok_info = ctx.search_stats_tier.create_cast_token(hours=int(body.get("hours") or 12), user_id=principal.user_id, base_url=base)
        tok = tok_info["token"]
        k_q = f"&key={key}" if key else ""
        return {
            "ok": True,
            "data": {
                "mid": cid,
                "number": str(row["number"]) if row else ck,
                "title": str(row["title"]) if row else "",
                "source": source,
                "key": key,
                "token": tok,
                "expires_at": tok_info["expires_at"],
                "base": base,
                "url": f"{base}/api/user/play/{source}/{cid}?ct={tok}{k_q}",
                "cover_url": f"{base}/api/user/cast/cover/{cid}?ct={tok}",
                "subtitles_url": f"{base}/api/user/subtitles?item_id={cid}&ct={tok}",
                "subtitle_url_tpl": f"{base}/api/user/subtitle/{{sid}}?format=vtt&ct={tok}",
                "hint": "投屏链接使用有时效的只读令牌，可随时在设备与投屏页吊销。",
            },
        }

    @router.get("/cast/cover/{item_id}")
    def compat_cast_cover(item_id: int, _user: AuthPrincipal = Depends(require_user_or_cast), ctx: AppContext = Depends(get_ctx)) -> Response:
        cid, ck = resolve_ck_by_id(ctx, item_id)
        if _user.auth_mode != "signed":
            assert_item_allowed(ctx, _user, item_id=cid, canonical_key=ck)
        raw = ""
        with ctx.db.user_db() as uconn:
            ov = uconn.execute(
                "SELECT cover FROM meta_override WHERE user_id = ? AND canonical_key = ? AND cover != ''",
                (_user.user_id, ck),
            ).fetchone()
            if ov:
                raw = str(ov["cover"])
        if not raw:
            with ctx.db.catalog_db() as cconn:
                row = cconn.execute("SELECT poster_path, fanart_path FROM catalog_items WHERE id = ?", (cid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Item not found")
            raw = str(row["poster_path"] or row["fanart_path"] or "")
        if not raw:
            raise HTTPException(status_code=404, detail="No cover image")
        if raw.startswith("/api/user/photo/"):
            p = ctx.media_exp.resolve_photo_path(raw.rsplit("/", 1)[-1].split("?")[0])
            if p and p.is_file():
                return FileResponse(p, headers={"Cache-Control": "public, max-age=604800"})
        if raw.startswith(("http://", "https://")):
            from server.media.image_proxy import fetch_remote_image_cached
            cached_p, ctype = fetch_remote_image_cached(raw, ctx)
            if cached_p and cached_p.is_file():
                return FileResponse(cached_p, media_type=ctype or "image/jpeg", headers={"Cache-Control": "public, max-age=604800"})
            raise HTTPException(status_code=404, detail="Remote cover unavailable")
        p = ctx.resolve_local_media_path(raw)
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Cover file not found")
        rendered = ctx.thumbs.get_or_create(p, tier="thumb_md")
        return FileResponse(rendered.path, media_type=rendered.media_type, headers={"Cache-Control": "public, max-age=604800"})

    @router.post("/crash")
    async def compat_crash(request: Request, _user: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        return ctx.search_stats_tier.record_crash_report(str((body or {}).get("text") or ""))

    @router.get("/update/manifest")
    def compat_update_manifest(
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

    @router.get("/update/harmony/{digest}")
    @router.head("/update/harmony/{digest}", include_in_schema=False)
    def compat_harmony_package(
        digest: str,
        request: Request,
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        hdrs = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
        if set(request.query_params.keys()) != {"exp", "sig"}:
            raise HTTPException(status_code=400, detail="请从手机检查更新页面发起下载。", headers=hdrs)
        clean_digest = (digest or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", clean_digest):
            raise HTTPException(status_code=404, detail="安装包不存在，请重新检查更新。", headers=hdrs)
        if not ctx.signer.verify(f"/api/user/update/harmony/{clean_digest}", exp, sig):
            raise HTTPException(status_code=401, detail="下载链接已过期，请点「重试」重新检查更新。", headers=hdrs)
        rel = ctx.search_stats_tier.verify_harmony_package(clean_digest)
        if not rel:
            raise HTTPException(status_code=409, detail="安装包已更新或尚未就绪，请重新检查更新。", headers=hdrs)
        return FileResponse(
            rel["path"],
            media_type="application/octet-stream",
            filename=f"AVera-{rel['version']}.hap",
            headers=hdrs,
        )

    # --- P1-10: Trailer Compat Endpoints & P1-7 Thin AI Compat Forwarding ---

    @router.get("/trailer/{item_id}")
    @router.head("/trailer/{item_id}", include_in_schema=False)
    def compat_trailer_stream(
        item_id: int,
        request: Request,
        i: int = Query(default=0, ge=0),
        _u: AuthPrincipal = Depends(require_user_or_cast),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        _, ck = resolve_ck_by_id(ctx, item_id)
        assert_item_allowed(ctx, _u, canonical_key=ck)
        return ctx.trailers.stream_trailer(ck, i, request)

    @router.get("/trailers")
    def compat_trailers_blindbox(
        limit: int = Query(default=12, ge=1, le=30),
        _u: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if not ctx.settings.trailers_enabled:
            return {"ok": True, "enabled": False, "items": []}
        import json as _json
        allowed = resolve_allowed_library_keys(ctx, _u)
        hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=_u.user_id)
        with ctx.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT id, canonical_key, number, title, actors_json, poster_path, trailer_urls_json "
                "FROM catalog_items WHERE trailer_urls_json != '[]' AND trailer_urls_json != '' "
                + ("AND EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id=catalog_items.id AND cs.library_key IN (SELECT value FROM json_each(?))) " if allowed is not None else "")
                + "AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY RANDOM() LIMIT ?",
                ((_json.dumps(sorted(allowed)),) if allowed is not None else ()) + (_json.dumps(sorted(hidden)), limit),
            ).fetchall()
        items = []
        for r in rows:
            raw_t = [str(u) for u in _json.loads(r["trailer_urls_json"] or "[]") if u]
            if not raw_t:
                continue
            signed = ctx.sign_trailer_urls(str(r["canonical_key"]), raw_t)
            items.append({
                "id": int(r["id"]),
                "canonical_key": str(r["canonical_key"]),
                "number": str(r["number"]),
                "title": str(r["title"]),
                "actors": _json.loads(r["actors_json"] or "[]")[:3],
                "poster": ctx.sign_media_urls(int(r["id"])).get("thumb_md", "") if r["poster_path"] else "",
                "url": signed[0] if signed else "",
                "trailers": signed,
            })
        return {"ok": True, "enabled": True, "items": items}

    @router.post("/search/smart")
    def compat_spoken_search(
        body: dict[str, Any], principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        interpret = body.get("interpret") is True
        if interpret:
            assert_can_use_ai(ctx, principal)
        drop = body.get("drop_chips", [])
        dropped = drop.split(",") if isinstance(drop, str) else drop if isinstance(drop, list) else []
        try:
            limit = max(1, min(60, int(body.get("limit") or 30)))
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(status_code=400, detail="请使用有效的结果数量。")
        return ctx.search_curate.search_3d(
            str(body.get("q") or ""), limit=limit, drop_chips=[str(d) for d in dropped],
            user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            llm=ctx.llm if interpret else None,
        )

    @router.get("/search/smart")
    def compat_ai_smart_search(
        q: str = Query(..., min_length=1),
        drop_chips: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=60),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        dropped = [x.strip() for x in drop_chips.split(",") if x.strip()]
        return ctx.search_curate.smart_search(
            q,
            limit=limit,
            user_id=principal.user_id,
            drop_chips=dropped,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

    @router.get("/ai/visual-channels")
    def compat_ai_vchannels(response: Response, group_key: str = "", _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, _u, group_key)
        return {"ok": True, "items": ctx.vision.list_visual_channels(user_id=_u.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _u), group_item_ids=group_ids)}

    @router.get("/ai/contrast-blindbox")
    def compat_ai_blindbox(limit: int = 12, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.vision.build_contrast_blindbox(
            limit=max(1, min(40, limit)), ctx=ctx, user_id=_u.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, _u),
        )

    @router.get("/ai/plot-tags")
    def compat_ai_plot_tags(
        limit: int = 80,
        group_key: str = "",
        sort: str = "discover",
        seed: int = 0,
        _u: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        _, group_keys = resolve_group_scope(ctx, _u, group_key)
        return ctx.subtitles.list_plot_tags_summary(user_id=_u.user_id,
            limit=limit,
            group_canonical_keys=group_keys,
            sort=sort,
            seed=seed,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=resolve_allowed_library_keys(ctx, _u),
        )

    @router.get("/plot-tags")
    def compat_plot_tags_alias(
        q: str = "",
        group_key: str = "",
        limit: int = 120,
        offset: int = 0,
        include_candidates: bool = False,
        sort: str = "discover",
        seed: int = 0,
        _u: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        _, group_keys = resolve_group_scope(ctx, _u, group_key)
        res = ctx.subtitles.list_plot_tags_summary(user_id=_u.user_id,
            limit=limit,
            offset=offset,
            q=q,
            include_candidates=include_candidates,
            sort=sort,
            seed=seed,
            allowed_library_keys=resolve_allowed_library_keys(ctx, _u), sign_fn=_sign_fn(ctx),
            group_canonical_keys=group_keys,
        )
        items = list(res.get("items") or [])
        norm = [
            {
                "id": stable_facet_id("plot_tag", str(x.get("tag") or "")),
                "name": str(x.get("tag") or ""),
                "tag": str(x.get("tag") or ""),
                "count": int(x.get("film_count") or x.get("scene_count") or 0),
                "scene_count": int(x.get("scene_count") or 0),
                "film_count": int(x.get("film_count") or 0),
                "cover": str(x.get("cover") or ""),
                "covers": list(x.get("covers") or []),
                "hook_quote": str(x.get("hook_quote") or ""),
                "status": str(x.get("status") or "seed"),
                "latest_at": str(x.get("latest_at") or ""),
                "sample_mid": int(x.get("sample_mid") or 0),
                "featured_mid": int(x.get("featured_mid") or x.get("sample_mid") or 0),
                "featured_chapter_idx": int(x.get("featured_chapter_idx") or 0),
                "featured_start_ms": int(x.get("featured_start_ms") or 0),
            }
            for x in items
        ]
        # The summary cache is shared. Personalize the response copy only.
        if norm:
            with ctx.db.user_db() as conn:
                row = conn.execute("SELECT value_json FROM app_settings WHERE key=?",
                                   (f"facet_favorites:{_u.user_id}:plot",)).fetchone()
            try:
                raw = _json.loads(row[0]) if row else []
            except (TypeError, ValueError):
                raw = []
            fav = {str(k) for k in raw} if isinstance(raw, list) else set()
            for tag in norm:
                tag["isFavorite"] = tag["name"] in fav or str(tag["id"]) in fav
        return {
            "ok": True,
            "items": norm,
            "total": int(res.get("total") or len(norm)),
            "offset": int(res.get("offset") or 0),
            "limit": int(res.get("limit") or limit),
            "has_more": bool(res.get("has_more")),
            "sort": str(res.get("sort") or sort or "discover"),
            "seed": int(res.get("seed") or 0),
        }

    @router.post("/plot-tags/backfill-zero-ai")
    async def compat_plot_tags_backfill_zero_ai(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        tags = body.get("tags") if isinstance(body, dict) and isinstance(body.get("tags"), list) else None
        return ctx.subtitles.backfill_plot_tags_zero_ai(tag_names=tags)

    @router.post("/plot-tags/add")
    async def compat_plot_tags_add(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        name = str((body or {}).get("name") or "").strip()
        raw_al = (body or {}).get("aliases") or []
        if isinstance(raw_al, str):
            aliases = [x.strip() for x in re.split(r"[,，、/\s]+", raw_al) if x.strip()]
        else:
            aliases = [str(x).strip() for x in raw_al if str(x).strip()]
        try:
            return ctx.subtitles.add_custom_plot_tag(name, aliases=aliases)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Batch Chapters Backfill, Policy & Vision Engine Compat ---

    @router.get("/chapters/backfill/estimate")
    def compat_chapters_bf_estimate(
        limit: int = Query(default=20, ge=1, le=200),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.subtitles.estimate_chapters_backfill(limit=limit)

    @router.get("/chapters/backfill/status")
    def compat_chapters_bf_status(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.subtitles.get_chapters_backfill_status()

    @router.post("/chapters/backfill/start")
    async def compat_chapters_bf_start(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        return ctx.subtitles.start_chapters_backfill(
            limit=int((body or {}).get("limit") or 20),
            force=bool((body or {}).get("force", False)),
        )

    @router.post("/chapters/backfill/stop")
    def compat_chapters_bf_stop(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.subtitles.stop_chapters_backfill()

    @router.get("/chapters/policy")
    def compat_chapters_policy_get(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, **ctx.subtitles.get_chapters_policy()}

    @router.post("/chapters/policy")
    async def compat_chapters_policy_set(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.subtitles.save_chapters_policy(
            warm_mode=body.get("warm_mode") if isinstance(body, dict) else None,
            offpeak_only=body.get("offpeak_only") if isinstance(body, dict) and "offpeak_only" in body else None,
        )

    @router.get("/vision/engine")
    @router.get("/vision/engine/status")
    def compat_vision_engine_status(
        onboarding_only: bool = False,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, _user)
        if onboarding_only:
            return ctx.vision.vision_onboarding_hint()
        return ctx.vision.vision_reader_status(allowed)

    @router.post("/vision/engine/install")
    def compat_vision_install(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return ctx.vision.install_visual_model()

    @router.post("/vision/engine/stop-download")
    def compat_vision_cancel_download(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        ctx.vision.local_encoder.store.stop()
        return ctx.vision.vision_status()

    @router.post("/vision/engine/uninstall")
    def compat_vision_uninstall(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return ctx.vision.uninstall_visual_model()

    @router.post("/vision/engine/onboard-dismiss")
    def compat_vision_dismiss(_admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return ctx.vision.set_vision_engine_settings(onboard_dismissed=True)

    @router.post("/vision/engine/idle-warmup")
    async def compat_vision_idle(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ):
        body = await request.json()
        value = body.get("idle_warmup", body.get("enabled")) if isinstance(body, dict) else None
        if not isinstance(value, bool):
            raise HTTPException(status_code=400, detail="请选择是否在空闲时分析剧照。")
        return ctx.vision.set_vision_engine_settings(idle_warmup=value)

    @router.post("/vision/engine/enable")
    def compat_vision_engine_enable(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.vision.set_vision_engine_settings(enabled=True)

    @router.post("/vision/engine/disable")
    def compat_vision_engine_disable(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.vision.set_vision_engine_settings(enabled=False)

    @router.post("/vision/engine/settings")
    async def compat_vision_engine_settings(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.vision.set_vision_engine_settings(
            enabled=body.get("enabled") if isinstance(body, dict) and "enabled" in body else None,
            idle_warmup=body.get("idle_warmup") if isinstance(body, dict) and "idle_warmup" in body else None,
        )

    @router.post("/vision/engine/backfill")
    async def compat_vision_engine_backfill(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        return ctx.vision.start_vision_backfill(limit=int((body or {}).get("limit") or 100), stop=False)

    @router.post("/vision/engine/backfill/stop")
    def compat_vision_engine_backfill_stop(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.vision.start_vision_backfill(stop=True)

    @router.get("/plot-tags/{tag_key}/media")
    def compat_plot_tag_media(
        tag_key: str,
        tag_name: str = "",
        group_key: str = "",
        actor: str = "",
        page: int = 1,
        page_size: int = 40,
        limit: int = 0,
        pin_mid: int = 0,
        pin_chapter: int = 0,
        _u: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        want = tag_key.strip()
        allowed = resolve_allowed_library_keys(ctx, _u)
        from server.domains.group_scope import resolve_group_scope
        _, group_keys = resolve_group_scope(ctx, _u, group_key)
        if want.isdecimal() and len(want) <= 10:
            fid = int(want)
            named = tag_name.strip()
            valid_pair = named and stable_facet_id("plot_tag", named) == fid
            if valid_pair:
                with ctx.db.user_db() as conn:
                    if conn.execute("SELECT 1 FROM media_plot_tags WHERE tag_name=? LIMIT 1", (named,)).fetchone():
                        want = named
            if want == tag_key.strip():
                names = ctx.subtitles.plot_tag_names(fid)
                if len(names) == 1:
                    want = names[0]
                elif len(names) > 1:
                    # CRC collisions must keep the legacy first-visible popular match.
                    start = 0
                    while True:
                        labels = ctx.subtitles.list_plot_tags_summary(
                            user_id=_u.user_id, limit=500, offset=start, include_candidates=True, sort="popular",
                            allowed_library_keys=allowed, group_canonical_keys=group_keys,
                        )
                        found = next((row["tag"] for row in labels["items"] if row["tag"] in names), None)
                        if found is not None:
                            want = found
                            break
                        if not labels["has_more"] or not labels["items"]:
                            want = named if valid_pair else names[0]
                            break
                        start += len(labels["items"])
                elif valid_pair:
                    want = named
        eff_lim = max(1, min(100, int(limit or page_size or 40)))
        eff_off = max(0, (max(1, int(page or 1)) - 1) * eff_lim)
        return ctx.subtitles.list_plot_tag_scenes(
            want, user_id=_u.user_id, limit=eff_lim, offset=eff_off, actor=actor,
            pin_mid=pin_mid, pin_chapter=pin_chapter,
            sign_fn=_sign_fn(ctx),
            allowed_library_keys=allowed,
            group_canonical_keys=group_keys,
        )

    @router.get("/visual-channels")
    def compat_visual_channels_list(response: Response, group_key: str = "", include_hidden: bool = False,
                                    _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        allowed = resolve_allowed_library_keys(ctx, _u)
        from server.domains.group_scope import resolve_group_scope
        group_ids, group_keys = resolve_group_scope(ctx, _u, group_key)
        st = ctx.vision.vision_reader_status(allowed) if allowed is not None else ctx.vision.vision_status()
        if group_keys is not None:
            with ctx.db.user_db() as conn:
                args = (_json.dumps(list(group_keys)),)
                movies, attrs = conn.execute("SELECT COUNT(DISTINCT canonical_key),COUNT(*) FROM still_attrs WHERE canonical_key IN (SELECT value FROM json_each(?))", args).fetchone()
                embeddings = conn.execute("SELECT COUNT(*) FROM still_embeddings WHERE canonical_key IN (SELECT value FROM json_each(?))", args).fetchone()[0]
            st = {**st, "indexed_movies": movies, "indexed_attrs": attrs, "indexed_embeddings": embeddings}
        return {
            "ok": True,
            "items": ctx.vision.list_visual_channels(user_id=_u.user_id, with_previews=True, allowed_library_keys=allowed,
                                                     group_item_ids=group_ids, include_hidden=include_hidden),
            "indexed_movies": int(st.get("indexed_movies") or 0),
            "indexed_attrs": int(st.get("indexed_attrs") or 0),
            "indexed_embeddings": int(st.get("indexed_embeddings") or 0),
            "warming": bool((st.get("backfill") or {}).get("running")),
        }

    @router.post("/visual-channels")
    async def compat_visual_channels_create(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.vision.create_visual_channel(
                user_id=_u.user_id,
                name=str((body or {}).get("name") or "").strip(),
                prompt_text=str((body or {}).get("prompt_text") or (body or {}).get("prompt") or "").strip(),
                query_text=str((body or {}).get("query_text") or (body or {}).get("query") or "").strip(),
                color_hint=str((body or {}).get("color_hint") or "#D95382").strip(),
                seed_still_urls=list((body or {}).get("seed_still_urls") or []),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/visual-channels/{channel_id}")
    def compat_visual_channels_update(channel_id: str, body: VisualChannelEdit | VisualChannelVisibility,
                                      _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.vision.update_visual_channel(channel_id, user_id=_u.user_id, **body.model_dump())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/visual-channels/{channel_id}")
    def compat_visual_channels_delete(channel_id: str, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.vision.delete_visual_channel(channel_id, user_id=_u.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/visual-channels/{channel_id}/stills")
    def compat_visual_channel_stills(response: Response, channel_id: str, limit: int = 36, group_key: str = "",
                                     shuffle: bool = False, _u: AuthPrincipal = Depends(require_user),
                                     ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, _u, group_key)
        try:
            return ctx.vision.query_visual_channel(
                channel_id, limit=limit, user_id=_u.user_id, require_channel=True, shuffle=shuffle,
                allowed_library_keys=resolve_allowed_library_keys(ctx, _u), group_item_ids=group_ids)
        except FileNotFoundError as exc:
            raise HTTPException(404, "视觉频道不存在") from exc

    @router.post("/stills/similar")
    async def compat_stills_similar(request: Request, _u: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        body = await request.json()
        url = str((body or {}).get("still_url") or (body or {}).get("url") or "").strip()
        if url.startswith("/api/v1/gallery/"):
            from starlette.concurrency import run_in_threadpool
            from server.ai.gallery.explorer import similar
            try:
                mid, limit = int(body.get("metadata_id") or 0), int(body.get("limit") or 24)
            except (TypeError, ValueError, OverflowError) as exc:
                raise HTTPException(400, "请重新选择图片。") from exc
            return await run_in_threadpool(similar, ctx, _u, url, mid, limit)
        return ctx.vision.search_similar_stills(
            allowed_library_keys=resolve_allowed_library_keys(ctx, _u),
            still_url=str((body or {}).get("still_url") or (body or {}).get("url") or "").strip(),
            metadata_id=int((body or {}).get("metadata_id") or 0),
            canonical_key=str((body or {}).get("canonical_key") or "").strip(),
            query_text=str((body or {}).get("query") or (body or {}).get("q") or "").strip(),
            limit=int((body or {}).get("limit") or 24),
        )

    @router.get("/radar")
    def compat_ai_radar(
        tab: str = "",
        include_picks: bool = False,
        actor_id: int = 0,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
        collection: bool = False,
        actor_name: str = "",
        compact: bool = False,
        take: int = 0,
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        res = ctx.search_curate.get_radar_feed(user_id=principal.user_id, group=False)
        followed_names = res["follows"]
        with ctx.db.user_db() as conn:
            progress = {r["actor_key"]: r for r in ctx.search_curate.radar_actor_progress(
                conn, principal.user_id,
            )}
            health = [dict(r) for r in conn.execute("SELECT * FROM radar_provider_health ORDER BY provider")]

        regular = res["regular_items"]
        folded = res["folded_compilations"]
        names = {str(n).lower() for n in followed_names}
        names.update(str(it["actor_key"]).lower() for it in regular + folded if it["kind"] == "actor")
        actors = {}
        owned_by_actor: dict[str, set[int]] = {}
        missing_by_actor: dict[str, set[str]] = {}
        with ctx.db.catalog_db() as cconn:
            if names:
                ph = ",".join("?" * len(names))
                candidates = cconn.execute(
                    f"SELECT id, canonical_name, avatar_path FROM actors WHERE lower(canonical_name) IN ({ph})", tuple(names),
                ).fetchall()
                visible = set()
                if candidates and allowed_libs:
                    # Same source test as is_actor_visible, on one account-scoped
                    # reader for the entire roster. No grant means no actor IDs.
                    with ctx.db.catalog_for_user(principal.user_id) as view:
                        visible = {row[0] for row in view.execute(
                            "SELECT DISTINCT ia.actor_id FROM item_actors ia "
                            "JOIN catalog_sources cs ON cs.item_id=ia.item_id "
                            "WHERE ia.actor_id IN (SELECT value FROM json_each(?)) "
                            "AND cs.library_key IN (SELECT value FROM json_each(?))",
                            (_json.dumps([a["id"] for a in candidates]), _json.dumps(sorted(allowed_libs))))}
                for ar in candidates:
                    if allowed_libs is None or ar["id"] in visible:
                        actors[ar["canonical_name"].lower()] = ar
            if actors:
                ph = ",".join("?" * len(actors))
                owned_sql, scope = owned_condition(allowed_libs)
                for nm, iid in cconn.execute(
                    "SELECT a.canonical_name, ia.item_id FROM actors a JOIN item_actors ia ON ia.actor_id=a.id "
                    f"JOIN catalog_items ci ON ci.id=ia.item_id WHERE a.id IN ({ph}) AND {owned_sql}",
                    (*[a["id"] for a in actors.values()], *scope),
                ):
                    owned_by_actor.setdefault(nm.lower(), set()).add(iid)

        today = dt.date.today()
        recent = (today - dt.timedelta(days=180)).isoformat()
        for it in regular + folded:
            nm = it["actor_key"]
            key = nm.lower() if it["kind"] == "actor" else f"{it['kind']}:{nm}"
            ar = actors.get(key) if it["kind"] == "actor" else None
            it["actor_id"] = int(ar["id"]) if ar else 0
            it["actor_name"] = ar["canonical_name"] if ar else nm
            if compact:
                it["cover"] = it["cover_url"]
            else:
                it["cover"] = ctx.public_image_url(it["cover_url"])
                it["cover_url"] = it["cover"]
                it["stills"] = [ctx.public_image_url(url) for url in it["stills"] if url]
            it["is_noise"] = it["is_compilation"] and it["state"] != "promoted_regular"
            release = it["release_date"][:10]
            if it["owned"]:
                it["bucket"] = "owned"
            elif release > today.isoformat():
                it["bucket"] = "upcoming"
            elif release >= recent:
                it["bucket"] = "missing_new"
            else:
                it["bucket"] = "missing_old"
            if not it["is_noise"]:
                if it["owned"]:
                    owned_by_actor.setdefault(key, set()).add(it["metadata_id"])
                else:
                    from server.db.canonical import normalize_number
                    missing_by_actor.setdefault(key, set()).add(
                        normalize_number(it["canonical_key"]) or it["canonical_key"]
                    )

        follows_objs = []
        for nm in followed_names:
            # A second device may have unfollowed during the catalog query.
            if nm not in progress:
                continue
            key = nm.lower()
            ar = actors.get(key)
            owned = len(owned_by_actor.get(key, ()))
            missing = len(missing_by_actor.get(key, ()))
            follows_objs.append({
                "actor_id": int(ar["id"]) if ar else 0, "name": nm, "actor_name": nm,
                "avatar": ctx.public_image_url(ar["avatar_path"]) if ar else "",
                "added_at": progress[nm]["created_at"],
                **{k: progress[nm][k] for k in ("last_status", "last_sync", "last_error", "last_fetched",
                                                "last_attempt", "last_added", "last_sources")},
                "coverage": progress[nm].get("coverage"),
                "owned_count": owned, "missing_count": missing, "total_count": owned + missing,
            })
        def in_scope(it):
            if collection and actor_name:
                return it["kind"] == "actor" and it["actor_key"] == actor_name
            return not actor_id or it["actor_id"] == actor_id

        items = [it for it in regular if in_scope(it)]
        noise_items = [it for it in folded if in_scope(it)]
        items = ctx.search_curate.merge_matches(items)
        noise_items = ctx.search_curate.merge_matches(noise_items)
        focus = next((f for f in follows_objs if f["actor_id"] == actor_id), None) if collection and actor_id else None
        if collection and actor_name:
            focus = next((f for f in follows_objs if f["actor_name"] == actor_name), None)
            if not focus:
                raise HTTPException(404, "订阅已变化，请刷新名单。")
        if follows_objs:
            from server.ai.radar_catalogue import projections
            try:
                catalogues = projections(ctx.db, principal.user_id, [f["actor_name"] for f in follows_objs],
                                         detail=focus["actor_name"] if focus else None)
            except LookupError as exc:
                raise HTTPException(404, "订阅已变化，请刷新名单。") from exc
            for follow in follows_objs:
                data = catalogues.get(follow["actor_name"])
                if data and data["has_catalogue"]:
                    owned = data["counts"]["owned"]
                    total = data["released_regular"]
                    follow.update(owned_count=owned, missing_count=total - owned, total_count=total)
        groups = {}
        entries = None
        if (include_picks and items) or focus:
            if compact:
                from server.ai.radar_gaps import collection_entries, pick_states
                keys = {it["canonical_key"] for it in items if not it["owned"]}
                if focus:
                    name = focus["actor_name"]
                    with ctx.db.user_db() as uconn:
                        entries = collection_entries(uconn, principal.user_id, name, catalogues[name])
                    keys.update(row["number"] for row in entries)
                groups = pick_states(ctx.pool, principal.user_id, keys)
            else:
                from server.ingest.work_cards import index
                with ctx.db.user_db() as uconn:
                    uconn.execute("BEGIN")
                    groups = index(ctx.pool, uconn, principal.user_id).groups
            for it in items:
                if it["owned"]:
                    continue
                group = groups.get(it["canonical_key"])
                it["pick_state"] = (group.history or group.state) if group else "unlisted"
                if group and group.noise_reason:
                    it["pick_reason"] = group.noise_reason
        for group in (items, noise_items):
            group.sort(key=lambda it: (it["release_date"], it["number"]), reverse=True)
        tabs = {k: [it for it in items if it["bucket"] == k] for k in ("upcoming", "missing_new", "missing_old")}
        tabs.update(all=[it for it in items if not it["owned"]], wanted=[it for it in items if it["state"] == "wanted"
                    or it.get("pick_state") in ("wanted", "queued", "verify")])
        selected_tab = tab.strip().lower() or "all"
        if focus:
            from server.ai.radar_gaps import collection as actor_collection
            tabs, res["collection"] = actor_collection(
                ctx, principal.user_id, focus, items, groups, catalogues[focus["actor_name"]],
                compact_tab=selected_tab if compact else None, take=take, entries=entries,
            )
        counts = {k: len(group) for k, group in tabs.items()}
        tabs.update(new=tabs["missing_new"], missing=tabs["all"], noise=noise_items,
                    owned=[it for it in items if it["owned"]])
        now_ts = dt.datetime.now().timestamp()
        prov_out = []
        if ctx.scraper.r18.ready and not any(h["provider"] == "r18dev" for h in health):
            health.append({"provider": "r18dev"})
        for h in health:
            cd = float(h.get("cooldown_until") or 0)
            prov_out.append({
                "provider": str(h.get("provider") or ""),
                "fail_count": int(h.get("fail_count") or 0),
                "in_cooldown": cd > now_ts,
                "cooldown_mins": max(1, int((cd - now_ts + 59) / 60)) if cd > now_ts else 0,
                "updated_at": str(h.get("updated_at") or ""),
                "cooldown_until": cd,
                "offline_ready": h.get("provider") == "r18dev" and ctx.scraper.r18.ready,
                "last_error": str(h.get("last_error") or ""),
            })

        sync = ctx.search_curate.sync_state(principal.user_id)
        selected = tabs.get(selected_tab, tabs["all"])
        if compact:
            # Only materialize private image URLs for returned cards. Raw provider
            # references must never escape through the legacy duplicate arrays.
            res.pop("regular_items", None)
            res.pop("folded_compilations", None)
            res["items_total"] = len(selected)
            # A deep link without a matching follow has no collection pager.
            if take > 0 and (not collection or focus):
                selected = selected[:take]
        if not collection and selected:
            from server.ai.radar_artwork import attach_alert_alternatives
            attach_alert_alternatives(ctx, principal.user_id, selected, compact=compact)
        if compact:
            for card in {id(row): row for row in [*selected, *noise_items]}.values():
                original_cover = card.get("cover") or ""
                card["cover"] = ctx.public_image_url(original_cover)
                if "cover_url" in card:
                    card["cover_url"] = (card["cover"] if card["cover_url"] == original_cover
                                         else ctx.public_image_url(card["cover_url"]))
                card["stills"] = [ctx.public_image_url(url) for url in card.get("stills", ()) if url]
                if card.get("cover_alternatives"):
                    card["cover_alternatives"] = [
                        ctx.public_image_url(url) for url in card["cover_alternatives"] if url
                    ]
        return {
            **res, "items": selected,
            "follows": follows_objs, "tab_counts": counts,
            "noise_count": len(noise_items), "noise_items": noise_items if compact else noise_items[:80],
            "providers": prov_out, "sync_state": sync, "syncing": sync["running"],
        }

    @router.get("/radar/actor/{aid}")
    def radar_actor(aid: int, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
            raise HTTPException(status_code=404, detail="演员不存在")
        feed = compat_ai_radar("all", actor_id=aid, principal=principal, ctx=ctx, collection=True)
        row = next((f for f in feed["follows"] if f["actor_id"] == aid), None)
        if row:
            return {"ok": True, "following": True, **row}
        items = [it for it in feed["regular_items"] if it["actor_id"] == aid]
        owned = sum(it["owned"] for it in items)
        return dict(ok=True, actor_id=aid, following=False, last_sync="", owned_count=owned,
                    total_count=len(items), missing_count=len(items) - owned)

    @router.post("/radar/sync")
    def compat_radar_sync(payload: RadarSyncPayload | None = None, principal: AuthPrincipal = Depends(require_user),
                          ctx: AppContext = Depends(get_ctx)):
        body = payload or RadarSyncPayload()
        return ctx.search_curate.start_radar_sync_bg(body.actor_id, body.mode, ctx.pool, principal.user_id, manual=True)

    @router.post("/radar/follow")
    async def compat_radar_follow(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        aid = int((body or {}).get("actor_id") or 0)
        actor_key = str((body or {}).get("actor_key") or (body or {}).get("name") or "").strip()
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        if aid > 0:
            if allowed_libs is not None and not ctx.discovery.is_actor_visible(aid, allowed_libs, user_id=principal.user_id):
                raise HTTPException(status_code=404, detail="演员不存在")
            actor_key = ctx.discovery._resolve_actor_name_by_id(aid)
        elif actor_key:
            aid = ctx.discovery.lookup_actor(actor_key, user_id=principal.user_id, allowed_library_keys=allowed_libs)["id"]
            if aid:
                actor_key = ctx.discovery._resolve_actor_name_by_id(aid)
        if not actor_key:
            raise HTTPException(status_code=422, detail="缺少 actor_id 或演员名称")
        action = str((body or {}).get("action") or "").strip().lower()
        want_follow = action != "remove" if action else bool((body or {}).get("follow", True))
        if want_follow:
            ctx.search_curate.upsert_radar_subscription(
                kind="actor", target_value=actor_key, fetch_avwiki=False, user_id=principal.user_id,
            )
            ctx.search_curate.start_radar_sync_bg(actor_id=aid, mode="full", pool_service=ctx.pool,
                                                  user_id=principal.user_id, actor_name=actor_key)
            return dict(ok=True, followed=True, following=True, actor=actor_key, actor_id=aid, actor_name=actor_key)
        ctx.search_curate.unfollow_actor(actor_key, user_id=principal.user_id)
        return dict(ok=True, followed=False, following=False, actor=actor_key, actor_id=aid, actor_name=actor_key)

    @router.post("/radar/cover-recovery")
    def radar_cover_recovery(payload: dict[str, str], response: Response,
                             principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ai.radar_artwork import recover
        response.headers["Cache-Control"] = "private, no-store"
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请使用本人账号查看。")
        try:
            return recover(ctx, principal.user_id, payload.get("actor", "").strip(),
                           payload.get("number", "").strip())
        except LookupError as exc:
            raise HTTPException(404, "清单已变化，请刷新后重试。") from exc

    @router.post("/radar/collection-choice")
    def radar_collection_choice(payload: dict[str, str], principal: AuthPrincipal = Depends(require_user),
                                ctx: AppContext = Depends(get_ctx)):
        from server.ai.radar_gaps import admit
        try:
            return admit(ctx, principal.user_id, payload.get("actor", "").strip(),
                         payload.get("number", "").strip(), payload.get("action", ""))
        except LookupError as exc:
            raise HTTPException(404, "订阅已变化，请刷新名单。") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/radar/state")
    @router.post("/radar/item-state")
    async def compat_radar_item_state(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        num = str((body or {}).get("number") or "").strip()
        st = str((body or {}).get("state") or "new").strip().lower()
        if not num:
            raise HTTPException(status_code=422, detail="number 必填")
        try:
            return ctx.search_curate.set_radar_state(num, st, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
