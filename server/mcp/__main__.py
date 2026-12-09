"""Lightweight stdio CLI entrypoint (`python -m server.mcp`) for Claude Desktop / Cursor / Antigravity."""

from __future__ import annotations

import json
import os
import sys

from server.config import AveraSettings
from server.context import AppContext


def main() -> None:
    scope = os.environ.get("AVERA_MCP_SCOPE", "read").strip().lower()
    if scope not in ("read", "curate", "admin"):
        scope = "read"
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
            resp = ctx.mcp.handle_jsonrpc(req, scope=scope)
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
