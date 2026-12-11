"""AVera Native MCP Server (JSON-RPC 2.0, 3-Tier Scoped RBAC, Mandatory Two-Phase Dry-Run).

Exposes all 17 design-doc tools (including 4 natural-language plugin co-creation tools)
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
        "description": "Return AVera 6-slot manifest.json schema, full PluginHostAPI signatures, password-field security rules, and complete sources+actions plugin templates for AI co-creation.",
        "inputSchema": {"type": "object", "properties": {}},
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
        "description": "Validate manifest.json, import plugin.py inside an isolated sandbox, and optionally dry-run an action or schedule callback returning output and full traceback.",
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

        if name == "get_plugin_sdk_spec":
            return self._build_plugin_sdk_spec()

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

        if name == "write_plugin_draft":
            return self._write_plugin_draft(args)

        if name == "test_plugin_sandbox":
            return self._test_plugin_sandbox(args)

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
            "plugin_write_enabled": bool(self.ctx.settings.mcp_allow_plugin_write),
            "valid_slots": list(VALID_SLOTS),
            "security_rules": [
                "所有敏感凭据字段（Cookie / Token / API Key / Password）必须在 manifest.json 的 config_schema.properties 中显式声明 \"format\": \"password\"。",
                "用户凭据只能由用户在 AVera 前端密码框自行填写，严禁经 AI 对话传递明文，严禁硬编码进 plugin.py。",
                "MCP 写插件默认关闭，仅当服务端显式设置环境变量 AVERA_MCP_ALLOW_PLUGIN_WRITE=1 且完成 dry_run=true 预览确认后才可写入外部 plugins 目录。",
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
                    "name": "api.register_content_type",
                    "signature": "api.register_content_type(spec: dict) -> dict",
                    "description": "注册自定义内容大类（如 asmr/cos_video），自动接入分类器、建库大类卡片选择器、片库筛选与智能分组；禁止覆盖内置 8 大类。",
                },
            ],
            "example_sources_and_actions_plugin": {
                "manifest.json": sample_manifest,
                "plugin.py": sample_plugin_py,
            },
        }

    def _write_plugin_draft(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.ctx.settings.mcp_allow_plugin_write:
            raise PermissionError(
                "MCP 插件写入已由安全总闸默认关闭（AVERA_MCP_ALLOW_PLUGIN_WRITE 未开启）。"
                "如需允许 AI 写入外部插件目录，请在服务端设置环境变量 AVERA_MCP_ALLOW_PLUGIN_WRITE=1 后重试。"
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

    def _test_plugin_sandbox(self, args: dict[str, Any]) -> dict[str, Any]:
        slug, target_dir = self._resolve_external_plugin_dir(str(args.get("plugin_id") or ""))
        if not target_dir.is_dir():
            raise FileNotFoundError(f"插件目录不存在：{slug}")
        return self.ctx.plugins.sandbox_test_plugin(
            target_dir,
            action_id=str(args.get("action_id") or ""),
            action_payload=args.get("action_payload") if isinstance(args.get("action_payload"), dict) else None,
            schedule_job_id=str(args.get("schedule_job_id") or ""),
            config_override=args.get("config_override") if isinstance(args.get("config_override"), dict) else None,
        )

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
