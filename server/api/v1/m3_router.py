"""M3 FastAPI router: Full-Scenario AI, Caretaker & SLA Watchdog, Subscription Pool, Sniffer & 6-Slot Plugins."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from server.api.v1.groups_router import FileAssignment
from server.domains import radar_shelf
from server.api.v1.m2_router import LLMConfigPayload, LLM_PRESETS, update_llm_config
from server.api.v1.router import get_ctx, require_admin, require_admin_or_curate, require_user
from server.db.connection import utc_now_iso
from server.domains.creator_visuals import ASSET_PREFIX, is_asset_url
from server.domains.creators import (
    creator_subscription_ids, discover_popular_creators, discovered_profile, ensure_discovered_creator_in_catalog,
    get_creator_discover_sources, ingest_creator_trends, set_discovered_creator_dismissed,
)
from server.auth import AuthPrincipal
from server.ai.subtitle_access import SubtitleAccess
from server.context import AppContext
from server.plugins import purposes
from server.plugins.manager import PluginManifestError
from server.rbac import assert_can_edit_meta, assert_can_download, assert_can_use_ai, assert_item_allowed, assert_source_allowed, resolve_allowed_library_keys


class StoryRequest(BaseModel):
    style: str = "cinematic"
    regenerate: bool = False


class FeedbackDraft(BaseModel):
    category: str = Field(default="问题反馈", max_length=80)
    user_note: str = Field(default="", max_length=10000)
    page_route: str = Field(default="", max_length=1000)
    page_title: str = Field(default="", max_length=300)
    client_errors: list[dict[str, Any]] = Field(default_factory=list)
    include_logs: bool = True
    use_ai: bool = True
    omitted_error_count: int = Field(default=0, ge=0)


class FeedbackSubmit(FeedbackDraft):
    title: str = Field(max_length=500)
    markdown: str = Field(max_length=100000)
    screenshots: list[str] = Field(default_factory=list, max_length=3)


class DailyDismissPayload(BaseModel):
    canonical_key: str = Field(default="", max_length=512)
    item_id: int | None = Field(default=None, gt=0)


class DailyDeckSavePayload(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    subtitle: str = Field(default="", max_length=500)
    save_mode: Literal["auto", "dynamic", "snapshot"] = "auto"
    save_rules: dict[str, Any] = Field(default_factory=dict)
    item_ids: list[int] = Field(default_factory=list, max_length=500)


class ShortsFeedbackPayload(BaseModel):
    canonical_key: str
    action: str
    heat_level: int = 2
    watch_ms: int = 0


class WithdrawShortLike(BaseModel):
    canonical_key: str = Field(min_length=1)
    feedback_id: int = Field(gt=0, le=9223372036854775807)


class VisualChannelCreatePayload(BaseModel):
    name: str = Field(min_length=1)
    prompt: str = Field(min_length=1)


class MLVisionConfigPayload(BaseModel):
    ml_base_url: str | None = None
    protocol: str | None = None
    model: str | None = None
    api_key: str | None = None


class SmartCollectionPayload(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""
    rules: dict[str, Any] = Field(default_factory=dict)


class MomentPlaylistPayload(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""


class MomentItemPayload(BaseModel):
    canonical_key: str
    file_key: str = Field("", max_length=64)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    label: str = ""
    quote_text: str = ""


class SelectedRadarActors(BaseModel):
    names: list[str] = Field(min_length=1, max_length=100)


class RadarSyncPayload(BaseModel):
    actor_id: int = Field(0, ge=0)
    mode: str = Field("incremental", pattern="^(incremental|full)$")


class RadarFollowPayload(BaseModel):
    actor_key: str = Field(min_length=1)


class RadarCandidatePayload(BaseModel):
    actor_key: str
    canonical_key: str
    title: str
    release_date: str = ""
    runtime_sec: int = 0
    actors: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class CaretakerJobConfigPayload(BaseModel):
    enabled: bool | None = None
    schedule_mode: str | None = None
    sla_minutes: int | None = None


class CaretakerHeartbeatPayload(BaseModel):
    job_id: str = Field(min_length=1)
    name: str = ""
    status: str = "ok"
    summary: str = ""
    sla_minutes: int = 360
    fix_hint: str = ""
    error: str = ""


class ActorMergePayload(BaseModel):
    source_name: str = Field(min_length=1)
    target_name: str = Field(min_length=1)


class JavActorReconcilePayload(BaseModel):
    dry_run: bool = False
    allow_network: bool = True
    bridge_limit: int = Field(default=80, ge=0, le=500)
    film_budget: int = Field(default=60, ge=0, le=300)


class JavActorEnrichPayload(BaseModel):
    limit: int = Field(default=120, ge=1, le=1000)
    include_gfriends: bool = True
    include_javdatabase: bool = True
    include_wiki: bool = True
    include_yunet: bool = True
    giga_first: bool = True


class LocalizePostersPayload(BaseModel):
    rebind_limit: int = Field(default=0, ge=0, le=100000)
    remote_limit: int = Field(default=0, ge=0, le=10000)
    max_workers: int = Field(default=6, ge=1, le=8)
    smart_crop_landscape: bool = True
    include_all_remote_fanart: bool = False


class CreatorCluePayload(BaseModel):
    title: str = Field(default="", max_length=1024)
    uri: str = Field(min_length=1, max_length=8192)


class PoolImportPayload(BaseModel):
    source_channel: str = "manual_mcp"
    blocked_keywords: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    historical: bool = False


class IntakeConfirmation(BaseModel, extra="forbid", strict=True):
    ref: str = Field(pattern="^[a-f0-9]{64}$")
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    number: str = Field(min_length=1, max_length=64)
    confirm: bool


class PoolReviewRequest(BaseModel, extra="forbid", strict=True):
    action: Literal["enable", "disable", "refresh", "visible"]
    ids: list[int] = Field(default_factory=list, max_length=20)
    confirm: bool = False


class PoolDecisionPayload(BaseModel):
    revision: str = Field(default="", max_length=64)
    decision: str  # want | tombstone | defer | cancel | undo
    reason: str = "user_skipped"
    auto_download: bool | None = None


class WaitTarget(BaseModel, extra="forbid"):
    require_local: bool = False
    min_resolution: Literal[0, 720, 1080, 2160] = 0
    subtitled: bool = False
    min_edition: Literal["", "cracked", "ltx", "uncensored"] = ""


def _dump_wait_target(target: WaitTarget | None) -> dict[str, Any] | None:
    if target is None:
        return None
    data = target.model_dump()
    if not data.get("min_edition"):
        data.pop("min_edition", None)
    return data


class WantedDispatchPayload(BaseModel):
    limit: Any = 50
    provider: str = Field(default="", max_length=64)
    item_ids: list[Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]] = Field(
        default_factory=list, description="Omit for all wanted items. An empty list selects none."
    )


class PoolTargetPayload(BaseModel, extra="forbid"):
    target: WaitTarget | None
    auto_download: bool | None = None


class LibraryChoice(BaseModel, extra="forbid"):
    decision: Literal["want", "cancel", "defer", "tombstone", "revert"]
    revision: str = Field(min_length=64, max_length=64)
    target: WaitTarget | None = None


class PoolChannelUpdatePayload(BaseModel):
    channel: str = ""
    name: str | None = None
    enabled: bool | None = None
    dispatch_mode: str | None = None  # manual_review | auto_push
    poll_interval_minutes: int | None = None
    auto_push_filters: dict[str, Any] | None = None


class PoolBatchDecidePayload(BaseModel):
    revisions: dict[int, str] = Field(default_factory=dict, max_length=200)
    item_ids: list[int] = Field(default_factory=list)
    decision: str  # want | tombstone | defer
    reason: str = "user_batch"
    trigger_action: str = ""
    selected_uri: str = Field(default="", max_length=8192)


class CreatorSniffPayload(BaseModel):
    public_sources: list[str] | None = None
    limit: int = Field(default=20, ge=1, le=100)


class CreatorSubscribePayload(BaseModel):
    subscribed: bool | None = None


class DiscoverIngestPayload(BaseModel):
    source_name: str = ""
    source_plugin: str = ""
    distill_with_llm: bool = False
    items: list[dict[str, Any]]


class DiscoverPicture(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    revision: str = Field(default="", max_length=64)
    candidate: str = Field(default="", max_length=256)
    upload: str = Field(default="", max_length=4194304)


class DiscoverRefreshPayload(BaseModel):
    warm_visuals: bool = True
    visual_limit: int = Field(default=16, ge=0)


class DiscoverDismissPayload(BaseModel):
    dismissed: bool = True


class DiscoverSniffPayload(CreatorSniffPayload):
    public_sources: list[str] | None = Field(default=None, max_length=5)
    name: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, max_length=12)
    handles: list[str] = Field(default_factory=list, max_length=12)


class DiscoverSubscribePayload(CreatorSubscribePayload):
    canonical_name: str = Field(min_length=1, max_length=80)
    display_name: str = Field(default="", max_length=120)
    kind: str = ""
    platform: str = Field(default="", max_length=60)
    aliases: list[str] = Field(default_factory=list, max_length=12)
    handles: list[str] = Field(default_factory=list, max_length=12)
    bio: str = Field(default="", max_length=500)


class SniffIngestPayload(BaseModel):
    canonical_key: str
    raw_text: str = ""
    links: list[str] = Field(default_factory=list)
    release_date: str = ""
    manual_paste: bool = False


class PluginInstallationPayload(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    restore: bool = Field(strict=True)
    confirm: bool = Field(strict=True)


class PluginUpdatePayload(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class PluginPurposePayload(BaseModel):
    purposes: list[str] = Field(max_length=len(purposes.OPTIONS))


class PluginActionPayload(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    expected_version: str | None = Field(None, max_length=96)
    expected_user_id: int | None = Field(None, gt=0)


class OrganizerPolicyPayload(BaseModel):
    metadata_dir: str | None = Field(None, max_length=500)
    update_mode: str | None = None
    thumb: bool | None = None
    stills: bool | None = None
    avatars: bool | None = None
    subtitle_copy: bool | None = None
    enabled: bool | None = None
    preset: str | None = None
    template: str | None = None
    mode: str | None = None
    conflict_policy: str | None = None
    write_nfo: bool | None = None
    write_images: bool | None = None
    auto_on_tier0: bool | None = None
    cleanup_empty_dirs: bool | None = None
    target_root: str | None = None


class OrganizerBatchPayload(BaseModel):
    draft: OrganizerPolicyPayload | None = None
    token: str = Field("", max_length=96)
    offset: int = Field(0, ge=0)
    folder: str = Field("", max_length=500)
    metadata_only: bool = False
    source_ids: list[int] | None = Field(None, max_length=1000)
    confirm_replace: bool = Field(False, strict=True)
    library_key: str = Field(min_length=1)
    canonical_keys: list[str] = Field(default_factory=list)
    limit: int = Field(default=200, ge=1, le=1000)


class IngestPipelineConfigPayload(BaseModel):
    stage1_scrape: str | None = None
    stage2_warmup: str | None = None
    stage3_subtitle: str | None = None
    stage4_ai: str | None = None
    night_start_hour: int | None = None
    night_end_hour: int | None = None
    auto_scan_enabled: bool | None = None
    auto_scan_interval_sec: int | None = None
    cloud_watch_enabled: bool | None = None
    cloud_watch_interval_sec: int | None = None
    cloud_watch_max_depth: int | None = Field(None, ge=1, le=16)
    cloud_watch_budget_per_tick: int | None = Field(None, ge=1, le=500)
    cloud_watch_step_delay_sec: float | None = Field(None, ge=0, le=4)
    subtitle_min_score: int | None = None


class ProfileTestRequest(BaseModel):
    profile_id: str = ""
    draft: dict[str, Any] | None = None


def mount_ai_routes(router: APIRouter, *, compat: bool = False) -> None:
    prefix = "/ai" if compat else "/ai/llm"

    @router.get(prefix + "/config")
    def get_config(
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        config = ctx.llm.cfg.masked_dict()
        return {"ok": True, "config": config, "presets": LLM_PRESETS, **config}

    @router.put(prefix + "/config")
    def put_config(
        payload: LLMConfigPayload,
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        config = update_llm_config(ctx, payload)
        return {"ok": True, "config": config, **config}

    @router.post(prefix + "/test-profile")
    def test_profile(
        payload: ProfileTestRequest,
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.llm.test_profile(payload.profile_id, payload.draft)

    @router.post(prefix + "/models")
    def list_profile_models(
        payload: ProfileTestRequest,
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.llm.list_models(payload.profile_id, payload.draft)

    @router.get("/ai/analyzed")
    def analyzed(
        limit: int = Query(default=30, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        content_type: str = "",
        q: str = "",
        story_only: bool = False,
        exclude_story: bool = False,
        sort: str = "recent",
        mood: str = "",
        seed: int = Query(default=0, ge=0),
        include_counts: bool = False,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.subtitles.list_analyzed_films(
            limit=limit, offset=offset, content_type=content_type, sign_fn=ctx.sign_media_urls,
            q=q, story_only=story_only, exclude_story=exclude_story,
            sort=sort, mood=mood, seed=seed,
            user_id=principal.user_id, include_counts=include_counts,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            hidden_ids=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id),
        )

    for alias in (("/chapters/analyzed", "/plot_tags/analyzed") if compat else ("/ai/chapters",)):
        router.add_api_route(alias, analyzed, methods=["GET"])


def _set_creator_subscription(ctx: AppContext, creator_id: int, name: str,
                              subscribed: bool | None, user_id: int) -> dict[str, Any]:
    now = utc_now_iso()
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO pool_channels(channel,name,updated_at) VALUES('creator_selfie','创作者订阅',?)",
            (now,),
        )
        if subscribed is None:
            subscribed = creator_id not in creator_subscription_ids(conn, user_id)
        key = f"creator:{creator_id}"
        if subscribed:
            # A follow is not a pending download. Never dispatch the creator as a film.
            conn.execute(
                "INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,created_at,updated_at) "
                "VALUES(?,?,'creator_selfie','following',?,?,?) "
                "ON CONFLICT(user_id,canonical_key,channel) DO UPDATE SET decision='following',"
                "meta_json=excluded.meta_json,updated_at=excluded.updated_at",
                (user_id, key, json.dumps({"creator_id": creator_id, "title": name}, ensure_ascii=False), now, now),
            )
        else:
            conn.execute(
                "DELETE FROM subscription_pool_items WHERE user_id=? AND canonical_key=? AND channel='creator_selfie'",
                (user_id, key),
            )
            conn.execute("DELETE FROM radar_checks WHERE user_id=? AND kind='creator' AND target_value=?",
                         (user_id, key))
    return {"ok": True, "creator_id": creator_id, "subscribed": subscribed, "pool_channel": "creator_selfie"}


def _creator_profile(ctx: AppContext, principal: AuthPrincipal, creator_id: int) -> dict[str, Any]:
    try:
        return ctx.creators.get_creator_detail(
            creator_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )["creator"]
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="找不到该创作者") from exc


def build_m3_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1-m3-ai-caretaker-eco"])

    @router.get("/local-copy/jobs")
    def local_copy_jobs(user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return ctx.local_copies.list(user.user_id, 0, admin=True, allowed=resolve_allowed_library_keys(ctx, user))

    @router.post("/local-copy/jobs/clear-failed")
    def clear_failed_local_copy_jobs(user: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.local_copies import CopyIssue
        try:
            return ctx.local_copies.clear_failed(user.user_id)
        except CopyIssue:
            raise HTTPException(403, "当前账号无法管理保存任务。") from None

    mount_ai_routes(router)

    # Mounted ahead of the older M3.5 health handler. Keep its defaults and auth.
    @router.get("/subtitles/health")
    def subtitles_health(
        limit: int = 100, offset: int = 0, q: str = "", status: str = "", content_type: str = "",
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

    # --- 1. Dynamic Ambient Glass (OKLCH Palette) ---

    @router.get("/ai/palette/{canonical_key}")
    def ai_get_palette(
        canonical_key: str,
        force: bool = Query(default=False),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.palettes.get_or_extract(canonical_key, force=force)

    @router.post("/ai/palette/warm")
    def ai_warm_palettes(
        limit: int = Query(default=40, ge=1, le=200),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.palettes.warm_missing(limit=limit)

    # --- 2. 3-Tier Subtitles, Line-Number Chapters & Visual Light-Novel Story Mode ---

    @router.get("/ai/subtitles/{canonical_key}")
    def ai_list_subtitles(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        items = SubtitleAccess(ctx, principal).discover(canonical_key)
        return {"ok": True, "canonical_key": canonical_key, "items": items}

    @router.post("/ai/subtitles/{canonical_key}/upload")
    async def ai_upload_subtitle(
        canonical_key: str,
        file: UploadFile = File(...),
        analysis_only: bool = Query(default=False),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import asyncio
        raw = await file.read()
        try:
            return await asyncio.to_thread(
                ctx.subtitles.save_uploaded_subtitle,
                canonical_key, file.filename or f"{canonical_key}.srt", raw, analysis_only=analysis_only,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/ai/chapters/{canonical_key}/analyze")
    def ai_analyze_chapters(
        canonical_key: str,
        force: bool = Query(default=False),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_use_ai(ctx, principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.subtitles.analyze_chapters(canonical_key, force=force, user_id=principal.user_id)

    @router.get("/ai/chapters/{canonical_key}")
    def ai_get_chapters(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        res = ctx.subtitles.get_chapters(canonical_key, user_id=principal.user_id)
        return {"ok": True, "available": res is not None, "data": res}

    @router.post("/ai/story/{canonical_key}")
    def ai_story_mode(
        canonical_key: str,
        payload: StoryRequest,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_use_ai(ctx, principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.subtitles.get_or_generate_story(
            canonical_key, style=payload.style, regenerate=payload.regenerate, user_id=principal.user_id
        )

    # --- 3. Shorts (刷一刷) Invisible 4-Tier Wave Warming & Inline Cues ---

    @router.get("/shorts/feed")
    def shorts_feed(
        limit: int = Query(default=10, ge=1, le=60),
        dur: int = Query(default=15, ge=5, le=60),
        pace: str = Query(default="balanced"),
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
        group_ids = None
        if group_key.strip():
            from server.domains.group_scope import resolve_group_scope
            group_ids, _ = resolve_group_scope(ctx, principal, group_key)
        return ctx.shorts.build_feed(
            limit=limit,
            dur_sec=dur,
            pace=pace,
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

    @router.get("/shorts/liked")
    def previous_likes(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Proof for the old browser-only list. Do not receive or adopt unowned local data."""
        with ctx.db.user_db() as conn:
            likes = conn.execute(
                "SELECT canonical_key,created_at FROM shorts_feedback WHERE user_id=? AND action='like' "
                "ORDER BY id DESC LIMIT 500", (principal.user_id,),
            ).fetchall()
        if not likes:
            return {"items": []}
        allowed = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_db() as conn:
            visible = {
                row["canonical_key"]: (row["id"], row["number"])
                for row in conn.execute(
                    "SELECT id,canonical_key,number FROM catalog_items WHERE number<>'' AND canonical_key IN "
                    "(SELECT value FROM json_each(?)) AND EXISTS (SELECT 1 FROM catalog_sources s "
                    "WHERE s.item_id=catalog_items.id AND (? OR s.library_key IN (SELECT value FROM json_each(?))))",
                    (json.dumps([r["canonical_key"] for r in likes]), allowed is None, json.dumps(list(allowed or []))),
                )
            }
        return {"items": [
            {"meta_id": visible[r["canonical_key"]][0], "number": visible[r["canonical_key"]][1],
             "liked_at": r["created_at"]} for r in likes if r["canonical_key"] in visible
        ]}

    @router.post("/shorts/feedback")
    def shorts_feedback(
        payload: ShortsFeedbackPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if resolve_allowed_library_keys(ctx, principal) is not None:
            assert_item_allowed(ctx, principal, canonical_key=payload.canonical_key)
        try:
            return ctx.shorts.record_feedback(
                payload.canonical_key,
                payload.action,
                heat_level=payload.heat_level,
                watch_ms=payload.watch_ms,
                user_id=principal.user_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/shorts/feedback/withdraw")
    def withdraw_short_like(payload: WithdrawShortLike, principal: AuthPrincipal = Depends(require_user),
                            ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return ctx.shorts.withdraw_like(principal.user_id, payload.feedback_id, payload.canonical_key)

    # --- 4. Vision Channels, Living Actor Universe & Contrast Blindbox ---

    @router.get("/ai/visual-channels")
    def list_visual_channels(
        response: Response,
        group_key: str = "",
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        allowed = resolve_allowed_library_keys(ctx, _user)
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, _user, group_key)
        return {"ok": True, "items": ctx.vision.list_visual_channels(user_id=_user.user_id, allowed_library_keys=allowed, group_item_ids=group_ids)}

    @router.post("/ai/visual-channels")
    def create_visual_channel(
        payload: VisualChannelCreatePayload,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.vision.create_custom_channel(payload.name, payload.prompt, user_id=_user.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/ai/visual-channels/query")
    def query_visual_channel(
        response: Response,
        q: str = Query(..., min_length=1),
        group_key: str = "",
        limit: int = Query(default=24, ge=1, le=60),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        from server.domains.group_scope import resolve_group_scope
        group_ids, _ = resolve_group_scope(ctx, _user, group_key)
        return ctx.vision.query_visual_channel(
            q, limit=limit, user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user), group_item_ids=group_ids
        )

    @router.get("/ai/ml/config")
    def get_ml_vision_config(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, **ctx.vision.get_ml_config(include_secret=False)}

    @router.put("/ai/ml/config")
    def save_ml_vision_config(
        payload: MLVisionConfigPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            **ctx.vision.save_ml_config(
                ml_base_url=payload.ml_base_url,
                protocol=payload.protocol,
                model=payload.model,
                api_key=payload.api_key,
            ),
        }

    @router.get("/actors/{actor_name}/universe")
    def get_actor_universe(
        actor_name: str,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.vision.actor_universe(actor_name, user_id=_user.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, _user))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="演员不存在") from exc

    @router.get("/ai/contrast-blindbox")
    def contrast_blindbox(
        limit: int = Query(default=12, ge=1, le=40),
        actor: str = Query(default=""),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.vision.build_contrast_blindbox(
            limit=limit, actor=actor, ctx=ctx, user_id=_user.user_id,
            allowed_library_keys=resolve_allowed_library_keys(ctx, _user),
        )

    # --- 5. 3D Hybrid Search, Taste, Smart/Moment Playlists & Actor Radar ---

    @router.get("/search/smart")
    def search_smart(
        q: str = Query(default=""),
        drop_chips: str = Query(default=""),
        limit: int = Query(default=30, ge=1, le=100),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        dropped = [x.strip() for x in drop_chips.split(",") if x.strip()]
        res = ctx.search_curate.search_3d(
            q,
            limit=limit,
            user_id=principal.user_id,
            drop_chips=dropped,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        if q.strip() and len(res.get("items") or res.get("films") or []) <= 2:
            ctx.search_stats_tier.record_search_miss(q, len(res.get("items") or res.get("films") or []), user_id=principal.user_id)
        return res

    @router.post("/search/smart")
    def search_smart_post(
        body: dict[str, Any],
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        # Def endpoint runs off the event loop. Only this explicit opt-in may
        # contact the configured model, and only with the supplied words.
        interpret = body.get("interpret") is True
        if interpret:
            assert_can_use_ai(ctx, principal)
        raw_drop = body.get("drop_chips")
        if isinstance(raw_drop, str):
            dropped = [x.strip() for x in raw_drop.split(",") if x.strip()]
        elif isinstance(raw_drop, list):
            dropped = [str(x).strip() for x in raw_drop if str(x).strip()]
        else:
            dropped = []
        q_str = str(body.get("q") or "")
        try:
            limit = max(1, min(100, int(body.get("limit") or 30)))
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(status_code=400, detail="请使用有效的结果数量。")
        res = ctx.search_curate.search_3d(
            q_str, limit=limit, llm=ctx.llm if interpret else None,
            user_id=principal.user_id,
            drop_chips=dropped,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        if q_str.strip() and len(res.get("items") or res.get("films") or []) <= 2:
            ctx.search_stats_tier.record_search_miss(q_str, len(res.get("items") or res.get("films") or []), user_id=principal.user_id)
        return res

    @router.get("/search/recommendations")
    def search_recommendations(
        limit: int = Query(default=12, ge=1, le=30),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.search_recommendations(limit=limit, user_id=principal.user_id)

    @router.get("/ai/plot-tags")
    def list_ai_plot_tags(
        group_key: str = "",
        limit: int = Query(default=80, ge=1, le=200),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        _, group_keys = resolve_group_scope(ctx, _user, group_key)
        return ctx.subtitles.list_plot_tags_summary(
            user_id=_user.user_id,
            limit=limit, sign_fn=ctx.sign_media_urls, allowed_library_keys=resolve_allowed_library_keys(ctx, _user),
            group_canonical_keys=group_keys,
        )

    @router.get("/ai/plot-tags/{tag}/scenes")
    def list_ai_plot_tag_scenes(
        tag: str,
        group_key: str = "",
        limit: int = Query(default=40, ge=1, le=100),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.domains.group_scope import resolve_group_scope
        _, group_keys = resolve_group_scope(ctx, _user, group_key)
        return ctx.subtitles.list_plot_tag_scenes(
            tag, user_id=_user.user_id, limit=limit, sign_fn=ctx.sign_media_urls, allowed_library_keys=resolve_allowed_library_keys(ctx, _user),
            group_canonical_keys=group_keys,
        )

    @router.get("/ai/vision/status")
    def ai_vision_status(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.vision.vision_reader_status(resolve_allowed_library_keys(ctx, _user))

    @router.post("/ai/vision/backfill")
    async def ai_vision_backfill(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import asyncio
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        return await asyncio.to_thread(
            ctx.vision.start_vision_backfill,
            limit=int(body.get("limit") or 50),
            stop=bool(body.get("stop", False)),
        )

    @router.post("/ai/stills/similar")
    def ai_stills_similar(
        body: dict[str, Any],
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            iid = int(body.get("metadata_id") or body.get("item_id") or 0)
            limit = int(body.get("limit") or 12)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="没有识别到这张剧照，请重新选择。") from None
        return ctx.vision.find_similar_stills(
            still_url=str(body.get("still_url") or body.get("url") or ""),
            canonical_key=str(body.get("canonical_key") or ""), metadata_id=iid,
            query_text=str(body.get("query_text") or ""), limit=limit,
            allowed_library_keys=resolve_allowed_library_keys(ctx, _user),
        )

    @router.post("/ai/chapters/backfill")
    async def ai_chapters_backfill(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import asyncio
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        if bool(body.get("stop", False)):
            return await asyncio.to_thread(ctx.subtitles.stop_chapters_backfill)
        return await asyncio.to_thread(
            ctx.subtitles.start_chapters_backfill,
            limit=int(body.get("limit") or 20),
            force=bool(body.get("force", False)),
        )

    @router.get("/llm/profiles")
    def list_llm_profiles(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "items": ctx.llm.list_profiles()}

    @router.post("/llm/profiles")
    async def save_llm_profile(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.llm.save_profile(
                str((body or {}).get("name") or ""),
                dict(body or {}),
                activate=bool((body or {}).get("activate", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/llm/profiles/{name}/activate")
    def activate_llm_profile(
        name: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.llm.activate_profile(name)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/llm/profiles/{name}")
    def delete_llm_profile(
        name: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.llm.delete_profile(name)

    @router.get("/ai/taste")
    def ai_taste_profile(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        prof = ctx.search_curate.build_taste_profile(user_id=principal.user_id)
        dcfg = ctx.discovery.get_daily_config(user_id=principal.user_id)
        prof["preset"] = dcfg["preset"]
        prof["explore_ratio"] = dcfg["explore_ratio"]
        return prof

    def _m3_sign_fn(ctx: AppContext):
        from server.compat.m35_compat import _sign_fn
        return _sign_fn(ctx)

    @router.get("/daily/decks")
    def daily_decks(mode: Literal["all", "plot", "visual", "explore"] = "all", batch: int = Query(0, ge=0, le=999),
                    limit: int = Query(12, ge=6, le=24), principal: AuthPrincipal = Depends(require_user),
                    ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        from server.compat.router import hydrate_daily
        allowed = resolve_allowed_library_keys(ctx, principal)
        config = ctx.discovery.get_daily_config(user_id=principal.user_id)
        recs = ctx.search_curate.build_daily_recommendations(user_id=principal.user_id, mode=mode, batch=batch, limit=limit,
                  preset=config["preset"], explore_ratio=config["explore_ratio"], allowed_library_keys=allowed)
        decks = ctx.search_curate.build_daily_decks(user_id=principal.user_id, mode=mode, batch=batch, allowed_library_keys=allowed)
        decks, recs = hydrate_daily(ctx, decks, recs)
        return {"ok": True, "mode": mode, "batch": batch, "decks": decks, "recommend": recs}

    @router.post("/daily/decks/save")
    def save_daily_deck(payload: DailyDeckSavePayload, principal: AuthPrincipal = Depends(require_user),
                        ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        name = payload.title.strip()
        if not name:
            raise HTTPException(422, "片单名称不能为空")
        allowed = resolve_allowed_library_keys(ctx, principal)
        if payload.save_rules and payload.save_mode != "snapshot":
            supported = {"min_rating", "mark", "marks", "tag", "actor", "year_from", "year_to", "min_year", "min_score", "content_type", "mood", "plot_tags", "visual_terms", "studio", "director", "series", "has_sub", "has_chapters", "has_story", "unwatched", "version_tags"}
            if set(payload.save_rules) - supported:
                raise HTTPException(422, "片单包含不支持的条件")
            for field in ("plot_tags", "visual_terms", "version_tags"):
                if field in payload.save_rules and (not isinstance(payload.save_rules[field], list) or not payload.save_rules[field] or any(not isinstance(x, str) or not x.strip() for x in payload.save_rules[field])):
                    raise HTTPException(422, "片单条件必须包含有效的标签")
            for field in ("has_sub", "has_chapters", "has_story", "unwatched"):
                if field in payload.save_rules and type(payload.save_rules[field]) is not bool:
                    raise HTTPException(422, "请检查片单条件")
            try:
                ctx.search_curate.evaluate_smart_collection(payload.save_rules, user_id=principal.user_id, allowed_library_keys=allowed)
            except (ValueError, TypeError, OverflowError) as exc:
                raise HTTPException(422, "请检查片单条件") from exc
            with ctx.db.user_db() as conn:
                row = conn.execute("SELECT id FROM smart_collections WHERE user_id=? AND name=? ORDER BY id LIMIT 1", (principal.user_id, name)).fetchone()
            if row:
                result = ctx.search_curate.update_smart_collection(int(row[0]), user_id=principal.user_id, name=name, rules=payload.save_rules)
            else:
                result = ctx.search_curate.create_smart_collection(name, payload.save_rules, description=payload.subtitle, user_id=principal.user_id)
            return {"ok": True, "kind": "dynamic", "id": result["id"], "name": name, "auto_updating": True, "message": "已存入「我的片单」（新片入库自动更新）"}
        hidden = ctx.smart_groups.get_hidden_item_ids(scope="home", user_id=principal.user_id) | ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id)
        with ctx.db.catalog_for_user(principal.user_id) as conn:
            rows = conn.execute("SELECT id,canonical_key FROM catalog_items WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(payload.item_ids),)).fetchall()
            scoped = None if allowed is None else {r[0] for r in conn.execute("SELECT DISTINCT item_id FROM catalog_sources WHERE library_key IN (SELECT value FROM json_each(?))", (json.dumps(list(allowed)),))}
            keys = [r["canonical_key"] for r in rows if r["id"] not in hidden and (scoped is None or r["id"] in scoped)]
        try:
            result = ctx.discovery.create_collection(name, user_id=principal.user_id)
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(409, str(exc)) from exc
        with ctx.db.user_db() as conn:
            conn.executemany("INSERT INTO collection_items(user_id,collection_id,canonical_key,created_at) VALUES(?,?,?,?)", [(principal.user_id, result["id"], ck, utc_now_iso()) for ck in keys])
        return {"ok": True, "kind": "snapshot", "id": result["id"], "name": result["name"], "count": len(keys), "auto_updating": False, "message": f"已存入「我的片单」（共 {len(keys)} 部）"}

    @router.post("/daily/dismiss")
    def dismiss_daily_item(
        payload: DailyDismissPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_for_user(principal.user_id) as conn:
            if payload.item_id is not None:
                row = conn.execute("SELECT id, canonical_key FROM catalog_items WHERE id=?", (payload.item_id,)).fetchone()
            else:
                row = conn.execute("SELECT id, canonical_key FROM catalog_items WHERE canonical_key=?", (payload.canonical_key.strip(),)).fetchone()
        if not row or (payload.canonical_key and payload.canonical_key.strip() != row["canonical_key"]):
            raise HTTPException(status_code=404, detail="影片不存在")
        assert_item_allowed(ctx, principal, item_id=int(row["id"]))
        from server.ai.daily_curator import dismiss_item
        dismiss_item(ctx.db, principal.user_id, str(row["canonical_key"]))
        ctx.search_curate.invalidate_daily_recommendations_cache(principal.user_id)
        return {"ok": True}

    @router.get("/collections/smart")
    def list_smart_collections(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "items": ctx.search_curate.list_smart_collections(
                user_id=principal.user_id,
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                private_hidden_ids=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id),
            ),
        }

    @router.post("/collections/smart/preview")
    def preview_smart_collection(
        payload: SmartCollectionPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            items = ctx.search_curate.evaluate_smart_collection(
                payload.rules, user_id=principal.user_id,
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                private_hidden_ids=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id),
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="请检查片单条件和年份") from exc
        return {"ok": True, "total": len(items), "items": items[:5]}

    @router.post("/collections/smart")
    def create_smart_collection(
        payload: SmartCollectionPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.create_smart_collection(
            payload.name, payload.rules, description=payload.description, user_id=principal.user_id
        )

    @router.get("/collections/smart/{collection_id}/items")
    def get_smart_collection_items(
        collection_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.search_curate.smart_collection_items(
                collection_id,
                user_id=principal.user_id,
                sign_fn=_m3_sign_fn(ctx),
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                private_hidden_ids=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put("/collections/smart/{collection_id}")
    async def update_smart_collection(
        collection_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_curate.update_smart_collection(
                collection_id,
                user_id=principal.user_id,
                name=body.get("name") if "name" in body else None,
                rules=body.get("rules") if "rules" in body else None,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/collections/smart/{collection_id}")
    def delete_smart_collection(
        collection_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.search_curate.delete_smart_collection(collection_id, user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/collections/moments")
    def list_moment_playlists(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "items": ctx.search_curate.list_moment_playlists(
                user_id=principal.user_id,
                sign_fn=_m3_sign_fn(ctx),
                allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
                private_hidden_ids=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=principal.user_id),
            ),
        }

    @router.post("/collections/moments")
    def create_moment_playlist(
        payload: MomentPlaylistPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.create_moment_playlist(
            payload.name, payload.description, user_id=principal.user_id
        )

    @router.put("/collections/moments/{playlist_id}")
    async def update_moment_playlist(
        playlist_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_curate.update_moment_playlist(
                playlist_id,
                user_id=principal.user_id,
                name=body.get("name") if "name" in body else None,
                description=body.get("description") if "description" in body else None,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/collections/moments/{playlist_id}")
    def delete_moment_playlist(
        playlist_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.search_curate.delete_moment_playlist(playlist_id, user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/collections/moments/{playlist_id}/items")
    def add_moment_playlist_item(
        playlist_id: int,
        payload: MomentItemPayload,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_item_allowed(ctx, _user, canonical_key=payload.canonical_key)
        try:
            return ctx.search_curate.add_moment_item(
                playlist_id,
                payload.canonical_key,
                payload.start_ms,
                payload.end_ms,
                label=payload.label,
                quote_text=payload.quote_text,
                file_key=payload.file_key,
                user_id=_user.user_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.delete("/collections/moments/{playlist_id}/items/{entry_id}")
    def delete_moment_playlist_item(
        playlist_id: int,
        entry_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.search_curate.remove_moment_playlist_item(playlist_id, entry_id, user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/radar")
    def get_actor_radar(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.get_radar_feed(user_id=principal.user_id)

    @router.get("/radar/catalogue")
    def actor_catalogue(name: str = Query(min_length=1, max_length=256), view: str = "all",
                        offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=80),
                        q: str = Query("", max_length=120), site: str = "",
                        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ai.radar_catalogue import directory
        try:
            return directory(ctx.db, principal.user_id, name, view, offset, limit, q, site)
        except LookupError as exc:
            raise HTTPException(404, "当前账号未追更该演员。") from exc

    @router.post("/radar/sync")
    def sync_actor_radar(
        payload: RadarSyncPayload | None = None,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = payload or RadarSyncPayload()
        return ctx.search_curate.start_radar_sync_bg(body.actor_id, body.mode, ctx.pool, principal.user_id, manual=True)

    @router.post("/radar/follows")
    def follow_actor_radar(
        payload: RadarFollowPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.follow_actor(payload.actor_key, user_id=principal.user_id)

    @router.delete("/radar/follows/{actor_key}")
    def unfollow_actor_radar(
        actor_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.unfollow_actor(actor_key, user_id=principal.user_id)

    @router.post("/radar/state")
    async def set_radar_item_state(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return ctx.search_curate.set_radar_state(
                str((body or {}).get("canonical_key") or ""),
                str((body or {}).get("state") or ""),
                actor_key=str((body or {}).get("actor_key") or ""),
                user_id=principal.user_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/radar/candidates")
    def ingest_radar_candidate(
        payload: RadarCandidatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.ingest_radar_candidate(
            payload.actor_key,
            payload.canonical_key,
            payload.title,
            user_id=_admin.user_id,
            release_date=payload.release_date,
            runtime_sec=payload.runtime_sec,
            actors=payload.actors,
            tags=payload.tags,
        )

    def shelf_call(fn, ctx, principal, *args, **kwargs):
        if principal.auth_mode in ("scoped_token", "cast"):
            raise HTTPException(403, "请使用自己的账号查看订阅资料。")
        try:
            return fn(ctx, principal.user_id, resolve_allowed_library_keys(ctx, principal), *args, **kwargs)
        except radar_shelf.ShelfUnavailable as exc:
            raise HTTPException(404, "这部作品已不在你的订阅资料中，请刷新。") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/radar/shelf")
    def radar_shelf_list(
        section: Literal["missing", "folded", "wanted", "owned"] = "missing",
        q: str = Query("", max_length=120), offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=60),
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ):
        return shelf_call(radar_shelf.list_shelf, ctx, principal, section=section, q=q, offset=offset, limit=limit)

    @router.get("/radar/shelf/{number}")
    def radar_shelf_detail(number: str, principal: AuthPrincipal = Depends(require_user),
                           ctx: AppContext = Depends(get_ctx)):
        return shelf_call(radar_shelf.detail, ctx, principal, number)

    @router.post("/radar/shelf/{number}/refresh")
    def radar_shelf_refresh(number: str, principal: AuthPrincipal = Depends(require_admin),
                            ctx: AppContext = Depends(get_ctx)):
        return shelf_call(radar_shelf.supplement, ctx, principal, number)

    @router.get("/radar/shelf/{number}/files")
    def radar_shelf_files(number: str, q: str = Query("", max_length=128), offset: int = Query(0, ge=0),
                          principal: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return shelf_call(radar_shelf.file_choices, ctx, principal, number, q, offset)

    @router.post("/radar/shelf/{number}/files")
    def radar_shelf_match(number: str, payload: FileAssignment, principal: AuthPrincipal = Depends(require_admin),
                          ctx: AppContext = Depends(get_ctx)):
        return shelf_call(radar_shelf.match_file, ctx, principal, number, payload)

    @router.post("/radar/check-selected")
    def check_selected(body: SelectedRadarActors, principal: AuthPrincipal = Depends(require_user),
                       ctx: AppContext = Depends(get_ctx)):
        return ctx.search_curate.start_radar_sync_bg(pool_service=ctx.pool, user_id=principal.user_id,
                                                     manual=True, selected_names=body.names)

    @router.get("/radar/subscriptions")
    def list_5d_radar_subscriptions(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.list_radar_subscriptions(user_id=principal.user_id)

    @router.post("/radar/subscriptions")
    async def upsert_5d_radar_subscription(
        request: Request,
        background: BackgroundTasks,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            fetch_aliases = bool((body or {}).get("fetch_avwiki", True))
            result = await asyncio.to_thread(
                ctx.search_curate.upsert_radar_subscription,
                kind=str((body or {}).get("kind") or "actor"),
                target_value=str((body or {}).get("target_value") or ""),
                mode=str((body or {}).get("mode") or "new_only"),
                noise_preset_enabled=bool((body or {}).get("noise_preset_enabled", True)),
                exclude_keywords=list((body or {}).get("exclude_keywords") or []),
                fetch_avwiki=fetch_aliases, defer_aliases=True,
                baseline_date=str((body or {}).get("baseline_date") or ""),
                user_id=principal.user_id,
            )
            saved = result["subscription"]
            if fetch_aliases and saved["kind"] == "actor":
                background.add_task(ctx.search_curate.refresh_subscription_aliases, saved)
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/radar/subscriptions/{sub_id}")
    def delete_5d_radar_subscription(
        sub_id: int,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.search_curate.delete_radar_subscription(sub_id, user_id=principal.user_id)

    @router.post("/radar/avwiki-aliases")
    async def lookup_avwiki_aliases_api(
        request: Request,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        allowed_libs = resolve_allowed_library_keys(ctx, _user)
        can_persist = _user.is_admin or _user.can_edit_meta
        if isinstance(body, dict) and "persist" in body and bool(body.get("persist")) and not can_persist:
            assert_can_edit_meta(_user)
        try:
            return await asyncio.to_thread(
                ctx.search_curate.lookup_avwiki_aliases,
                str((body or {}).get("actor_name") or ""),
                persist=bool((body or {}).get("persist", True)) if can_persist else False,
                allowed_library_keys=allowed_libs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/discover/federated")
    def federated_discover_search_api(
        q: str = Query(default=""),
        sources: str = Query(default="local,scraper,open_registries"),
        limit: int = Query(default=30, ge=1, le=100),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed = resolve_allowed_library_keys(ctx, principal)
        src_list = [s.strip() for s in (sources or "").split(",") if s.strip()]
        return ctx.search_curate.federated_discover_search(
            q,
            user_id=principal.user_id,
            allowed_library_keys=allowed,
            sources=src_list,
            limit=limit,
            scraper_engine=ctx.scraper,
            enrichment_service=ctx.creator_enrichment,
        )

    # --- 6. Library Caretaker & SLA Watchdog ---

    def require_job_access(ctx, user, job_id):
        from server.ingest.source_health import may_manage
        if not may_manage(ctx.db, ctx.plugins, user.user_id, job_id):
            raise HTTPException(404, "没有可访问的来源。")

    @router.get("/caretaker/digest")
    def caretaker_digest(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.caretaker.get_digest(user_id=_user.user_id)

    @router.put("/caretaker/jobs/{job_id}")
    def caretaker_update_job(
        job_id: str,
        payload: CaretakerJobConfigPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        require_job_access(ctx, _admin, job_id)
        try:
            return ctx.caretaker.update_job_config(
                job_id,
                enabled=payload.enabled,
                schedule_mode=payload.schedule_mode,
                sla_minutes=payload.sla_minutes,
            )
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/caretaker/jobs/{job_id}/run")
    def caretaker_run_job(
        job_id: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        require_job_access(ctx, _admin, job_id)
        try:
            return ctx.caretaker.run_job(job_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/caretaker/heartbeat")
    def caretaker_heartbeat(
        payload: CaretakerHeartbeatPayload,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        require_job_access(ctx, _user, payload.job_id)
        return ctx.caretaker.record_external_heartbeat(
            job_id=payload.job_id,
            name=payload.name,
            status=payload.status,
            summary=payload.summary,
            sla_minutes=payload.sla_minutes,
            fix_hint=payload.fix_hint,
            error=payload.error,
        )

    @router.get("/caretaker/incidents/{incident_id}/diagnostics")
    def caretaker_incident_diagnostics(
        incident_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            details = ctx.caretaker.get_sanitized_incident(incident_id)
            require_job_access(ctx, _admin, details["job_id"])
            return details
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/caretaker/actors/merge")
    def caretaker_merge_actors(
        payload: ActorMergePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.caretaker.merge_actor_duplicates(payload.source_name, payload.target_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/caretaker/actors/reconcile")
    def caretaker_reconcile_jav_actors(
        payload: JavActorReconcilePayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        eff = payload or JavActorReconcilePayload()
        return ctx.jav_actor_enrichment.reconcile_jav_actors(
            dry_run=eff.dry_run,
            allow_network=eff.allow_network,
            bridge_limit=eff.bridge_limit,
            film_budget=eff.film_budget,
        )

    @router.post("/caretaker/actors/enrich-jav")
    def caretaker_enrich_jav_actors(
        payload: JavActorEnrichPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        eff = payload or JavActorEnrichPayload()
        return ctx.jav_actor_enrichment.enrich_jav_actors(
            limit=eff.limit,
            include_gfriends=eff.include_gfriends,
            include_javdatabase=eff.include_javdatabase,
            include_wiki=eff.include_wiki,
            include_yunet=eff.include_yunet,
            giga_first=eff.giga_first,
        )

    @router.post("/caretaker/localize-posters")
    def caretaker_localize_posters(
        payload: LocalizePostersPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Rebind local companion posters (zero copy) and persist remaining remote poster URLs to local WebP."""
        from server.media.poster_localizer import localize_all_posters

        eff = payload or LocalizePostersPayload()
        res = localize_all_posters(
            ctx.db,
            ctx.settings.assets_dir,
            path_mapper=ctx.path_mapper,
            proxy_router=ctx.proxy_router,
            rebind_limit=eff.rebind_limit,
            remote_limit=eff.remote_limit,
            max_workers=eff.max_workers,
            smart_crop_landscape=eff.smart_crop_landscape,
            include_all_remote_fanart=eff.include_all_remote_fanart,
        )
        ctx.search_stats_tier.invalidate_storage_cache()
        return res

    # --- 7. Multi-Source Subscription Pool, Tombstone Ledger & Magnet/ED2K Sniffer ---

    @router.get("/pool/channels")
    def pool_list_channels(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.pool.list_channels(user_id=principal.user_id)

    @router.put("/pool/channels")
    def pool_update_channel_body(
        payload: PoolChannelUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            ch = ctx.pool.update_channel_config(
                payload.channel,
                {k: v for k, v in payload.model_dump().items() if k != "channel" and v is not None},
            )
            return {"ok": True, "channel": ch}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/pool/channels/{channel}")
    def pool_update_channel_path(
        channel: str,
        payload: PoolChannelUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            ch = ctx.pool.update_channel_config(
                channel,
                {k: v for k, v in payload.model_dump().items() if k != "channel" and v is not None},
            )
            return {"ok": True, "channel": ch}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/pool/tools")
    def pool_tools(principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        """Return permitted receiving actions without connection settings or unrelated plugin buttons."""
        handlers = ctx.plugins._action_handlers.copy()
        items = []
        for action in ctx.plugins.capabilities_summary()["actions"]:
            pid, aid = str(action.get("plugin_id") or ""), str(action.get("id") or "")
            handler = handlers.get(f"{pid}:{aid}")
            if not handler or not handler.get("delivery") or pid == "local_delete":
                continue
            if handler.get("requires_admin") and not principal.is_admin:
                continue
            items.append({"plugin_id": pid, "id": aid, "label": str(action.get("label") or aid),
                          "single_link": pid == "download_bridge"})
        return {"items": items}

    @router.get("/pool/library/{item_id}")
    def library_choice_view(item_id: int, response: Response, principal: AuthPrincipal = Depends(require_user),
                            ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_cards import library_status
        if principal.auth_mode not in ("cookie", "bearer") or not 0 < item_id < 2**63:
            raise HTTPException(404, "未找到这部作品。")
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return library_status(ctx, principal.user_id, item_id)
        except LookupError as exc:
            raise HTTPException(404, "未找到这部作品。") from exc

    @router.post("/pool/library/{item_id}/choice")
    def library_choice(item_id: int, payload: LibraryChoice, response: Response,
                       principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        card = library_choice_view(item_id, response, principal, ctx)
        if card["work"]["revision"] != payload.revision:
            raise HTTPException(409, "这部作品的选择已更新，请刷新后再决定。")
        if payload.target is not None and payload.decision != "want":
            raise HTTPException(400, "只有想看可以指定目标版本。")
        try:
            return ctx.pool.decide(card["id"] or 0, payload.decision, revision=payload.revision,
                                   user_id=principal.user_id, library=(card["work"]["item_id"], card["canonical_key"]),
                                   target=_dump_wait_target(payload.target))
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.get("/pool/summary")
    def work_summary(response: Response, principal: AuthPrincipal = Depends(require_user),
                     ctx: AppContext = Depends(get_ctx)):
        response.headers["Cache-Control"] = "private, no-store"
        return ctx.pool.summary(principal.user_id)

    def feedback_owner(principal):
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号使用反馈中心。")

    @router.get("/feedback/snapshot")
    def feedback_snapshot(response: Response, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains.feedback_center import collect_snapshot
        feedback_owner(principal)
        response.headers["Cache-Control"] = "private, no-store"
        return collect_snapshot(ctx, principal)

    @router.post("/feedback/draft")
    def feedback_draft(payload: FeedbackDraft, response: Response, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains.feedback_center import draft_issue
        feedback_owner(principal)
        response.headers["Cache-Control"] = "private, no-store"
        return draft_issue(ctx, principal, **payload.model_dump())

    @router.post("/feedback/submit")
    def feedback_submit(payload: FeedbackSubmit, response: Response, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains.feedback_center import submit_report
        feedback_owner(principal)
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return submit_report(ctx, principal, **payload.model_dump(exclude={"page_title", "use_ai"}))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @router.get("/feedback/history")
    def feedback_history(response: Response, limit: int = Query(30, ge=1, le=100), principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains.feedback_center import list_reports
        feedback_owner(principal)
        response.headers["Cache-Control"] = "private, no-store"
        return list_reports(ctx, principal, limit)

    @router.get("/feedback/reports/{report_id}")
    def feedback_report(report_id: str, response: Response, principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains.feedback_center import get_report
        feedback_owner(principal)
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return get_report(ctx, principal, report_id)
        except FileNotFoundError as error:
            raise HTTPException(404, "未找到反馈记录。") from error

    @router.get("/pool/intake")
    def work_intake(response: Response, offset: int = Query(0, ge=0, le=2147483647),
                    limit: int = Query(20, ge=1, le=80), kind: Literal["all", "single", "multi", "none"] = Query("all"), principal: AuthPrincipal = Depends(require_user),
                    ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_intake import describe
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号查看来源。")
        response.headers["Cache-Control"] = "private, no-store"
        return describe(ctx, principal.user_id, offset, limit, kind=kind)

    @router.post("/pool/intake/dismiss")
    def dismiss_work(response: Response, payload: dict[str, Any] = Body(...),
                     principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_intake import dismiss
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号操作。")
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return dismiss(ctx, principal.user_id, str(payload.get("ref") or ""), str(payload.get("revision") or ""))
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @router.post("/pool/intake/batch")
    def batch_work(response: Response, payload: dict[str, Any] = Body(...),
                   principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_intake import batch_resolve
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号操作。")
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return batch_resolve(ctx, principal.user_id, str(payload.get("action") or ""), payload.get("targets"))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @router.post("/pool/intake/confirm")
    def confirm_work(payload: IntakeConfirmation, response: Response,
                     principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_intake import confirm
        if principal.auth_mode not in ("cookie", "bearer") or payload.confirm is not True:
            raise HTTPException(403, "请本人确认作品编号后再收录。")
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return confirm(ctx, principal.user_id, payload.ref, payload.revision, payload.number)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @router.post("/pool/intake/sync")
    def sync_intake_feed(
        response: Response,
        body: dict[str, Any] | None = Body(default=None),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号同步来源。")
        response.headers["Cache-Control"] = "private, no-store"
        req = body if isinstance(body, dict) else {}
        job_id = str(req.get("job_id") or "").strip()
        actor_name = str(req.get("actor_name") or "").strip()
        schedule_mode = str(req.get("schedule_mode") or "").strip()
        sla_minutes = req.get("sla_minutes")
        run_now = bool(req.get("run_now", True))

        if job_id:
            if not principal.is_admin:
                raise HTTPException(403, "只有管理员可同步或修改旁挂插件来源。")
            if not ctx.plugins.has_schedule(job_id):
                raise HTTPException(404, "未找到对应的订阅源同步任务。")
            require_job_access(ctx, principal, job_id)
            if schedule_mode or sla_minutes is not None:
                eff_sla = max(15, min(1440, int(sla_minutes))) if sla_minutes is not None else None
                try:
                    ctx.caretaker.update_job_config(
                        job_id,
                        schedule_mode=schedule_mode or None,
                        sla_minutes=eff_sla,
                    )
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
            run_res: dict[str, Any] = {}
            if run_now:
                run_res = ctx.caretaker.run_job(job_id)
            with ctx.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT job_id,schedule_mode,sla_minutes,state,last_run_at,last_ok_at,last_summary,last_error "
                    "FROM caretaker_jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
            job_d = dict(row) if row else {"job_id": job_id}
            from server.ingest import source_health
            extra = {}
            source = source_health.bindings(ctx.plugins).get(job_id)
            if source:
                require_job_access(ctx, principal, job_id)
                with ctx.db.user_db() as uconn:
                    current = uconn.execute("SELECT * FROM caretaker_jobs WHERE job_id=?", (job_id,)).fetchone()
                    health = source_health.status(uconn, source, principal.user_id, current)
                extra["health"] = health
                job_d["last_ok_at"] = health["source_ok_at"]
            return {
                **extra,
                "ok": bool(run_res.get("ok", True)) if run_now else True,
                "kind": "plugin_job",
                "job_id": job_id,
                "summary": str(run_res.get("summary") or job_d.get("last_summary") or ""),
                "error": str(run_res.get("error") or job_d.get("last_error") or ""),
                "last_sync_at": job_d.get("last_run_at") or "",
                "last_ok_at": job_d.get("last_ok_at") or "",
                "schedule_mode": job_d.get("schedule_mode") or "",
                "sla_minutes": int(job_d.get("sla_minutes") or 0),
                "state": job_d.get("state") or "healthy",
            }

        if actor_name:
            aid = 0
            allowed_libs = resolve_allowed_library_keys(ctx, principal)
            with ctx.db.catalog_db() as cconn:
                r = cconn.execute(
                    "SELECT id FROM actors WHERE lower(canonical_name)=lower(?) LIMIT 1",
                    (actor_name,),
                ).fetchone()
                if r and (allowed_libs is None or ctx.discovery.is_actor_visible(int(r["id"]), allowed_libs, user_id=principal.user_id)):
                    aid = int(r["id"])
            res = ctx.search_curate.start_radar_sync_bg(
                user_id=principal.user_id,
                actor_id=aid if aid > 0 else None,
                pool_service=ctx.pool,
            )
            return {
                "ok": bool(res.get("ok", True)),
                "kind": "actor_radar",
                "actor_name": actor_name,
                "summary": f"已触发「{actor_name}」追更同步" if res.get("ok", True) else "当前正在同步中，请稍候",
            }

        raise HTTPException(400, "请指定要同步的订阅来源。")

    @router.post("/pool/review")
    def work_review(payload: PoolReviewRequest, principal: AuthPrincipal = Depends(require_admin),
                    ctx: AppContext = Depends(get_ctx)):
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录自己的账号确认资料来源。")
        try:
            return ctx.pool.reviews.configure(principal.user_id, payload.action, payload.ids, payload.confirm)
        except ValueError as error:
            raise HTTPException(409, detail=str(error)) from error

    @router.get("/pool/art/{item_id}/{token}")
    def work_art(item_id: int, token: str, inline: bool = False, principal: AuthPrincipal = Depends(require_user),
                 ctx: AppContext = Depends(get_ctx)):
        if principal.auth_mode not in ("cookie", "bearer") or len(token) != 32:
            raise HTTPException(404, "图片暂时不可用。")
        hit = ctx.pool.reviews.artwork(principal.user_id, item_id, token)
        if not hit:
            raise HTTPException(404, "图片暂时不可用。")
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        if inline:
            import base64
            from pathlib import Path
            from fastapi.responses import JSONResponse
            if hit[1] not in ("image/webp", "image/png", "image/jpeg"):
                raise HTTPException(404, "图片格式不适合预览。")
            try:
                with Path(hit[0]).open("rb") as f:
                    data = f.read(8 * 1024 * 1024 + 1)
            except OSError as exc:
                raise HTTPException(404, "图片暂时不可用。") from exc
            if len(data) > 8 * 1024 * 1024:
                raise HTTPException(413, "图片太大，暂时无法显示。")
            url = f"data:{hit[1]};base64," + base64.b64encode(data).decode("ascii")
            return JSONResponse({"url": url}, headers=headers)
        return FileResponse(hit[0], media_type=hit[1], headers=headers)

    @router.post("/pool/items/{item_id}/resources")
    def work_resources(item_id: int, response: Response, principal: AuthPrincipal = Depends(require_user),
                       ctx: AppContext = Depends(get_ctx)):
        from server.ingest.work_cards import listing
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录本人的账号查看资源。")
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return listing(ctx.pool, principal.user_id, "", "", 1, 0, "", reveal=item_id)
        except LookupError as error:
            raise HTTPException(404, "这条记录已变化，请刷新后重试。") from error

    @router.get("/pool/items")
    def pool_list(
        response: Response,
        gap_actor: int | None = Query(default=None, ge=0, le=2147483647),
        discovered_after: str = Query(default="", max_length=30),
        release_window: str = Query(default="", pattern="^(|recent|past|future|unknown)$"),
        source_channel: str = "",
        state: str = "",
        limit: int = Query(default=80, ge=1, le=200),
        offset: int = Query(default=0, ge=0, le=2147483647),
        search: str = Query(default="", max_length=96),
        actor_id: int = Query(default=0, ge=0, le=2147483647),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        from server.ingest.pick_scope import gap_scope, cutoff
        scope = gap_scope(ctx, principal.user_id, gap_actor) if gap_actor is not None else None
        return ctx.pool.list_pool(
            gap=scope, discovered_after=cutoff(discovered_after), release_window=release_window,
            source_channel=source_channel, state=state, limit=limit, offset=offset,
            search=search, actor_id=actor_id, user_id=principal.user_id,
        )

    @router.post("/pool/import-batch")
    def pool_import_batch(
        payload: PoolImportPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.pool.ingest_items(
            payload.items,
            source_channel=("userscript_import" if principal.auth_mode == "scoped_token"
                            and principal.scope == "userscript" else payload.source_channel),
            blocked_keywords=payload.blocked_keywords,
            historical=payload.historical,
            index_links=True,
            user_id=principal.user_id,
        )

    @router.post("/pool/clues")
    def save_creator_clue(payload: CreatorCluePayload, principal: AuthPrincipal = Depends(require_user),
                          ctx: AppContext = Depends(get_ctx)) -> dict:
        from server.ingest.source_clues import keep_creator_clue
        try:
            return keep_creator_clue(ctx.pool, principal.user_id, payload.title, payload.uri)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    def _delivery_runner(ctx, principal):
        def run(spec, data):
            entries = ctx.plugins._action_handlers.copy()
            # A retry uses the exact plugin selected on the initial request.
            matches = [v for name, v in entries.items() if name == spec and ":" in spec]
            if len(matches) != 1:
                raise FileNotFoundError("未能确定唯一的接收工具")
            pid, aid = matches[0]["plugin_id"], matches[0]["action_id"]
            if (pid == "local_delete" or (matches[0].get("delivery") is False)
                    or matches[0].get("requires_admin") and not principal.is_admin):
                raise PermissionError("此操作不能用于交付")
            result = ctx.plugins.invoke_action(
                pid, aid, {**data, "user_id": principal.user_id},
                is_admin=principal.is_admin, expected_version=matches[0].get("version"),
            )
            # An exception after sending is not evidence that nothing reached the tool.
            if isinstance(result, dict) and result.get("ok") is False and result.get("error"):
                return {"ok": False, "uncertain": True}
            return result
        return run

    @router.post("/pool/items/{item_id}/retry-delivery")
    def retry_pool_delivery(item_id: int, principal: AuthPrincipal = Depends(require_user),
                            ctx: AppContext = Depends(get_ctx)) -> dict:
        try:
            return ctx.pool.retry_delivery(principal.user_id, item_id, _delivery_runner(ctx, principal))
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.post("/pool/items/batch-decide")
    def pool_batch_decide(
        payload: PoolBatchDecidePayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        act_spec = (payload.trigger_action or "").strip()
        if act_spec:
            if ":" not in act_spec:
                candidates = [k for k, v in ctx.plugins._action_handlers.copy().items() if v["action_id"] == act_spec]
                if len(candidates) != 1:
                    raise HTTPException(409, detail="请重新选择接收工具，原选择已不可用或有重名。")
                act_spec = candidates[0]
            handler = ctx.plugins._action_handlers.get(act_spec)
            if not handler:
                raise HTTPException(409, detail="接收工具不可用，请检查插件配置。")
            if handler.get("requires_admin") and not principal.is_admin:
                raise HTTPException(403, detail="当前账号没有使用这项接收工具的权限。")
            if handler["plugin_id"] == "local_delete" or (handler.get("delivery") is False):
                raise HTTPException(400, detail="这项操作不能接收下载任务。")
            if handler["plugin_id"] == "download_bridge" and not payload.selected_uri:
                raise HTTPException(400, detail="请先选中要交给工具的一条资源。")
        if payload.selected_uri and (not act_spec or payload.decision != "want" or len(payload.item_ids) != 1):
            raise HTTPException(400, detail="请为这一部作品选择接收工具。")

        try:
            return ctx.pool.batch_decide(
                payload.item_ids,
                payload.decision,
                reason=payload.reason,
                trigger_action=act_spec,
                selected_uri=payload.selected_uri,
                revisions=payload.revisions,
                user_id=principal.user_id,
                action_runner=_delivery_runner(ctx, principal) if act_spec else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/pool/items/{item_id}/sniff")
    def sniff_pool_item(
        item_id: int,
        response: Response,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.ingest.work_cards import listing, link_matches_wait_target
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录本人的账号后再嗅探资源。")
        response.headers["Cache-Control"] = "private, no-store"
        with ctx.db.user_db() as c:
            row = c.execute(
                "SELECT canonical_key, decision, meta_json FROM subscription_pool_items WHERE id=? AND user_id=?",
                (item_id, principal.user_id),
            ).fetchone()
            if not row or row["decision"] == "tombstoned":
                raise HTTPException(404, "找不到这条作品记录。")
            ck = row["canonical_key"]
            meta = json.loads(row["meta_json"] or "{}")
            wait_target = meta.get("wait_target")
            rel = str(meta.get("release_date") or "")
            if not rel:
                rc = c.execute(
                    "SELECT data_json FROM work_review_cache WHERE user_id=? AND canonical_key=?",
                    (principal.user_id, ck),
                ).fetchone()
                if rc:
                    rel = str(json.loads(rc["data_json"] or "{}").get("release_date") or "")
        sniff_res = ctx.sniffer.sniff_for_item(ck, release_date=rel, user_id=principal.user_id)
        try:
            ranked = listing(ctx.pool, principal.user_id, "", "", 1, 0, "", reveal=item_id)["items"]
        except LookupError:
            ranked = []
        avail_marks = list(dict.fromkeys(m for it in ranked for m in (it.get("marks") or [])))
        cracked_cnt = sum(1 for it in ranked if set(it.get("marks") or ()) & {"破解", "LTX", "流出", "无码"})
        match_cnt = sum(1 for it in ranked if link_matches_wait_target(it.get("marks") or [], wait_target))
        if sniff_res.get("skipped_unreleased"):
            res_state = "upcoming"
        elif ranked:
            res_state = "ready" if (not wait_target or match_cnt > 0) else "edition_missing"
        elif sniff_res.get("sniff_status") == "error":
            res_state = "unsearched"
        else:
            res_state = "searched_empty"
        return {
            "ok": True,
            "canonical_key": ck,
            "items": ranked,
            "resource_count": len(ranked),
            "cracked_resource_count": cracked_cnt,
            "matching_resource_count": match_cnt,
            "available_marks": avail_marks,
            "resource_state": res_state,
            "sniffed_at": sniff_res.get("sniffed_at") or "",
            "skipped_unreleased": bool(sniff_res.get("skipped_unreleased")),
            "failed_sources": sniff_res.get("failed_sources") or [],
        }

    @router.post("/pool/wanted/dispatch-ready")
    def dispatch_ready_wanted(response: Response, body: WantedDispatchPayload | None = Body(default=None),
                              principal: AuthPrincipal = Depends(require_user),
                              ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        from server.ingest.pool import dispatch_ready_wanted_items
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录本人的账号后再下载。")
        assert_can_download(principal)
        response.headers["Cache-Control"] = "private, no-store"
        item_ids = body.item_ids if body and "item_ids" in body.model_fields_set else None
        value = body.limit if body else 50
        limit = max(1, min(500, value)) if type(value) is int else 50
        try:
            return dispatch_ready_wanted_items(ctx, principal.user_id, item_ids=item_ids, limit=limit,
                                               provider=body.provider if body else "")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/pool/wanted/recheck")
    def recheck_wanted_pool(
        response: Response,
        limit: int = Query(default=6, ge=1, le=12),
        body: dict[str, Any] | None = Body(default=None),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from datetime import datetime, timedelta, timezone
        from server.ingest.work_cards import listing, link_matches_wait_target
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录本人的账号后再复查盯源。")
        response.headers["Cache-Control"] = "private, no-store"
        eff_limit = limit
        if isinstance(body, dict) and isinstance(body.get("limit"), int):
            eff_limit = max(1, min(12, int(body["limit"])))
        wanted_res = ctx.pool.list_pool(state="wanted", limit=100, user_id=principal.user_id)
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()
        candidates = []
        skipped_cooldown = 0
        for it in wanted_res.get("items") or []:
            work = it.get("work") or {}
            if it.get("target_met"):
                continue
            rstate = work.get("resource_state") or ""
            if rstate in ("ready", "upcoming"):
                continue
            sniffed_at = work.get("sniffed_at") or ""
            if sniffed_at and sniffed_at > cutoff:
                skipped_cooldown += 1
                continue
            candidates.append(it)
            if len(candidates) >= eff_limit:
                break
        checked_items = []
        newly_matched = 0
        for it in candidates:
            ck = it["canonical_key"]
            rel = str(it.get("release_date") or "")
            ctx.sniffer.sniff_for_item(ck, release_date=rel, user_id=principal.user_id)
            try:
                ranked = listing(ctx.pool, principal.user_id, "", "", 1, 0, "", reveal=it["id"])["items"]
            except LookupError:
                ranked = []
            wait_target = it.get("wait_target")
            match_cnt = sum(1 for r in ranked if link_matches_wait_target(r.get("marks") or [], wait_target))
            if match_cnt > 0:
                newly_matched += 1
            checked_items.append({
                "id": it["id"],
                "canonical_key": ck,
                "resource_count": len(ranked),
                "matching_resource_count": match_cnt,
            })
        auto_dispatched = 0
        if principal.effective_can_download:
            from server.ingest.pool import dispatch_ready_wanted_items
            from server.ingest.work_cards import index

            # The sniffing page only limits new searches. Reconsider all current
            # wanted leads (including newly matched ones), never historical picks.
            with ctx.db.user_db() as conn:
                wanted = index(ctx.pool, conn, principal.user_id).view(state="wanted")
                ids = [group.lead for group in wanted if not group.history]
            auto_dispatched = dispatch_ready_wanted_items(
                ctx, principal.user_id, item_ids=ids, only_auto_download=True, limit=eff_limit,
            )["dispatched"]
        return {
            "ok": True,
            "checked": len(checked_items),
            "newly_matched": newly_matched,
            "auto_dispatched": auto_dispatched,
            "still_waiting": max(0, len(checked_items) - newly_matched),
            "skipped_cooldown": skipped_cooldown,
            "items": checked_items,
        }

    @router.put("/pool/items/{item_id}/target")
    def set_pool_target(item_id: int, payload: PoolTargetPayload, principal: AuthPrincipal = Depends(require_user),
                        ctx: AppContext = Depends(get_ctx)) -> dict:
        try:
            target = _dump_wait_target(payload.target)
            return ctx.pool.set_target(item_id, target, user_id=principal.user_id, auto_download=payload.auto_download)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @router.post("/pool/items/{item_id}/decide")
    def pool_decide(
        item_id: int,
        payload: PoolDecisionPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.pool.decide(item_id, payload.decision, reason=payload.reason, user_id=principal.user_id,
                                  revision=payload.revision, auto_download=payload.auto_download)
            # An ordinary choice conveys interest only. Only an explicit handoff may call a receiver.
            return res
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/pool/tombstones")
    def pool_tombstones(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.pool.list_tombstones(user_id=_user.user_id)
        return {"ok": True, "items": items, "total": len(items)}

    @router.post("/pool/tombstones/{canonical_key}/restore")
    def pool_restore_tombstone(
        canonical_key: str,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.pool.restore_tombstone(canonical_key, user_id=_user.user_id)

    @router.get("/creators/subscriptions")
    def creator_subscriptions(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.user_db() as conn:
            ids = creator_subscription_ids(conn, principal.user_id)
        allowed = resolve_allowed_library_keys(ctx, principal)
        if ids:
            with ctx.db.catalog_db() as conn:
                if allowed is None:
                    ids.intersection_update(r[0] for r in conn.execute("SELECT id FROM actors"))
                else:
                    ids.intersection_update(r[0] for r in conn.execute(
                        "SELECT DISTINCT ia.actor_id FROM item_actors ia JOIN catalog_sources cs ON cs.item_id=ia.item_id "
                        "WHERE cs.library_key IN (SELECT value FROM json_each(?)) "
                        "UNION SELECT id FROM actors WHERE profile_source='discover' AND NOT EXISTS "
                        "(SELECT 1 FROM item_actors WHERE actor_id=actors.id)", (json.dumps(sorted(allowed)),),
                    ))
        return {"ok": True, "creator_ids": sorted(ids)}

    @router.get("/creators/discover")
    def discover_creators(
        mode: Literal["recommended", "hot", "recent", "following", "random"] = "recommended",
        category: str = "", style: str = "", q: str = "", only_unowned: bool = False,
        scope: Literal["all", "owned", "unowned"] = "all", source: str = "",
        limit: int = Query(default=48, ge=1), offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        result = discover_popular_creators(
            ctx.db, user_id=principal.user_id, category=category, style=style, q=q, only_unowned=only_unowned,
            scope=scope, source=source, limit=limit, offset=offset, visuals=ctx.creator_visuals, mode=mode,
            allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )

        def public(ref: str) -> str:
            if ref.startswith(ASSET_PREFIX + "c5") and len(ref) == len(ASSET_PREFIX)+43:
                path = ctx.creator_visuals.cached_path(ref)
                return ctx.public_image_url(str(path)) if path else ""
            return ref if is_asset_url(ref) else ctx.public_image_url(ref)

        for item in result["items"]:
            item["avatar_url"] = public(item["avatar_url"])
            item["preview_images"] = [public(u) for u in item["preview_images"]]
            samples = item.get("sample_releases") or []
            if samples and principal.role == "admin":
                offered = ctx.downloads.links.offer_discovery(principal.user_id, {"items": samples})
                item["sample_releases"] = offered.get("items", samples)
            elif samples:
                item["sample_releases"] = [
                    {"title": s.get("title", ""), "size_text": s.get("size_text", ""), "source": s.get("source", "")}
                    for s in samples
                ]
        return result

    @router.post("/creators/discover/picture")
    def discover_picture(payload: DiscoverPicture, _admin: AuthPrincipal = Depends(require_admin),
                         ctx: AppContext = Depends(get_ctx)):
        try:
            return ctx.creator_visuals.picture(payload.key, payload.revision, payload.candidate, payload.upload)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/creators/discover/asset/{filename}")
    def creator_discovery_asset(
        filename: str,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> FileResponse:
        if filename.startswith("c5") and len(filename) == 43:
            raise HTTPException(404, "请重新打开创作者档案")
        path = ctx.creator_visuals.cached_path(ASSET_PREFIX + filename)
        if not path:
            raise HTTPException(status_code=404, detail="预览图不存在，请重新同步榜单")
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @router.get("/creators/discover/stream")
    def creator_stream(
        tab: Literal["account", "role", "clip", "pack", "match", "saved"] = "account",
        q: str = Query("", max_length=80), shuffle: int = Query(0, ge=0, le=2147483647),
        limit: int = Query(24, ge=1, le=96), offset: int = Query(0, ge=0),
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ):
        from server.domains import cn_discovery
        entries, status = cn_discovery.read(ctx.db, principal.user_id, resolve_allowed_library_keys(ctx, principal),
                                             ctx.creator_visuals, admin=principal.is_admin)
        result = cn_discovery.page(entries, tab, offset, limit, shuffle, q)
        def picture(ref):
            if ref.startswith(ASSET_PREFIX + "c5") and len(ref) == len(ASSET_PREFIX) + 43:
                path = ctx.creator_visuals.cached_path(ref)
                return ctx.public_image_url(str(path)) if path else ""
            return ref if is_asset_url(ref) else ctx.public_image_url(ref)
        for item in result["items"]:
            # Use the original slot before filtering expired or unavailable images.
            index = item.pop("avatar_index", None)
            signed = [picture(ref) for ref in item["images"]]
            avatar = signed[index] if type(index) is int and 0 <= index < len(signed) else ""
            item["images"] = [url for url in signed if url]
            item["avatar_url"] = avatar
            item["preview_images"] = [url for url in item["images"] if url != avatar]
        return {**result, **status, "updating": ctx.creator_visuals.discovery_running(),
                "deferred": principal.is_admin and ctx.creator_visuals.discovery_deferred}

    @router.post("/creators/discover/pin")
    def creator_pin(key: str = Body(embed=True, max_length=96), selected: bool = Body(embed=True),
                    principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx)):
        from server.domains import cn_discovery
        entries, _ = cn_discovery.read(ctx.db, principal.user_id, resolve_allowed_library_keys(ctx, principal),
                                       ctx.creator_visuals)
        item = next((entry for entry in entries if entry["key"] == key), None)
        if not item:
            raise HTTPException(404, "条目已变化，请刷新后重试")
        try:
            return cn_discovery.pin(ctx.db, principal.user_id, item, selected)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/creators/discover/directory")
    def directory_settings(enabled: bool = Body(embed=True), source: Literal["bluesky", "x", "identity", "portraits"] = Body("bluesky"),
                           admin: AuthPrincipal = Depends(require_admin),
                           ctx: AppContext = Depends(get_ctx)):
        from server.ingest import cn_directory, cn_archive, cn_identity, cn_portraits
        with ctx.db.user_db() as conn:
            key = {"x": cn_archive.ENABLED, "identity": cn_identity.ENABLED,
                   "portraits": cn_portraits.ENABLED, "bluesky": cn_directory.ENABLED}[source]
            cn_directory.put(conn, key, enabled)
        return {"enabled": enabled, "queued": enabled and ctx.creator_visuals.schedule_discovery()}

    @router.get("/creators/discover/sources")
    def creator_discovery_sources(
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return get_creator_discover_sources(ctx.db, ctx.plugins, ctx.creator_visuals)

    @router.post("/creators/discover/refresh")
    def refresh_discovered_creators(
        payload: DiscoverRefreshPayload = DiscoverRefreshPayload(),
        principal: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.caretaker.refresh_creator_trends(
            visual_limit=min(36, payload.visual_limit) if payload.warm_visuals else 0,
        )

    @router.post("/creators/discover/ingest")
    def ingest_discovered_creators(
        payload: DiscoverIngestPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if payload.distill_with_llm:
            assert_can_use_ai(ctx, principal)
        try:
            return ingest_creator_trends(ctx.db, **payload.model_dump(), llm=ctx.llm,
                                         visuals=ctx.creator_visuals, user_id=principal.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/creators/discover/{canonical_key}/dismiss")
    def dismiss_discovered_creator(
        canonical_key: str, payload: DiscoverDismissPayload = DiscoverDismissPayload(),
        principal: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        result = set_discovered_creator_dismissed(ctx.db, canonical_key, payload.dismissed)
        if not result["ok"]:
            raise HTTPException(status_code=404, detail=result["detail"])
        return result

    @router.post("/creators/discover/ai-expand")
    def expand_creators(principal: AuthPrincipal = Depends(require_admin_or_curate)) -> dict[str, Any]:
        return {"ok": False, "added": 0, "items": [],
                "detail": "已升级为外部实时热榜插件机制，请在「管理 → 插件」接入热榜源或点击「同步榜单」自动更新"}

    @router.post("/creators/discover/sniff")
    def sniff_discovered_creator(
        payload: DiscoverSniffPayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if not payload.name.strip() or any(len(term) > 100 for term in (*payload.aliases, *payload.handles)):
            raise HTTPException(status_code=422, detail="请检查创作者名称、别名和账号")
        try:
            entry = discovered_profile(ctx.db, payload.name) or {}
        except ValueError:
            # Ambiguous alias: search only the supplied phrase, never borrow another profile.
            entry = {}
        result = ctx.sniffer.sniff_creator_resources(
            payload.name.strip(), aliases=payload.aliases or entry.get("aliases", []),
            handles=payload.handles or entry.get("handles", []), kind=entry.get("kind", "cn_selfie"),
            limit=payload.limit, plugin_manager=ctx.plugins, allow_public_fallback=True,
            user_id=principal.user_id, public_sources=payload.public_sources,
            live_platform=entry.get("platform", "") if entry.get("source_plugin") == "builtin_live_trends" else "",
        )

        return ctx.downloads.links.offer_discovery(principal.user_id, result)

    @router.post("/creators/discover/subscribe")
    def subscribe_discovered_creator(
        payload: DiscoverSubscribePayload,
        principal: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            creator_id = ensure_discovered_creator_in_catalog(
                ctx.db, payload.model_dump(), allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        res = _set_creator_subscription(ctx, creator_id, payload.display_name or payload.canonical_name,
                                        payload.subscribed, principal.user_id)
        if res.get("subscribed") and hasattr(ctx, "cn_influencer"):
            try:
                ctx.cn_influencer._record_self_growing_pack()
            except Exception:
                pass
        return res

    @router.post("/creators/{creator_id}/sniff")
    def sniff_creator(
        creator_id: int,
        payload: CreatorSniffPayload | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        principal: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        creator = _creator_profile(ctx, principal, creator_id)
        handle = creator["social_handle"]
        result = ctx.sniffer.sniff_creator_resources(
            creator["name"], aliases=creator["aliases"], handles=[handle] if handle else [],
            kind=creator["creator_kind"], limit=payload.limit if payload else limit, plugin_manager=ctx.plugins,
            user_id=principal.user_id, allow_public_fallback=True,
            public_sources=payload.public_sources if payload else None,
        )
        return ctx.downloads.links.offer_discovery(principal.user_id, {**result, "creator_id": creator_id})

    @router.post("/creators/{creator_id}/subscribe")
    def subscribe_creator(
        creator_id: int,
        payload: CreatorSubscribePayload | None = None,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.auth_mode == "cast" or (principal.auth_mode == "scoped_token" and getattr(principal, "token_scope", "") not in ("curate", "admin")):
            raise HTTPException(status_code=403, detail="当前令牌无权修改创作者订阅")
        creator = _creator_profile(ctx, principal, creator_id)
        return _set_creator_subscription(ctx, creator_id, creator["name"],
                                         payload.subscribed if payload else None, principal.user_id)

    @router.post("/ingest/sniff")
    def sniff_ingest(
        payload: SniffIngestPayload,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.sniffer.ingest_links_for_item(
            payload.canonical_key,
            payload.links or payload.raw_text,
            release_date=payload.release_date,
            user_id=_user.user_id,
            manual_paste=payload.manual_paste,
        )

    @router.post("/ingest/sniff/{canonical_key}/active")
    def sniff_active(
        canonical_key: str,
        release_date: str = Query(default=""),
        source: Literal["", "javdb", "javbus", "sukebei", "bt4g"] = Query(default=""),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.sniffer.sniff_for_item(canonical_key, release_date=release_date, user_id=_user.user_id,
                                          source=source)

    @router.get("/ingest/sniff/{canonical_key}")
    def sniff_list(
        canonical_key: str,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.sniffer.list_resources(canonical_key, user_id=_user.user_id)
        return {"ok": True, "canonical_key": canonical_key, "items": items}

    @router.get("/ingest/wanted.xml")
    def wanted_rss(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        base = str(request.base_url).rstrip("/")
        xml = ctx.sniffer.build_wanted_rss(base_url=base, user_id=principal.user_id)
        return Response(content=xml.encode("utf-8"), media_type="application/rss+xml; charset=utf-8")

    # --- 8. Six-Slot Plugin Ecosystem ---

    @router.get("/plugins")
    def plugins_list(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        manager = _user.is_admin and _user.auth_mode in ("cookie", "bearer")
        items = ctx.plugins.list_plugins(for_admin=manager)
        if not _user.is_admin:
            for item in items:
                if item["plugin_id"] == "download_bridge":
                    item["config"] = {}
        return {"ok": True, "items": items, "summary": ctx.plugins.capabilities_summary(items),
                "removed": ctx.plugins.removed_plugins() if manager else [],
                "purpose_options": [{"id": key, "label": label} for key, label in purposes.OPTIONS.items()]}

    @router.post("/plugins/{plugin_id}/installation")
    def change_plugin_installation(
        plugin_id: str, payload: PluginInstallationPayload,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if not principal.is_admin or principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请用管理员账号登录后管理插件。")
        if not payload.confirm:
            raise HTTPException(400, "请先确认要操作的插件。")
        try:
            return ctx.plugins.change_installation(plugin_id, payload.revision, restore=payload.restore)
        except PluginManifestError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, detail=str(exc)) from exc

    @router.put("/plugins/{plugin_id}/purposes")
    def plugins_classify(
        plugin_id: str,
        payload: PluginPurposePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.plugins.set_purposes(plugin_id, payload.purposes)
        except PluginManifestError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, detail=str(exc)) from exc

    @router.post("/plugins/reload")
    def plugins_reload(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.plugins.reload_all()

    @router.get("/mcp/settings")
    def mcp_settings_get(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ):
        from fastapi.responses import JSONResponse
        from server.mcp.server import plugin_write_settings
        if not _admin.session_id or _admin.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请本人登录后核对。")
        return JSONResponse(plugin_write_settings(ctx), headers={"Cache-Control": "private, no-store"})

    @router.put("/mcp/settings")
    def mcp_settings_put(
        body: dict[str, Any],
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ):
        from fastapi.responses import JSONResponse
        from server.mcp.server import set_mcp_plugin_write_enabled
        if not _admin.session_id or _admin.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请本人登录后核对。")
        if (type(body.get("allow_plugin_write")) is not bool or set(body) - {"allow_plugin_write", "previous"}
                or "previous" in body and not isinstance(body["previous"], str)):
            raise HTTPException(400, "请明确选择是否允许可信插件开发。")
        try:
            current = set_mcp_plugin_write_enabled(ctx, body["allow_plugin_write"], previous=body.get("previous"))
        except ValueError:
            raise HTTPException(409, "开发权限已变化，请重新核对。") from None
        return JSONResponse(current, headers={"Cache-Control": "private, no-store"})

    @router.put("/plugins/{plugin_id}")
    def plugins_update(
        plugin_id: str,
        payload: PluginUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.plugins.update_plugin(plugin_id, enabled=payload.enabled, config=payload.config)
        except PluginManifestError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/plugins/{plugin_id}/actions/{action_id}")
    def plugins_invoke_action(
        plugin_id: str,
        action_id: str,
        body: PluginActionPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if plugin_id == "download_bridge":
            raise HTTPException(400, detail="请到订阅池选定一条链接再交给接收工具。")
        # Enforce admin role for destructive/privileged plugin actions (e.g. local_delete, manifest requires_admin)
        plugin_meta = next((p for p in ctx.plugins.list_plugins() if p["plugin_id"] == plugin_id), None)
        action_meta = None
        if plugin_meta:
            action_meta = next(
                (a for a in (plugin_meta.get("manifest", {}).get("actions") or []) if a.get("id") == action_id),
                None,
            )
        dangerous = (
            plugin_id in ("local_delete",)
            or bool(action_meta and action_meta.get("requires_admin"))
            or any(k in action_id.lower() for k in ("delete", "remove", "purge", "unlink", "exec", "organize"))
        )
        if dangerous and principal.role != "admin":
            raise HTTPException(status_code=403, detail="该插件动作涉及高危写/删操作，仅管理员可执行。")
        try:
            data = {**body.payload, "user_id": principal.user_id}
            if body.expected_user_id is not None and body.expected_user_id != principal.user_id:
                raise HTTPException(409, detail="账号已切换，请重新打开页面。")
            return ctx.plugins.invoke_action(plugin_id, action_id, data, is_admin=principal.is_admin,
                                             expected_version=body.expected_version)
        except PermissionError as exc:
            raise HTTPException(403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- 9. Post-Scrape Local File Organizer, Dry-Run Preview & Batch Rollback (DESIGN_DATA_SCRAPER.md §12) ---

    @router.get("/organizer/policies")
    def organizer_list_policies(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "items": ctx.organizer.list_policies()}

    @router.put("/organizer/policies/{library_key}")
    def organizer_update_policy(
        library_key: str,
        payload: OrganizerPolicyPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            pol = ctx.organizer.update_policy(library_key, payload.model_dump())
            return {"ok": True, "policy": pol}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/organizer/preview")
    def organizer_preview(
        payload: OrganizerBatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.organizer.preview_batch(
                payload.library_key, draft=payload.draft.model_dump() if payload.draft else None,
                canonical_keys=payload.canonical_keys or None,
                limit=payload.limit, owner=(_admin.user_id, _admin.session_id), folder=payload.folder,
                offset=payload.offset, metadata_only=payload.metadata_only,
            )
            res.pop("_raw_items", None)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="存储发生变化，请检查目录和批次记录。") from exc

    @router.post("/organizer/execute")
    def organizer_execute(
        payload: OrganizerBatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.organizer.execute_batch(
                payload.library_key, token=payload.token, source_ids=payload.source_ids,
                confirm_replace=payload.confirm_replace,
                canonical_keys=payload.canonical_keys or None,
                limit=payload.limit, owner=(_admin.user_id, _admin.session_id), folder=payload.folder,
                offset=payload.offset, metadata_only=payload.metadata_only,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="存储发生变化，请检查目录和批次记录。") from exc

    @router.get("/organizer/ledger")
    def organizer_ledger(
        limit: int = Query(default=20, ge=1, le=100),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "items": ctx.organizer.list_batches(limit=limit)}

    @router.post("/organizer/batches/{batch_id}/rollback")
    def organizer_rollback(
        batch_id: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.organizer.rollback_batch(batch_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="存储发生变化，请检查目录和批次记录。") from exc

    # --- 10. Auto-Ingest Flywheel Pipeline (DESIGN_CARETAKER_ECOSYSTEM.md §1.5) ---

    @router.get("/ingest/pipeline/config")
    def ingest_pipeline_get_config(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "config": ctx.ingest_pipeline.get_config()}

    @router.put("/ingest/pipeline/config")
    def ingest_pipeline_put_config(
        payload: IngestPipelineConfigPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        patch = {k: v for k, v in payload.model_dump().items() if v is not None}
        try:
            cfg = ctx.ingest_pipeline.update_config(patch)
            return {"ok": True, "config": cfg}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/ingest/pipeline/status")
    def ingest_pipeline_status(
        adaptive: bool = False,
        limit: int = Query(default=20, ge=1, le=100),
        state: str = Query(default=""),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        result = ctx.ingest_pipeline.get_pipeline_status(
            recent_limit=limit, state_filter=state, user_id=_user.user_id,
            allowed=resolve_allowed_library_keys(ctx, _user),
            hidden=ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=_user.user_id),
        )
        for monitor in result["library_monitors"]:
            if monitor["monitor_mode"] == "cloud_adaptive_ring":
                monitor["watch_mode"] = "cloud_adaptive_ring"
                if not adaptive:  # Older clients use a closed monitor_mode enum.
                    monitor["monitor_mode"] = "cloud_low_qps"
        return result

    @router.post("/ingest/pipeline/retry")
    async def ingest_pipeline_retry(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        cks = body.get("canonical_keys") if isinstance(body, dict) and isinstance(body.get("canonical_keys"), list) else None
        st = str((body or {}).get("state") or "failed")
        eg = str((body or {}).get("error_group") or "")
        reset = bool((body or {}).get("reset_stage", False))
        return ctx.ingest_pipeline.retry_jobs(
            canonical_keys=cks,
            state=st,
            error_group=eg,
            reset_stage=reset,
        )

    # --- 11. SSE Real-Time Remote Canvas, `ai_stage` Snapshots & 30s MCP Onboarding (§6.1-§6.2) ---

    @router.get("/events/stream")
    async def sse_events_stream(
        request: Request,
        device_id: str = Query(default="web"),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> StreamingResponse:
        """Per-user SSE push channel for 9-view real-time MCP `present_to_client` remote canvas."""
        import asyncio
        import json as _json

        _loop, q = ctx.events.subscribe(principal.user_id, device_id=device_id)

        async def _gen():
            try:
                hello = {
                    "connected": True,
                    "user_id": principal.user_id,
                    "live_canvas_enabled": ctx.events.is_live_canvas_enabled(principal.user_id),
                }
                yield f"event: ready\ndata: {_json.dumps(hello, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(q.get(), timeout=20.0)
                        ev_name = str(evt.get("event") or "message")
                        yield f"event: {ev_name}\ndata: {_json.dumps(evt.get('data') or {}, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                ctx.events.unsubscribe(principal.user_id, q)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/client-context")
    def get_client_context_api(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.events.get_client_context(user_id=principal.user_id)

    @router.put("/client-context")
    async def update_client_context_api(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.events.update_client_context(principal.user_id, body if isinstance(body, dict) else {})

    @router.put("/events/live-canvas")
    async def toggle_live_canvas_api(
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.events.set_live_canvas_enabled(bool((body or {}).get("enabled", True)), user_id=principal.user_id)

    @router.get("/ai-stage")
    def list_ai_stages_api(
        limit: int = Query(default=20, ge=1, le=50),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.events.list_recent_stages(user_id=principal.user_id, limit=limit)

    @router.get("/ai-stage/{stage_id}")
    def get_ai_stage_api(
        stage_id: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.events.get_stage_snapshot(stage_id, user_id=principal.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get("/mcp/onboarding")
    def mcp_onboarding_wizard(
        request: Request,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """30-second plug-and-play MCP config templates & scenario prompt cards (0 Token burn on AVera)."""
        base = str(request.base_url).rstrip("/")
        mcp_url = f"{base}/mcp"
        return {
            "ok": True,
            "mcp_url": mcp_url,
            "tools_count": len(ctx.mcp.allowed_tools("admin")),
            "clients": {
                "claude_desktop": {
                    "label": "Claude Desktop / Antigravity",
                    "config": {
                        "mcpServers": {
                            "avera": {
                                "url": mcp_url,
                                "headers": {"Authorization": "Bearer <粘贴你的 AVera curate/admin 令牌>"},
                            }
                        }
                    },
                },
                "cursor": {
                    "label": "Cursor / Windsurf / Codex",
                    "config": {
                        "mcpServers": {
                            "avera": {
                                "type": "http",
                                "url": mcp_url,
                                "headers": {"Authorization": "Bearer <粘贴你的 AVera curate/admin 令牌>"},
                            }
                        }
                    },
                },
            },
            "prompt_cards": [
                {"title": "今晚看什么（推专题大屏）", "prompt": "查查我最近没看过的高分中字影片，按氛围挑 6 部推到 AVera 专题舞台给我挑。"},
                {"title": "跨片名场面连播", "prompt": "找几部带剧情章节的职场/甜宠名场面，串一个片段连播队列推到我屏幕上。"},
                {"title": "洗版升 LTX 体检", "prompt": "帮我分析片库里哪些片还能升级到 LTX 或 4K，把对比候选推送到滑卡审片台。"},
                {"title": "自然语言加追更", "prompt": "帮我订阅河北彩伽（自动合并曾用名），只追新作并自动过滤合集/写真/VR。"},
                {"title": "一键找日字并精译", "prompt": "看看我当前正在看的这部片有没有字幕，没有就去全网找，只有日字的话帮我按需精译成中字。"},
                {"title": "片库空目录干跑体检", "prompt": "帮我预检一遍本地片库里的空目录、孤儿 NFO 和冗余版本，推审批抽屉给我看后再决定清不清。"},
            ],
        }

    # --- 12. High-Frequency Utility Tools: Mirror Speed-Test, Jvedio Import, Housekeeping & 720p GIF ---

    @router.get("/scraper/mirrors")
    def get_scraper_mirrors(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.mirrors.get_pools()

    @router.put("/scraper/mirrors")
    async def update_scraper_mirrors(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return ctx.mirrors.update_pools(
            pools=(body or {}).get("pools"),
            active=(body or {}).get("active"),
        )

    @router.post("/scraper/mirrors/speed-test")
    async def speed_test_scraper_mirrors(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        return await asyncio.to_thread(
            ctx.mirrors.speed_test_and_select,
            source=str((body or {}).get("source") or "all"),
            auto_switch=bool((body or {}).get("auto_switch", True)),
        )

    @router.post("/migration/jvedio/dry-run")
    async def jvedio_import_dry_run(
        request: Request,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return await asyncio.to_thread(
                ctx.jvedio.inspect_and_import,
                str((body or {}).get("db_path") or ""),
                user_id=principal.user_id,
                dry_run=True,
            )
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/migration/jvedio/run")
    async def jvedio_import_run(
        request: Request,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        try:
            return await asyncio.to_thread(
                ctx.jvedio.inspect_and_import,
                str((body or {}).get("db_path") or ""),
                user_id=principal.user_id,
                dry_run=False,
            )
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/migration/jvedio/upload")
    async def jvedio_import_upload(
        file: UploadFile = File(...),
        dry_run: bool = Query(default=True),
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Upload a Jvedio `.sqlite` database directly from the browser for dry-run preview or import."""
        import tempfile
        from pathlib import Path as _Path

        data = await file.read()
        if not data or len(data) > 128 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="上传文件为空或超过 128 MB 上限")
        def import_uploaded() -> dict[str, Any]:
            tmp_dir = _Path(tempfile.mkdtemp(prefix="avera_jvedio_"))
            tmp_db = tmp_dir / "jvedio_upload.sqlite"
            try:
                tmp_db.write_bytes(data)
                return ctx.jvedio.inspect_and_import(tmp_db, user_id=principal.user_id, dry_run=dry_run)
            finally:
                try:
                    tmp_db.unlink(missing_ok=True)
                    tmp_dir.rmdir()
                except OSError:
                    pass

        try:
            return await asyncio.to_thread(import_uploaded)
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/housekeeping/preview")
    def housekeeping_preview_api(
        library_key: str = Query(default=""),
        include_cloud: bool = Query(default=False),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.lib_housekeeping.preview_cleanup(library_key=library_key, include_cloud=include_cloud)

    @router.post("/housekeeping/execute")
    async def housekeeping_execute_api(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.json()
        return await asyncio.to_thread(
            ctx.lib_housekeeping.execute_cleanup,
            paths=list((body or {}).get("paths") or []),
            dry_run=bool((body or {}).get("dry_run", True)),
        )

    @router.post("/items/{item_id}/gif")
    async def export_item_gif_api(
        item_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Export a 3s / 5s / 8s 720p HD GIF clip from the item's playable video source."""
        from server.media.streaming import export_gif_clip

        assert_item_allowed(ctx, principal, item_id=item_id)
        assert_can_download(principal)
        try:
            body = await request.json()
        except Exception:
            body = {}
        start_sec = float((body or {}).get("start_sec") or 0.0)
        duration_sec = int((body or {}).get("duration_sec") or 5)
        source_id = (body or {}).get("source_id")
        allowed_keys = resolve_allowed_library_keys(ctx, principal)
        if source_id:
            assert_source_allowed(ctx, principal, int(source_id))

        from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

        cloud_keys, cloud_roots = get_cloud_mount_scope(ctx.db)

        def cloud_or_strm(source) -> bool:
            return bool(
                source["is_strm"] or source["provider"] == "strm"
                or str(source["file_path"] or "").lower().endswith(".strm")
                or source["library_key"] in cloud_keys
                or is_path_on_cloud_mount(source["file_path"], cloud_roots)
            )

        with ctx.db.catalog_db() as cconn:
            item_row = cconn.execute("SELECT canonical_key FROM catalog_items WHERE id = ?", (int(item_id),)).fetchone()
            if not item_row:
                raise HTTPException(status_code=404, detail="影片不存在")
            if source_id:
                srow = cconn.execute(
                    "SELECT file_path, is_strm, provider, library_key FROM catalog_sources WHERE id = ? AND item_id = ?",
                    (int(source_id), int(item_id)),
                ).fetchone()
            else:
                sources = cconn.execute(
                    "SELECT file_path, is_strm, provider, library_key FROM catalog_sources "
                    "WHERE item_id = ? AND is_online = 1 ORDER BY id",
                    (int(item_id),),
                ).fetchall()
                if allowed_keys is not None:
                    sources = [s for s in sources if s["library_key"] in allowed_keys]
                    if not sources:
                        raise HTTPException(status_code=403, detail="No authorized source")
                srow = next(
                    (s for s in sources if s["provider"] == "local" and s["file_path"] and not cloud_or_strm(s)),
                    sources[0] if sources else None,
                )
        if srow and allowed_keys is not None and srow["library_key"] not in allowed_keys:
            raise HTTPException(status_code=403, detail="No authorized source")
        if srow and cloud_or_strm(srow):
            raise HTTPException(
                status_code=400,
                detail="为防网盘触发风控，暂不支持直接对网盘/STRM 源截取 GIF，请选择本地硬盘版本",
            )
        if not srow or not str(srow["file_path"] or "").strip():
            raise HTTPException(status_code=404, detail="该影片没有可用的本地视频源")
        local_p = ctx.resolve_local_media_path(str(srow["file_path"]))
        try:
            res = await asyncio.to_thread(
                export_gif_clip,
                local_p,
                ctx.settings.assets_dir / "gifs",
                start_sec=start_sec,
                duration_sec=duration_sec,
                tag=str(item_row["canonical_key"]),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        res["download_url"] = f"/api/v1/media/gif/{res['filename']}"
        return res

    @router.get("/media/gif/{filename}")
    def download_generated_gif_api(
        filename: str,
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> FileResponse:
        import re as _re

        if not _re.match(r"^gif_[A-Za-z0-9_\-]+\.gif$", filename or ""):
            raise HTTPException(status_code=400, detail="非法 GIF 文件名")
        p = (ctx.settings.assets_dir / "gifs" / filename).resolve()
        gifs_root = (ctx.settings.assets_dir / "gifs").resolve()
        if gifs_root not in p.parents or not p.is_file():
            raise HTTPException(status_code=404, detail="GIF 文件不存在或已过期清理")
        return FileResponse(str(p), media_type="image/gif", filename=filename)

    return router
