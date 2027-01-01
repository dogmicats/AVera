"""AVera unified FastAPI + Uvicorn ASGI entrypoint."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import os
import threading
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from server.api.v1.creators_router import build_creators_router
from server.api.v1.downloads import build_downloads_router
from server.api.v1.subtitle_review import build_subtitle_review_router
from server.api.v1.server_update import build_server_update_router
from server.api.v1.client_update import build_client_update_router
from server.api.v1.groups_router import build_groups_router
from server.api.v1.local_copies import build_local_copies_router
from server.api.v1.personal_memory import build_personal_memory_router
from server.api.v1.personal_updates import build_personal_updates_router
from server.api.v1.gallery import build_gallery_router
from server.api.v1.m2_router import build_m2_router
from server.api.v1.m3_router import build_m3_router
from server.api.v1.m35_router import build_m35_router
from server.api.v1.router import build_v1_router
from server.api.v1.short_dramas import build_short_drama_router
from server.api.v1.source_review import build_source_review_router
from server.api.v1.candidates import build_candidate_router
from server.api.v1.site_rules import build_site_router
from server.compat.router import build_compat_router
from server.config import REPO_ROOT, VERSION, AveraSettings
from server.context import AppContext
from server.domains.discovery import ConcurrentMemoryEdit
from server.mcp.router import build_mcp_router


_GZIP_SKIP_MARKERS = (
    "/stream", "/video", "/events", "/sse", "/mcp", "/img",
    "/still/", "/frame/", "/clip/", "/thumb/", "/images/", "/portrait",
    "/live-cover", "/live-portrait", "/sprite", "/preview/",
)


class _SafeGZipMiddleware:
    """Compress JS/CSS/HTML/JSON while bypassing media binaries, Range playback, and SSE streams."""

    def __init__(self, app: ASGIApp, minimum_size: int = 500) -> None:
        self.raw_app = app
        self.gzip_app = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.raw_app(scope, receive, send)
            return
        path = str(scope.get("path") or "").lower()
        if any(m in path for m in _GZIP_SKIP_MARKERS) or path.endswith(
            (".mp4", ".mkv", ".webm", ".ts", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".ico", ".zip")
        ):
            await self.raw_app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in (scope.get("headers") or ())}
        if b"range" in headers or b"text/event-stream" in headers.get(b"accept", b"").lower():
            await self.raw_app(scope, receive, send)
            return
        await self.gzip_app(scope, receive, send)


class _CachedStaticFiles(StaticFiles):
    """Add long-lived Cache-Control to hashed/versioned frontend build assets."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304) and "cache-control" not in response.headers:
            qs = bytes(scope.get("query_string") or b"").decode("latin1", errors="ignore")
            is_hashed = ("v=" in qs) or path.startswith("chunk-")
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if is_hashed else "no-cache"
            )
        return response


@lru_cache(maxsize=8)
def _asset_version(path: Path, mtime_ns: int, size: int) -> str:
    # File stat is only a local memoization key. Identical builds share a cache URL.
    return hashlib.sha256(path.read_bytes()).hexdigest()[:20]


def _web_entry(dist: Path) -> str:
    """Keep the relative mount point and the old asset paths, even behind a caching proxy."""
    html = (dist / "index.html").read_text(encoding="utf-8")
    for name in ("avera-app.js", "avera-app.css"):
        path = dist / "assets" / name
        target = f'"./assets/{name}"'
        if target not in html:
            continue
        try:
            meta = path.stat()
            version = _asset_version(path, meta.st_mtime_ns, meta.st_size)
        except FileNotFoundError:
            continue  # A development build may still be copying its assets.
        html = html.replace(target, f'"./assets/{name}?v={version}"')
    return html


def _prewarm_gallery(ctx: AppContext) -> None:
    # A fresh installation has no account yet. Keep the owner's actual scope
    # if their access or role has changed since the last startup.
    owner = ctx.auth.principal_for_user(1, auth_mode="cookie")
    if owner is not None:
        from server.ai.gallery import library
        library.prewarm(ctx, owner)


