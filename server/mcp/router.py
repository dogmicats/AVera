"""Streamable HTTP FastAPI router for AVera Native MCP Server (`POST /mcp`)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from server.api.v1.router import get_ctx, resolve_allowed_library_keys
from server.context import AppContext


def build_mcp_router() -> APIRouter:
    router = APIRouter(tags=["mcp"])

    @router.post("/mcp")
    async def mcp_endpoint(request: Request, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        # Authenticate via Authorization: Bearer <scoped_token_or_session_token> or session cookie
        auth_hdr = request.headers.get("authorization") or ""
        scope = ""
        principal = None
        if auth_hdr.lower().startswith("bearer "):
            principal = ctx.auth.resolve_bearer(auth_hdr[7:].strip())
        else:
            cookie_tok = request.cookies.get("avera_session") or ""
            if cookie_tok:
                principal = ctx.auth.resolve_cookie_session(cookie_tok)
                if principal:
                    ctx.auth.verify_csrf_and_origin(request, principal.csrf_token)

        if principal:
            if principal.auth_mode == "scoped_token":
                sc = (principal.scope or "").strip()
                if sc == "userscript":
                    raise HTTPException(
                        status_code=403,
                        detail="油猴伴侣令牌仅限采集订阅池，不能调用 MCP 管理接口；请签发专用 MCP 令牌（read / curate / admin）。",
                    )
                if sc in ("mcp:read", "read"):
                    scope = "read"
                elif sc in ("mcp:curate", "curate"):
                    scope = "curate"
                elif sc in ("mcp:admin", "admin", "api"):
                    # A previously issued token cannot retain admin access after demotion.
                    scope = "admin" if principal.is_admin else "read"
            else:
                scope = "admin" if principal.role == "admin" else "read"

        if not scope:
            raise HTTPException(
                status_code=401,
                detail="MCP 认证失败：请提供有效的 AVera 作用域令牌（read / curate / admin）。",
            )
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="MCP 请求体必须为 JSON-RPC 2.0 对象")
        allowed_libs = resolve_allowed_library_keys(ctx, principal) if principal else None
        uid = int(principal.user_id)
        return await asyncio.to_thread(
            ctx.mcp.handle_jsonrpc,
            payload,
            scope=scope,
            user_id=uid,
            allowed_library_keys=allowed_libs,
        )

    @router.get("/mcp/info")
    def mcp_info(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        from server.mcp.server import is_mcp_plugin_write_enabled

        return {
            "ok": True,
            "endpoint": "/mcp",
            "protocol": "MCP JSON-RPC 2.0 (Streamable HTTP + stdio `python -m server.mcp`)",
            "scopes": ["read", "curate", "admin"],
            "tools_count": len(ctx.mcp.allowed_tools("admin")),
            "plugin_write_enabled": is_mcp_plugin_write_enabled(ctx),
            "plugin_write_env_locked": bool(ctx.settings.mcp_allow_plugin_write),
        }

    return router
