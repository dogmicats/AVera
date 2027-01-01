"""Frozen /api/v1/* FastAPI endpoints for AVera M1."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from server.domains import catalog_visibility, playback_history
from server.domains.catalog_origin import attach_origins
from server.domains.library_art import apply_detail_art, stills_pending
from server.domains.catalog_removal import MetadataRemoval, removal_revision
from server.domains.source_parts import order_parts, part_fields
from server.network.windows_home import local_control
from server.auth import SESSION_COOKIE_NAME, AuthPrincipal, is_lan_ip
from server.config import DEFAULT_PORT, FINISH_RATIO, MDNS_SERVICE_TYPE, VERSION, ProxyChannelsConfig
from server.context import AppContext
from server.db.canonical import normalize_number
from server.db.backup import BackupSpaceError
from server.db.connection import utc_now_iso
from server.db.text_norm import norm_query
from server.media.classifier import get_valid_content_types
from server.media.cloud_guard import (
    configured_cloud_mount, get_cloud_mount_scope, is_library_cloud_mount, is_path_on_cloud_mount,
    looks_like_cloud_mount,
)
from server.media.image_proxy import _url_matches_origin_base
from server.media.streaming import direct_play_response, web_remux_response, web_transcode_response
from server.media.thumbs import THUMB_ASSET_VERSION
from server.providers.base import canonical_source_path, compute_marks, display_duration, display_tags, source_filename
from server.providers.install_paths import folder_path, unavailable_message, windows_volume_choices
from server.rbac import (
    assert_can_use_ai,
    assert_can_cast,
    assert_can_download,
    assert_can_edit_meta,
    assert_item_allowed,
    assert_library_allowed,
    assert_source_allowed,
    resolve_allowed_library_keys,
)


class _RemotePlayback(Response):
    """Open and close both upstream resources inside the ASGI response lifetime."""

    def __init__(self, request: Request, url: str, cfg: dict[str, Any], attachment: bool):
        super().__init__()
        base = str(cfg.get("server_url") or cfg.get("base_url") or "").strip()
        if not _url_matches_origin_base(url, base):
            raise HTTPException(status_code=502, detail="Invalid playback origin")
        parsed = urlparse(url)
        if parsed.username is not None or parsed.netloc.lower() != urlparse(base).netloc.lower():
            raise HTTPException(status_code=502, detail="Invalid playback origin")
        query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "api_key"]
        self.url = urlunparse(parsed._replace(query=urlencode(query), fragment=""))
        self.method = request.method
        self.attachment = attachment
        self.upstream_headers = {"Accept-Encoding": "identity"}
        if cfg.get("api_key"):
            self.upstream_headers["X-Emby-Token"] = str(cfg["api_key"]).strip()
        if request.headers.get("range"):
            self.upstream_headers["Range"] = request.headers["range"]

    async def __call__(self, scope, receive, send):
        started = False
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=60) as client:
                async with client.stream(self.method, self.url, headers=self.upstream_headers) as upstream:
                    if upstream.status_code not in (200, 206, 416):
                        raise HTTPException(status_code=502, detail="Remote playback unavailable")
                    headers = {
                        k: upstream.headers[k]
                        for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")
                        if k in upstream.headers
                    }
                    observe = getattr(self, "observe_headers", None)
                    if observe and upstream.status_code in (200, 206):
                        observe(upstream.headers)
                    if self.attachment:
                        headers["Content-Disposition"] = "attachment"
                    started = True
                    await StreamingResponse(
                        upstream.aiter_bytes(), status_code=upstream.status_code, headers=headers,
                    )(scope, receive, send)
        except httpx.HTTPError as exc:
            if started:
                raise
            raise HTTPException(status_code=502, detail="Remote playback unavailable") from exc


def _viewer_source(source: dict[str, Any]) -> dict[str, Any]:
    safe = {key: source[key] for key in (
        "id", "item_id", "library_key", "library_name", "provider", "is_online", "is_strm",
        "is_cloud_mount", "file_size", "disc_part", "version_tags", "play_direct", "play_remux",
    )}
    for field in ("part_group", "part_number", "part_count", "source_title", "file_fact", "play_transcode"):
        if field in source:
            safe[field] = source[field]
    safe["duration_sec"] = source["file_fact"]["seconds"] or 0
    safe["filename"] = source_filename(source["file_path"])
    # Providers also store diagnostics such as emby_raw_path inside media_info.
    info = source["media_info"]
    safe["media_info"] = {key: info[key] for key in (
        "container", "definition", "mosaic", "width", "height", "codec", "resolution", "fps",
        "duration_sec", "bitrate_kbps", "audio_codec", "metadata_source", "strm_zero_probe", "watermark_penalty",
    ) if isinstance(info, dict) and key in info and isinstance(info[key], (str, int, float))}
    return safe


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def assert_memory_item(ctx: AppContext, principal: AuthPrincipal, key: str) -> None:
    if key not in ctx.discovery.visible_memory_keys(principal.user_id, [key]):
        raise HTTPException(status_code=403, detail="当前账号未被授权访问该影片所属媒体库。")
    assert_item_allowed(ctx, principal, canonical_key=key)


def require_user(request: Request, ctx: AppContext = Depends(get_ctx)) -> AuthPrincipal:
    principal = ctx.auth.authenticate_request(request)
    if principal.auth_mode in ("scoped_token", "cast"):
        facet = request.path_params.get("kind", "")
        query = request.query_params.get("facet_kind", "").strip().lower()
        if facet == "user_tag" or query in ("user_tag", "user_tag_id"):
            raise HTTPException(403, "请登录自己的账号查看我的标签。")
    return principal


def require_admin(principal: AuthPrincipal = Depends(require_user)) -> AuthPrincipal:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privilege required")
    return principal


def require_admin_or_curate(principal: AuthPrincipal = Depends(require_user)) -> AuthPrincipal:
    if principal.role == "admin":
        return principal
    scope = (principal.scope or "").strip().lower()
    if principal.auth_mode == "scoped_token" and scope in ("curate", "mcp:curate"):
        return principal
    raise HTTPException(status_code=403, detail="Admin or curate scoped token required")


def _ip_in_trusted_proxies(peer_ip: str, trusted: list[str]) -> bool:
    import ipaddress

    try:
        peer = ipaddress.ip_address(peer_ip)
    except ValueError:
        return peer_ip in trusted
    for entry in trusted:
        e = entry.strip()
        if not e:
            continue
        try:
            if "/" in e:
                if peer in ipaddress.ip_network(e, strict=False):
                    return True
            elif peer == ipaddress.ip_address(e):
                return True
        except ValueError:
            if peer_ip == e:
                return True
    return False


def client_ip_of(request: Request) -> str:
    peer = request.client.host if request.client else "127.0.0.1"
    ctx = getattr(request.app.state, "ctx", None)
    trusted = list(ctx.settings.trusted_proxies) if ctx else ["127.0.0.1", "::1"]
    if _ip_in_trusted_proxies(peer, trusted):
        fwd = request.headers.get("x-forwarded-for", "").strip()
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


# --- Pydantic payloads ---

class PlaybackFields(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    ticket: str = Field(pattern=r"^[0-9a-f]{64}$")
    seconds: int = Field(gt=0, le=604800)
    width: int = Field(gt=0, le=32768)
    height: int = Field(gt=0, le=32768)


class HiddenMetadataPage(BaseModel):
    expected_user_id: int = Field(gt=0, strict=True)
    q: str = Field(default="", max_length=160)
    offset: int = Field(default=0, ge=0, le=2**31 - 1)


class RestoreHiddenMetadata(BaseModel):
    expected_user_id: int = Field(gt=0, strict=True)
    item_id: int = Field(gt=0, strict=True)


class SetupPayload(BaseModel):
    username: str = "admin"
    password: str = Field(min_length=6)


class LoginPayload(BaseModel):
    username: str
    password: str
    device_name: str = "Web Browser"
    device_type: str = "web"


class CreateUserPayload(BaseModel):
    username: str
    password: str = Field(min_length=6)
    role: str = "viewer"
    display_name: str = ""
    avatar_url: str = ""
    is_disabled: bool = False
    hidden_on_login: bool = False
    allowed_library_ids: list[str | int] | None = None
    can_download: bool = True
    can_use_ai: bool = True
    ai_daily_budget_usd: float | None = None
    can_cast: bool = True
    can_edit_meta: bool | None = None
    max_concurrent_sessions: int = 0


class UpdateUserPayload(BaseModel):
    role: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    is_disabled: bool | None = None
    hidden_on_login: bool | None = None
    allowed_library_ids: list[str | int] | None = None
    can_download: bool | None = None
    can_use_ai: bool | None = None
    ai_daily_budget_usd: float | None = None
    can_cast: bool | None = None
    can_edit_meta: bool | None = None
    max_concurrent_sessions: int | None = None


class ResetPasswordPayload(BaseModel):
    new_password: str = Field(min_length=6)
    revoke_sessions: bool = True


class DisableUserPayload(BaseModel):
    disabled: bool = True


class SelfProfilePayload(BaseModel):
    display_name: str | None = None
    avatar_url: str | None = None


class SelfPasswordPayload(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


class AuthSettingsPayload(BaseModel):
    hide_users_on_wan: bool | None = None
    hide_all_public_users: bool | None = None
    session_limit_policy: str | None = None


class ScopedTokenPayload(BaseModel):
    name: str
    scope: str = "userscript"


class ProxyUpdatePayload(BaseModel):
    local_bypass_hosts: list[str] | None = None
    scraper_proxy: str | None = None
    site_proxies: dict[str, str] | None = None
    ai_proxy: str | None = None


class ProxyTestPayload(BaseModel):
    channel: str = "local_direct"
    target_url: str


class HomeNetworkPayload(BaseModel):
    # Empty string is an explicit shutdown. Missing and malformed fields never enable sharing.
    network: str = Field(pattern=r"^(?:[a-f0-9]{64})?$")


class LanDiscoveryUpdatePayload(BaseModel):
    enabled: bool | None = None
    server_name: str | None = None
    advertise_url: str | None = None
    wan_url: str | None = None
    share_wan_url: bool | None = None


class PathMappingPayload(BaseModel):
    name: str
    source_prefix: str
    target_prefix: str
    desktop_smb_prefix: str = ""
    priority: int = 100


class BrowseFocusPayload(BaseModel):
    view_id: str = Field(min_length=1, max_length=80)
    sequence: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)
    visible_ids: list[int] = Field(default_factory=list, max_length=48)
    nearby_ids: list[int] = Field(default_factory=list, max_length=24)
    playing: bool = False
    active_id: int | None = None


class LibraryCreatePayload(BaseModel):
    library_key: str
    name: str
    provider: str  # local | strm | emby | jellyfin | legacy_amane
    initial_scan: bool = False
    root_path: str = ""
    read_only: bool = True
    writeback_enabled: bool = False
    is_cloud_mount: bool | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class LibraryUpdatePayload(BaseModel):
    name: str | None = None
    root_path: str | None = None
    is_cloud_mount: bool | None = None
    read_only: bool | None = None
    writeback_enabled: bool | None = None
    auto_scan_interval_sec: int | None = None
    config: dict[str, Any] | None = None


class EmbyPreviewViewsPayload(BaseModel):
    base_url: str = ""
    api_key: str = ""
    username: str = ""
    library_key: str = ""  # Optional: reuse saved api_key when editing an existing Emby/Jellyfin library


class InspectSubfoldersPayload(BaseModel):
    root_path: str


class LibraryNotifyPayload(BaseModel):
    subpath: str = ""
    sync: bool = False


class MetadataRemovalPayload(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirm: bool = Field(strict=True)


class UndoMetadataRemovalPayload(BaseModel):
    undo_key: str = Field(min_length=16, max_length=64)


class CatalogBatchPayload(BaseModel):
    item_ids: list[int] = Field(min_length=1, max_length=200)
    action: Literal["assign_creator", "set_content_type", "add_to_collection", "pin_to_group"]
    creator_id: int = Field(default=0, ge=0)
    creator_name: str = Field(default="", max_length=80)
    content_type: str = ""
    collection_id: int = 0
    group_key: str = ""


class CheckBatchPayload(BaseModel):
    numbers: list[str]


class HistoryUpsertPayload(BaseModel):
    canonical_key: str
    file_key: str = Field("", max_length=64)
    client_ts_ms: int = Field(0, ge=0)
    updated_ms: int = Field(0, ge=0)
    position: float = 0.0
    duration: float = 0.0
    finished: bool = False
    client_ts: float = 0.0
    local_date: str = ""
    local_hour: int = -1
    src: str = "app"


class RatingPayload(BaseModel):
    score: int = Field(ge=0, le=5)
    previous_score: int | None = Field(default=None, ge=0, le=5)


class CommentPayload(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class AnnotationPayload(BaseModel):
    t_ms: int = Field(ge=0)
    body: str = Field(min_length=1, max_length=1000)
    file_key: str = ""


class MetaOverridePayload(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    cover: str = ""


class MigrationPayload(BaseModel):
    legacy_dir: str = ""
    legacy_user_dir: str = ""
    legacy_resources_dir: str = ""
    user_db_path: str = ""
    translations_db_path: str = ""
    link_mode: str = "copy"
    include_resources: bool = True
    resources_mode: str = ""  # "", "referenced_only", "all", "skip"
    path_mappings: list[dict[str, Any]] = Field(default_factory=list)
    media_search_roots: list[str] = Field(default_factory=list)
    async_mode: bool = False


class VerifyMediaPathPayload(BaseModel):
    legacy_root: str
    candidate_dir: str
    sample_rels: list[str] = Field(default_factory=list)


class AutoDetectPathMappingsPayload(BaseModel):
    search_roots: list[str] = Field(default_factory=list)
    apply: bool = False


class CastLinkPayload(BaseModel):
    canonical_key: str
    source_id: int | None = None
    ttl_sec: int = 3600


class BackupImportPayload(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    subtitle_choices: list[dict[str, Any]] = Field(default_factory=list)
    personal_tags: list[dict[str, Any]] = Field(default_factory=list)
    tombstones: list[dict[str, Any]] = Field(default_factory=list)
    tier_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    user_comments: list[dict[str, Any]] = Field(default_factory=list)
    frame_picks: list[dict[str, Any]] = Field(default_factory=list)
    ai_chapters: list[dict[str, Any]] = Field(default_factory=list)
    smart_collections: list[dict[str, Any]] = Field(default_factory=list)
    moment_playlists: list[dict[str, Any]] = Field(default_factory=list)
    radar_follows: list[dict[str, Any]] = Field(default_factory=list)
    meta_overrides: list[dict[str, Any]] = Field(default_factory=list)
    cover_overrides: list[dict[str, Any]] | None = None
    collection_definitions: list[dict[str, Any]] = Field(default_factory=list)
    tables: list[str] | None = None
    mode: str = "merge"
    dry_run: bool = False
    kinds: list[str] = Field(default_factory=lambda: ["all"])


def build_v1_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1"])
    from server.api.v1.preview_limits import preview_router
    router.include_router(preview_router())
    from server.api.v1.cloud_permissions import cloud_router
    router.include_router(cloud_router())

    # --- System & Capabilities ---

    @router.get("/health")
    def health(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {
            "ok": True,
            "service": "AVera",
            "version": VERSION,
            "port_default": DEFAULT_PORT,
            "sandbox_mode": ctx.settings.sandbox_mode,
            "schema_versions": ctx.schema_versions,
            "time": utc_now_iso(),
        }

    @router.get("/discover")
    def lan_discover_public(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        """Zero-login minimal LAN discovery probe (DESIGN_CLIENTS_PARITY.md §4.3.1 — zero private info)."""
        if not ctx.lan_discovery.get_config()["enabled"]:
            raise HTTPException(status_code=404, detail="LAN discovery is disabled")
        return ctx.lan_discovery.build_public_payload()

    @router.get("/capabilities")
    def capabilities(request: Request, response: Response, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Authorization, Cookie"
        # Only interactive admin sessions can prefill the migration wizard.
        # This public startup probe must not record activity or fall back from a stale bearer.
        scheme, _, value = request.headers.get("authorization", "").strip().partition(" ")
        bearer = scheme.lower() == "bearer"
        sid = value.strip() if bearer else request.cookies.get(SESSION_COOKIE_NAME, "").strip()
        show_paths = False
        if sid and "token" not in request.query_params:
            session = ctx.auth._resolve_session(sid, "bearer" if bearer else "cookie", touch=False)
            show_paths = session is not None and session.is_admin
        return {
            "version": VERSION,
            "setup_required": not ctx.auth.has_any_user(),
            "features": {
                "trailers": {"enabled": ctx.settings.trailers_enabled},
                "dual_db": True,
                "split_proxy_channels": 4,
                "lan_discovery": {
                    "enabled": ctx.lan_discovery.get_config()["enabled"],
                    "udp_port": ctx.settings.discovery_udp_port,
                    "mdns_service": MDNS_SERVICE_TYPE,
                },
                "web_remux": True,
                "legacy_migration_v3": True,
                "caretaker_sla_watchdog": True,
                "subscription_pool": True,
                "mcp_server": True,
                "ai_experience": True,
                "multi_user_rbac": True,
                "sandbox_mode": ctx.settings.sandbox_mode,
                "server_environment": ctx.settings.server_environment,
            },
            "plugins": ctx.plugins.capabilities_summary(),
            "storage": {
                "db_dir": str(ctx.settings.db_dir) if show_paths else "",
                "assets_dir": str(ctx.settings.assets_dir) if show_paths else "",
                "decoupled": ctx.settings.db_dir.resolve() != ctx.settings.assets_dir.resolve(),
                "default_legacy_dir": ctx.settings.legacy_amane_dir if show_paths else "",
                "default_legacy_user_dir": ctx.settings.legacy_user_dir if show_paths else "",
                "default_legacy_resources_dir": ctx.settings.legacy_resources_dir if show_paths else "",
            },
        }

    # --- Auth & Sessions ---

    @router.get("/auth/status")
    def auth_status(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return {"setup_required": not ctx.auth.has_any_user()}

    @router.post("/auth/setup")
    def auth_setup(payload: SetupPayload, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        if ctx.auth.has_any_user():
            raise HTTPException(status_code=409, detail="Initial admin already configured")
        user = ctx.auth.create_user(payload.username, payload.password, role="admin")
        return {"ok": True, "user": user}

    @router.post("/auth/login")
    def auth_login(
        payload: LoginPayload,
        request: Request,
        response: Response,
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        res = ctx.auth.login(
            username=payload.username,
            password=payload.password,
            ip=client_ip_of(request),
            device_name=payload.device_name,
            device_type=payload.device_type,
            user_agent=request.headers.get("user-agent", ""),
        )
        ctx.auth.set_session_cookie(response, res["session_id"])
        return {
            "ok": True,
            "user": res["user"],
            "csrf_token": res["csrf_token"],
            "bearer_token": res["session_id"],
            "expires_at": res["expires_at"],
            "evicted_sessions": res.get("evicted_sessions", 0),
            "session_notice": res.get("session_notice", ""),
        }

    @router.post("/auth/logout")
    def auth_logout(
        response: Response,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.session_id:
            ctx.auth.revoke_session(principal.session_id)
        ctx.auth.clear_session_cookie(response)
        return {"ok": True}

    @router.get("/auth/me")
    def auth_me(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        # This is only a browser storage namespace, never an authorization token.
        allowed = resolve_allowed_library_keys(ctx, principal)
        namespace = json.dumps([
            ctx.lan_discovery.get_config()["server_id"], principal.user_id,
            None if allowed is None else sorted(allowed),
        ])
        return {**principal.to_me_dict(), "local_scope": hashlib.sha256(namespace.encode()).hexdigest()}

    @router.get("/auth/public-users")
    def auth_public_users(
        request: Request,
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Zero-login user picker: returns ONLY enabled & non-hidden users' minimal public fields."""
        lan = is_lan_ip(client_ip_of(request))
        return ctx.auth.list_public_users(is_lan=lan)

    @router.post("/auth/users")
    def auth_create_user(
        payload: CreateUserPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            user = ctx.auth.create_user(
                payload.username,
                payload.password,
                role=payload.role,
                display_name=payload.display_name,
                avatar_url=payload.avatar_url,
                is_disabled=payload.is_disabled,
                hidden_on_login=payload.hidden_on_login,
                allowed_library_ids=payload.allowed_library_ids,
                can_download=payload.can_download,
                can_use_ai=payload.can_use_ai,
                ai_daily_budget_usd=payload.ai_daily_budget_usd,
                can_cast=payload.can_cast,
                can_edit_meta=payload.can_edit_meta,
                max_concurrent_sessions=payload.max_concurrent_sessions,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "user": user}

    # --- Emby-grade Multi-User Management & Self-Service (DESIGN_CLIENTS_PARITY.md §4.2.1) ---

    @router.get("/users")
    def admin_list_users(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"items": ctx.auth.list_users()}

    @router.post("/users")
    def admin_create_user(
        payload: CreateUserPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import sqlite3 as _sqlite3

        try:
            user = ctx.auth.create_user(
                payload.username,
                payload.password,
                role=payload.role,
                display_name=payload.display_name,
                avatar_url=payload.avatar_url,
                is_disabled=payload.is_disabled,
                hidden_on_login=payload.hidden_on_login,
                allowed_library_ids=payload.allowed_library_ids,
                can_download=payload.can_download,
                can_use_ai=payload.can_use_ai,
                ai_daily_budget_usd=payload.ai_daily_budget_usd,
                can_cast=payload.can_cast,
                can_edit_meta=payload.can_edit_meta,
                max_concurrent_sessions=payload.max_concurrent_sessions,
            )
        except _sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="用户名已存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "user": user}

    @router.put("/users/me/profile")
    def user_update_my_profile(
        payload: SelfProfilePayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.auth.update_own_profile(
            principal.user_id,
            display_name=payload.display_name,
            avatar_url=payload.avatar_url,
        )

    @router.post("/users/me/password")
    def user_change_my_password(
        payload: SelfPasswordPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.auth.change_own_password(
            principal.user_id,
            old_password=payload.old_password,
            new_password=payload.new_password,
            keep_session_id=principal.session_id,
        )

    @router.get("/users/{user_id}")
    def admin_get_user(
        user_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        user = ctx.auth.get_user(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        return {"user": user}

    @router.patch("/users/{user_id}")
    def admin_update_user(
        user_id: int,
        payload: UpdateUserPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        patch = {k: getattr(payload, k) for k in payload.model_fields_set}
        user = ctx.auth.update_user(user_id, patch)
        if {"allowed_library_ids", "is_disabled", "role"}.intersection(patch):
            from server.media import portrait_evidence
            portrait_evidence.purge(ctx.settings.assets_dir, ctx.db, owner=user_id)
        return {"ok": True, "user": user}

    @router.delete("/users/{user_id}")
    def admin_delete_user(
        user_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        result = ctx.auth.delete_user(user_id)
        from server.media import portrait_evidence
        portrait_evidence.purge(ctx.settings.assets_dir, ctx.db, owner=user_id)
        return result

    @router.post("/users/{user_id}/reset-password")
    def admin_reset_user_password(
        user_id: int,
        payload: ResetPasswordPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.auth.reset_password(
            user_id,
            payload.new_password,
            revoke_sessions=payload.revoke_sessions,
        )

    @router.post("/users/{user_id}/disable")
    def admin_disable_user(
        user_id: int,
        payload: DisableUserPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = payload or DisableUserPayload(disabled=True)
        res = ctx.auth.set_disabled(user_id, disabled=body.disabled)
        from server.media import portrait_evidence
        portrait_evidence.purge(ctx.settings.assets_dir, ctx.db, owner=user_id)
        return res

    @router.get("/admin/sessions")
    def admin_list_sessions(
        active_only: bool = Query(default=True),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"items": ctx.auth.list_admin_sessions(active_only=active_only)}

    @router.get("/admin/auth-settings")
    def admin_get_auth_settings(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "settings": ctx.auth.get_auth_settings()}

    @router.put("/admin/auth-settings")
    def admin_update_auth_settings(
        payload: AuthSettingsPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        patch = {k: getattr(payload, k) for k in payload.model_fields_set}
        return {"ok": True, "settings": ctx.auth.update_auth_settings(patch)}

    @router.get("/auth/sessions")
    def auth_sessions(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        uid = None if principal.role == "admin" else principal.user_id
        return {"items": ctx.auth.list_sessions(user_id=uid)}

    @router.delete("/auth/sessions/{session_id}")
    def auth_revoke_session(
        session_id: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        owner_uid = None if principal.role == "admin" else principal.user_id
        ok = ctx.auth.revoke_session(session_id, owner_user_id=owner_uid)
        if not ok:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"ok": True, "revoked": True}

    def own_grants(principal: AuthPrincipal = Depends(require_admin)) -> AuthPrincipal:
        if principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请用自己的管理员账号管理连接。")
        return principal

    @router.get("/auth/tokens")
    def auth_list_grants(principal: AuthPrincipal = Depends(own_grants), ctx: AppContext = Depends(get_ctx)):
        return {"items": ctx.auth.owned_grants(principal.user_id)}

    @router.delete("/auth/tokens/{grant_id}")
    def auth_revoke_grant(grant_id: str, principal: AuthPrincipal = Depends(own_grants),
                          ctx: AppContext = Depends(get_ctx)):
        if not ctx.auth.revoke_own_grant(principal.user_id, grant_id):
            raise HTTPException(404, "这项授权已不存在，请刷新连接列表。")
        return {"ok": True, "revoked": True}

    @router.post("/auth/tokens")
    def auth_create_token(
        payload: ScopedTokenPayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            tok = ctx.auth.create_scoped_token(principal.user_id, payload.name, payload.scope)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **tok}

    # --- 4-Channel Split Proxy Routing ---

    @router.get("/network/proxies")
    def get_proxies(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"channels": ctx.proxy_router.masked_dict()}

    @router.put("/network/proxies")
    def update_proxies(
        payload: ProxyUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        cur = ctx.proxy_router.cfg
        new_cfg = ProxyChannelsConfig(
            local_bypass_hosts=payload.local_bypass_hosts if payload.local_bypass_hosts is not None else cur.local_bypass_hosts,
            scraper_proxy=payload.scraper_proxy if payload.scraper_proxy is not None else cur.scraper_proxy,
            site_proxies=payload.site_proxies if payload.site_proxies is not None else cur.site_proxies,
            ai_proxy=payload.ai_proxy if payload.ai_proxy is not None else cur.ai_proxy,
        )
        ctx.save_proxy_config(new_cfg)
        return {"ok": True, "channels": ctx.proxy_router.masked_dict()}

    @router.post("/network/proxies/test")
    def test_proxy_channel(
        payload: ProxyTestPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        effective_channel, proxy_url = ctx.proxy_router.resolve(payload.target_url, channel=payload.channel)
        t0 = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {"timeout": 8.0, "follow_redirects": True, "trust_env": False}
            if proxy_url:
                kwargs["proxy"] = proxy_url
            with httpx.Client(**kwargs) as client:
                r = client.head(payload.target_url)
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {
                "ok": r.status_code < 500,
                "requested_channel": payload.channel,
                "effective_channel": effective_channel,
                "used_proxy": bool(proxy_url),
                "status_code": r.status_code,
                "latency_ms": latency_ms,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            safe_err = re.sub(r"://[^/@\s]+@", "://***@", str(exc))
            return {
                "ok": False,
                "requested_channel": payload.channel,
                "effective_channel": effective_channel,
                "used_proxy": bool(proxy_url),
                "latency_ms": latency_ms,
                "error": safe_err,
                "action_hint": "Check proxy host/port or local firewall rules for this channel.",
            }

    @router.get("/network/discovery")
    async def get_lan_discovery_config(
        request: Request,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        home = ctx.lan_discovery.home
        local = local_control(request) and _admin.auth_mode in ("cookie", "bearer")
        if home and local:
            await home.refresh()
        result = ctx.lan_discovery.get_admin_status()
        if home:
            result["home"] = home.snapshot(local)
        return result

    @router.put("/network/home")
    async def set_home_network(
        request: Request, payload: HomeNetworkPayload,
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ):
        home = ctx.lan_discovery.home
        if (not home or not local_control(request) or admin.auth_mode not in ("cookie", "bearer")
                or request.headers.get("x-avera-home") != "1"):
            raise HTTPException(403, "请在这台电脑的本机浏览器内操作。")
        try:
            await home.change(payload.network)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return home.snapshot(True)

    @router.put("/network/discovery")
    def update_lan_discovery_config(
        request: Request,
        payload: LanDiscoveryUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        patch = {k: v for k, v in payload.model_dump().items() if v is not None}
        if ctx.lan_discovery.home and (not local_control(request) or set(patch) != {"server_name"}
                                      or _admin.auth_mode not in ("cookie", "bearer")):
            raise HTTPException(403, "请在本机的家庭影音服务器设置中管理共享。")
        try:
            return ctx.lan_discovery.update_config(patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Cross-Environment Path Mappings ---

    @router.get("/path-mappings")
    def list_path_mappings(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as conn:
            rows = conn.execute("SELECT * FROM path_mappings ORDER BY priority ASC, id ASC").fetchall()
        return {"items": [dict(r) for r in rows]}

    @router.post("/path-mappings")
    def upsert_path_mapping(
        payload: PathMappingPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with ctx.db.catalog_db() as conn:
            conn.execute(
                "INSERT INTO path_mappings(name, source_prefix, target_prefix, desktop_smb_prefix, priority, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET source_prefix=excluded.source_prefix, "
                "target_prefix=excluded.target_prefix, desktop_smb_prefix=excluded.desktop_smb_prefix, "
                "priority=excluded.priority, updated_at=excluded.updated_at",
                (payload.name, payload.source_prefix, payload.target_prefix, payload.desktop_smb_prefix, payload.priority, now, now),
            )
        ctx.reload_path_mappings()
        return {"ok": True, "name": payload.name}

    @router.post("/path-mappings/auto-detect")
    def auto_detect_path_mappings(
        payload: AutoDetectPathMappingsPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Auto-discover remounted media folders for existing unreachable libraries & optionally apply mappings."""
        body = payload or AutoDetectPathMappingsPayload()
        extra = [Path(p.strip()) for p in body.search_roots if p and p.strip()]
        res = ctx.migration.detect_post_migration_mappings(extra_search_roots=extra, apply=body.apply)
        if body.apply:
            ctx.reload_path_mappings()
        return res

    @router.delete("/path-mappings/{mapping_id}")
    def delete_path_mapping(
        mapping_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as conn:
            conn.execute("DELETE FROM path_mappings WHERE id = ?", (mapping_id,))
        ctx.reload_path_mappings()
        return {"ok": True}

    # --- Libraries & Three Media Providers ---

    @router.get("/experience/capabilities")
    def experience_capabilities(
        item_id: int | None = Query(default=None, gt=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        cached = []
        if item_id:
            assert_item_allowed(ctx, principal, item_id=item_id)
            with ctx.db.catalog_db() as conn:
                item = conn.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (item_id,)).fetchone()
            if item:
                cached = ctx.subtitles.readable_novel_styles(item["canonical_key"])
        try:
            assert_can_use_ai(ctx, principal)
            permitted = True
        except HTTPException:
            permitted = False
        tasks = ctx.llm.available_tasks()
        return {
            **{task: bool(ready and permitted) for task, ready in tasks.items()},
            "cached_story_styles": cached, "can_configure": principal.role == "admin",
        }

    @router.post("/experience/focus")
    def update_browse_focus(
        payload: BrowseFocusPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, bool]:
        # A hint cannot authorize any work. Optional source previews require
        # a separate per-library grant and an authenticated, stable viewport.
        ids = set(payload.visible_ids).union(payload.nearby_ids)
        if payload.active_id:
            ids.add(payload.active_id)
        keys = {}
        if ids:
            allowed = resolve_allowed_library_keys(ctx, principal)
            ph = ",".join("?" for _ in ids)
            with ctx.db.catalog_db() as conn:
                rows = conn.execute(
                    f"SELECT i.id,i.canonical_key,s.library_key FROM catalog_items i "
                    f"JOIN catalog_sources s ON s.item_id=i.id WHERE i.id IN ({ph}) AND s.is_online=1",
                    tuple(ids),
                ).fetchall()
            for row in rows:
                if allowed is None or row["library_key"] in allowed:
                    if principal.auth_mode == "cast":
                        assert_item_allowed(ctx, principal, item_id=row["id"])
                    keys[row["id"]] = row["canonical_key"]
        ctx.ingest_pipeline.update_focus(
            principal.user_id, payload.view_id, keys.get(payload.active_id, ""),
            [keys[i] for i in payload.visible_ids if i in keys],
            nearby=[keys[i] for i in payload.nearby_ids if i in keys], playing=payload.playing,
            sequence=payload.sequence,
        )
        if hasattr(ctx, "previews"):
            ctx.previews.observe(principal, payload, keys)
        return {"ok": True}

    @router.get("/filter/facets")
    def filter_facets(
        response: Response,
        section: Literal["visual", "plot", "counts"] | None = None,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "private, no-store"
        access = ("users", "libraries", "catalog_items", "catalog_sources", "smart_groups", "group_members",
                  "personal_hidden_metadata", "personal_works", "removed_review_sources")
        revision = ctx.db.version(*access)
        result = ctx.query_builder.filter_facets(
            section=section,
            user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal),
        )
        if revision != ctx.db.version(*access):
            raise HTTPException(409, "可访问的片库已变化，请重新加载筛选条件。")
        return result

    @router.get("/libraries")
    def list_libraries(
        role: str = Query(default="all", description="all | media | resource"),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_db() as conn:
            rows = conn.execute("SELECT * FROM libraries ORDER BY id ASC").fetchall()
        counts_by_lib = ctx.query_builder.library_item_counts()
        role_l = (role or "all").strip().lower()
        local = []
        out = []
        for r in rows:
            d = dict(r)
            if allowed_libs is not None and str(d.get("library_key") or "") not in allowed_libs:
                continue
            cfg = json.loads(d.pop("config_json", "{}") or "{}")
            # Never echo secrets/tokens plaintext
            for ck in list(cfg.keys()):
                if any(tok in ck.lower() for tok in ("key", "secret", "token", "password", "cookie")) and cfg[ck]:
                    cfg[ck] = "****"
            provider = str(d.get("provider") or "local")
            is_virtual = provider == "virtual"
            is_resource = not is_virtual
            show_as_media = True if is_virtual else bool(cfg.get("show_as_media_library", True))
            if role_l == "media" and not show_as_media:
                continue
            if role_l == "resource" and not is_resource:
                continue
            if principal.role == "admin":
                d["config"] = cfg
            else:
                d["root_path"] = ""
                d["config"] = {
                    k: cfg[k]
                    for k in ("show_as_media_library", "content_type", "media_kind", "read_only", "is_cloud_mount")
                    if k in cfg
                }
            d["is_virtual"] = is_virtual
            d["is_resource"] = is_resource
            d["show_as_media_library"] = show_as_media
            d["item_count"] = counts_by_lib.get(str(d.get("library_key") or ""), 0)
            from server.providers.fs_probe import is_mount_read_only
            d["mount_read_only"] = (
                False
                if is_virtual or provider not in ("local", "strm")
                else is_mount_read_only(d.get("root_path") or "")
            )
            d["is_cloud_mount"] = configured_cloud_mount(provider, d["name"], d["root_path"], cfg)
            if principal.role == "admin" and provider in ("local", "strm"):
                local.append(d)
            out.append(d)
        if local:
            statuses = ctx.ingest_pipeline.local_scan_statuses([d["library_key"] for d in local])
            for d in local:
                d.update(statuses[d["library_key"]])
        return {"items": out}

    def local_path(raw: str, ctx: AppContext, old: str = "") -> str:
        try:
            return folder_path(raw, ctx.settings.server_environment, old=old)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/libraries/inspect-subfolders")
    def inspect_library_subfolders(
        payload: InspectSubfoldersPayload,
        ctx: AppContext = Depends(get_ctx),
        _admin: AuthPrincipal = Depends(require_admin),
    ) -> dict[str, Any]:
        """List 1st-level subfolders under a mounted path for Emby-style folder binding or 1-click split."""
        import os as _os
        from server.providers.local_dir import IGNORED_SUBDIR_NAMES

        raw = (payload.root_path or "").strip()
        if not raw:
            raise HTTPException(status_code=400, detail="请先填写文件夹路径。")
        root = Path(local_path(raw, ctx))
        if not root.is_dir():
            raise HTTPException(status_code=404, detail=unavailable_message(ctx.settings.server_environment))
        subfolders: list[dict[str, str]] = []
        try:
            with _os.scandir(root) as it:
                for entry in sorted(it, key=lambda e: e.name.lower()):
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    nm = entry.name
                    if nm.startswith((".", "@", "#")) or nm.lower() in IGNORED_SUBDIR_NAMES:
                        continue
                    subfolders.append({
                        "name": nm,
                        "path": canonical_source_path(entry.path),
                    })
                    if len(subfolders) >= 60:
                        break
        except OSError as exc:
            raise HTTPException(status_code=400, detail=unavailable_message(ctx.settings.server_environment)) from exc
        return {"ok": True, "root_path": canonical_source_path(str(root)), "subfolders": subfolders}

    @router.get("/libraries/browse-mounts")
    def browse_mounted_media_dirs(
        path: str = Query(default="", description="Optional directory to drill down into; empty lists all detected mounted roots + their 1st-level subfolders"),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Auto-discover mounted media roots (`/media`, `/media2`, existing library roots) & immediate subfolders.

        Strictly read-only shallow `os.scandir` (zero recursion into cloud mounts to prevent bans!).
        """
        import os as _os
        from server.media.classifier import infer_dir_default_content_type
        from server.providers.local_dir import IGNORED_SUBDIR_NAMES

        # Do not probe a mount to decide if it is expensive to scan. A named
        # subdirectory may have no cloud hint of its own.
        _, mounted_roots = get_cloud_mount_scope(ctx.db)

        def _list_children(dir_p: Path, limit: int = 80) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            try:
                with _os.scandir(dir_p) as it:
                    for entry in sorted(it, key=lambda e: e.name.lower()):
                        try:
                            if not entry.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        nm = entry.name
                        if nm.startswith((".", "@", "#")) or nm.lower() in IGNORED_SUBDIR_NAMES:
                            continue
                        ep = canonical_source_path(entry.path)
                        out.append({
                            "name": nm,
                            "path": ep,
                            "parent": canonical_source_path(str(dir_p)),
                            "is_cloud_hint": looks_like_cloud_mount(nm, ep) or is_path_on_cloud_mount(ep, mounted_roots),
                            "suggested_content_type": infer_dir_default_content_type(nm, ep),
                        })
                        if len(out) >= limit:
                            break
            except OSError:
                return []
            return out

        req_path = (path or "").strip()
        if req_path:
            target = Path(local_path(req_path, ctx))
            if not target.is_dir():
                return {"ok": True, "current_path": canonical_source_path(req_path), "parent_path": "", "roots": [], "entries": []}
            norm_cur = canonical_source_path(str(target))
            par = canonical_source_path(str(target.parent)) if target.parent != target else ""
            return {
                "ok": True,
                "current_path": norm_cur,
                "parent_path": par,
                "roots": [],
                "entries": _list_children(target),
            }

        if ctx.settings.server_environment == "windows":
            return windows_volume_choices()

        # Auto-discover mounted roots: standard Docker media mount points + existing local library roots/parents
        cand_roots: list[str] = []
        for env_k in ("AVERA_MEDIA_LOCAL_DIR", "AVERA_MEDIA_CLOUD_DIR", "AVERA_MEDIA_ROOT"):
            ev = (_os.environ.get(env_k) or "").strip()
            if ev:
                cand_roots.append(ev)
        for std in ("/media", "/media2", "/media3", "/movies", "/videos"):
            cand_roots.append(std)
        with ctx.db.catalog_db() as cconn:
            for lr in cconn.execute("SELECT provider, root_path FROM libraries WHERE provider IN ('local', 'strm')").fetchall():
                rp = str(lr["root_path"] or "").strip()
                if rp:
                    p_obj = Path(rp)
                    # Add parent root (e.g. `/media` when a library is `/media/JAV`) so siblings are immediately browsable!
                    if p_obj.parent != p_obj and str(p_obj.parent) not in ("/", "\\"):
                        cand_roots.append(str(p_obj.parent))
                    cand_roots.append(rp)

        valid_roots: list[str] = []
        seen_raw: set[str] = set()
        for raw_r in cand_roots:
            norm_r = canonical_source_path(raw_r)
            if not norm_r or norm_r in seen_raw:
                continue
            try:
                if not Path(norm_r).is_dir():
                    continue
            except OSError:
                continue
            seen_raw.add(norm_r)
            valid_roots.append(norm_r)

        # Keep only top-level non-nested mount roots (e.g. keep `/media`, don't re-expand `/media/JAV`
        # as a second root that dumps hundreds of movie folders into the initial dropdown).
        top_roots: list[str] = []
        for cand in valid_roots:
            cand_low = cand.rstrip("/").lower()
            is_nested = any(
                other != cand and cand_low.startswith(other.rstrip("/").lower() + "/")
                for other in valid_roots
            )
            if not is_nested:
                top_roots.append(cand)

        roots_out: list[dict[str, Any]] = []
        flat_entries: list[dict[str, Any]] = []
        seen_entries: set[str] = set()
        for norm_r in top_roots:
            p = Path(norm_r)
            children = _list_children(p, limit=60)
            is_cloud = looks_like_cloud_mount(p.name, norm_r) or is_path_on_cloud_mount(norm_r, mounted_roots)
            roots_out.append({
                "name": p.name or norm_r,
                "path": norm_r,
                "is_cloud_hint": is_cloud,
                "suggested_content_type": infer_dir_default_content_type(p.name, norm_r),
                "child_count": len(children),
            })
            if norm_r not in seen_entries:
                seen_entries.add(norm_r)
                flat_entries.append({
                    "name": p.name or norm_r,
                    "path": norm_r,
                    "parent": "",
                    "is_root": True,
                    "is_cloud_hint": is_cloud,
                    "suggested_content_type": infer_dir_default_content_type(p.name, norm_r),
                })
            for ch in children:
                if ch["path"] not in seen_entries:
                    seen_entries.add(ch["path"])
                    flat_entries.append({**ch, "is_root": False})

        return {"ok": True, "current_path": "", "parent_path": "", "roots": roots_out, "entries": flat_entries}

    def remote_views(cfg):
        # MigrationWizard used a different name before account binding.
        views = cfg.get("selected_view_ids")
        return cfg.get("included_view_ids") if views is None else views

    def check_remote_views(views):
        if not isinstance(views, list) or not views or not all(isinstance(v, str) and v.strip() for v in views):
            raise HTTPException(422, "请至少选择一个要同步的媒体库。")

    def remote_options(cfg):
        def flag(current, legacy):
            if current and current in cfg:
                value = cfg[current]
            else:
                value = cfg.get(legacy, False)
                # Accept only a text flag that preserves the restriction.
                if value == "true":
                    return True
            if not isinstance(value, bool):
                raise HTTPException(422, "同步设置无法确认，请重新选择同步模式和筛选范围。")
            return value

        if "sync_mode" in cfg:
            mode = cfg["sync_mode"]
            if mode not in ("memory_only", "full"):
                raise HTTPException(422, "同步模式无法确认，请重新选择同步模式。")
        else:
            mode = "memory_only" if flag(None, "memory_only") else "full"
        return mode, flag("only_jav_pattern", "jav_only")

    def confirm_remote(ctx, cfg, root, submitted, previous=None, previous_root=""):
        from server.providers.emby_jellyfin import UserSelectionError

        old = previous or {}
        keys = ("base_url", "api_key", "username", "remote_user_id", "remote_server_id")
        changed = previous is None or previous_root != root or any(cfg.get(k) != old.get(k) for k in keys)
        explicit = submitted.get("view_selection_explicit") is True
        if not changed and not explicit and submitted.get("selected_view_ids", []) is None:
            if "selected_view_ids" in old:
                cfg["selected_view_ids"] = old["selected_view_ids"]
            else:
                cfg.pop("selected_view_ids", None)
        views = remote_views(cfg)
        if "included_view_ids" in submitted and views != submitted["included_view_ids"]:
            raise HTTPException(422, "媒体库范围不一致，请重新选择要同步的媒体库。")
        if changed or explicit or views != remote_views(old):
            # Never infer a new user's scope from the previous connection.
            check_remote_views(remote_views(submitted))
            if views != remote_views(submitted):
                raise HTTPException(422, "媒体库范围不一致，请重新选择要同步的媒体库。")
        if changed or explicit or any(k in submitted for k in ("sync_mode", "memory_only", "only_jav_pattern", "jav_only")):
            remote_options(cfg)
        if not changed and not explicit and views == remote_views(old):
            return
        base = str(cfg.get("base_url") or root).strip().rstrip("/")
        old_base = str(old.get("base_url") or previous_root).strip().rstrip("/")
        if previous is not None and base != old_base and submitted.get("api_key") in (None, "", "****"):
            raise HTTPException(422, "更换服务器后请重新填写 API 密钥。")
        if not base or not cfg.get("api_key") or cfg.get("api_key") == "****":
            raise HTTPException(422, "请先填写 Emby/Jellyfin 服务器地址和 API 密钥。")
        if (changed or explicit) and not all(submitted.get(k) for k in ("remote_user_id", "remote_server_id")):
            raise HTTPException(409, "请先预览并重新选择远端用户。")
        try:
            ctx.emby_provider.confirm_binding(base, cfg, views)
        except UserSelectionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(502, "无法核实远端用户，请检查连接后重新预览。") from exc

    @router.post("/libraries")
    def register_library(
        payload: LibraryCreatePayload,
        background_tasks: BackgroundTasks,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if payload.provider not in ("local", "strm", "emby", "jellyfin", "legacy_amane", "virtual"):
            raise HTTPException(status_code=400, detail="Unsupported library provider")
        now = utc_now_iso()
        root_path_val = payload.root_path
        if payload.provider in ("local", "strm"):
            with ctx.db.catalog_db() as conn:
                prev = conn.execute("SELECT root_path FROM libraries WHERE library_key=? AND provider=?",
                                    (payload.library_key, payload.provider)).fetchone()
            root_path_val = local_path(payload.root_path, ctx, prev["root_path"] if prev else "")
        cfg_data = dict(payload.config or {})
        from server.providers.volume_identity import CONFIG_KEY, identify
        cfg_data.pop(CONFIG_KEY, None)
        if payload.provider in ("emby", "jellyfin"):
            confirm_remote(ctx, cfg_data, root_path_val, payload.config)
        if payload.provider == "virtual":
            cfg_data["is_cloud_mount"] = False
            cfg_data["show_as_media_library"] = True
            if isinstance(cfg_data.get("folder_prefixes"), list):
                cfg_data["folder_prefixes"] = [
                    canonical_source_path(str(p).strip())
                    for p in cfg_data["folder_prefixes"]
                    if str(p or "").strip()
                ]
        elif payload.is_cloud_mount is not None:
            cfg_data["is_cloud_mount"] = bool(payload.is_cloud_mount)
        if payload.provider == "local" and cfg_data.get("is_cloud_mount") is None:
            # Quick add, pasted paths and migration all honor an already registered
            # mount. The administrator can still explicitly designate a local disk.
            _, mounted_roots = get_cloud_mount_scope(ctx.db)
            if is_path_on_cloud_mount(root_path_val, mounted_roots):
                cfg_data["is_cloud_mount"] = True
        cfg_data["is_cloud_mount"] = configured_cloud_mount(payload.provider, payload.name, root_path_val, cfg_data)
        with ctx.db.catalog_db() as conn:
            existing = conn.execute("SELECT root_path, provider, config_json FROM libraries WHERE library_key=?",
                                    (payload.library_key,)).fetchone()
            previous_config = json.loads(existing["config_json"] or "{}") if existing else {}
            identity = previous_config.get(CONFIG_KEY)
            if identity:
                if existing["root_path"] != root_path_val or existing["provider"] != payload.provider:
                    raise HTTPException(409, "该片库已绑定磁盘，请先核对磁盘身份，不能直接更改目录。")
                cfg_data[CONFIG_KEY] = identity
            elif not existing and payload.provider == "local" and not cfg_data["is_cloud_mount"]:
                try:
                    cfg_data[CONFIG_KEY] = identify(root_path_val)
                except OSError:
                    pass  # Existing and unavailable locations are never silently enrolled later.
            from server.ingest.mounted_exports import configure_request
            configure_request(ctx, cfg_data, json.loads(existing["config_json"] or "{}") if existing else {},
                              payload.config, library_key=payload.library_key, owner=_admin.user_id,
                              provider=payload.provider, root=root_path_val, readonly=payload.read_only,
                              previous_root=existing["root_path"] if existing else "")
            if (payload.provider != "local" or cfg_data["is_cloud_mount"] or payload.read_only
                    or existing and (existing["root_path"] != root_path_val or existing["provider"] != "local")):
                cfg_data.pop("accept_local_copies", None)
            first_local = (
                payload.initial_scan and payload.provider in ("local", "strm") and bool(payload.root_path.strip())
                and not cfg_data["is_cloud_mount"]
                and existing is None
            )
            conn.execute(
                "INSERT INTO libraries(library_key, name, provider, root_path, read_only, writeback_enabled, config_json, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(library_key) DO UPDATE SET name=excluded.name, provider=excluded.provider, "
                "root_path=excluded.root_path, read_only=excluded.read_only, "
                "writeback_enabled=excluded.writeback_enabled, config_json=excluded.config_json, updated_at=excluded.updated_at",
                (
                    payload.library_key,
                    payload.name,
                    payload.provider,
                    root_path_val,
                    1 if payload.read_only else 0,
                    1 if payload.writeback_enabled else 0,
                    json.dumps(cfg_data, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        if existing:
            ctx.previews.refresh_registry()
        result = {"ok": True, "library_key": payload.library_key, "is_cloud_mount": bool(cfg_data["is_cloud_mount"])}
        if payload.initial_scan:
            started = first_local and ctx.ingest_pipeline.queue_initial_scan(payload.library_key, cfg_data)
            if started:
                background_tasks.add_task(ctx.ingest_pipeline.scan_new_library, payload.library_key, root_path_val)
            result["initial_scan_started"] = started
        return result

    @router.post("/libraries/emby/preview-views")
    def preview_emby_views(
        payload: EmbyPreviewViewsPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Connect read-only to Emby/Jellyfin and list all media libraries so user can pick ONLY NSFW/JAV libraries."""
        base_url = (payload.base_url or "").strip()
        api_key = (payload.api_key or "").strip()
        username = (payload.username or "").strip()
        expected = None
        if payload.library_key and (not api_key or api_key == "****" or not base_url):
            with ctx.db.catalog_db() as conn:
                row = conn.execute("SELECT root_path, config_json FROM libraries WHERE library_key = ?", (payload.library_key,)).fetchone()
            if row:
                saved_cfg = json.loads(row["config_json"] or "{}")
                old_base = str(saved_cfg.get("base_url") or row["root_path"] or "").strip()
                base_url = base_url or old_base
                if not api_key or api_key == "****":
                    if old_base.rstrip("/") != base_url.rstrip("/"):
                        raise HTTPException(422, "更换服务器后请重新填写 API 密钥。")
                    api_key = str(saved_cfg.get("api_key") or "").strip()
                if not username:
                    username = str(saved_cfg.get("username") or "").strip()
                    if saved_cfg.get("remote_server_id") or saved_cfg.get("remote_user_id"):
                        expected = (saved_cfg.get("remote_server_id"), saved_cfg.get("remote_user_id"))
        if not base_url or not api_key:
            raise HTTPException(status_code=400, detail="请先填写 Emby/Jellyfin 服务器地址和 API 密钥。")
        try:
            return ctx.emby_provider.list_views(base_url=base_url, api_key=api_key, username=username, expected=expected)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"连接 Emby/Jellyfin 失败：{exc}") from exc

    @router.put("/libraries/{library_key}")
    def update_library(
        library_key: str,
        payload: LibraryUpdatePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with ctx.db.catalog_db() as conn:
            row = conn.execute("SELECT * FROM libraries WHERE library_key = ?", (library_key,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Library not found")
            provider = str(row["provider"] or "local")
            cfg = json.loads(row["config_json"] or "{}")
            from server.providers.volume_identity import CONFIG_KEY
            if isinstance(payload.config, dict):
                for ck, cv in payload.config.items():
                    if ck == CONFIG_KEY:
                        continue
                    if ck == "api_key" and (not cv or str(cv).strip() == "****"):
                        continue
                    if ck == "folder_prefixes" and isinstance(cv, list):
                        cfg[ck] = [canonical_source_path(str(p).strip()) for p in cv if str(p or "").strip()]
                    else:
                        cfg[ck] = cv
            if payload.is_cloud_mount is not None:
                cfg["is_cloud_mount"] = bool(payload.is_cloud_mount)
            if payload.auto_scan_interval_sec is not None:
                v = int(payload.auto_scan_interval_sec)
                cfg["auto_scan_interval_sec"] = 0 if v <= 0 else max(60, min(86400, v))
            new_name = payload.name.strip() if payload.name else row["name"]
            new_ro = (1 if payload.read_only else 0) if payload.read_only is not None else int(row["read_only"])
            new_wb = (
                (1 if payload.writeback_enabled else 0)
                if payload.writeback_enabled is not None
                else int(row["writeback_enabled"] or 0)
            )
            if new_ro == 1:
                new_wb = 0
            new_root = row["root_path"]
            if payload.root_path is not None and payload.root_path.strip():
                rp = payload.root_path.strip()
                new_root = local_path(rp, ctx, row["root_path"]) if provider in ("local", "strm") else rp
                if cfg.get(CONFIG_KEY) and new_root != row["root_path"]:
                    raise HTTPException(409, "该片库已绑定磁盘，请先核对磁盘身份，不能直接更改目录。")
                if provider in ("emby", "jellyfin"):
                    cfg["base_url"] = new_root
            if provider in ("emby", "jellyfin"):
                confirm_remote(ctx, cfg, new_root, payload.config or {}, json.loads(row["config_json"] or "{}"),
                               row["root_path"])
                conn.execute("BEGIN IMMEDIATE")
                fresh = conn.execute("SELECT * FROM libraries WHERE library_key=?", (library_key,)).fetchone()
                if not fresh or tuple(fresh) != tuple(row):
                    raise HTTPException(409, "媒体库设置已变化，请刷新后重试。")
            from server.ingest.mounted_exports import configure_request
            configure_request(ctx, cfg, json.loads(row["config_json"] or "{}"), payload.config,
                              library_key=library_key, owner=_admin.user_id, provider=provider,
                              root=new_root, readonly=bool(new_ro), previous_root=row["root_path"])
            if new_root != row["root_path"] or new_ro or cfg.get("is_cloud_mount") or provider != "local":
                cfg.pop("accept_local_copies", None)
            if provider == "strm":
                if new_root != row["root_path"] and (payload.config or {}).get("local_placeholders") is not True:
                    cfg.pop("local_placeholders", None)
                cfg["is_cloud_mount"] = configured_cloud_mount(provider, new_name, new_root, cfg)
            conn.execute(
                "UPDATE libraries SET name=?, root_path=?, read_only=?, writeback_enabled=?, config_json=?, updated_at=? WHERE library_key=?",
                (new_name, new_root, new_ro, new_wb, json.dumps(cfg, ensure_ascii=False), now, library_key),
            )
        ctx.previews.refresh_registry()
        return {
            "ok": True,
            "library_key": library_key,
            "name": new_name,
            "root_path": new_root,
            "read_only": bool(new_ro),
            "writeback_enabled": bool(new_wb),
            "is_cloud_mount": bool(cfg.get("is_cloud_mount", False)),
        }

    @router.delete("/libraries/{library_key}")
    def delete_library(
        library_key: str,
        remove_orphan_items: bool = Query(default=True),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Remove a media library from AVera catalog ONLY. Strictly NEVER touches disk files or personal watch memory."""
        with ctx.db.catalog_db() as conn:
            row = conn.execute("SELECT library_key, name FROM libraries WHERE library_key = ?", (library_key,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Library not found")
            affected_iids = [
                int(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT item_id FROM catalog_sources WHERE library_key = ?", (library_key,)
                ).fetchall()
            ]
            cur_del = conn.execute("DELETE FROM catalog_sources WHERE library_key = ?", (library_key,))
            removed_sources = int(cur_del.rowcount or 0)
            conn.execute("DELETE FROM libraries WHERE library_key = ?", (library_key,))
            removed_orphans = 0
            if remove_orphan_items and affected_iids:
                for i in range(0, len(affected_iids), 500):
                    chunk = affected_iids[i : i + 500]
                    ph = ",".join("?" * len(chunk))
                    orphans = [
                        int(r[0])
                        for r in conn.execute(
                            f"SELECT ci.id FROM catalog_items ci "
                            f"WHERE ci.id IN ({ph}) "
                            f"AND NOT EXISTS (SELECT 1 FROM catalog_sources cs WHERE cs.item_id = ci.id)",
                            tuple(chunk),
                        ).fetchall()
                    ]
                    if orphans:
                        oph = ",".join("?" * len(orphans))
                        conn.execute(f"DELETE FROM item_actors WHERE item_id IN ({oph})", tuple(orphans))
                        conn.execute(f"DELETE FROM catalog_items WHERE id IN ({oph})", tuple(orphans))
                        removed_orphans += len(orphans)
        from server.media import portrait_evidence
        portrait_evidence.purge(ctx.settings.assets_dir, ctx.db, library=library_key)
        # Clear cached directory mtimes for removed library
        try:
            with ctx.db.user_db() as uconn:
                uconn.execute("DELETE FROM app_settings WHERE key = ?", (f"ingest_dir_mtimes:{library_key}",))
                uconn.execute("DELETE FROM app_settings WHERE key = ?", (f"library_scan_result:{library_key}",))
        except Exception:
            pass
        ctx.previews.refresh_registry()
        return {
            "ok": True,
            "library_key": library_key,
            "name": str(row["name"] or library_key),
            "removed_sources": removed_sources,
            "removed_orphan_items": removed_orphans,
            "disk_untouched": True,
            "user_memory_preserved": True,
        }

    @router.post("/libraries/{library_key}/scan")
    def scan_library(
        library_key: str,
        limit: int = Query(default=0, ge=0),
        async_mode: bool = Query(default=False),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        with ctx.db.catalog_db() as conn:
            lib = conn.execute("SELECT * FROM libraries WHERE library_key = ?", (library_key,)).fetchone()
        if not lib:
            raise HTTPException(status_code=404, detail="Library not found")
        provider = lib["provider"]
        cfg = json.loads(lib["config_json"] or "{}")
        eff_limit = limit or ctx.settings.sandbox_limit

        if provider in ("local", "strm"):
            is_cloud = is_library_cloud_mount(ctx.db, library_key)
            if not is_cloud and not ctx.ingest_pipeline.claim_local_scan(library_key):
                raise HTTPException(status_code=409, detail="这个片库正在扫描中，可以先去片库查看已发现的影片。")

            def _run_local_scan() -> dict[str, Any]:
                try:
                    prev_mtimes = ctx.ingest_pipeline._load_dir_mtimes(library_key) if is_cloud else None
                    if not is_cloud:
                        ctx.ingest_pipeline._monitor_update(library_key, "local_realtime", "scanning")
                    res = ctx.local_provider.scan_library(
                        library_key,
                        lib["root_path"],
                        provider_name=provider,
                        limit=eff_limit,
                        prev_dir_mtimes=prev_mtimes if prev_mtimes else None,
                        is_cloud_mount=is_cloud,
                        default_content_type=str(cfg.get("default_content_type") or ""),
                    )
                    if res.get("ok") and res.get("dir_mtimes"):
                        ctx.ingest_pipeline._save_dir_mtimes(library_key, res["dir_mtimes"])
                    enq = ctx.ingest_pipeline.enqueue_from_scan(res)
                    res["pipeline_enqueued"] = int(enq["enqueued"])
                    ctx.ingest_pipeline.record_local_result(library_key, res, update_monitor=not is_cloud)
                    try:
                        if res.get("new_canonical_keys") or res.get("healed_moved_files"):
                            ctx.smart_groups.recompute_all()
                    except Exception:
                        pass
                    return res
                except Exception:
                    ctx.ingest_pipeline.record_local_result(
                        library_key, {"ok": False, "root_online": False}, update_monitor=not is_cloud,
                    )
                    raise
                finally:
                    if not is_cloud:
                        ctx.ingest_pipeline.release_local_scan(library_key)

            if async_mode and not is_cloud:
                import threading as _threading

                def _bg_worker() -> None:
                    try:
                        _run_local_scan()
                    except Exception:
                        pass

                _threading.Thread(target=_bg_worker, name=f"avera-scan-{library_key}", daemon=True).start()
                return {
                    "ok": True,
                    "async_started": True,
                    "library_key": library_key,
                    "message": "已在后台开始全量扫描，新发现的影片会陆续自动入库。",
                }

            return _run_local_scan()
        if provider in ("emby", "jellyfin"):
            from server.providers.emby_jellyfin import UserSelectionError

            try:
                views = remote_views(cfg)
                if views == [] and cfg.get("included_view_ids"):
                    raise HTTPException(422, "新旧媒体库范围不一致，请重新选择要同步的媒体库。")
                if cfg.get("view_selection_explicit") or (views is not None and views != []):
                    check_remote_views(views)
                # Read old wizard flags without rewriting the saved configuration.
                mode, jav_only = remote_options(cfg)
                return ctx.emby_provider.sync_library(
                    library_key=library_key,
                    expected=ctx.emby_provider.binding(cfg),
                    library_snapshot=(provider, lib["root_path"], lib["config_json"]),
                    base_url=str(cfg.get("base_url") or lib["root_path"]),
                    api_key=str(cfg.get("api_key") or ""),
                    username=str(cfg.get("username") or ""),
                    provider_name=provider,
                    user_id=_admin.user_id,
                    limit=eff_limit,
                    selected_view_ids=views or None,
                    sync_mode=mode,
                    only_jav_pattern=jav_only,
                )
            except UserSelectionError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except httpx.HTTPError as exc:
                raise HTTPException(502, "无法核实远端用户，请检查连接后重试。") from exc
            except (ValueError, TypeError, OverflowError) as exc:
                raise HTTPException(502, "远端用户或媒体数据格式异常，本次未同步。请检查远端数据后重试。") from exc
        if provider == "legacy_amane":
            amane_db = Path(lib["root_path"])
            if amane_db.is_dir():
                amane_db = amane_db / "amane.db"
            return ctx.legacy_provider.import_catalog(amane_db, library_key=library_key, user_id=_admin.user_id, limit=eff_limit)
        if provider == "virtual":
            cnt = ctx.query_builder.library_item_counts().get(library_key, 0)
            return {
                "ok": True,
                "virtual": True,
                "library_key": library_key,
                "items_upserted": cnt,
                "detail": "自建媒体库按指定文件夹与规则实时归集，无需单独扫盘。",
            }
        raise HTTPException(status_code=400, detail=f"Unsupported provider: {provider}")

    @router.put("/libraries/{library_key}/watch-hot-dirs")
    def pin_cloud_dirs(library_key: str, payload: dict[str, list[str]] | list[str],
                       _auth: AuthPrincipal = Depends(require_admin_or_curate), ctx: AppContext = Depends(get_ctx)):
        dirs = payload if isinstance(payload, list) else payload.get("dirs", payload.get("pinned_hot_dirs"))
        if dirs is None:
            raise HTTPException(422, "请提供子目录列表，清空常驻目录请传空列表")
        try:
            return ctx.ingest_pipeline.pin_hot_dirs(library_key, dirs)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/libraries/{library_key}/notify")
    def notify_library_ingest(
        library_key: str,
        payload: LibraryNotifyPayload | None = None,
        _auth: AuthPrincipal = Depends(require_admin_or_curate),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_library_allowed(ctx, _auth, library_key)
        body = payload or LibraryNotifyPayload()
        try:
            res = ctx.ingest_pipeline.notify_library(
                library_key,
                subpath=body.subpath,
                start_async=not body.sync,
            )
            if body.sync and res.get("enqueued"):
                res["processed_sync"] = ctx.ingest_pipeline.drain_sync(max_jobs=max(10, int(res["enqueued"]) + 5))
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Catalog Query & Batch Check ---

    @router.get("/catalog/items")
    def list_catalog_items(
        request: Request,
        q: str = "",
        library_key: str = "",
        actor: str = "",
        tag: str = "",
        online_only: bool = False,
        non_standard: bool | None = None,
        series_collapse: bool = False,
        limit: int = Query(default=40, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        if principal.auth_mode == "scoped_token" and principal.scope.startswith("mcp:"):
            # The compatibility listing returns the same projection as the search
            # tool, never a signed image or a media handle.
            from server.mcp.views import Views
            view = Views(ctx, principal.user_id, resolve_allowed_library_keys(ctx, principal), "read")
            result = view.search({"query": q, "library_key": library_key, "actor": actor, "tag": tag,
                                  "online_only": online_only, "limit": limit, "offset": offset})
            return {**result, "limit": limit, "offset": offset, "q_norm": q.strip()}
        # Delegate unified filtering & sorting to M3.5 UnifiedQueryBuilder (preserves full M1 contract)
        qp = dict(request.query_params)
        qp["q"] = q
        if library_key:
            qp["library_key"] = library_key
        if actor:
            qp["actor"] = actor
        if tag:
            qp["tag"] = tag
        if online_only:
            qp["online_only"] = "1"
        if non_standard is not None:
            qp["non_standard"] = "1" if non_standard else "0"
        if series_collapse:
            qp["series_collapse"] = "1"
        qp["limit"] = str(limit)
        qp["offset"] = str(offset)

        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        qres = ctx.query_builder.query_items(
            qp,
            user_id=principal.user_id,
            sign_fn=lambda iid: ctx.sign_media_urls(iid),
            card_style="v1",
            allowed_library_keys=allowed_libs,
        )
        base_items = qres["items"]
        item_ids = [int(x["id"]) for x in base_items]
        cks = [str(x["canonical_key"]) for x in base_items]
        sources_by_item: dict[int, list[dict[str, Any]]] = {}
        locks_by_id: dict[int, list[str]] = {}
        poster_by_id: dict[int, bool] = {}
        if item_ids:
            ph = ",".join("?" * len(item_ids))
            with ctx.db.catalog_for_user(principal.user_id) as cconn:
                for s in cconn.execute(
                    f"SELECT * FROM catalog_sources WHERE item_id IN ({ph}) ORDER BY is_online DESC, id ASC",
                    tuple(item_ids),
                ):
                    if allowed_libs is None or str(s["library_key"] or "") in allowed_libs:
                        sources_by_item.setdefault(int(s["item_id"]), []).append(dict(s))
                for r in cconn.execute(
                    f"SELECT id, locked_fields_json, poster_path, fanart_path FROM catalog_items WHERE id IN ({ph})",
                    tuple(item_ids),
                ):
                    locks_by_id[int(r["id"])] = json.loads(r["locked_fields_json"] or "[]")
                    poster_by_id[int(r["id"])] = bool(r["poster_path"] or r["fanart_path"])

        favs: set[str] = set()
        hist_map: dict[str, dict[str, Any]] = {}
        if cks:
            ph = ",".join("?" * len(cks))
            with ctx.db.user_db() as uconn:
                favs = {
                    r["canonical_key"]
                    for r in uconn.execute(
                        f"SELECT canonical_key FROM favorites WHERE user_id = ? AND canonical_key IN ({ph})",
                        (principal.user_id, *cks),
                    )
                }
                for h in uconn.execute(
                    f"SELECT canonical_key, position, duration, finished, plays, file_key, source_stamp FROM history WHERE user_id = ? AND canonical_key IN ({ph})",
                    (principal.user_id, *cks),
                ):
                    hist_map[h["canonical_key"]] = dict(h)
            version_map = playback_history.sources_for(ctx.db, hist_map, allowed_libs)
            for key, event in hist_map.items():
                event.update(playback_history.resume_fields(event, version_map[key]))
                event.pop("file_key")
                event.pop("source_stamp")

        items = []
        for it in base_items:
            iid = int(it["id"])
            ck = str(it["canonical_key"])
            srcs = sources_by_item.get(iid, [])
            is_online = any(int(s["is_online"]) == 1 for s in srcs) if srcs else False
            all_vtags = sorted({t for s in srcs for t in display_tags(s)})
            urls = ctx.sign_media_urls(iid, int(srcs[0]["id"]) if srcs else None)
            items.append({
                **it,
                "locked_fields": locks_by_id.get(iid, []),
                "is_online": is_online,
                "version_tags": all_vtags,
                "source_count": len(srcs),
                "favorite": ck in favs,
                "history": hist_map.get(ck),
                "has_poster": poster_by_id.get(iid, False) or bool(it.get("poster_is_custom")),
                "urls": urls,
            })

        return {"items": items, "total": int(qres["total"]), "limit": limit, "offset": offset, "q_norm": qres["q_norm"]}

    @router.post("/catalog/items/batch")
    def batch_catalog_items(
        payload: CatalogBatchPayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ids = list(dict.fromkeys(payload.item_ids))
        action, uid, now = payload.action, principal.user_id, utc_now_iso()
        with ctx.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"SELECT id, canonical_key, content_type, locked_fields_json FROM catalog_items WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
            if len(rows) != len(ids):
                raise HTTPException(404, "部分影片已不存在，请刷新后重新选择。")
            keys = [r["canonical_key"] for r in rows]
            if action == "assign_creator":
                try:
                    affected = ctx.creators.assign_items(conn, ids, payload.creator_id, payload.creator_name)
                except FileNotFoundError as exc:
                    raise HTTPException(404, str(exc)) from exc
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
            elif action == "set_content_type":
                ct = payload.content_type.strip()
                if ct not in get_valid_content_types():
                    raise HTTPException(400, "请选择有效的影片大类。")
                affected = 0
                for row in rows:
                    locks = json.loads(row["locked_fields_json"] or "[]")
                    if "content_type" not in locks:
                        locks.append("content_type")
                    elif row["content_type"] == ct:
                        continue
                    conn.execute("UPDATE catalog_items SET content_type=?, locked_fields_json=?, updated_at=? WHERE id=?",
                                 (ct, json.dumps(locks), now, row["id"]))
                    affected += 1
            elif action == "add_to_collection":
                with ctx.db.user_db() as user:
                    user.execute("BEGIN IMMEDIATE")
                    cid = payload.collection_id
                    if not user.execute("SELECT 1 FROM collections WHERE user_id=? AND id=?", (uid, cid)).fetchone():
                        raise HTTPException(404, "找不到该片单，请重新选择。")
                    affected = user.executemany(
                        "INSERT OR IGNORE INTO collection_items(user_id,collection_id,canonical_key,start_ms,created_at) "
                        "VALUES(?,?,?,0,?)", [(uid, cid, key, now) for key in keys],
                    ).rowcount
            else:
                group = conn.execute(
                    "SELECT id, include_keys_json, exclude_keys_json FROM smart_groups WHERE group_key=?",
                    (payload.group_key,),
                ).fetchone()
                if not group:
                    raise HTTPException(404, "找不到该分组，请重新选择。")
                include = set(json.loads(group["include_keys_json"]))
                exclude = set(json.loads(group["exclude_keys_json"]))
                affected = len(set(keys) - (include - exclude))
                conn.execute("UPDATE smart_groups SET include_keys_json=?, exclude_keys_json=? WHERE id=?",
                             (json.dumps(sorted(include.union(keys))), json.dumps(sorted(exclude.difference(keys))), group["id"]))
                ctx.smart_groups.recompute_group(group["id"], user_id=uid, connection=conn)
        if action in ("assign_creator", "set_content_type"):
            ctx.query_builder.invalidate_catalog()
        return {"ok": True, "action": action, "affected": affected}

    removal = MetadataRemoval()

    def _check_metadata_admin(principal: AuthPrincipal):
        if not principal.is_admin or principal.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请用管理员账号登录后管理片库资料。")

    def _refresh_catalog(ctx: AppContext):
        ctx.query_builder.invalidate_catalog()
        ctx._home_snapshot_cache.clear()

    def _check_hidden_access(ctx, principal, expected, response):
        response.headers["Cache-Control"] = "private, no-store"
        if principal.auth_mode not in ("cookie", "bearer") or expected != principal.user_id:
            raise HTTPException(403, "请重新打开当前账号的片库。")
        if resolve_allowed_library_keys(ctx, principal) is not None:
            raise HTTPException(403, "当前账号只能查看指定资料库的影片。")
        # Private groups keep their own stronger visibility rules.
        return ctx.smart_groups.get_hidden_item_ids(scope="catalog")

    @router.post("/hidden-metadata/list")
    def list_hidden_metadata(
        payload: HiddenMetadataPage, response: Response,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        private = _check_hidden_access(ctx, principal, payload.expected_user_id, response)
        return catalog_visibility.listing(ctx.db, principal.user_id, private, payload.q, payload.offset)

    @router.post("/hidden-metadata/restore")
    def restore_hidden_metadata(
        payload: RestoreHiddenMetadata, response: Response,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        private = _check_hidden_access(ctx, principal, payload.expected_user_id, response)
        if not catalog_visibility.restore(ctx.db, principal.user_id, payload.item_id, private):
            raise HTTPException(409, "这条资料的状态已变化，请重新打开列表。")
        _refresh_catalog(ctx)
        ctx.search_curate.invalidate_daily_recommendations_cache(user_id=principal.user_id)
        return {"ok": True}

    @router.post("/catalog/{item_id:int}/remove-metadata")
    def remove_catalog_metadata(
        item_id: int, payload: MetadataRemovalPayload,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        _check_metadata_admin(principal)
        if not payload.confirm:
            raise HTTPException(400, "请在影片详情中确认要删除的资料。")
        result = removal.remove(ctx.db, principal.user_id, item_id, payload.revision)
        _refresh_catalog(ctx)
        return result

    @router.post("/catalog/{item_id:int}/remove-metadata/undo")
    def undo_catalog_metadata_removal(
        item_id: int, payload: UndoMetadataRemovalPayload,
        principal: AuthPrincipal = Depends(require_user), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        _check_metadata_admin(principal)
        result = removal.restore(ctx.db, principal.user_id, item_id, payload.undo_key)
        _refresh_catalog(ctx)
        return result

    @router.get("/catalog/items/{canonical_key}")
    def get_catalog_item(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.db.personal_catalog import FIRST_PERSONAL_ID
        from server.media.thumbs import revised_urls
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_for_user(principal.user_id) as cconn:
            r = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Item not found")
            from server.ingest.inventory import heal_item_offline_sources
            heal_item_offline_sources(ctx, int(r["id"]))
            srcs = [
                dict(s)
                for s in cconn.execute(
                    "SELECT cs.*, COALESCE(l.provider, '') AS library_provider, "
                    "COALESCE(l.name, '') AS library_name, COALESCE(l.root_path, '') AS library_root, "
                    "COALESCE(l.config_json, '{}') AS library_config_json "
                    "FROM catalog_sources cs LEFT JOIN libraries l ON l.library_key = cs.library_key "
                    "WHERE cs.item_id = ? ORDER BY cs.is_online DESC, cs.id ASC",
                    (r["id"],),
                ).fetchall()
                if allowed_libs is None or str(s["library_key"] or "") in allowed_libs
            ]
            from server.scraper.recycle_state import visible_sources
            srcs = visible_sources(cconn, r["canonical_key"], srcs)
            awaiting_stills = stills_pending(cconn, r, srcs, principal.user_id)
            availability = {"id": int(r["id"]), "source_count": len(srcs)}
            attach_origins(cconn, [availability])
            if not srcs and int(r["id"]) < FIRST_PERSONAL_ID and principal.is_admin and principal.auth_mode in ("bearer", "cookie"):
                availability["removal_revision"] = removal_revision(r)
            ext_comments = ctx.media_exp.list_catalog_comments(canonical_key, user_id=principal.user_id)
            comp_row = cconn.execute(
                "SELECT tier0_status, tier1_json, tier2_json, next_retry_at, updated_at FROM item_completeness WHERE item_id = ?",
                (r["id"],),
            ).fetchone()
            cached_sources = [
                str(sr["source_id"])
                for sr in cconn.execute(
                    "SELECT source_id FROM scrape_raw_cache WHERE canonical_key = ? ORDER BY source_id",
                    (canonical_key,),
                ).fetchall()
            ]

            from server.domains.file_facts import details as file_details
            facts = file_details(
                cconn, int(r["id"]), srcs, allowed_libs, db=ctx.db,
                preview=principal.is_admin and principal.auth_mode in ("cookie", "bearer"),
            )
        parts = part_fields(srcs)
        for s in srcs:
            s["file_fact"] = facts[s["id"]]
            use_facts = s["is_strm"] or s["file_fact"].get("origin")
            if use_facts:
                s["file_size"] = s["file_fact"]["bytes"] or 0
            s["duration_sec"] = display_duration(s)
            if use_facts or not s["duration_sec"]:
                s["duration_sec"] = s["file_fact"]["seconds"] or 0
            s.update(parts.get(s["id"], {}))
            lcfg = json.loads(s.pop("library_config_json", "{}") or "{}")
            s["is_cloud_mount"] = configured_cloud_mount(
                s.pop("library_provider"), s["library_name"], s["library_root"] or s["file_path"], lcfg,
            )
            s["version_tags"] = display_tags(s)
            s.pop("version_tags_json", None)
            s["media_info"] = json.loads(s.pop("media_info_json", "{}") or "{}")
            record = s["media_info"].pop("_original", None)
            if (record and principal.role == "admin" and record.get("original") and s["is_online"]
                    and not record.get("played") and not record.get("disputed_fields")
                    and not {"seconds", "width", "height"}.issubset(record["values"])):
                s["observation_key"] = record["identity"]
            if principal.role == "admin":
                s["desktop_smb_path"] = ctx.path_mapper.to_desktop_smb(s["file_path"])
            s["play_direct"] = ctx.signer.signed_stream_url(f"/api/v1/media/play/{s['id']}?mode=direct")
            s["play_remux"] = ctx.signer.signed_stream_url(f"/api/v1/media/play/{s['id']}?mode=remux")
            s["play_transcode"] = ctx.signer.signed_stream_url(f"/api/v1/media/play/{s['id']}?mode=transcode")
            if s["is_strm"]:
                # The upstream URL is needed only by the actual playback response.
                s["stream_ref"] = s["play_direct"] if s["stream_ref"] else ""
        order_parts(srcs)

        with ctx.db.user_db() as uconn:
            fav = uconn.execute(
                "SELECT 1 FROM favorites WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, canonical_key),
            ).fetchone()
            hist = uconn.execute(
                "SELECT position, duration, played_at, client_ts, finished, plays, file_key, source_stamp FROM history WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, canonical_key),
            ).fetchone()
            rating = uconn.execute(
                "SELECT score FROM user_ratings WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, canonical_key),
            ).fetchone()
            my_comments = [
                {**dict(c), "mine": True}
                for c in uconn.execute(
                    "SELECT id, body, created_at, updated_at FROM user_comments WHERE user_id = ? AND canonical_key = ? ORDER BY id DESC",
                    (principal.user_id, canonical_key),
                ).fetchall()
            ]
            palette = uconn.execute(
                "SELECT dominant, secondary, muted_bg, glow, on_dominant FROM media_palettes WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()

        all_vtags = sorted({t for s in srcs for t in s["version_tags"]})
        from server.providers.base import source_edition_marks
        marks = compute_marks({mark for s in srcs for mark in source_edition_marks({
            **s, "version_tags_json": json.dumps(s["version_tags"], ensure_ascii=False),
            "media_info_json": json.dumps(s["media_info"], ensure_ascii=False),
        })})
        raw_stills = [str(u) for u in json.loads(r["extrafanart_json"] or "[]") if u]
        signed_stills = [ctx.public_image_url(u) for u in raw_stills]
        from server.domains.still_exploration import item_still_gallery_terms
        still_terms = item_still_gallery_terms(ctx.db, canonical_key, raw_stills, vision=ctx.vision)
        signed_poster = ctx.public_image_url(r["poster_path"] or r["fanart_path"] or "")
        signed_fanart = ctx.public_image_url(r["fanart_path"] or "")
        raw_trailers = [str(u) for u in json.loads(r["trailer_urls_json"] or "[]") if u]
        signed_trailers = ctx.sign_trailer_urls(canonical_key, raw_trailers)
        detail = {
            **availability,
            "canonical_key": canonical_key,
            "number": r["number"],
            "title": r["title"],
            "original_title": r["original_title"],
            "plot": r["plot"],
            "actors": json.loads(r["actors_json"] or "[]"),
            "tags": json.loads(r["tags_json"] or "[]"),
            "studio": r["studio"],
            "series": r["series"],
            "publisher": r["publisher"],
            "director": r["director"],
            "release_date": r["release_date"],
            "runtime_sec": int(r["runtime_sec"] or 0),
            "content_type": str(r["content_type"] or "jav") if "content_type" in r.keys() else "jav",
            "media_orientation": str(r["media_orientation"] or "") if "media_orientation" in r.keys() else "",
            "episode_group_key": str(r["episode_group_key"] or "") if "episode_group_key" in r.keys() else "",
            "episode_no": str(r["episode_no"] or "") if "episode_no" in r.keys() else "",
            "has_metadata": bool(r["has_metadata"]) if "has_metadata" in r.keys() else bool(r["plot"] or r["studio"]),
            "scores": json.loads(r["scores_json"] or "{}"),
            "extrafanart": signed_stills,
            "stills": signed_stills,
            "still_terms": still_terms,
            "poster": signed_poster,
            "fanart": signed_fanart,
            "poster_path": signed_poster,
            "fanart_path": signed_fanart,
            "marks": marks,
            "locked_fields": json.loads(r["locked_fields_json"] or "[]"),
            "is_non_standard": bool(r["is_non_standard"]),
            "completeness": (
                {
                    "tier0": comp_row["tier0_status"],
                    "tier1": json.loads(comp_row["tier1_json"] or "{}"),
                    "tier2": json.loads(comp_row["tier2_json"] or "{}"),
                    "updated_at": comp_row["updated_at"],
                }
                if comp_row
                else None
            ),
            "scrape_sources": cached_sources,
            "trailers": signed_trailers,
            "trailer_sources_raw": raw_trailers if ctx.settings.trailers_enabled else [],
            "parts_resolved": True,
            "sources": srcs if principal.role == "admin" else [_viewer_source(s) for s in srcs],
            "favorite": bool(fav),
            "rating": int(rating["score"]) if rating else 0,
            "history": ({
                **{k: hist[k] for k in hist.keys() if k not in ("file_key", "source_stamp")},
                **playback_history.detail_fields(ctx.db, principal.user_id, canonical_key, hist, allowed_libs),
            } if hist else None),
            "comments": my_comments + ext_comments,
            "annotations": ctx.media_exp.list_annotations(
                canonical_key, user_id=principal.user_id, allowed_library_keys=allowed_libs,
            )["items"],
            "palette": dict(palette) if palette else None,
            "urls": revised_urls(ctx.sign_media_urls(int(r["id"]), int(srcs[0]["id"]) if srcs else None), r),
        }

        if awaiting_stills:
            detail["stills_pending"] = True
        if detail["content_type"] in ("cn", "cn_studio", "cn_selfie"):
            ov = ctx.query_builder.load_overrides_map([canonical_key], user_id=principal.user_id).get(canonical_key)
            ctx.query_builder.apply_overrides_to_card(detail, ov)
            apply_detail_art(ctx, detail, r, srcs, principal.user_id, ov, bool(raw_stills))
            detail["poster_path"], detail["fanart_path"] = detail["poster"], detail["fanart"]
        return detail

    @router.post("/catalog/check-batch")
    def catalog_check_batch(
        payload: CheckBatchPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Fast batch ownership/status lookup for userscript & subscription pool."""
        results: dict[str, dict[str, Any]] = {}
        cks = [normalize_number(n) or n.strip().upper() for n in payload.numbers if n and n.strip()]
        if not cks:
            return {"results": results}

        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        ph = ",".join("?" * len(cks))
        from server.ingest.inventory import source_condition

        visible, scope = source_condition(allowed_libs)
        owned_ids: dict[str, int] = {}
        vtags_by_ck: dict[str, list[str]] = {}
        source_marks_by_ck: dict[str, set[str]] = {}
        ext_sub_by_ck: dict[str, bool] = {}
        with ctx.db.catalog_db() as cconn:
            from server.db.number_alias import catalog_pairs
            pairs = catalog_pairs(cconn, cks)
            lookup = sorted(set(cks).union(pairs.values()))
            marks_sql = ",".join("?" * len(lookup))
            for source in cconn.execute(
                "SELECT ci.canonical_key, cs.item_id, cs.provider, cs.file_path, cs.media_info_json, cs.version_tags_json, cs.has_external_sub "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
                f"WHERE ci.canonical_key IN ({marks_sql}) AND {visible} AND NOT EXISTS ("
                "SELECT 1 FROM group_members gm JOIN smart_groups gr ON gr.id=gm.group_id "
                "WHERE gm.item_id=ci.id AND gr.visibility_mode='private')", (*lookup, *scope),
            ):
                ck = source["canonical_key"]
                owned_ids[ck] = int(source["item_id"])
                from server.providers.base import source_edition_marks
                vtags_by_ck.setdefault(ck, []).extend(display_tags(source))
                source_marks_by_ck.setdefault(ck, set()).update(source_edition_marks(source, display=True))
                if source["has_external_sub"]:
                    ext_sub_by_ck[ck] = True

        with ctx.db.user_db() as uconn:
            tombs = {
                r["canonical_key"]
                for r in uconn.execute(
                    f"SELECT canonical_key FROM tombstone_ledger WHERE user_id = ? AND canonical_key IN ({ph})",
                    (principal.user_id, *cks),
                )
            }
            pool = {
                r["canonical_key"]: r["decision"]
                for r in uconn.execute(
                    f"SELECT canonical_key, decision FROM subscription_pool_items WHERE user_id = ? AND canonical_key IN ({ph})",
                    (principal.user_id, *cks),
                )
            }

        for incoming, stored in pairs.items():
            if stored in owned_ids:
                owned_ids[incoming] = owned_ids[stored]
                vtags_by_ck[incoming] = vtags_by_ck[stored]
                source_marks_by_ck[incoming] = source_marks_by_ck.get(stored, set())
                ext_sub_by_ck[incoming] = ext_sub_by_ck.get(stored, False)
        for ck in cks:
            if ck in owned_ids:
                status = "owned"
            elif ck in tombs:
                status = "tombstoned"
            elif ck in pool:
                status = f"pool:{pool[ck]}"
            else:
                status = "missing"
            vtags_sorted = sorted(set(vtags_by_ck.get(ck, [])))
            results[ck] = {
                "canonical_key": ck,
                "status": status,
                "item_id": owned_ids.get(ck),
                "version_tags": vtags_sorted,
                "marks": compute_marks(source_marks_by_ck.get(ck, set())) if ck in owned_ids else [],
            }
        return {"results": results}

    # --- User Memory Mutations ---

    @router.put("/user/favorites/{canonical_key}")
    def add_favorite(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        with ctx.db.user_db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                (principal.user_id, canonical_key, utc_now_iso()),
            )
            total = ctx.discovery.memory_total(conn, principal.user_id, favorites=True)
        return {"ok": True, "favorite": True, "total": total}

    @router.delete("/user/favorites/{canonical_key}")
    def remove_favorite(
        canonical_key: str,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        with ctx.db.user_db() as conn:
            conn.execute(
                "DELETE FROM favorites WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, canonical_key),
            )
            conn.execute(
                "DELETE FROM collection_items WHERE user_id = ? AND canonical_key = ?",
                (principal.user_id, canonical_key),
            )
            total = ctx.discovery.memory_total(conn, principal.user_id, favorites=True)
        return {"ok": True, "favorite": False, "total": total}

    @router.post("/user/history")
    def upsert_history(
        payload: HistoryUpsertPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        pos = max(0.0, payload.position)
        dur = max(0.0, payload.duration)
        finished = 1 if (payload.finished or (dur > 0 and pos >= dur * FINISH_RATIO)) else 0
        assert_item_allowed(ctx, principal, canonical_key=payload.canonical_key)
        try:
            row = playback_history.save_progress(
                ctx.db, principal.user_id, payload.canonical_key, pos, dur, finished, payload.client_ts,
                payload.client_ts_ms or payload.updated_ms, payload.file_key, resolve_allowed_library_keys(ctx, principal),
                sample=lambda conn: ctx.search_stats_tier.add_play_sample(
                    payload.canonical_key,
                    position=pos,
                    duration=dur,
                    src=str(payload.src or "app"),
                    local_date=str(payload.local_date or ""),
                    local_hour=int(payload.local_hour),
                    user_id=principal.user_id, conn=conn,
                ),
            )
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="此版本或进度无效，请重新打开影片。") from exc
        if row.get("skipped") or row.get("stale_ignored"):
            return row
        return {
            "ok": True,
            "position": row["position"],
            "duration": row["duration"],
            "finished": bool(row["finished"]),
            "plays": int(row["plays"]),
        }

    @router.put("/user/ratings/{canonical_key}")
    def set_rating(
        canonical_key: str,
        payload: RatingPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_memory_item(ctx, principal, canonical_key)
        return ctx.discovery.set_rating(
            canonical_key, payload.score, user_id=principal.user_id, previous_score=payload.previous_score,
        )

    @router.put("/user/meta-override/{canonical_key}")
    def put_meta_override(
        canonical_key: str,
        payload: MetaOverridePayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Manual metadata edit: persists override AND automatically locks edited fields in catalog_items."""
        assert_can_edit_meta(principal)
        assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        now = utc_now_iso()
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO meta_override(user_id, canonical_key, fields_json, cover, updated_at) "
                "VALUES(?,?,?,?,?)",
                (principal.user_id, canonical_key, json.dumps(payload.fields, ensure_ascii=False), payload.cover, now),
            )
        locks = set(payload.fields.keys())
        if payload.cover:
            locks.add("poster")
        with ctx.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, locked_fields_json FROM catalog_items WHERE canonical_key = ?", (canonical_key,)
            ).fetchone()
            if row:
                cur_locks = set(json.loads(row["locked_fields_json"] or "[]"))
                merged = sorted(cur_locks | locks)
                updates: dict[str, Any] = {
                    "locked_fields_json": json.dumps(merged, ensure_ascii=False),
                    "updated_at": now,
                }
                col_map = {"title": "title", "plot": "plot", "studio": "studio", "series": "series", "release_date": "release_date"}
                for fk, col in col_map.items():
                    if fk in payload.fields:
                        updates[col] = str(payload.fields[fk])
                if "actors" in payload.fields and isinstance(payload.fields["actors"], list):
                    updates["actors_json"] = json.dumps(payload.fields["actors"], ensure_ascii=False)
                if "tags" in payload.fields and isinstance(payload.fields["tags"], list):
                    updates["tags_json"] = json.dumps(payload.fields["tags"], ensure_ascii=False)
                if payload.cover:
                    updates["poster_path"] = payload.cover
                set_sql = ", ".join(f"{k} = ?" for k in updates)
                cconn.execute(f"UPDATE catalog_items SET {set_sql} WHERE id = ?", (*updates.values(), row["id"]))
        return {"ok": True, "canonical_key": canonical_key, "locked_fields": sorted(locks)}

    # --- Media Playback (Direct Play + Web Direct Stream Remux) & Multi-level WebP Thumbnails ---

    def _authorize_media(
        request: Request,
        resource_path: str,
        exp: int,
        sig: str,
        ctx: AppContext,
        *,
        ct: str = "",
    ) -> AuthPrincipal | None:
        from server.rbac import resolve_cast_principal

        if exp > 0 and sig:
            if ctx.signer.verify(resource_path, exp, sig):
                return None
            raise HTTPException(status_code=403, detail="Media URL signature expired or invalid")
        if ct:
            cast_principal = resolve_cast_principal(ctx, ct)
            if cast_principal is not None:
                return cast_principal
            raise HTTPException(status_code=403, detail="Cast token invalid or revoked")
        return ctx.auth.authenticate_request(request, enforce_csrf=False)

    def _remote_media_response(ctx, src, file_path, request, attachment) -> Response | None:
        stream_url = str(src["stream_ref"] or "")
        if src["provider"] in ("emby", "jellyfin"):
            if not stream_url or (src["file_path"] and not src["is_strm"] and file_path.is_file()):
                return None
            with ctx.db.catalog_db() as conn:
                lib = conn.execute(
                    "SELECT config_json, root_path FROM libraries WHERE library_key = ?", (src["library_key"],),
                ).fetchone()
            cfg = json.loads(lib["config_json"] or "{}") if lib else {}
            if lib and not cfg.get("base_url"):
                cfg["base_url"] = lib["root_path"]
            return _RemotePlayback(request, stream_url, cfg, attachment)
        if src["is_strm"]:
            if attachment:
                raise HTTPException(status_code=409, detail="这是云端播放链接，尚没有可下载的本地文件。")
            from server.providers.strm import refresh_link
            link = refresh_link(ctx, src)
            if not link:
                raise HTTPException(status_code=409, detail="这份云端来源暂不可用，请检查链接后重试，或选择其他版本。")
            return RedirectResponse(url=link, status_code=302, headers={"Cache-Control": "private, no-store"})
        return None

    @router.post("/media/play/{source_id}/facts")
    def playback_fields(source_id: int, payload: PlaybackFields, principal: AuthPrincipal = Depends(require_admin),
                        ctx: AppContext = Depends(get_ctx)):
        from server.media.playback_facts import accept
        assert_source_allowed(ctx, principal, source_id)
        return {"accepted": accept(ctx, principal, source_id, payload.ticket, payload.model_dump(exclude={"ticket"}))}

    @router.get("/media/play/{source_id}")
    @router.head("/media/play/{source_id}", include_in_schema=False)
    def play_media(
        source_id: int,
        request: Request,
        mode: str = Query(default="direct"),
        start: float = Query(default=0.0, ge=0.0),
        download: bool = Query(default=False),
        dl: bool = Query(default=False),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        resource_path = f"/api/v1/media/play/{source_id}?mode={mode}"
        principal = _authorize_media(request, resource_path, exp, sig, ctx)
        if download or dl:
            if principal is None:
                principal = ctx.auth.authenticate_request(request, enforce_csrf=False)
            assert_can_download(principal)
        if principal is not None:
            assert_source_allowed(ctx, principal, source_id)
        with ctx.db.catalog_db() as cconn:
            src = cconn.execute("SELECT * FROM catalog_sources WHERE id = ?", (source_id,)).fetchone()
        if not src:
            raise HTTPException(status_code=404, detail="Media source not found")
        if not src["is_online"] and not src["is_strm"]:
            from server.ingest.inventory import heal_item_offline_sources
            heal_item_offline_sources(ctx, int(src["item_id"]))
            with ctx.db.catalog_db() as cconn:
                src = cconn.execute("SELECT * FROM catalog_sources WHERE id = ?", (source_id,)).fetchone()
            if not src:
                raise HTTPException(status_code=404, detail="Media source not found")
        if not src["is_online"] and (not src["is_strm"] or src["provider"] in ("emby", "jellyfin")):
            raise HTTPException(status_code=404, detail="Media source is currently offline (cold drive unmounted)")
        file_path = ctx.resolve_local_media_path(src["file_path"]) if str(src["file_path"] or "").strip() else Path("")
        if not src["is_strm"] and src["provider"] in ("local", "legacy_amane") and not file_path.is_file():
            from server.ingest.inventory import heal_item_offline_sources
            heal_item_offline_sources(ctx, int(src["item_id"]))
        if hasattr(ctx, "previews"):
            ctx.previews.observe()
        remote = _remote_media_response(ctx, src, file_path, request, bool(download or dl))
        from server.media.playback_facts import media_request
        media_request(ctx, request, src, mode, bool(download or dl), remote)
        if remote is not None:
            return remote
        is_cloud = is_library_cloud_mount(ctx.db, str(src["library_key"] or ""))
        cloud_cache = ctx.play_cache if is_cloud else None
        playback_principal = f"{principal.user_id}:{principal.session_id}" if principal else ""
        if mode == "transcode" and not (download or dl):
            return web_transcode_response(file_path, request, start_sec=start, source_id=source_id, is_cloud_mount=is_cloud,
                                          principal_id=playback_principal)
        if mode == "remux" and not (download or dl):
            return web_remux_response(
                file_path,
                request,
                start_sec=start,
                source_id=source_id,
                is_cloud_mount=is_cloud,
                cloud_cache=cloud_cache,
                principal_id=playback_principal,
            )
        return direct_play_response(
            file_path,
            request,
            cloud_cache=cloud_cache,
            as_attachment=bool(download or dl),
        )

    @router.get("/media/download/{source_id}")
    @router.head("/media/download/{source_id}", include_in_schema=False)
    def download_media(
        source_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        """Original media file download endpoint guarded by `can_download` & library scoping."""
        assert_can_download(principal)
        assert_source_allowed(ctx, principal, source_id)
        with ctx.db.catalog_db() as cconn:
            src = cconn.execute("SELECT * FROM catalog_sources WHERE id = ?", (source_id,)).fetchone()
        if not src:
            raise HTTPException(status_code=404, detail="Media source not found")
        if src["is_strm"] and src["provider"] not in ("emby", "jellyfin"):
            raise HTTPException(status_code=409, detail="这份来源只提供播放链接，暂时没有可下载的本地文件。")
        if int(src["is_online"]) == 0:
            raise HTTPException(status_code=404, detail="Media source is currently offline (cold drive unmounted)")
        file_path = ctx.resolve_local_media_path(src["file_path"]) if str(src["file_path"] or "").strip() else Path("")
        remote = _remote_media_response(ctx, src, file_path, request, True)
        if remote is not None:
            return remote
        is_cloud = is_library_cloud_mount(ctx.db, str(src["library_key"] or ""))
        cloud_cache = ctx.play_cache if is_cloud else None
        return direct_play_response(file_path, request, cloud_cache=cloud_cache, as_attachment=True)

    _ALLOWED_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}

    from server.cache import TTLCache

    # Share only catalog inputs across sizes of the same image. Authorization,
    # mapped paths, private directories and the actual file are checked each time.
    _image_inputs = TTLCache(ttl=60, maxsize=1024)

    def _image_input(ctx: AppContext, key, table: str, load):
        db = ctx.db

        def stamp(path):
            st = path.stat()
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

        # Also invalidate on an external catalog replacement or SQLite writer.
        try:
            catalog = stamp(db.catalog_path)
            try:
                wal = stamp(Path(str(db.catalog_path) + "-wal"))
            except FileNotFoundError:
                wal = None
        except OSError:
            return load()
        return _image_inputs.get_or_create(
            (db, table, key), load, shared=True, version=(db.version(table), catalog, wal)
        )

    def _is_allowed_local_image(img_path: Path, ctx: AppContext) -> bool:
        if img_path.suffix.lower() not in _ALLOWED_IMG_EXTS:
            return False
        try:
            resolved = img_path.resolve()
        except OSError:
            return False
        private_feedback = (ctx.settings.assets_dir / "feedback_reports").resolve()
        if resolved == private_feedback or private_feedback in resolved.parents:
            return False
        try:
            if resolved.is_relative_to(ctx.settings.assets_dir.resolve()):
                return True
        except OSError:
            pass
        allowed_roots: list[Path] = []
        with ctx.db.catalog_db() as cconn:
            for r in cconn.execute("SELECT root_path FROM libraries WHERE root_path != ''").fetchall():
                allowed_roots.append(Path(ctx.path_mapper.to_local(str(r["root_path"]))))
            for r in cconn.execute("SELECT target_prefix FROM path_mappings WHERE target_prefix != ''").fetchall():
                allowed_roots.append(Path(str(r["target_prefix"])))
        # A resolve() on an unrelated mount can block. Lexical containment
        # changes the order only. Keep all alias roots and verify the real path.
        allowed_roots.sort(key=lambda root: not resolved.is_relative_to(root))
        for root in allowed_roots:
            try:
                rr = root.resolve()
            except OSError:
                continue
            if resolved == rr or rr in resolved.parents:
                return True
        return False

    @router.get("/media/asset")
    @router.head("/media/asset", include_in_schema=False)
    def get_managed_asset(
        request: Request,
        p: str = Query(..., description="Base64url-encoded managed local image path"),
        v: int = Query(default=THUMB_ASSET_VERSION),
        w: int = Query(default=0, ge=0, le=1920),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ct: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.image_proxy import b64url_decode, is_allowed_local_image, media_type_for_path

        resource_path = f"/api/v1/media/asset?p={p}&v={v}"
        principal = _authorize_media(request, resource_path, exp, sig, ctx, ct=ct)
        allowed_libs = resolve_allowed_library_keys(ctx, principal) if principal is not None else None
        try:
            raw_path = b64url_decode(p)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid asset reference")
        img_path = ctx.resolve_local_media_path(raw_path)
        if not img_path.is_file() and img_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
            wp = img_path.with_suffix(".webp")
            if wp.is_file():
                img_path = wp
        if not is_allowed_local_image(img_path, ctx, allowed_library_keys=allowed_libs):
            raise HTTPException(status_code=403, detail="Asset path outside allowed media/assets roots or unsupported type")
        if not img_path.is_file():
            raise HTTPException(status_code=404, detail="Asset file not found")
        st = img_path.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        resize = 0 < w <= 1280 and img_path.suffix.lower() != ".gif"
        if resize:
            cloud_roots = _image_input(ctx, "cloud", "libraries", lambda: get_cloud_mount_scope(ctx.db)[1])
            resize = not is_path_on_cloud_mount(img_path, cloud_roots)
        if resize:
            try:
                import io
                from PIL import Image
                digest = hashlib.sha1(f"{img_path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:24]
                thumb = ctx.settings.assets_dir / "thumbs" / f"asset_w{w}" / digest[:2] / f"{digest}.webp"
                if not thumb.is_file():
                    with Image.open(img_path) as image:
                        if image.width > w:
                            image.thumbnail((w, image.height))
                        output = io.BytesIO()
                        image.save(output, format="WEBP", quality=80)
                    thumb.parent.mkdir(parents=True, exist_ok=True)
                    import tempfile, os
                    with tempfile.NamedTemporaryFile(dir=thumb.parent, delete=False) as tmp:
                        temp_name = tmp.name
                        tmp.write(output.getvalue())
                    try:
                        os.replace(temp_name, thumb)
                    finally:
                        if os.path.exists(temp_name):
                            os.unlink(temp_name)
                etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}-w{w}"'
                if request.headers.get("if-none-match") == etag:
                    return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})
                return FileResponse(thumb, media_type="image/webp", headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})
            except Exception:
                pass
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})
        return FileResponse(
            path=img_path,
            media_type=media_type_for_path(img_path),
            headers={"ETag": etag, "Cache-Control": "private, max-age=86400"},
        )

    @router.get("/media/proxy")
    @router.head("/media/proxy", include_in_schema=False)
    def proxy_remote_image(
        request: Request,
        b: str = Query(default="", description="Base64url-encoded remote image URL"),
        url: str = Query(default="", description="Raw remote image URL"),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ct: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        from server.media.image_proxy import b64url_decode, fetch_remote_image_cached

        if b:
            resource_path = f"/api/v1/media/proxy?b={b}"
            try:
                target = b64url_decode(b).strip()
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid proxy image reference")
        else:
            target = (url or "").strip()
            resource_path = f"/api/v1/media/proxy?url={target}"
        if not target:
            raise HTTPException(status_code=400, detail="Missing image URL")
        principal = _authorize_media(request, resource_path, exp, sig, ctx, ct=ct)
        allowed_libs = resolve_allowed_library_keys(ctx, principal) if principal is not None else None
        try:
            res = fetch_remote_image_cached(target, ctx, allowed_library_keys=allowed_libs)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        if not res:
            raise HTTPException(status_code=404, detail="Remote image unavailable")
        p_cached, mtype = res
        st = p_cached.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})
        return FileResponse(
            path=p_cached,
            media_type=mtype,
            headers={"ETag": etag, "Cache-Control": "private, max-age=86400"},
        )

    @router.get("/media/thumb/{item_id}")
    def get_thumbnail(
        item_id: int,
        request: Request,
        tier: str = Query(default="thumb_md"),
        v: int = Query(default=THUMB_ASSET_VERSION),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        resource_path = f"/api/v1/media/thumb/{item_id}?tier={tier}&v={v}"
        principal = _authorize_media(request, resource_path, exp, sig, ctx)
        if principal is not None:
            assert_item_allowed(ctx, principal, item_id=item_id)
        if tier == "scene":
            # A legacy chapter may have no timestamp. The regular fanart tier
            # intentionally falls back to posters, which do not depict a scene.
            from server.media.scene_art import scene_image

            hit = scene_image(ctx, item_id, 1, 0)
            if not hit:
                raise HTTPException(status_code=404, detail="此桥段暂时没有可用画面")
            return FileResponse(hit[0], media_type=hit[1], headers={"Cache-Control": "private, max-age=86400"})

        def poster_record():
            with ctx.db.catalog_db() as cconn:
                return cconn.execute(
                    "SELECT poster_path, fanart_path, content_type FROM catalog_items WHERE id = ?", (item_id,)
                ).fetchone()

        row = _image_input(ctx, item_id, "catalog_items", poster_record)
        if not row:
            raise HTTPException(status_code=404, detail="Item not found")
        item_ct = str(row["content_type"] or "").strip().lower()
        raw_poster = str(row["poster_path"] or "").strip()
        raw_fanart = str(row["fanart_path"] or "").strip()
        if tier in ("orig", "fanart"):
            candidates = [(raw_fanart, False), (raw_poster, True)]
        else:
            candidates = [(raw_poster, False), (raw_fanart, True)]
        candidates = [(c, is_fb) for c, is_fb in candidates if c]
        if not candidates:
            raise HTTPException(status_code=404, detail="No poster image available")
        img_path: Path | None = None
        used_fanart_fallback = False
        last_403 = False
        for raw_img, is_fb in candidates:
            if raw_img.startswith(("http://", "https://")):
                from server.media.image_proxy import fetch_remote_image_cached

                try:
                    result = fetch_remote_image_cached(raw_img, ctx)
                except PermissionError:
                    last_403 = True
                    continue
                cached = result[0] if result else None
                if cached is not None and cached.is_file():
                    img_path = cached
                    used_fanart_fallback = is_fb
                    break
            else:
                if raw_img.startswith("/api/user/photo/"):
                    # Legacy manual covers use the photo route, not a local path.
                    filename = raw_img.removeprefix("/api/user/photo/").split("?", 1)[0]
                    cand_p = ctx.media_exp.resolve_photo_path(filename)
                    if cand_p is None:
                        continue
                else:
                    cand_p = ctx.resolve_local_media_path(raw_img)
                if not cand_p.is_file() and cand_p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                    wp = cand_p.with_suffix(".webp")
                    if wp.is_file():
                        cand_p = wp
                if not _is_allowed_local_image(cand_p, ctx):
                    last_403 = True
                    continue
                if cand_p.is_file() and cand_p.stat().st_size > 0:
                    img_path = cand_p
                    used_fanart_fallback = is_fb
                    break
        if img_path is None:
            if last_403:
                raise HTTPException(status_code=403, detail="Image path outside allowed media/assets roots or unsupported type")
            raise HTTPException(status_code=404, detail="Poster image file not found")
        # Temporary vertical smart-crop when displaying landscape fanart in vertical poster slots (thumb_sm / thumb_md)
        if used_fanart_fallback and tier in ("thumb_sm", "thumb_md"):
            try:
                from server.scraper.cropper import smart_crop_poster

                cres = smart_crop_poster(
                    img_path,
                    ctx.settings.assets_dir / "posters",
                    filename_prefix="v3_temp_poster_",
                    allow_dvd_spine_lock=(item_ct in ("", "jav")),
                )
                cropped_p = Path(str(cres.get("output_path") or ""))
                if cropped_p.is_file():
                    img_path = cropped_p
            except Exception:
                pass
        try:
            rendered = ctx.thumbs.get_or_create(img_path, tier=tier)
        except Exception as exc:
            raise HTTPException(status_code=404, detail="Poster image file is corrupted or unreadable") from exc
        if v == THUMB_ASSET_VERSION and request.headers.get("if-none-match") == rendered.etag:
            return Response(status_code=304, headers={"ETag": rendered.etag, "Cache-Control": "private, max-age=86400"})
        return FileResponse(
            path=rendered.path,
            media_type=rendered.media_type,
            headers={
                "ETag": rendered.etag,
                "X-AVera-Asset-Version": str(THUMB_ASSET_VERSION),
                "Cache-Control": "private, max-age=86400" if v == THUMB_ASSET_VERSION else "no-cache",
            },
        )

    @router.post("/cast/link")
    def create_cast_link(
        payload: CastLinkPayload,
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_cast(principal)
        assert_item_allowed(ctx, principal, canonical_key=payload.canonical_key)
        if payload.source_id:
            assert_source_allowed(ctx, principal, payload.source_id)
        allowed_libs = resolve_allowed_library_keys(ctx, principal)
        with ctx.db.catalog_db() as cconn:
            item = cconn.execute(
                "SELECT id FROM catalog_items WHERE canonical_key = ?", (payload.canonical_key,)
            ).fetchone()
            if not item:
                raise HTTPException(status_code=404, detail="Item not found")
            if payload.source_id:
                src = cconn.execute("SELECT id, library_key FROM catalog_sources WHERE id = ?", (payload.source_id,)).fetchone()
            else:
                src_rows = cconn.execute(
                    "SELECT id, library_key FROM catalog_sources WHERE item_id = ? AND is_online = 1 ORDER BY id ASC",
                    (item["id"],),
                ).fetchall()
                src = next(
                    (s for s in src_rows if allowed_libs is None or str(s["library_key"] or "") in allowed_libs),
                    None,
                )
        if not src:
            raise HTTPException(status_code=404, detail="No online source available for cast")
        ttl = max(60, min(payload.ttl_sec, 86400))
        direct_url = ctx.signer.signed_stream_url(f"/api/v1/media/play/{src['id']}?mode=direct", ttl_sec=ttl)
        remux_url = ctx.signer.signed_stream_url(f"/api/v1/media/play/{src['id']}?mode=remux", ttl_sec=ttl)
        transcode_url = ctx.signer.signed_stream_url(f"/api/v1/media/play/{src['id']}?mode=transcode", ttl_sec=ttl)
        token = secrets.token_hex(16)
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        exp_iso = (now_dt + dt.timedelta(seconds=ttl)).isoformat().replace("+00:00", "Z")
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO cast_tokens(token, user_id, canonical_key, created_at, expires_at) VALUES(?,?,?,?,?)",
                (token, principal.user_id, payload.canonical_key, now_dt.isoformat().replace("+00:00", "Z"), exp_iso),
            )
        return {"ok": True, "cast_token": token, "expires_at": exp_iso, "direct_url": direct_url, "remux_url": remux_url, "transcode_url": transcode_url}

    # --- Lossless Legacy Amane Migration Wizard API (Admin) ---

    def _detect_default_legacy_mounts(ctx: AppContext) -> dict[str, Any]:
        import os as _os

        from server.db.migrate_v3 import _discover_legacy_paths

        def _fast_dir_count(d: Path | None, cap: int = 200) -> tuple[int, bool]:
            """Fast bounded file count (<10ms even on 100k-file sharded NAS HDD directories)."""
            if not d or not d.is_dir():
                return 0, False
            count = 0
            stack = [d]
            while stack:
                cur = stack.pop()
                try:
                    with _os.scandir(cur) as it:
                        for entry in it:
                            try:
                                if entry.is_file(follow_symlinks=False):
                                    count += 1
                                    if count >= cap:
                                        return count, True
                                elif entry.is_dir(follow_symlinks=False):
                                    stack.append(Path(entry.path))
                            except OSError:
                                continue
                except OSError:
                    continue
            return count, False

        def _pick_dir(configured: str, fallbacks: tuple[str, ...]) -> Path | None:
            cands: list[Path] = []
            if (configured or "").strip():
                cands.append(Path(configured.strip()))
            for fb in fallbacks:
                p = Path(fb)
                if p not in cands:
                    cands.append(p)
            first_existing: Path | None = None
            for p in cands:
                if p.is_dir():
                    if first_existing is None:
                        first_existing = p
                    try:
                        if any(p.iterdir()):
                            return p
                    except OSError:
                        continue
            return first_existing

        in_docker = Path("/.dockerenv").exists() or Path("/legacy").is_dir()
        amane_p = _pick_dir(ctx.settings.legacy_amane_dir, ("/legacy/amane-data",))
        user_p = _pick_dir(ctx.settings.legacy_user_dir, ("/legacy/amane-user-data",))
        res_p = _pick_dir(ctx.settings.legacy_resources_dir, ("/legacy/amane-resources",))

        discovered = (
            _discover_legacy_paths(amane_p, legacy_user_dir=user_p, legacy_resources_dir=res_p)
            if amane_p is not None
            else {
                "amane_db": None,
                "user_db": None,
                "translations_db": None,
                "resources_dir": res_p,
                "subtitles_dir": None,
                "photos_dir": None,
                "highlights_dir": None,
            }
        )
        res_files, res_more = _fast_dir_count(discovered.get("resources_dir"))
        sub_files, sub_more = _fast_dir_count(discovered.get("subtitles_dir"))
        photo_files, photo_more = _fast_dir_count(discovered.get("photos_dir"))
        ready = bool(discovered.get("amane_db") or discovered.get("user_db"))

        parts: list[str] = []
        if discovered.get("amane_db"):
            parts.append("主片库")
        if discovered.get("user_db"):
            parts.append("观影记忆库")
        if discovered.get("translations_db"):
            parts.append("翻译缓存")
        if res_files > 0:
            parts.append(f"缩略图/剧照资源 {res_files}{'+' if res_more else ''} 份")
        if sub_files > 0:
            parts.append(f"外挂字幕 {sub_files}{'+' if sub_more else ''} 份")
        if photo_files > 0:
            parts.append(f"演员写真 {photo_files}{'+' if photo_more else ''} 份")

        if ready:
            src_label = "容器已挂载的旧版数据" if in_docker else "已配置的旧版数据目录"
            hint = f"已自动识别{src_label}（{' · '.join(parts)}），无需手填映射路径，直接点下方「① 先检查旧数据」即可。"
            if res_files == 0 and in_docker:
                hint += "（未检测到外部缩略图资源目录，如需一并搬运旧缩略图可在编排文件额外只读挂载 amane-resources）"
        else:
            hint = (
                "暂未在默认挂载目录发现旧版数据，请展开下方手动填写路径，或在容器编排文件中挂载旧版数据目录。"
                if in_docker
                else "请填写旧版 Amane 数据目录后点击检查。"
            )

        return {
            "ok": True,
            "in_docker": in_docker,
            "ready": ready,
            "legacy_dir": str(amane_p) if amane_p else "",
            "legacy_user_dir": str(user_p) if user_p else "",
            "legacy_resources_dir": str(discovered.get("resources_dir")) if discovered.get("resources_dir") else (str(res_p) if res_p else ""),
            "found": {
                "amane_db": bool(discovered.get("amane_db")),
                "user_db": bool(discovered.get("user_db")),
                "translations_db": bool(discovered.get("translations_db")),
                "resources_files": res_files,
                "subtitles_files": sub_files,
                "photos_files": photo_files,
            },
            "hint": hint,
        }

    @router.get("/migration/auto-detect")
    def migration_auto_detect(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return _detect_default_legacy_mounts(ctx)

    def _resolve_mig_paths(
        payload: MigrationPayload,
        ctx: AppContext,
    ) -> tuple[Path, Path | None, Path | None, Path | None, Path | None]:
        auto = _detect_default_legacy_mounts(ctx)
        raw_legacy = payload.legacy_dir.strip() or auto["legacy_dir"]
        legacy_p = Path(raw_legacy) if raw_legacy else Path("")
        if not raw_legacy or not legacy_p.exists():
            if auto["ready"] and payload.legacy_dir.strip():
                raise HTTPException(
                    status_code=400,
                    detail="当前路径在容器内不可见；系统已自动识别挂载好的旧版目录，请直接留空使用自动识别结果（无需手填宿主机路径）。",
                )
            raise HTTPException(
                status_code=400,
                detail="找不到旧版 Amane 主库目录，请检查目录是否已挂载或路径是否可读。",
            )
        legacy_user_p: Path | None = None
        raw_user = payload.legacy_user_dir.strip() or auto["legacy_user_dir"]
        if raw_user:
            cand_user = Path(raw_user)
            if payload.legacy_user_dir.strip() and not cand_user.exists():
                raise HTTPException(
                    status_code=400,
                    detail="找不到旧版 amane-user 观影数据目录，请检查目录是否已挂载或直接留空使用自动识别。",
                )
            if cand_user.exists():
                legacy_user_p = cand_user
        legacy_res_p: Path | None = None
        raw_res = payload.legacy_resources_dir.strip() or auto["legacy_resources_dir"]
        if raw_res:
            cand_res = Path(raw_res)
            if payload.legacy_resources_dir.strip() and not cand_res.exists():
                raise HTTPException(
                    status_code=400,
                    detail="找不到旧版缩略图与截图资源目录（amane-resources），请检查路径是否存在并可读。",
                )
            if cand_res.is_dir():
                legacy_res_p = cand_res
        user_db_p = Path(payload.user_db_path.strip()) if payload.user_db_path.strip() else None
        trans_db_p = Path(payload.translations_db_path.strip()) if payload.translations_db_path.strip() else None
        return legacy_p, legacy_user_p, legacy_res_p, user_db_p, trans_db_p

    @router.get("/migration/progress")
    def migration_progress(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Real-time persistent progress snapshot for dry-run / full / incremental migration."""
        return {"ok": True, "progress": ctx.migration.get_progress()}

    @router.post("/migration/cancel")
    def migration_cancel(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Safely pause/cancel a running migration at the next checkpoint without losing completed data."""
        return ctx.migration.cancel_job()

    def _serialize_mig_params(payload: MigrationPayload) -> dict[str, Any]:
        return {
            "legacy_dir": payload.legacy_dir,
            "legacy_user_dir": payload.legacy_user_dir,
            "legacy_resources_dir": payload.legacy_resources_dir,
            "user_db_path": payload.user_db_path,
            "translations_db_path": payload.translations_db_path,
            "link_mode": payload.link_mode,
            "include_resources": bool(payload.include_resources),
            "resources_mode": str(payload.resources_mode or ""),
            "path_mappings": list(payload.path_mappings or []),
            "media_search_roots": list(payload.media_search_roots or []),
        }

    def _start_migration_run(
        payload: MigrationPayload,
        admin: AuthPrincipal,
        ctx: AppContext,
        *,
        incremental: bool,
        skip_stages: list[str] | None = None,
        skip_resource_shards: list[str] | None = None,
        resume_job_id: str | None = None,
    ) -> dict[str, Any]:
        from server.db.migrate_v3 import apply_confirmed_path_mappings

        legacy_p, legacy_user_p, legacy_res_p, user_db_p, trans_db_p = _resolve_mig_paths(payload, ctx)
        mode = "incremental" if incremental else "full"
        eff_skip_stages = list(skip_stages or []) if not incremental else []
        eff_skip_shards = list(skip_resource_shards or [])

        def _exec() -> dict[str, Any]:
            applied_map = None
            if payload.path_mappings and "catalog" not in eff_skip_stages:
                applied_map = apply_confirmed_path_mappings(
                    ctx.db, ctx.path_mapper, payload.path_mappings, remap_existing=False
                )
                ctx.reload_path_mappings()
            res = ctx.migration.migrate(
                legacy_p,
                legacy_user_dir=legacy_user_p,
                legacy_resources_dir=legacy_res_p,
                user_db_path=user_db_p,
                translations_db_path=trans_db_p,
                incremental=incremental,
                link_mode=payload.link_mode,
                include_resources=payload.include_resources,
                resources_mode=payload.resources_mode,
                skip_stages=set(eff_skip_stages) if eff_skip_stages else None,
                skip_resource_shards=set(eff_skip_shards) if eff_skip_shards else None,
                user_id=admin.user_id,
            )
            if applied_map is not None:
                res["applied_path_mappings"] = applied_map
            return res

        if payload.async_mode:
            try:
                return ctx.migration.start_async_job(
                    mode,
                    _exec,
                    request_params=_serialize_mig_params(payload),
                    initial_completed_stages=eff_skip_stages,
                    initial_completed_shards=eff_skip_shards,
                    owner_id=admin.user_id,
                    resume_job_id=resume_job_id,
                )
            except ValueError as exc:
                raise HTTPException(409, detail=str(exc)) from exc
        return _exec()

    @router.post("/migration/resume")
    def migration_resume(
        payload: MigrationPayload | None = None,
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Resume an interrupted/paused migration, skipping already-completed stages & resource shards instantaneously."""
        cur = ctx.migration.get_progress()
        if cur.get("running"):
            return {"ok": True, "accepted": True, "already_running": True, "progress": cur}
        saved = cur.get("request_params") or {}
        if (not saved or not cur.get("job_id") or not cur.get("can_resume")
                or cur.get("status") not in ("interrupted", "cancelled", "failed")
                or cur.get("mode") not in ("full", "incremental")):
            raise HTTPException(409, detail="当前没有可继续的搬家任务，请刷新查看上次结果。")
        if cur.get("owner_id") is not None and cur["owner_id"] != admin.user_id:
            raise HTTPException(403, detail="请切回发起这次搬家的账号后再继续。")
        merged = dict(saved)
        if payload is not None:
            raw = payload.model_dump(exclude_unset=True)
            merged.update(raw)
        merged["async_mode"] = True
        eff = MigrationPayload(**merged)
        is_inc = cur.get("mode") == "incremental"

        # A shared catalog directory does not imply the same personal DB, attachments or mappings.
        same_source = _serialize_mig_params(MigrationPayload(**saved)) == _serialize_mig_params(eff)
        done_stages: list[str] = []
        done_shards: list[str] = []
        if same_source and not is_inc:
            seen_st: set[str] = set()
            for sk in cur.get("completed_stages") or []:
                if sk and sk not in seen_st:
                    seen_st.add(sk)
                    done_stages.append(sk)
            for st in cur.get("stages") or []:
                sk = st.get("key")
                if sk and st.get("status") in ("done", "skipped") and sk not in seen_st:
                    seen_st.add(sk)
                    done_stages.append(sk)
            done_shards = list(cur.get("completed_shards") or [])

        return _start_migration_run(
            eff,
            admin,
            ctx,
            incremental=is_inc,
            skip_stages=done_stages,
            skip_resource_shards=done_shards,
            resume_job_id=cur["job_id"],
        )

    @router.post("/migration/verify-media-path")
    def migration_verify_media_path(
        payload: VerifyMediaPathPayload,
        _admin: AuthPrincipal = Depends(require_admin),
    ) -> dict[str, Any]:
        """Verify a user-specified mounted media folder against real sample files from legacy amane.db."""
        from server.db.migrate_v3 import verify_candidate_media_dir

        return verify_candidate_media_dir(
            payload.legacy_root,
            payload.candidate_dir,
            payload.sample_rels,
        )

    @router.post("/migration/dry-run")
    def migration_dry_run(
        payload: MigrationPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        legacy_p, legacy_user_p, legacy_res_p, user_db_p, trans_db_p = _resolve_mig_paths(payload, ctx)
        extra_roots = [Path(r.strip()) for r in payload.media_search_roots if r and r.strip()]

        def _exec() -> dict[str, Any]:
            return ctx.migration.dry_run(
                legacy_p,
                legacy_user_dir=legacy_user_p,
                legacy_resources_dir=legacy_res_p,
                user_db_path=user_db_p,
                translations_db_path=trans_db_p,
                media_search_roots=extra_roots or None,
            )

        if payload.async_mode:
            return ctx.migration.start_async_job(
                "dry_run", _exec, request_params=_serialize_mig_params(payload)
            )
        return _exec()

    @router.post("/migration/run")
    def migration_run(
        payload: MigrationPayload,
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return _start_migration_run(payload, admin, ctx, incremental=False)

    @router.post("/migration/repair-posters")
    def migration_repair_posters(
        payload: MigrationPayload | None = None,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Fast 2-second repair of legacy poster_path / fanart_path / deduplicated extrafanart for already-migrated items."""
        from server.db.migrate_v3 import _discover_legacy_paths

        eff = payload or MigrationPayload()
        legacy_p, legacy_user_p, legacy_res_p, user_db_p, trans_db_p = _resolve_mig_paths(eff, ctx)
        paths = _discover_legacy_paths(
            legacy_p,
            user_db_p,
            trans_db_p,
            legacy_user_dir=legacy_user_p,
            legacy_resources_dir=legacy_res_p,
        )
        if not paths.get("amane_db"):
            raise HTTPException(status_code=400, detail="未找到旧版 amane.db，无法修正封面映射。")
        res = ctx.legacy_provider.repair_legacy_media_urls(
            paths["amane_db"],
            legacy_resources_dir=paths.get("resources_dir"),
        )
        ctx.search_stats_tier.invalidate_storage_cache()
        return res

    @router.post("/migration/incremental")
    def migration_incremental(
        payload: MigrationPayload,
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return _start_migration_run(payload, admin, ctx, incremental=True)

    # --- Backup, Portable Restore & Housekeeping (Admin) ---

    @router.get("/backup/list")
    def backup_list(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"items": ctx.backup.list_backups()}

    @router.post("/backup/hot")
    def backup_hot(
        note: str = "",
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.backup.create_hot_backup(kind="manual", note=note)
        except BackupSpaceError as exc:
            raise HTTPException(status_code=507, detail=str(exc)) from exc

    @router.get("/backup/export")
    def backup_export(
        principal: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.backup.export_portable(user_id=principal.user_id, allowed_library_keys=resolve_allowed_library_keys(ctx, principal))

    @router.post("/backup/import")
    def backup_import(
        payload: BackupImportPayload,
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        portable_doc = payload.model_dump(exclude_unset=True, exclude={"mode", "dry_run", "tables", "kinds"})
        kinds_set = set(payload.tables if payload.tables is not None else payload.kinds)
        return ctx.backup.import_portable(
            portable_doc,
            mode=payload.mode,
            dry_run=payload.dry_run,
            kinds=kinds_set,
            user_id=admin.user_id,
        )

    @router.get("/backup/rollback-info")
    def backup_rollback_info(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.backup.latest_rollback_info(user_id=_admin.user_id)

    @router.post("/backup/rollback")
    def backup_rollback(
        admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.backup.rollback_last_import(user_id=admin.user_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/housekeeping/run")
    def housekeeping_run(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.housekeeping.run_all()

    return router