def _desktop_radar_catchup(ctx, state: dict, now: float) -> None:
    """Dispatch at most one previously due account per minute after startup."""
    window = state["window"]
    if window is None or now < state["next"] or ctx.ingest_pipeline.playback_active():
        return
    if state["users"] is None:
        state["users"] = ctx.search_curate.due_radar_users(window, existing_before=window)
    if not state["users"]:
        state["window"] = None
        return
    uid = state["users"].pop(0)
    state["next"] = now + 60
    try:
        ctx.search_curate.start_radar_sync_bg(user_id=uid, pool_service=ctx.pool,
                                              due_at=window, existing_before=window)
    except Exception:
        # A dispatch is tried once here; normal night scheduling owns retries.
        logging.getLogger("avera.watchdog").exception("Missed radar dispatch failed")


def create_app(settings: AveraSettings | None = None) -> FastAPI:
    if settings is not None and settings.db_dir.name == "db":
        from server.upgrade_enrollment import check_legacy_start
        check_legacy_start(settings.db_dir.absolute().parent)
    cfg = settings or AveraSettings.from_env()
    ctx = AppContext(cfg)
    from server.ai.gallery.maintenance import Maintenance
    ctx.gallery_maintenance = Maintenance(ctx)
    ctx.caretaker.watchdog_interval_sec = max(0.1, float(cfg.watchdog_interval_sec or 60.0))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from server.media import isolated_run
        await asyncio.to_thread(isolated_run.start)
        try:
            async with _services():
                yield
        finally:
            await asyncio.to_thread(isolated_run.stop)

    @asynccontextmanager
    async def _services():
        stop_evt = asyncio.Event()
        finish_jobs = threading.Event()
        interval = ctx.caretaker.watchdog_interval_sec

        idle_task = None

        async def _run_idle() -> None:
            try:
                await asyncio.to_thread(ctx.caretaker.run_idle_ai_backfill_tick, stop_event=finish_jobs)
            except Exception:
                logging.getLogger("avera.watchdog").exception("Idle AI tick failed")

        async def _watchdog_loop() -> None:
            nonlocal idle_task
            tick = 0
            desktop_boot = os.getenv("AVERA_DEPLOYMENT") == "windows"
            started_at = asyncio.get_running_loop().time()
            desktop_maintenance_attempted = False
            boot_local = dt.datetime.now().astimezone()
            missed_window = boot_local.replace(hour=7, minute=0, second=0, microsecond=0) if desktop_boot and boot_local.hour >= 7 else None
            catchup = {"window": missed_window, "users": None, "next": started_at + 60}
            while not stop_evt.is_set():
                try:
                    await asyncio.to_thread(ctx.caretaker.evaluate_sla_watchdog)
                    # Run scheduled Caretaker jobs + local incremental discovery + daily auto hot backup on real daemon intervals
                    if interval >= 1.0 and not stop_evt.is_set():
                        if (idle_task is None or idle_task.done()) and ctx.caretaker.idle_ai_due():
                            idle_task = asyncio.create_task(_run_idle(), name="avera-idle-ai")
                        if tick > 0:
                            await asyncio.to_thread(ctx.ingest_pipeline.run_incremental_local_scans, stop_event=finish_jobs)
                        if stop_evt.is_set():
                            break
                        elapsed = asyncio.get_running_loop().time() - started_at
                        await asyncio.to_thread(ctx.caretaker.run_due_scheduled_jobs, stop_event=finish_jobs,
                                                skip_radar=desktop_boot and elapsed < 60)
                        if not stop_evt.is_set():
                            await asyncio.to_thread(_desktop_radar_catchup, ctx, catchup, asyncio.get_running_loop().time())
                        desktop_ready = (desktop_boot and not desktop_maintenance_attempted
                                         and asyncio.get_running_loop().time() - started_at >= 60
                                         and not ctx.ingest_pipeline.playback_active())
                        regular_due = tick % 10 == 0 and (not desktop_boot or desktop_maintenance_attempted)
                        if (desktop_ready or regular_due) and not stop_evt.is_set():
                            if desktop_boot:
                                desktop_maintenance_attempted = True
                            await asyncio.to_thread(ctx.run_periodic_maintenance)
                        if tick > 0 and not stop_evt.is_set() and getattr(ctx.vision, "_pending_frames", None):
                            from server.ai.gallery import frames
                            await asyncio.to_thread(frames.flush, ctx, finish_jobs)
                except Exception:
                    logging.getLogger("avera.watchdog").exception("Watchdog/scheduler tick failed")
                # External short-drama board auto-polling is retired by default (Route C:
                # keep local short-drama library + on-demand episode sniff/download only).
                if interval >= 1.0 and not stop_evt.is_set():
                    try:
                        await asyncio.to_thread(ctx.site_rules.tick)
                        await asyncio.to_thread(ctx.scraper.r18.tick)
                    except Exception as exc:
                        logging.getLogger("avera.watchdog").warning("Site update check failed (%s)", type(exc).__name__)
                tick += 1
                try:
                    await asyncio.wait_for(stop_evt.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    continue

        if not os.getenv("PYTEST_CURRENT_TEST"):
            def _heal_inventory():
                try:
                    from server.ingest.inventory import heal_false_offline_sources
                    heal_false_offline_sources(ctx)
                except Exception:
                    logging.getLogger("avera.startup").exception("Offline source healing failed")

            def _prewarm():
                if finish_jobs.wait(2):
                    return
                try:
                    from server.ai.gallery.tagger import upgrade_outdated_policy
                    upgrade_outdated_policy(ctx)
                except Exception:
                    logging.getLogger("avera.startup").exception("Gallery policy upgrade failed")
                if finish_jobs.is_set():
                    return
                try:
                    _prewarm_gallery(ctx)
                except Exception:
                    logging.getLogger("avera.startup").exception("Gallery prewarm failed")
            # Inventory checks include network mounts. Gallery reads use their
            # own versioned membership and must never wait for all mount stats.
            threading.Thread(target=_heal_inventory, name="avera-inventory-heal", daemon=True).start()
            threading.Thread(target=_prewarm, name="avera-prewarm", daemon=True).start()
        ctx.subtitles.resume_auto_tasks()
        ctx.creator_enrichment.resume_sweeps()
        ctx.local_copies.start()
        ctx.gallery_maintenance.start()
        ctx.pool.interrupt_deliveries()
        ctx.downloads.start()
        ctx.ingest_pipeline.start_worker()
        home = ctx.lan_discovery.home
        if home:
            await home.start()
        else:
            ctx.lan_discovery.start()
        ctx.discovery.warmup.resume(allow_automatic=interval >= 1.0 and ctx.discovery.background_allowed())
        if interval >= 1.0:
            ctx.discovery.start_gallery_prewarm()
            ctx.cloud_cover_drip.start()
        task = asyncio.create_task(_watchdog_loop(), name="avera-sla-watchdog")
        try:
            yield
        finally:
            stop_evt.set()
            if home:
                await home.stop()
            # Cancelling to_thread alone still leaves the executor running a full batch.
            finish_jobs.set()
            if idle_task is not None:
                await idle_task
            await asyncio.to_thread(ctx.gallery_maintenance.close)
            await asyncio.to_thread(ctx.subtitles.review.close)
            await asyncio.to_thread(ctx.subtitles.stop_auto_tasks)
            await asyncio.to_thread(ctx.drama_tracker.close)
            await asyncio.to_thread(ctx.pool.reviews.close)
            await asyncio.to_thread(ctx.scraper.r18.close)
            await asyncio.to_thread(ctx.downloads.close)
            await asyncio.to_thread(ctx.local_copies.close)
            ctx.discovery.stop_gallery_prewarm()
            await asyncio.to_thread(ctx.cloud_cover_drip.stop)
            await asyncio.to_thread(ctx.discovery.warmup.close)
            await asyncio.to_thread(ctx.creator_visuals.close)
            await asyncio.to_thread(ctx.creator_enrichment.stop_background_sweep)
            ctx.lan_discovery.stop()
            await asyncio.to_thread(ctx.previews.close)
            ctx.ingest_pipeline.stop_worker()
            await asyncio.to_thread(ctx.vision.close)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="AVera Server API",
        version=VERSION,
        description="AVera unified private media management & AI curation brain (PolyForm Noncommercial 1.0.0).",
        lifespan=lifespan,
    )
    app.state.ctx = ctx
    if os.name == "nt" and os.getenv("AVERA_DEPLOYMENT") == "windows":
        from server.network.windows_home import HomeSharing
        # Offline rehearsals and Shift-launch copies never acquire a LAN socket.
        if cfg.host == "127.0.0.1" and not cfg.sandbox_mode:
            ctx.lan_discovery.home = HomeSharing(app)

    @app.exception_handler(ConcurrentMemoryEdit)
    async def memory_conflict(_request: Request, exc: ConcurrentMemoryEdit) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409, headers={"Cache-Control": "private, no-store"})

    from server.load_metrics import LoadMetrics
    app.add_middleware(_SafeGZipMiddleware, minimum_size=500)
    app.add_middleware(LoadMetrics)
    # P0-1: Controlled CORS middleware for Tauri 2 WebView & dev frontends (never '*' with credentials)
    cors_origins = [o for o in (cfg.cors_allowed_origins or []) if o and o != "*"]
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            allow_headers=["Authorization", "X-AVera-CSRF", "Content-Type", "Range"],
            expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "ETag"],
        )

    app.include_router(build_v1_router())
    app.include_router(build_downloads_router())
    app.include_router(build_server_update_router())
    app.include_router(build_client_update_router())
    app.include_router(build_subtitle_review_router())
    app.include_router(build_local_copies_router())
    app.include_router(build_personal_updates_router())
    app.include_router(build_gallery_router())
    app.include_router(build_personal_memory_router())
    app.include_router(build_short_drama_router())
    app.include_router(build_source_review_router())
    app.include_router(build_candidate_router())
    app.include_router(build_site_router())
    app.include_router(build_groups_router())
    app.include_router(build_creators_router())
    app.include_router(build_m2_router())
    app.include_router(build_m3_router())
    app.include_router(build_m35_router())
    app.include_router(build_mcp_router())
    app.include_router(build_compat_router())

    # P0-3: Legacy /img compat proxy (accepts ?b= or ?url=; HMAC ?exp=&sig=, ?ct= cast token, or normal auth)
    @app.get("/img", include_in_schema=False)
    def serve_img_compat(
        request: Request,
        url: str = Query(default=""),
        b: str = Query(default=""),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ct: str = Query(default=""),
    ) -> Response:
        from server.media.image_proxy import (
            b64url_decode,
            fetch_remote_image_cached,
            is_allowed_local_image,
            media_type_for_path,
        )

        target = ""
        if b:
            try:
                target = b64url_decode(b).strip()
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid base64 image reference")
            res_path = f"/img?b={b}"
        else:
            target = (url or "").strip()
            res_path = f"/img?url={target}"
        if not target:
            raise HTTPException(status_code=400, detail="Missing url or b parameter")

        from server.rbac import resolve_allowed_library_keys, resolve_cast_principal

        principal = None
        if exp > 0 and sig and ctx.signer.verify(res_path, exp, sig):
            principal = None
        elif ct:
            principal = resolve_cast_principal(ctx, ct)
            if principal is None:
                raise HTTPException(status_code=403, detail="Cast token invalid or revoked")
        else:
            principal = ctx.auth.authenticate_request(request, enforce_csrf=False)

        allowed_libs = resolve_allowed_library_keys(ctx, principal) if principal is not None else None

        if target.startswith(("http://", "https://")):
            try:
                res = fetch_remote_image_cached(target, ctx, allowed_library_keys=allowed_libs)
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
            if not res:
                raise HTTPException(status_code=404, detail="Remote image unavailable")
            p, mtype = res
        else:
            p = ctx.resolve_local_media_path(target)
            if not is_allowed_local_image(p, ctx, allowed_library_keys=allowed_libs):
                raise HTTPException(status_code=403, detail="Image path outside allowed roots or unsupported type")
            if not p.is_file():
                raise HTTPException(status_code=404, detail="Image not found")
            mtype = media_type_for_path(p)
        st = p.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})
        return FileResponse(
            path=p,
            media_type=mtype,
            headers={"ETag": etag, "Cache-Control": "private, max-age=86400"},
        )

    tokens_css = REPO_ROOT / "packages" / "design-tokens" / "generated" / "tokens.css"
    logo_png = REPO_ROOT / "packages" / "design-tokens" / "assets" / "avera-icon-1024.png"
    userscript_js = REPO_ROOT / "apps" / "userscript" / "avera-companion.user.js"

    @app.get("/tokens.css", include_in_schema=False)
    def serve_tokens_css() -> FileResponse:
        return FileResponse(tokens_css, media_type="text/css")

    @app.get("/logo.png", include_in_schema=False)
    def serve_logo_png() -> FileResponse:
        return FileResponse(logo_png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/userscript/avera-companion.user.js", include_in_schema=False)
    def serve_userscript() -> FileResponse:
        return FileResponse(
            userscript_js,
            media_type="application/javascript; charset=utf-8",
            headers={"Content-Disposition": 'inline; filename="avera-companion.user.js"'},
        )

    legacy_dir = REPO_ROOT / "apps" / "legacy-dev"
    if (legacy_dir / "index.html").is_file():
        @app.get("/legacy-dev", include_in_schema=False)
        def serve_legacy_dev_index() -> FileResponse:
            return FileResponse(
                legacy_dir / "index.html",
                media_type="text/html",
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/legacy-dev/", include_in_schema=False)
        def redirect_legacy_dev_slash() -> RedirectResponse:
            return RedirectResponse(url="../legacy-dev", status_code=307)

        app.mount("/legacy-dev", StaticFiles(directory=str(legacy_dir)), name="legacy-dev-assets")

    web_dir = REPO_ROOT / "apps" / "web"
    web_dist_dir = web_dir / "dist"
    if (web_dist_dir / "index.html").is_file():
        @app.get("/", include_in_schema=False)
        def serve_index() -> HTMLResponse:
            return HTMLResponse(
                _web_entry(web_dist_dir),
                headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
            )

        if (web_dist_dir / "app-icon.png").is_file():
            @app.get("/app-icon.png", include_in_schema=False)
            def serve_web_app_icon() -> FileResponse:
                return FileResponse(
                    web_dist_dir / "app-icon.png",
                    media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"},
                )

        if (web_dist_dir / "assets").is_dir():
            app.mount("/assets", _CachedStaticFiles(directory=str(web_dist_dir / "assets")), name="web-dist-assets")
        app.mount("/web", StaticFiles(directory=str(web_dir)), name="web-assets")
    elif (web_dir / "index.html").is_file():
        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(
                web_dir / "index.html",
                media_type="text/html",
                headers={"Cache-Control": "no-cache"},
            )

        app.mount("/web", StaticFiles(directory=str(web_dir)), name="web-assets")
    else:
        @app.get("/", include_in_schema=False)
        def fallback_root() -> HTMLResponse:
            return HTMLResponse("<h1>AVera Server</h1><p>API running at ./api/v1/health</p>")

    return app
