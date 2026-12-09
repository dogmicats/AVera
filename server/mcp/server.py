"""AVera Native MCP Server (JSON-RPC 2.0, 3-Tier Scoped RBAC, Mandatory Two-Phase Dry-Run).

Exposes all 13 design-doc tools over both Streamable HTTP (`POST /mcp`) and stdio (`python -m server.mcp`).
"""

from __future__ import annotations

import json
from typing import Any

from server.config import VERSION
from server.db.canonical import normalize_number
from server.providers.base import compute_marks

SCOPE_RANK = {"read": 1, "curate": 2, "admin": 3}

MCP_TOOLS: list[dict[str, Any]] = [
    # --- Read Scope ---
    {
        "name": "search_smart",
        "scope": "read",
        "description": "3D Hybrid Smart Search across metadata, plot chapters, and visual mood/channels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural language query, e.g. '2023年后 暖光 职场 未看过'"},
                "limit": {"type": "integer", "default": 15},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_item_detail",
        "scope": "read",
        "description": "Fetch full archive detail for a movie by canonical_key including versions, chapters, palette, and completeness.",
        "inputSchema": {
            "type": "object",
            "properties": {"canonical_key": {"type": "string"}},
            "required": ["canonical_key"],
        },
    },
    {
        "name": "get_actor_profile",
        "scope": "read",
        "description": "Get Living Actor Universe profile: unified aliases, career span, co-stars, wardrobe, and works.",
        "inputSchema": {
            "type": "object",
            "properties": {"actor_name": {"type": "string"}},
            "required": ["actor_name"],
        },
    },
    {
        "name": "get_taste_profile",
        "scope": "read",
        "description": "Read local dual-axis (Plot × Visual) taste profile and daily recommendations.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "inspect_scrape_diagnostics",
        "scope": "read",
        "description": "Inspect sanitized scrape triage inbox items or source health diagnostics (zero secret leakage).",
        "inputSchema": {
            "type": "object",
            "properties": {"triage_id": {"type": "integer", "description": "Optional specific triage item id"}},
        },
    },
    {
        "name": "test_scraper_rules",
        "scope": "read",
        "description": "Zero-network Dry-Run preview of how current rules normalize a cached canonical_key.",
        "inputSchema": {
            "type": "object",
            "properties": {"canonical_key": {"type": "string"}},
            "required": ["canonical_key"],
        },
    },
    {
        "name": "get_caretaker_digest",
        "scope": "read",
        "description": "Fetch Library Caretaker digest headline, all job SLA states, recent runs, and open incidents.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_sanitized_incident",
        "scope": "read",
        "description": "Retrieve a secret-stripped Caretaker incident diagnostic bundle for AI troubleshooting.",
        "inputSchema": {
            "type": "object",
            "properties": {"incident_id": {"type": "integer"}},
            "required": ["incident_id"],
        },
    },
    # --- Curate Scope ---
    {
        "name": "manage_collections",
        "scope": "curate",
        "description": "List or create Dynamic Smart Collections or Moment Playlists.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_smart", "create_smart", "list_moments"]},
                "name": {"type": "string"},
                "rules": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "manage_wanted",
        "scope": "curate",
        "description": "List, add to, or decide on Subscription Pool wanted/upgrade items.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "tombstone"]},
                "number": {"type": "string"},
                "title": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "fix_item_match",
        "scope": "curate",
        "description": "Fix a triage inbox item with a corrected number and optional affix self-learning.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "triage_id": {"type": "integer"},
                "manual_number": {"type": "string"},
                "learn_affix": {"type": "boolean", "default": True},
            },
            "required": ["triage_id", "manual_number"],
        },
    },
    {
        "name": "trigger_caretaker_job",
        "scope": "curate",
        "description": "Trigger an immediate run of one of the 7 built-in Caretaker jobs.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    # --- Admin Scope (Mandatory Two-Phase Dry-Run) ---
    {
        "name": "update_scraper_config",
        "scope": "admin",
        "description": "Add learned affix rule or hot-reload scraper rule pack. Enforces dry_run=true preview unless confirm=true is explicitly passed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add_affix", "reset_source"]},
                "value": {"type": "string"},
                "dry_run": {"type": "boolean", "default": True},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["action", "value"],
        },
    },
]

