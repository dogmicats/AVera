"""Lightweight stdio CLI entrypoint (`python -m server.mcp`) for Claude Desktop / Cursor / Antigravity."""

from __future__ import annotations

import json
import os
import sys

from server.config import AveraSettings
from server.context import AppContext
from server.mcp.router import grant
from server.mcp.server import SCOPE_RANK
from server.rbac import resolve_allowed_library_keys


def main() -> None:
    scope = os.environ.get("AVERA_MCP_SCOPE", "read").strip().lower()
    if scope not in ("read", "curate", "admin"):
        scope = "read"
    # Never fall back to the first account. Revalidate each request so a
    # revoked grant or a change of library immediately takes effect.
    token = os.environ.pop("AVERA_MCP_TOKEN", "").strip()
    ctx = AppContext(AveraSettings.from_env())
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
        else:
            principal = ctx.auth.resolve_bearer(token) if token else None
            granted = grant(principal)
            if not isinstance(req, dict):
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
            elif not principal or not granted:
                resp = {"jsonrpc": "2.0", "id": req.get("id"), "error": {
                    "code": -32003, "message": "请在客户端私密环境中设置专用 AVERA_MCP_TOKEN。"}}
            else:
                active = min(scope, granted, key=SCOPE_RANK.get)
                resp = ctx.mcp.handle_jsonrpc(req, scope=active, user_id=principal.user_id,
                                              allowed_library_keys=resolve_allowed_library_keys(ctx, principal))
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
