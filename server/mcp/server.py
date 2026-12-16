"""AVera Native MCP Server (JSON-RPC 2.0, 3-Tier Scoped RBAC, Mandatory Two-Phase Dry-Run).

Exposes all 25 design-doc tools (including 9-view SSE real-time canvas `present_to_client`,
5D follow radar, 3-source subtitles, housekeeping preview, and 4 plugin co-creation tools)
over both Streamable HTTP (`POST /mcp`) and stdio (`python -m server.mcp`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from server.config import REPO_ROOT, VERSION
from server.db.canonical import normalize_number
from server.plugins.manager import VALID_SLOTS, validate_plugin_manifest
from server.providers.base import compute_marks

_PLUGIN_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,48}$")
_SECRET_PROP_RE = re.compile(r"(cookie|token|secret|password|passwd|api_?key|auth)", re.I)
_MAIN_REPO_FORBIDDEN_DIRS = ("server", "apps", "packages", "docs", "tools", "tests", "deploy")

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
    {
        "name": "get_plugin_sdk_spec",
        "scope": "read",
        "description": "AVera plugin SDK, host capabilities, permissions and templates. Optionally check needs before drafting. Missing capabilities are advisory and never grant permissions.",
        "inputSchema": {"type": "object", "properties": {
            "needs": {"type": "array", "items": {"type": "string"}, "maxItems": 32,
                      "description": "Capability identifiers only. See capabilities.catalog. Do not include user data."}
        }},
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
        "description": "Trigger an immediate run of a built-in Caretaker job. External schedulers are not available.",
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
    {
        "name": "write_plugin_draft",
        "scope": "admin",
        "description": "Write a validated plugin draft strictly into external plugins_dir/<plugin_id>/. Guarded by AVERA_MCP_ALLOW_PLUGIN_WRITE=1 (off by default) and mandatory dry_run=true two-phase confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string", "description": "Lowercase slug matching ^[a-z][a-z0-9_-]{1,48}$"},
                "manifest": {"type": "object", "description": "manifest.json object"},
                "plugin_py": {"type": "string", "description": "plugin.py source code"},
                "extra_files": {
                    "type": "object",
                    "description": "Optional extra relative text files inside the plugin folder",
                },
                "dry_run": {"type": "boolean", "default": True},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["plugin_id"],
        },
    },
    {
        "name": "test_plugin_sandbox",
        "scope": "admin",
        "description": "Validate a trusted plugin using simulated host callbacks. Python executes in the service process. This is not an OS sandbox. Never test untrusted code or a live delivery callback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "action_id": {"type": "string", "default": ""},
                "action_payload": {"type": "object"},
                "schedule_job_id": {"type": "string", "default": ""},
                "config_override": {"type": "object"},
            },
            "required": ["plugin_id"],
        },
    },
    {
        "name": "reload_plugins",
        "scope": "admin",
        "description": "Hot-reload all plugins from plugins_dir and return loaded/failed summary, actions, and Caretaker schedules.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    # --- 8 New Agent-Native Tools (Total = 25 Tools · DESIGN_CARETAKER_ECOSYSTEM.md §6.3) ---
    {
        "name": "query_catalog_advanced",
        "scope": "read",
        "description": "Advanced multi-filter catalog query (marks/LTX/subtitles/rating/content_type/exclude/stats) respecting user library scope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "content_type": {"type": "string", "default": ""},
                "mark": {"type": "string", "description": "Filter by mark: 无码 / 流出 / LTX / 破解 / 中字 / 4K"},
                "has_subtitles": {"type": "boolean"},
                "min_rating": {"type": "number", "default": 0},
                "unwatched_only": {"type": "boolean", "default": False},
                "exclude_keywords": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "list_libraries_and_groups",
        "scope": "read",
        "description": "List authorized libraries, materialized SmartGroups (respecting private isolation), and CreatorHub summary.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_client_context",
        "scope": "read",
        "description": "Read the user's currently active client browsing focus (page, item, actor, group, playback_ms) and SSE connection status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "present_to_client",
        "scope": "curate",
        "description": "Push any of 9 rich interactive canvas views over SSE (`curated_stage`, `filtered_view`, `actor_spotlight`, `clip_playlist`, `navigate_subpage`, `triage_deck`, `action_proposal`, `item_play`, `insight_board`) and persist a 7-day `ai_stage` snapshot + `avera://` deep link.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "view_type": {
                    "type": "string",
                    "enum": [
                        "curated_stage", "filtered_view", "actor_spotlight", "clip_playlist",
                        "navigate_subpage", "triage_deck", "action_proposal", "item_play", "insight_board",
                    ],
                },
                "title": {"type": "string", "default": ""},
                "payload": {"type": "object"},
                "ttl_days": {"type": "integer", "default": 7},
            },
            "required": ["view_type", "payload"],
        },
    },
    {
        "name": "manage_subscriptions",
        "scope": "curate",
        "description": "Manage 5D follow radar subscriptions (actor+AVWIKI / keyword / studio / director / series), new_only vs full_backfill mode, and noise exclusion presets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "upsert", "delete"], "default": "list"},
                "kind": {"type": "string", "enum": ["actor", "keyword", "studio", "director", "series"], "default": "actor"},
                "target_value": {"type": "string"},
                "mode": {"type": "string", "enum": ["new_only", "full_backfill"], "default": "new_only"},
                "noise_preset_enabled": {"type": "boolean", "default": True},
                "exclude_keywords": {"type": "array", "items": {"type": "string"}},
                "sub_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "search_and_fetch_subtitles",
        "scope": "curate",
        "description": "Search subtitles across xunlei + javzimu + avsubtitles.com (JP), optionally score/save best candidate or trigger on-demand AI zh/bilingual translation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canonical_key": {"type": "string"},
                "query": {"type": "string", "default": ""},
                "action": {"type": "string", "enum": ["search", "translate"], "default": "search"},
                "translate_mode": {"type": "string", "enum": ["zh", "bilingual"], "default": "zh"},
            },
            "required": ["canonical_key"],
        },
    },
    {
        "name": "find_upgrade_and_dedup",
        "scope": "read",
        "description": "Analyze LTX / cracked / 4K quality upgrade candidates and local perceptual video duplicates (`duplicate_candidates`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "run_housekeeping_preview",
        "scope": "admin",
        "description": "Mandatory dry-run preview of empty directories, orphan .nfo/stray images, and redundant low-quality versions (never hard-deletes).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "library_key": {"type": "string", "default": ""},
                "include_cloud": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "list_plugins",
        "scope": "read",
        "description": "List installed plugins with status, slot, actions, config_schema, and secret-masked config.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "configure_plugin",
        "scope": "admin",
        "description": "Enable/disable an installed plugin or update non-secret config fields (password/secret fields are rejected for security).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "enabled": {"type": "boolean"},
                "config": {"type": "object"},
            },
            "required": ["plugin_id"],
        },
    },
    {
        "name": "invoke_plugin_action",
        "scope": "admin",
        "description": "Invoke a registered action on an enabled plugin and return its structured result.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "action_id": {"type": "string"},
                "payload": {"type": "object", "default": {}},
            },
            "required": ["plugin_id", "action_id"],
        },
    },
]

_TOOL_BY_NAME = {t["name"]: t for t in MCP_TOOLS}


def is_mcp_plugin_write_enabled(ctx: Any) -> bool:
    """Allow MCP plugin draft writing via env var OR explicit Admin UI toggle in user.db app_settings."""
    if bool(getattr(getattr(ctx, "settings", None), "mcp_allow_plugin_write", False)):
        return True
    try:
        with ctx.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'mcp_allow_plugin_write'"
            ).fetchone()
            if row:
                raw = str(row["value_json"] or "").strip().lower()
                if raw in ("1", "true", "yes", "on"):
                    return True
                try:
                    parsed = json.loads(raw)
                    if parsed is True or (isinstance(parsed, dict) and parsed.get("enabled") is True):
                        return True
                except Exception:
                    pass
    except Exception:
        pass
    return False


def set_mcp_plugin_write_enabled(ctx: Any, enabled: bool) -> bool:
    from server.db.connection import utc_now_iso

    val = json.dumps({"enabled": bool(enabled)})
    with ctx.db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO app_settings(key, value_json, updated_at) VALUES('mcp_allow_plugin_write', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (val, utc_now_iso()),
        )
    return is_mcp_plugin_write_enabled(ctx)


def _plugin_capabilities(*, scope: str, writing_enabled: bool, requested: Any) -> dict[str, Any]:
    """Report the SDK boundary without persisting prompts, paths or account details."""
    # This is advisory. Actions are authorized again by their actual handlers.
    available = {
        "plugin.action": ("available", "插件可注册动作，管理员通过 MCP 调用。当前账号由 AVera 指定。"),
        "plugin.schedule": ("available", "插件可以注册自己的 AVera 内部任务，不会接管其他执行器。"),
        "plugin.write": (
            "requires_admin" if scope != "admin" else "available" if writing_enabled else "disabled",
            "需要管理员授权及插件开发开关。在管理页确认，先预览再写入。",
        ),
        "plugin.invoke": (
            "available" if scope == "admin" else "requires_admin",
            "只可调用已启用插件的已登记动作，插件还会核对账号与资源。",
        ),
        "ui.review": ("available" if scope in ("curate", "admin") else "requires_curate",
                      "可推送临时审阅卡片。具体交互取决于客户端。"),
        "ui.page": ("host_integration", "完整页面需要受信任的客户端组件。可先用现有动作与列表预览。"),
        "legacy.queue.read": ("unsupported", "无通用旧队列读取接口。可用已授权的只读快照在隔离环境核对顺序与状态。"),
        "nas.schedule.handoff": ("unsupported", "保留原执行器。先对账，状态不明的提交不要重发。"),
    }
    if requested is None:
        requested = []
    if not isinstance(requested, list) or len(requested) > 32:
        raise ValueError("一次最多检查 32 项插件能力。")
    checks = []
    for index, need in enumerate(requested):
        info = available.get(need) if isinstance(need, str) else None
        # Never reflect unknown strings. They may be private data, not identifiers.
        checks.append({"index": index, "capability": need if info else None,
                       "status": info[0] if info else "unknown",
                       "next": info[1] if info else "请核对现有接口。若确实缺少能力，可生成一份需求草稿。"})
    return {
        "host_version": VERSION, "scope": scope,
        "catalog": {key: {"status": status, "next": tip} for key, (status, tip) in available.items()},
        "checks": checks,
        "when_blocked": [
            "区分权限、配置、客户端版本和未提供的能力。保留草稿，说明哪些步骤可用、哪些仍暂停。",
            "不要自行放宽权限、直连私有数据库、注入脚本或接管外部任务。无法核对结果时只读回查。",
            "按下列字段整理需求，请用户审阅后自行决定是否分享。不要包含路径、片名、链接、令牌、账号或队列原文。",
        ],
        "request_template": ["要完成的事", "所需的最小读取范围", "是否写入与如何撤销", "已有接口的限制",
                             "可用的替代步骤", "如何验证", "宿主和插件版本"],
    }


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

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        scope: str = "read",
        user_id: int = 1,
        allowed_library_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        spec = _TOOL_BY_NAME.get(name)
        if not spec:
            raise ValueError(f"Unknown MCP tool: {name}")
        if SCOPE_RANK.get(scope, 0) < SCOPE_RANK[spec["scope"]]:
            raise PermissionError(
                f"当前 MCP 令牌权限为 '{scope}'，调用 {name} 需要 '{spec['scope']}' 权限。"
            )
        args = arguments or {}

        if name == "search_smart":
            return self.ctx.search_curate.search_3d(
                str(args.get("query") or ""),
                limit=int(args.get("limit") or 15),
                user_id=user_id,
                allowed_library_keys=allowed_library_keys,
            )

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
            if allowed_library_keys is not None:
                srcs = [s for s in srcs if str(s["library_key"] or "") in allowed_library_keys]
                if not srcs:
                    raise PermissionError("Current user has no authorized source for this item")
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
            return self.ctx.search_curate.build_taste_profile(user_id=user_id)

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

        if name == "get_plugin_sdk_spec":
            spec_view = self._build_plugin_sdk_spec()
            spec_view["capabilities"] = _plugin_capabilities(
                scope=scope, writing_enabled=spec_view["plugin_write_enabled"], requested=args.get("needs")
            )
            return spec_view

        if name == "manage_collections":
            act = str(args.get("action") or "list_smart")
            if act == "create_smart":
                return self.ctx.search_curate.create_smart_collection(
                    str(args.get("name") or "AI 智能片单"),
                    dict(args.get("rules") or {}),
                    user_id=user_id,
                )
            if act == "list_moments":
                return {"ok": True, "items": self.ctx.search_curate.list_moment_playlists(user_id=user_id)}
            return {"ok": True, "items": self.ctx.search_curate.list_smart_collections(user_id=user_id)}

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
                    user_id=user_id,
                )
            if act == "tombstone":
                raw_num = str(args.get("number") or "").strip()
                ck = normalize_number(raw_num) or raw_num
                res = self.ctx.pool.ingest_items([{"number": ck}], source_channel="manual_mcp", user_id=user_id)
                items = self.ctx.pool.list_pool(limit=100, user_id=user_id)["items"]
                target = next((x for x in items if x["canonical_key"] == ck), None)
                if target:
                    return self.ctx.pool.decide(int(target["id"]), "tombstone", reason="mcp_tombstone", user_id=user_id)
                return res
            return self.ctx.pool.list_pool(limit=40, user_id=user_id)

        if name == "fix_item_match":
            return self.ctx.triage.fix_with_number(
                int(args.get("triage_id") or 0),
                str(args.get("manual_number") or ""),
                learn_affix=bool(args.get("learn_affix", True)),
            )

        if name == "trigger_caretaker_job":
            from server.caretaker.service import BUILTIN_CARETAKER_JOBS

            job = str(args.get("job_id") or "")
            if job not in {entry["job_id"] for entry in BUILTIN_CARETAKER_JOBS}:
                raise PermissionError("这里只能触发 AVera 内置任务。外部任务请在原调度器核对。")
            return self.ctx.caretaker.run_job(job)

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

        if name == "write_plugin_draft":
            return self._write_plugin_draft(args)

        if name == "test_plugin_sandbox":
            return self._test_plugin_sandbox(args, user_id=user_id)

        if name == "reload_plugins":
            rel = self.ctx.plugins.reload_all()
            return {
                **rel,
                "plugins": [
                    {
                        "plugin_id": p["plugin_id"],
                        "name": p["name"],
                        "slot": p["slot"],
                        "status": p["status"],
                        "last_error": p["last_error"],
                    }
                    for p in self.ctx.plugins.list_plugins()
                ],
            }

        if name == "list_plugins":
            return {"ok": True, "items": self.ctx.plugins.list_plugins()}

        if name == "configure_plugin":
            pid = str(args.get("plugin_id") or "").strip()
            if not pid:
                raise ValueError("缺少 plugin_id")
            cfg_in = args.get("config") if isinstance(args.get("config"), dict) else None
            if cfg_in:
                # Reject password/secret fields over MCP to preserve write-only credential hygiene
                existing = next((p for p in self.ctx.plugins.list_plugins() if p["plugin_id"] == pid), None)
                props = ((existing or {}).get("config_schema") or {}).get("properties") or {}
                for k, v in cfg_in.items():
                    if str(v or "") and (
                        (isinstance(props.get(k), dict) and props[k].get("format") == "password")
                        or _SECRET_PROP_RE.search(str(k))
                    ):
                        raise PermissionError(
                            f"安全规范拦截：敏感字段 {k!r} 禁止经 MCP 对话传递，请引导用户在 AVera 前端插件设置密码框自行填写。"
                        )
            enabled_arg = args.get("enabled") if isinstance(args.get("enabled"), bool) else None
            return self.ctx.plugins.update_plugin(pid, enabled=enabled_arg, config=cfg_in)

        if name == "invoke_plugin_action":
            pid = str(args.get("plugin_id") or "").strip()
            aid = str(args.get("action_id") or "").strip()
            if not pid or not aid:
                raise ValueError("缺少 plugin_id 或 action_id")
            act_payload = dict(args.get("payload") or {}) if isinstance(args.get("payload"), dict) else {}
            act_payload["user_id"] = int(user_id)
            return self.ctx.plugins.invoke_action(pid, aid, act_payload)

        if name == "query_catalog_advanced":
            q = str(args.get("query") or "").strip().lower()
            ct = str(args.get("content_type") or "").strip().lower()
            want_mark = str(args.get("mark") or "").strip()
            min_r = float(args.get("min_rating") or 0)
            unwatched = bool(args.get("unwatched_only", False))
            has_sub = args.get("has_subtitles")
            excl = [str(x).strip().lower() for x in (args.get("exclude_keywords") or []) if str(x).strip()]
            lim = max(1, min(100, int(args.get("limit") or 20)))

            with self.ctx.db.user_db() as uconn:
                fav_cks = {
                    str(r["canonical_key"])
                    for r in uconn.execute("SELECT canonical_key FROM favorites WHERE user_id = ?", (int(user_id),)).fetchall()
                }
                rating_map = {
                    str(r["canonical_key"]): float(r["score"] or 0)
                    for r in uconn.execute("SELECT canonical_key, score FROM user_ratings WHERE user_id = ?", (int(user_id),)).fetchall()
                }
                watched_cks = {
                    str(r["canonical_key"])
                    for r in uconn.execute(
                        "SELECT canonical_key FROM history WHERE user_id = ? AND (finished = 1 OR plays > 0)",
                        (int(user_id),),
                    ).fetchall()
                }
                sub_cks = {
                    str(r["canonical_key"])
                    for r in uconn.execute("SELECT DISTINCT canonical_key FROM subtitle_owned").fetchall()
                }
                u_states = {
                    ck: {
                        "favorite": 1 if ck in fav_cks else 0,
                        "rating": rating_map.get(ck, 0.0),
                        "watched": 1 if ck in watched_cks else 0,
                    }
                    for ck in (fav_cks | set(rating_map.keys()) | watched_cks)
                }

            sql = "SELECT id, canonical_key, title, studio, release_date, content_type, runtime_sec FROM catalog_items WHERE 1=1"
            params: list[Any] = []
            if ct:
                sql += " AND lower(content_type) = ?"
                params.append(ct)
            if allowed_library_keys is not None:
                if not allowed_library_keys:
                    return {"ok": True, "items": [], "total": 0, "stats": {"by_content_type": {}}}
                ph = ",".join("?" for _ in allowed_library_keys)
                sql += f" AND EXISTS (SELECT 1 FROM catalog_sources cs0 WHERE cs0.item_id = catalog_items.id AND cs0.library_key IN ({ph}))"
                params.extend(allowed_library_keys)
            sql += " ORDER BY updated_at DESC LIMIT 800"

            matched: list[dict[str, Any]] = []
            ct_counts: dict[str, int] = {}
            with self.ctx.db.catalog_db() as cconn:
                rows = cconn.execute(sql, params).fetchall()
                src_tags: dict[int, list[str]] = {}
                for sr in cconn.execute("SELECT item_id, version_tags_json FROM catalog_sources WHERE is_online = 1").fetchall():
                    try:
                        src_tags.setdefault(int(sr["item_id"]), []).extend(json.loads(sr["version_tags_json"] or "[]"))
                    except Exception:
                        pass

            for r in rows:
                ck = str(r["canonical_key"])
                title = str(r["title"] or "")
                studio = str(r["studio"] or "")
                blob = f"{ck} {title} {studio}".lower()
                if q and q not in blob:
                    continue
                if excl and any(ek in blob for ek in excl):
                    continue
                st = u_states.get(ck) or {}
                if unwatched and int(st.get("watched") or 0):
                    continue
                if min_r > 0 and float(st.get("rating") or 0) < min_r:
                    continue
                item_has_sub = ck in sub_cks
                marks = compute_marks(src_tags.get(int(r["id"]), []), has_external_sub=item_has_sub)
                if has_sub is True and not (item_has_sub or "中字" in marks):
                    continue
                if has_sub is False and (item_has_sub or "中字" in marks):
                    continue
                if want_mark and want_mark not in marks:
                    continue
                c_key = str(r["content_type"] or "jav")
                ct_counts[c_key] = ct_counts.get(c_key, 0) + 1
                if len(matched) < lim:
                    matched.append({
                        "item_id": int(r["id"]),
                        "canonical_key": ck,
                        "title": title,
                        "studio": studio,
                        "release_date": str(r["release_date"] or ""),
                        "content_type": c_key,
                        "marks": marks,
                        "rating": float(st.get("rating") or 0),
                        "watched": bool(st.get("watched") or 0),
                        "favorite": bool(st.get("favorite") or 0),
                    })
            return {"ok": True, "items": matched, "total": sum(ct_counts.values()), "stats": {"by_content_type": ct_counts}}

        if name == "list_libraries_and_groups":
            with self.ctx.db.catalog_db() as cconn:
                libs = [dict(r) for r in cconn.execute("SELECT library_key, name, provider, content_type, is_cloud_mount FROM libraries ORDER BY id ASC").fetchall()]
            if allowed_library_keys is not None:
                allow_set = set(allowed_library_keys)
                libs = [l for l in libs if l["library_key"] in allow_set]
            groups = self.ctx.smart_groups.list_groups(user_id=user_id, include_private=False)
            creators = self.ctx.creators.list_creators(limit=25)
            return {
                "ok": True,
                "libraries": libs,
                "smart_groups": groups,
                "creators_summary": {"total": creators.get("total", 0), "top": (creators.get("items") or [])[:12]},
            }

        if name == "get_client_context":
            return self.ctx.events.get_client_context(user_id=user_id)

        if name == "present_to_client":
            return self.ctx.events.present_to_client(
                user_id=user_id,
                view_type=str(args.get("view_type") or ""),
                payload=args.get("payload") if isinstance(args.get("payload"), dict) else {},
                title=str(args.get("title") or ""),
                ttl_days=int(args.get("ttl_days") or 7),
            )

        if name == "manage_subscriptions":
            act = str(args.get("action") or "list").strip().lower()
            if act == "list":
                return self.ctx.search_curate.list_radar_subscriptions(user_id=user_id)
            if act == "upsert":
                return self.ctx.search_curate.upsert_radar_subscription(
                    kind=str(args.get("kind") or "actor"),
                    target_value=str(args.get("target_value") or ""),
                    mode=str(args.get("mode") or "new_only"),
                    noise_preset_enabled=bool(args.get("noise_preset_enabled", True)),
                    exclude_keywords=list(args.get("exclude_keywords") or []),
                    user_id=user_id,
                )
            if act == "delete":
                return self.ctx.search_curate.delete_radar_subscription(int(args.get("sub_id") or 0), user_id=user_id)
            raise ValueError(f"Unknown manage_subscriptions action: {act}")

        if name == "search_and_fetch_subtitles":
            ck = str(args.get("canonical_key") or "").strip()
            act = str(args.get("action") or "search").strip().lower()
            if act == "translate":
                return self.ctx.subtitles.translate_subtitle_on_demand(
                    canonical_key=ck,
                    mode=str(args.get("translate_mode") or "zh"),
                )
            return self.ctx.subtitles.search_online(query=str(args.get("query") or ck), canonical_key=ck)

        if name == "find_upgrade_and_dedup":
            lim = max(1, min(100, int(args.get("limit") or 30)))
            qual = self.ctx.quality.scan_redundant_versions()
            dups = self.ctx.perceptual_dedup.list_candidates(status="open", limit=lim)
            return {
                "ok": True,
                "upgrade_groups": (qual.get("groups") or [])[:lim],
                "reclaimable_bytes": qual.get("total_reclaimable_bytes", 0),
                "perceptual_duplicates": dups.get("items") or [],
                "perceptual_duplicate_total": dups.get("total", 0),
            }

        if name == "run_housekeeping_preview":
            hk = self.ctx.lib_housekeeping.preview_cleanup(
                library_key=str(args.get("library_key") or ""),
                include_cloud=bool(args.get("include_cloud", False)),
            )
            qual = self.ctx.quality.scan_redundant_versions()
            return {
                **hk,
                "redundant_version_groups": len(qual.get("groups") or []),
                "redundant_reclaimable_bytes": qual.get("total_reclaimable_bytes", 0),
                "note": "仅返回干跑预览清单，绝不直接硬删任何文件。",
            }

        raise ValueError(f"Unhandled MCP tool: {name}")

    # --- Natural-Language Plugin Co-Creation Helpers (DESIGN_CARETAKER_ECOSYSTEM.md §6.2) ---

    def _resolve_external_plugin_dir(self, plugin_id: str) -> tuple[str, Path]:
        slug = (plugin_id or "").strip()
        if not _PLUGIN_SLUG_RE.match(slug):
            raise ValueError(f"非法插件 ID：{plugin_id!r}（仅允许以小写字母开头、长度 2–49 的小写字母/数字/连字符/下划线）")
        plugins_root = self.ctx.settings.plugins_dir.resolve()
        # Guard against misconfigured plugins_dir pointing into core repository code directories
        repo_res = REPO_ROOT.resolve()
        for forbidden in _MAIN_REPO_FORBIDDEN_DIRS:
            fdir = (repo_res / forbidden).resolve()
            if plugins_root == fdir or fdir in plugins_root.parents:
                raise PermissionError(f"安全护栏拦截：plugins_dir 不能指向主仓核心目录 {forbidden}/")
        target = (plugins_root / slug).resolve()
        if target.parent != plugins_root:
            raise PermissionError("安全护栏拦截：检测到路径穿越，禁止越出外部 plugins 目录")
        return slug, target

    def _build_plugin_sdk_spec(self) -> dict[str, Any]:
        sample_manifest = {
            "id": "demo_ltx_115",
            "name": "LTX 破解订阅与 115 离线推送",
            "version": "1.0.0",
            "slot": "sources",
            "description": "定时抓取破解源入独立订阅池，并提供一键推送 115 离线动作。",
            "entry": "plugin.py",
            "config_schema": {
                "type": "object",
                "properties": {
                    "feed_url": {"type": "string", "title": "订阅源地址"},
                    "cookie_115": {
                        "type": "string",
                        "title": "115 Cookie（仅在 AVera 前端密码框填写，严禁经 AI 对话明文传递）",
                        "format": "password",
                    },
                },
            },
            "actions": [
                {"id": "push_115", "label": "推送 115 离线", "mount": "pool_batch"},
            ],
            "hooks": ["on_wanted"],
        }
        sample_plugin_py = (
            "def setup(api):\n"
            "    def poll_feed():\n"
            "        # 自动复用 AVera 四通道分流代理\n"
            "        with api.get_http_client(channel='scraper_proxy') as client:\n"
            "            _ = client  # client.get(api.config.get('feed_url', ''))\n"
            "        items = [{'number': 'SSIS-888', 'title': 'SSIS-888 无码破解', 'version_tags': ['破解', '4K']}]\n"
            "        res = api.ingest_pool(items, channel='ltx_cracked')\n"
            "        return {'summary': f\"入池 {res['inserted_new']} 条\", 'affected': res['inserted_new']}\n"
            "\n"
            "    def push_115(payload):\n"
            "        ck = payload.get('canonical_key', '')\n"
            "        cookie = api.config.get('cookie_115', '')\n"
            "        if not cookie:\n"
            "            return {'ok': False, 'error': '请先在 AVera 插件设置页填写 115 Cookie'}\n"
            "        resources = api.get_resources(ck, limit=5)\n"
            "        return {'ok': True, 'canonical_key': ck, 'queued_links': len(resources)}\n"
            "\n"
            "    api.register_schedule('ltx_cracked_poll', poll_feed, sla_minutes=720, schedule_mode='night_only', name='LTX 破解源抓取')\n"
            "    api.register_action('push_115', push_115)\n"
            "    api.on_event('on_wanted', lambda ev: push_115(ev) if ev.get('channel') == 'ltx_cracked' else None)\n"
        )
        return {
            "ok": True,
            "sdk_version": "avera.plugin.sdk.v1",
            "plugin_write_enabled": is_mcp_plugin_write_enabled(self.ctx),
            "valid_slots": list(VALID_SLOTS),
            "security_rules": [
                "插件调试只模拟部分宿主回调。Python 代码与服务在同一进程执行，只试跑已审查的可信代码，勿试跑真实投递。",
                "所有敏感凭据字段（Cookie / Token / API Key / Password）必须在 manifest.json 的 config_schema.properties 中显式声明 \"format\": \"password\"。",
                "用户凭据只能由用户在 AVera 前端密码框自行填写，严禁经 AI 对话传递明文，严禁硬编码进 plugin.py。",
                "MCP 写插件默认关闭，可在 AVera 管理台「系统 → 插件与 MCP」开启「允许 AI 通过 MCP 编写私有插件」，或设置环境变量 AVERA_MCP_ALLOW_PLUGIN_WRITE=1，并经 dry_run=true 预览确认后写入外部 plugins 目录。",
                "严禁向主仓代码目录写入或使用路径穿越字符（..）。",
            ],
            "manifest_schema": {
                "type": "object",
                "required": ["id", "name", "slot", "entry"],
                "properties": {
                    "id": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{1,48}$"},
                    "name": {"type": "string"},
                    "version": {"type": "string", "default": "0.1.0"},
                    "slot": {"type": "string", "enum": list(VALID_SLOTS)},
                    "description": {"type": "string"},
                    "author": {"type": "string"},
                    "entry": {"type": "string", "default": "plugin.py"},
                    "config_schema": {
                        "type": "object",
                        "description": "JSON Schema object; ALL secret/cookie/token/password fields MUST set format='password'",
                    },
                    "actions": {"type": "array", "items": {"type": "object"}},
                    "hooks": {"type": "array", "items": {"type": "string"}},
                },
            },
            "host_api_methods": [
                {
                    "name": "api.register_action",
                    "signature": "api.register_action(action_id: str, fn: Callable[[dict], Any]) -> None",
                    "description": "注册可在卡片/详情/批量订阅池触发的插件动作。",
                },
                {
                    "name": "api.on_event",
                    "signature": "api.on_event(event_name: str, fn: Callable[[dict], Any]) -> None",
                    "description": "监听生命周期事件：on_ingest / on_scrape_done / on_favorite / on_wanted / on_watch_done / on_caretaker_alert。",
                },
                {
                    "name": "api.ingest_pool",
                    "signature": "api.ingest_pool(items: list[dict], *, channel: str = '', blocked_keywords: list[str] | None = None, user_id: int = 1) -> dict",
                    "description": "写入指定订阅池子池，自动执行多番号拆分、库存画质对账、墓碑去重及按池 auto_push 触发。",
                },
                {
                    "name": "api.register_schedule",
                    "signature": "api.register_schedule(job_id: str, fn: Callable[[], dict], *, sla_minutes: int = 1440, schedule_mode: str = 'night_only', name: str = '', description: str = '', fix_hint: str = '') -> dict",
                    "description": "将插件定时任务直接挂入自治管家调度器与 SLA 看门狗。",
                },
                {
                    "name": "api.get_http_client",
                    "signature": "api.get_http_client(channel: str = 'scraper_proxy', *, target_url: str = '', timeout: float = 15.0, headers: dict | None = None) -> httpx.Client",
                    "description": "直接复用 AVera 四通道分流代理，无需重复维护代理配置。",
                },
                {
                    "name": "api.get_resources",
                    "signature": "api.get_resources(canonical_key: str, *, limit: int = 20) -> list[dict]",
                    "description": "一键读取该影片已嗅探到的优选磁力/ED2K 资源列表。",
                },
                {
                    "name": "api.get_config",
                    "signature": "api.get_config(key: str | None = None, default: Any = None) -> Any",
                    "description": "实时读取插件在 AVera 管理台保存的最新配置项（热修改后无需重启立即生效）。",
                },
                {
                    "name": "api.fetch_rss_items",
                    "signature": "api.fetch_rss_items(url: str, *, number_regex: str = '', channel: str = 'scraper_proxy', timeout: float = 20.0) -> list[dict]",
                    "description": "抓取任意 RSS/Atom 源并自动提取标题、链接、番号与磁力/ED2K 链接。",
                },
                {
                    "name": "api.query_catalog_status",
                    "signature": "api.query_catalog_status(canonical_keys: list[str]) -> dict[str, dict]",
                    "description": "批量查询番号的入库状态（exists / has_file / is_cracked / is_uncensored / version_tags）。",
                },
                {
                    "name": "api.register_content_type",
                    "signature": "api.register_content_type(spec: dict) -> dict",
                    "description": "注册自定义内容大类（如 asmr/cos_video），自动接入分类器、建库大类卡片选择器、片库筛选与智能分组；禁止覆盖内置 8 大类。",
                },
                {
                    "name": "api.register_wash_filter",
                    "signature": "api.register_wash_filter(fn: Callable[[list[dict]], set[str] | dict[str, str]]) -> None",
                    "description": "注册洗版豁免过滤器，返回需要免于洗版清理的 canonical_key 集合或 {canonical_key: 理由} 映射。",
                },
            ],
            "example_sources_and_actions_plugin": {
                "manifest.json": sample_manifest,
                "plugin.py": sample_plugin_py,
            },
        }

    def _write_plugin_draft(self, args: dict[str, Any]) -> dict[str, Any]:
        if not is_mcp_plugin_write_enabled(self.ctx):
            raise PermissionError(
                "MCP 插件写入已由安全总闸默认关闭。"
                "如需允许 AI 写入外部插件目录，请在 AVera 管理台「系统 → 插件与 MCP」开启「允许 AI 通过 MCP 编写私有插件」，"
                "或在服务端设置环境变量 AVERA_MCP_ALLOW_PLUGIN_WRITE=1 后重试。"
            )
        slug, target_dir = self._resolve_external_plugin_dir(str(args.get("plugin_id") or ""))
        manifest_raw = args.get("manifest")
        plugin_py = str(args.get("plugin_py") or "")
        extra_files = args.get("extra_files") if isinstance(args.get("extra_files"), dict) else {}

        if not isinstance(manifest_raw, dict):
            raise ValueError("缺少合法的 manifest 对象")
        if str(manifest_raw.get("id") or "").strip() != slug:
            raise ValueError(f"manifest.id ({manifest_raw.get('id')!r}) 必须与 plugin_id ({slug!r}) 完全一致")
        manifest = validate_plugin_manifest(manifest_raw)

        # Enforce format='password' on any credential-like config_schema fields
        props = (manifest.get("config_schema") or {}).get("properties") or {}
        if isinstance(props, dict):
            for prop_key, prop_def in props.items():
                if _SECRET_PROP_RE.search(str(prop_key)):
                    if not isinstance(prop_def, dict) or prop_def.get("format") != "password":
                        raise ValueError(
                            f"安全规范拦截：敏感配置字段 {prop_key!r} 必须在 config_schema 中声明 \"format\": \"password\"，"
                            "由用户在前端密码框自行填写，严禁经 AI 对话明文传递。"
                        )

        if not plugin_py.strip():
            raise ValueError("plugin_py 代码内容不能为空")

        files_to_write: dict[str, str] = {
            "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            manifest["entry"]: plugin_py,
        }
        if len(extra_files) > 18:
            raise ValueError("extra_files 数量超出上限（最多 18 个）")
        for rel_name, content in extra_files.items():
            rn = str(rel_name or "").strip().replace("\\", "/")
            if not rn or rn.startswith("/") or ".." in rn.split("/"):
                raise PermissionError(f"非法额外文件路径：{rel_name!r}")
            files_to_write[rn] = str(content or "")

        resolved_files: list[tuple[str, Path, bytes]] = []
        for rel_name, text_content in files_to_write.items():
            raw_bytes = text_content.encode("utf-8")
            if len(raw_bytes) > 256 * 1024:
                raise ValueError(f"文件 {rel_name} 超过 256KB 单文件上限")
            dst = (target_dir / rel_name).resolve()
            if target_dir not in dst.parents:
                raise PermissionError(f"安全护栏拦截：文件 {rel_name!r} 越出目标插件目录")
            resolved_files.append((rel_name, dst, raw_bytes))

        dry_run = bool(args.get("dry_run", True))
        confirm = bool(args.get("confirm", False))
        preview_list = [
            {
                "rel_path": rn,
                "bytes": len(rb),
                "preview": rb.decode("utf-8", errors="replace")[:800],
            }
            for rn, _dst, rb in resolved_files
        ]
        if dry_run or not confirm:
            return {
                "ok": True,
                "dry_run": True,
                "requires_confirm": True,
                "plugin_id": slug,
                "target_dir": str(target_dir),
                "manifest": manifest,
                "files_preview": preview_list,
                "note": "以上为写入预览（零落盘）；请经用户确认后传入 dry_run=false, confirm=true 正式写入外部插件目录。",
            }

        target_dir.mkdir(parents=True, exist_ok=True)
        for _rn, dst, rb in resolved_files:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(rb)
        return {
            "ok": True,
            "written": True,
            "plugin_id": slug,
            "target_dir": str(target_dir),
            "files": [rn for rn, _dst, _rb in resolved_files],
            "next_step": "请先调用 test_plugin_sandbox 沙盒校验，通过后再调用 reload_plugins 热重载上线。",
        }

    def _test_plugin_sandbox(self, args: dict[str, Any], *, user_id: int) -> dict[str, Any]:
        slug, target_dir = self._resolve_external_plugin_dir(str(args.get("plugin_id") or ""))
        if not target_dir.is_dir():
            raise FileNotFoundError(f"插件目录不存在：{slug}")
        return self.ctx.plugins.sandbox_test_plugin(
            target_dir,
            action_id=str(args.get("action_id") or ""),
            action_payload={**(args["action_payload"] if isinstance(args.get("action_payload"), dict) else {}),
                            "user_id": int(user_id)},
            schedule_job_id=str(args.get("schedule_job_id") or ""),
            config_override=args.get("config_override") if isinstance(args.get("config_override"), dict) else None,
        )

    def handle_jsonrpc(
        self,
        payload: dict[str, Any],
        *,
        scope: str = "read",
        user_id: int = 1,
        allowed_library_keys: list[str] | None = None,
    ) -> dict[str, Any]:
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
                out = self.call_tool(
                    tool_name,
                    tool_args,
                    scope=scope,
                    user_id=user_id,
                    allowed_library_keys=allowed_library_keys,
                )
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
