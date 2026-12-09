"""AVera unified FastAPI + Uvicorn ASGI entrypoint."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from server.api.v1.m2_router import build_m2_router
from server.api.v1.router import build_v1_router
from server.compat.router import build_compat_router
from server.config import REPO_ROOT, VERSION, AveraSettings
from server.context import AppContext


def create_app(settings: AveraSettings | None = None) -> FastAPI:
    cfg = settings or AveraSettings.from_env()
    ctx = AppContext(cfg)

    app = FastAPI(
        title="AVera Server API",
        version=VERSION,
        description="AVera unified private media management & AI curation brain (MIT).",
    )
    app.state.ctx = ctx

    app.include_router(build_v1_router())
    app.include_router(build_m2_router())
    app.include_router(build_compat_router())

    tokens_css = REPO_ROOT / "packages" / "design-tokens" / "generated" / "tokens.css"
    logo_png = REPO_ROOT / "packages" / "design-tokens" / "assets" / "avera-icon-1024.png"

    @app.get("/tokens.css", include_in_schema=False)
    def serve_tokens_css() -> FileResponse:
        return FileResponse(tokens_css, media_type="text/css")

    @app.get("/logo.png", include_in_schema=False)
    def serve_logo_png() -> FileResponse:
        return FileResponse(logo_png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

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

