"""AVera unified FastAPI + Uvicorn ASGI entrypoint."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from server.api.v1.m2_router import build_m2_router
from server.api.v1.m3_router import build_m3_router
from server.api.v1.m35_router import build_m35_router
from server.api.v1.router import build_v1_router
from server.compat.router import build_compat_router
from server.config import REPO_ROOT, VERSION, AveraSettings
from server.context import AppContext
from server.mcp.router import build_mcp_router


def create_app(settings: AveraSettings | None = None) -> FastAPI:
    cfg = settings or AveraSettings.from_env()
    ctx = AppContext(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_evt = asyncio.Event()
        interval = max(0.1, float(cfg.watchdog_interval_sec or 60.0))

        async def _watchdog_loop() -> None:
            tick = 0
            while not stop_evt.is_set():
                try:
                    await asyncio.to_thread(ctx.caretaker.evaluate_sla_watchdog)
                    # Run scheduled Caretaker jobs + daily auto hot backup & housekeeping on real daemon intervals
                    if interval >= 1.0:
                        await asyncio.to_thread(ctx.caretaker.run_due_scheduled_jobs)
                        if tick % 10 == 0:
                            await asyncio.to_thread(ctx.run_periodic_maintenance)
                except Exception:
                    pass
                tick += 1
                try:
                    await asyncio.wait_for(stop_evt.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    continue

        task = asyncio.create_task(_watchdog_loop(), name="avera-sla-watchdog")
        try:
            yield
        finally:
            stop_evt.set()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="AVera Server API",
        version=VERSION,
        description="AVera unified private media management & AI curation brain (MIT).",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    app.include_router(build_v1_router())
    app.include_router(build_m2_router())
    app.include_router(build_m3_router())
    app.include_router(build_m35_router())
    app.include_router(build_mcp_router())
    app.include_router(build_compat_router())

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

    web_dir = REPO_ROOT / "apps" / "web"
    if (web_dir / "index.html").is_file():
        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(web_dir / "index.html", media_type="text/html")

        app.mount("/web", StaticFiles(directory=str(web_dir)), name="web-assets")
    else:
        @app.get("/", include_in_schema=False)
        def fallback_root() -> HTMLResponse:
            return HTMLResponse("<h1>AVera Server</h1><p>API running at ./api/v1/health</p>")

    return app

