"""Streamable HTTP FastAPI router for AVera Native MCP Server (`POST /mcp`)."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from server.api.v1.router import get_ctx, require_user, resolve_allowed_library_keys
from server.mcp.capabilities import catalog
from server.context import AppContext


def grant(principal):
    if not principal:
        return ""
    if principal.auth_mode == "scoped_token":
        sc = principal.scope.casefold()
        if sc in ("mcp:read", "read"):
            return "read"
        if sc in ("mcp:curate", "curate"):
            return "curate"
        if sc not in ("mcp:admin", "admin", "api"):
            return ""
    return "admin" if principal.is_admin else "read"


def build_mcp_router() -> APIRouter:
    router = APIRouter(tags=["mcp"])

    @router.get("/api/v1/mcp/capabilities")
    def mcp_capabilities(response: Response, principal=Depends(require_user)):
        response.headers["Cache-Control"] = "private, no-store"
        return catalog(grant(principal))

    def owner_view(response: Response, principal=Depends(require_user), ctx=Depends(get_ctx)):
        from server.mcp.views import Views
        if principal.auth_mode not in ("cookie", "bearer") or not principal.session_id:
            raise HTTPException(403, "请本人登录后核对。")
        response.headers["Cache-Control"] = "private, no-store"
        return Views(ctx, principal.user_id, resolve_allowed_library_keys(ctx, principal), grant(principal))

    @router.get("/api/v1/mcp/history")
    def assistant_history(view=Depends(owner_view)):
        from server.mcp.history import recent
        return recent(view)

    @router.post("/api/v1/mcp/history/{change_id}/undo")
    def undo_assistant_change(change_id: int, view=Depends(owner_view)):
        from server.mcp.history import undo
        if not 0 < change_id <= 2**53 - 1 or not undo(view, change_id):
            raise HTTPException(409, "原记录已变化或无法访问，保留现有选择。")
        return {"ok": True}

    @router.post("/mcp")
    async def mcp_endpoint(request: Request, response: Response, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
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

        response.headers["Cache-Control"] = "private, no-store"
        scope = grant(principal)
        if principal and principal.auth_mode == "scoped_token" and not scope:
            raise HTTPException(403, "请使用专门的助手授权。")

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
        from server.mcp.server import review_connection
        # Preview receipts belong to a single connection. Keep only its fingerprint.
        credential = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else principal.session_id
        marker = review_connection.set(hashlib.sha256(credential.encode()).digest())
        try:
            return await asyncio.to_thread(
                ctx.mcp.handle_jsonrpc, payload, scope=scope, user_id=uid, allowed_library_keys=allowed_libs,
            )
        finally:
            review_connection.reset(marker)

    @router.get("/mcp/info")
    def mcp_info(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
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