_TOOL_BY_NAME = {t["name"]: t for t in MCP_TOOLS}


class AveraMCPServer:
    """Stateless JSON-RPC 2.0 dispatcher bound to an AVera AppContext."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def allowed_tools(self, scope: str) -> list[dict[str, Any]]:
        rank = SCOPE_RANK.get(scope, 1)
        return [
            {
                "name": t["name"],
                "description": f"[{t['scope']}] {t['description']}",
                "inputSchema": t["inputSchema"],
            }
            for t in MCP_TOOLS
            if SCOPE_RANK[t["scope"]] <= rank
        ]

    def call_tool(self, name: str, arguments: dict[str, Any], *, scope: str = "read") -> dict[str, Any]:
        spec = _TOOL_BY_NAME.get(name)
        if not spec:
            raise ValueError(f"Unknown MCP tool: {name}")
        if SCOPE_RANK.get(scope, 0) < SCOPE_RANK[spec["scope"]]:
            raise PermissionError(
                f"当前 MCP 令牌权限为 '{scope}'，调用 {name} 需要 '{spec['scope']}' 权限。"
            )
        args = arguments or {}

        if name == "search_smart":
            return self.ctx.search_curate.search_3d(str(args.get("query") or ""), limit=int(args.get("limit") or 15))

        if name == "get_item_detail":
            ck = str(args.get("canonical_key") or "").strip()
            with self.ctx.db.catalog_db() as cconn:
                row = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()
                if not row:
                    norm_ck = normalize_number(ck)
                    if norm_ck and norm_ck != ck:
                        row = cconn.execute("SELECT * FROM catalog_items WHERE canonical_key = ?", (norm_ck,)).fetchone()
                if not row:
                    return {"ok": False, "detail": f"未找到影片 {ck}"}
                srcs = [
                    dict(s)
                    for s in cconn.execute(
                        "SELECT id, provider, library_key, file_path, is_online, is_strm, disc_part, "
                        "file_size, duration_sec, version_tags_json, has_external_sub "
                        "FROM catalog_sources WHERE item_id = ? ORDER BY id ASC",
                        (row["id"],),
                    ).fetchall()
                ]
                comp_row = cconn.execute(
                    "SELECT * FROM item_completeness WHERE item_id = ?",
                    (row["id"],),
                ).fetchone()
            real_ck = str(row["canonical_key"])
            d = dict(row)
            d["actors"] = json.loads(d.pop("actors_json", "[]") or "[]")
            d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
            raw_vtags: set[str] = set()
            for s in srcs:
                vt = json.loads(s.pop("version_tags_json", "[]") or "[]")
                s["version_tags"] = vt
                s["marks"] = compute_marks(vt, has_external_sub=bool(s.get("has_external_sub")))
                raw_vtags.update(vt)
            d["marks"] = compute_marks(raw_vtags, has_external_sub=any(bool(s.get("has_external_sub")) for s in srcs))
            d["sources"] = srcs
            if comp_row:
                comp = dict(comp_row)
                comp["tier1"] = json.loads(comp.pop("tier1_json", "{}") or "{}")
                comp["tier2"] = json.loads(comp.pop("tier2_json", "{}") or "{}")
                d["completeness"] = comp
            else:
                d["completeness"] = None
            d["palette"] = self.ctx.palettes.get_or_extract(real_ck)
            d["chapters"] = self.ctx.subtitles.get_chapters(real_ck)
            return {"ok": True, "item": d}

        if name == "get_actor_profile":
            return self.ctx.vision.actor_universe(str(args.get("actor_name") or ""))

        if name == "get_taste_profile":
            return self.ctx.search_curate.build_taste_profile()

        if name == "inspect_scrape_diagnostics":
            tid = args.get("triage_id")
            if tid:
                return self.ctx.triage.get_sanitized_bundle(int(tid))
            return {
                "ok": True,
                "open_triage": self.ctx.triage.list_items(status="open")[:20],
                "source_health": self.ctx.scraper.breaker.snapshot_all(),
            }

        if name == "test_scraper_rules":
            return self.ctx.scraper.recompute_from_cache(str(args.get("canonical_key") or ""), persist=False)

        if name == "get_caretaker_digest":
            return self.ctx.caretaker.get_digest()

        if name == "get_sanitized_incident":
            return self.ctx.caretaker.get_sanitized_incident(int(args.get("incident_id") or 0))

        if name == "manage_collections":
            act = str(args.get("action") or "list_smart")
            if act == "create_smart":
                return self.ctx.search_curate.create_smart_collection(
                    str(args.get("name") or "AI 智能片单"),
                    dict(args.get("rules") or {}),
                )
            if act == "list_moments":
                return {"ok": True, "items": self.ctx.search_curate.list_moment_playlists()}
            return {"ok": True, "items": self.ctx.search_curate.list_smart_collections()}

        if name == "manage_wanted":
            act = str(args.get("action") or "list")
            if act == "add":
                return self.ctx.pool.ingest_items(
                    [{
                        "number": str(args.get("number") or ""),
                        "title": str(args.get("title") or ""),
                        "ingest_note": str(args.get("note") or ""),
                        "state": "wanted",
                    }],
                    source_channel="manual_mcp",
                )
            if act == "tombstone":
                raw_num = str(args.get("number") or "").strip()
                ck = normalize_number(raw_num) or raw_num
                res = self.ctx.pool.ingest_items([{"number": ck}], source_channel="manual_mcp")
                items = self.ctx.pool.list_pool(limit=100)["items"]
                target = next((x for x in items if x["canonical_key"] == ck), None)
                if target:
                    return self.ctx.pool.decide(int(target["id"]), "tombstone", reason="mcp_tombstone")
                return res
            return self.ctx.pool.list_pool(limit=40)

        if name == "fix_item_match":
            return self.ctx.triage.fix_with_number(
                int(args.get("triage_id") or 0),
                str(args.get("manual_number") or ""),
                learn_affix=bool(args.get("learn_affix", True)),
            )

        if name == "trigger_caretaker_job":
            return self.ctx.caretaker.run_job(str(args.get("job_id") or ""))

        if name == "update_scraper_config":
            action = str(args.get("action") or "")
            value = str(args.get("value") or "").strip()
            dry_run = bool(args.get("dry_run", True))
            confirm = bool(args.get("confirm", False))
            if dry_run or not confirm:
                return {
                    "ok": True,
                    "dry_run": True,
                    "requires_confirm": True,
                    "preview": f"即将执行高危配置变更：{action}({value!r})；请向用户确认后传入 dry_run=false, confirm=true 正式提交。",
                }
            if action == "add_affix":
                item = self.ctx.scraper.affix.add_rule(value, kind="prefix", sample_filename="mcp")
                return {"ok": True, "applied": True, "item": item}
            if action == "reset_source":
                self.ctx.scraper.breaker.reset(value)
                return {"ok": True, "applied": True, "source_id": value, "state": "healthy"}
            raise ValueError(f"Unsupported update_scraper_config action: {action}")

        raise ValueError(f"Unhandled MCP tool: {name}")

    def handle_jsonrpc(self, payload: dict[str, Any], *, scope: str = "read") -> dict[str, Any]:
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

        try:
            if method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "avera-mcp", "version": VERSION},
                        "capabilities": {"tools": {}},
                        "grantedScope": scope,
                    },
                }
            if method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": self.allowed_tools(scope)},
                }
            if method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                out = self.call_tool(tool_name, tool_args, scope=scope)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                        "structuredContent": out,
                        "isError": False,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except PermissionError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32003, "message": str(exc)},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }
