"""Integration Tests: Pool Per-Channel auto_push/batch-decide, Enhanced PluginHostAPI & MCP Plugin Co-Creation.

Covers DESIGN_CARETAKER_ECOSYSTEM.md §2.1, §2.2, §5.2 & §6.2 end-to-end against real SQLite DBs
and real FastAPI + MCP JSON-RPC endpoints.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings, ProxyChannelsConfig


def _make_app(tmp_path: Path, *, allow_plugin_write: bool = False):
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="pool-mcp-plugin-secret",
        cookie_secure=False,
        sandbox_mode=False,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
        mcp_allow_plugin_write=allow_plugin_write,
    )
    return create_app(cfg)


def _setup_admin(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AveraPoolPlugin1!"})
    assert r.status_code == 200, r.text
    lr = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AveraPoolPlugin1!", "device_name": "PoolTest", "device_type": "cli"},
    )
    assert lr.status_code == 200, lr.text
    return {"Authorization": f"Bearer {lr.json()['bearer_token']}"}


def _mcp_call(client: TestClient, token: str, tool_name: str, arguments: dict[str, Any], req_id: int = 1) -> dict[str, Any]:
    r = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_pool_channels_auto_push_filters_and_batch_decide(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ctx = app.state.ctx

    wanted_events: list[dict[str, Any]] = []
    pushed_115_calls: list[dict[str, Any]] = []

    with TestClient(app) as client:
        hdrs = _setup_admin(client)

        # Attach real plugin hooks/action via PluginManager
        ctx.plugins._event_hooks.setdefault("on_wanted", []).append(
            ("test_observer", lambda ev: wanted_events.append(dict(ev)))
        )
        ctx.plugins._action_handlers["mock_115:push_115"] = {
            "plugin_id": "mock_115",
            "action_id": "push_115",
            "fn": lambda pl: (pushed_115_calls.append(dict(pl)) or {"queued": True, "ck": pl["canonical_key"]}),
        }

        # 1) GET /api/v1/pool/channels exposes all 5 built-in channels (manual_review by default)
        ch_resp = client.get("/api/v1/pool/channels", headers=hdrs)
        assert ch_resp.status_code == 200, ch_resp.text
        ch_by_id = {c["channel"]: c for c in ch_resp.json()["channels"]}
        for builtin in ("actor_radar", "userscript_import", "rss_forum", "quality_upgrade", "manual_mcp"):
            assert builtin in ch_by_id
            assert ch_by_id[builtin]["dispatch_mode"] == "manual_review"

        # 2) Configure `actor_radar` as auto_push with strict safety filters, and custom `ltx_cracked` as manual_review
        u1 = client.put(
            "/api/v1/pool/channels",
            headers=hdrs,
            json={
                "channel": "actor_radar",
                "dispatch_mode": "auto_push",
                "auto_push_filters": {
                    "blocked_keywords": ["广告推广"],
                    "skip_compilations": True,
                    "max_per_run": 2,
                    "require_links": True,
                },
            },
        )
        assert u1.status_code == 200, u1.text
        assert u1.json()["channel"]["dispatch_mode"] == "auto_push"

        u2 = client.put(
            "/api/v1/pool/channels/ltx_cracked",
            headers=hdrs,
            json={"name": "LTX 破解洗版池", "dispatch_mode": "manual_review"},
        )
        assert u2.status_code == 200, u2.text
        assert u2.json()["channel"]["channel"] == "ltx_cracked"
        assert u2.json()["channel"]["dispatch_mode"] == "manual_review"

        # 3) Ingest 6 items into auto_push channel `actor_radar`:
        #    - SSIS-101 & SSIS-102 pass all filters -> auto-promoted to wanted + emit on_wanted!
        #    - SSIS-103 exceeds max_per_run=2 -> stays new
        #    - SSIS-104 is a compilation ("4時間 BEST 合集") -> stays new
        #    - SSIS-105 has no links (require_links=True) -> stays new
        #    - SSIS-106 matches blocked keyword -> filtered out
        mag = lambda ck, h: f"magnet:?xt=urn:btih:{h * 40}&dn={ck}-4K.mp4&xl=8000000000"
        imp_auto = client.post(
            "/api/v1/pool/import-batch",
            headers=hdrs,
            json={
                "source_channel": "actor_radar",
                "items": [
                    {"number": "SSIS-101", "title": "新作一", "links": [mag("SSIS-101", "1")]},
                    {"number": "SSIS-102", "title": "新作二", "links": [mag("SSIS-102", "2")]},
                    {"number": "SSIS-103", "title": "新作三超上限", "links": [mag("SSIS-103", "3")]},
                    {"number": "SSIS-104", "title": "4時間 BEST 合集", "links": [mag("SSIS-104", "4")]},
                    {"number": "SSIS-105", "title": "暂无磁链的新片", "links": []},
                    {"number": "SSIS-106", "title": "广告推广垃圾帖", "links": [mag("SSIS-106", "6")]},
                ],
            },
        )
        assert imp_auto.status_code == 200, imp_auto.text
        adata = imp_auto.json()
        assert adata["auto_pushed"] == 2
        assert adata["auto_pushed_keys"] == ["SSIS-101", "SSIS-102"]
        assert adata["skipped_filtered"] == 1
        by_ck = {r["canonical_key"]: r for r in adata["results"]}
        assert by_ck["SSIS-101"]["status"] == "wanted" and by_ck["SSIS-101"].get("auto_pushed") is True
        assert by_ck["SSIS-102"]["status"] == "wanted" and by_ck["SSIS-102"].get("auto_pushed") is True
        assert by_ck["SSIS-103"]["status"] == "new" and by_ck["SSIS-103"].get("auto_push_skipped") == "max_per_run_reached"
        assert by_ck["SSIS-104"]["status"] == "new" and by_ck["SSIS-104"].get("auto_push_skipped") == "filtered_compilation"
        assert by_ck["SSIS-105"]["status"] == "new" and by_ck["SSIS-105"].get("auto_push_skipped") == "missing_required_links"
        assert [ev["canonical_key"] for ev in wanted_events] == ["SSIS-101", "SSIS-102"]

        # 4) Ingest 3 items into manual_review custom sub-pool `ltx_cracked` -> all remain pending (`new`)
        imp_man = client.post(
            "/api/v1/pool/import-batch",
            headers=hdrs,
            json={
                "source_channel": "ltx_cracked",
                "items": [
                    {"number": "IPX-501", "title": "破解一号", "version_tags": ["破解", "中字"], "links": [mag("IPX-501", "a")]},
                    {"number": "IPX-502", "title": "破解二号", "version_tags": ["破解", "4K"], "links": [mag("IPX-502", "b")]},
                    {"number": "IPX-503", "title": "不感兴趣的三号"},
                ],
            },
        )
        assert imp_man.status_code == 200, imp_man.text
        assert imp_man.json()["auto_pushed"] == 0
        assert imp_man.json()["inserted_new"] == 3

        ltx_items = client.get("/api/v1/pool/items?source_channel=ltx_cracked", headers=hdrs).json()["items"]
        id_by_ck = {x["canonical_key"]: int(x["id"]) for x in ltx_items}
        assert all(x["state"] == "new" for x in ltx_items)

        # 5) Batch-decide: multi-select IPX-501 & IPX-502 -> want + trigger_action mock_115:push_115
        bd_want = client.post(
            "/api/v1/pool/items/batch-decide",
            headers=hdrs,
            json={
                "item_ids": [id_by_ck["IPX-501"], id_by_ck["IPX-502"]],
                "decision": "want",
                "trigger_action": "mock_115:push_115",
            },
        )
        assert bd_want.status_code == 200, bd_want.text
        bw = bd_want.json()
        assert bw["succeeded"] == 2 and bw["failed"] == 0
        assert len(bw["receipts"]) == 2
        assert all(r["ok"] and r["action_triggered"] == "mock_115:push_115" and r["action_result"]["ok"] for r in bw["receipts"])
        assert [c["canonical_key"] for c in pushed_115_calls] == ["IPX-501", "IPX-502"]

        # Batch tombstone IPX-503
        bd_tomb = client.post(
            "/api/v1/pool/items/batch-decide",
            headers=hdrs,
            json={"item_ids": [id_by_ck["IPX-503"]], "decision": "tombstone", "reason": "batch_skip"},
        )
        assert bd_tomb.status_code == 200 and bd_tomb.json()["succeeded"] == 1
        tombs = client.get("/api/v1/pool/tombstones", headers=hdrs).json()["items"]
        assert any(t["canonical_key"] == "IPX-503" for t in tombs)


def test_mcp_plugin_cocreation_and_host_api_full_loop(tmp_path: Path) -> None:
    app = _make_app(tmp_path, allow_plugin_write=False)
    ctx = app.state.ctx
    # Configure scraper proxy to verify api.get_http_client inherits ProxyRouter
    ctx.proxy_router.cfg = ProxyChannelsConfig(scraper_proxy="http://127.0.0.1:7890")

    with TestClient(app) as client:
        hdrs = _setup_admin(client)
        t_read = client.post("/api/v1/auth/tokens", headers=hdrs, json={"name": "ai-read", "scope": "read"}).json()["token"]
        t_admin = client.post("/api/v1/auth/tokens", headers=hdrs, json={"name": "ai-admin", "scope": "admin"}).json()["token"]

        # 1) External AI queries `get_plugin_sdk_spec` using read token
        spec_resp = _mcp_call(client, t_read, "get_plugin_sdk_spec", {}, req_id=1)
        spec_data = spec_resp["result"]["structuredContent"]
        assert spec_data["ok"] is True
        assert spec_data["plugin_write_enabled"] is False
        method_names = {m["name"] for m in spec_data["host_api_methods"]}
        assert {
            "api.register_action",
            "api.on_event",
            "api.ingest_pool",
            "api.register_schedule",
            "api.get_http_client",
            "api.get_resources",
        }.issubset(method_names)
        assert any("password" in rule for rule in spec_data["security_rules"])
        assert "manifest.json" in spec_data["example_sources_and_actions_plugin"]

        demo_manifest = {
            "id": "demo_ltx",
            "name": "Demo LTX 破解抓取与 115 推送",
            "version": "1.0.0",
            "slot": "sources",
            "description": "通过 MCP 自然语言共创生成的自定义插件",
            "entry": "plugin.py",
            "config_schema": {
                "type": "object",
                "properties": {
                    "cookie_115": {"type": "string", "title": "115 Cookie", "format": "password"},
                },
            },
            "actions": [{"id": "push_115", "label": "推送 115 离线"}],
            "hooks": ["on_wanted"],
        }
        demo_plugin_py = """
EVENTS = []

def setup(api):
    def poll_ltx():
        with api.get_http_client(channel="scraper_proxy", target_url="https://javdb.com/") as hc:
            client_type = type(hc).__name__
        res = api.ingest_pool(
            [
                {
                    "number": "PRED-901",
                    "title": "PRED-901 破解无码高清版",
                    "version_tags": ["破解", "4K"],
                    "ingest_note": "来自 demo_ltx 自动抓取",
                    "links": [
                        "magnet:?xt=urn:btih:dddddddddddddddddddddddddddddddddddddddd&dn=PRED-901-UC-4K.mp4&xl=9000000000"
                    ],
                }
            ],
            channel="custom:demo_ltx",
        )
        return {
            "summary": f"demo_ltx 抓取入池 {res['inserted_new']} 条，自动推送 {res.get('auto_pushed', 0)} 条",
            "affected": res["inserted_new"],
            "client_type": client_type,
            "auto_pushed": res.get("auto_pushed", 0),
        }

    def push_115(payload):
        ck = payload.get("canonical_key", "")
        resources = api.get_resources(ck, limit=5)
        EVENTS.append({"action": "push_115", "ck": ck, "links": len(resources)})
        return {"ok": True, "canonical_key": ck, "resources_found": len(resources)}

    api.register_schedule(
        "demo_ltx_poll",
        poll_ltx,
        sla_minutes=720,
        schedule_mode="night_only",
        name="Demo LTX 定时抓取",
    )
    api.register_action("push_115", push_115)
    api.on_event("on_wanted", lambda ev: push_115(ev) if ev.get("channel") == "custom:demo_ltx" else None)
"""

        # 2) Default switch OFF -> write_plugin_draft MUST be denied (-32003 PermissionError)!
        denied = _mcp_call(
            client,
            t_admin,
            "write_plugin_draft",
            {"plugin_id": "demo_ltx", "manifest": demo_manifest, "plugin_py": demo_plugin_py, "dry_run": False, "confirm": True},
            req_id=2,
        )
        assert "error" in denied and denied["error"]["code"] == -32003
        assert not (tmp_path / "plugins" / "demo_ltx").exists()

        # 3) Enable switch -> test security guards (path traversal & missing format='password')
        ctx.settings.mcp_allow_plugin_write = True

        bad_slug = _mcp_call(
            client,
            t_admin,
            "write_plugin_draft",
            {"plugin_id": "../escape", "manifest": demo_manifest, "plugin_py": demo_plugin_py, "dry_run": False, "confirm": True},
            req_id=3,
        )
        assert "error" in bad_slug

        bad_secret_manifest = {
            **demo_manifest,
            "config_schema": {"type": "object", "properties": {"cookie_115": {"type": "string", "title": "明文漏洞"}}},
        }
        bad_sec = _mcp_call(
            client,
            t_admin,
            "write_plugin_draft",
            {"plugin_id": "demo_ltx", "manifest": bad_secret_manifest, "plugin_py": demo_plugin_py, "dry_run": True},
            req_id=4,
        )
        assert "error" in bad_sec and "password" in bad_sec["error"]["message"]

        # 4) Mandatory dry_run preview -> ZERO files written yet!
        dry = _mcp_call(
            client,
            t_admin,
            "write_plugin_draft",
            {"plugin_id": "demo_ltx", "manifest": demo_manifest, "plugin_py": demo_plugin_py},
            req_id=5,
        )["result"]["structuredContent"]
        assert dry["dry_run"] is True and dry["requires_confirm"] is True
        assert not (tmp_path / "plugins" / "demo_ltx").exists()

        # 5) Confirmed write -> writes strictly into tmp_path/plugins/demo_ltx/
        written = _mcp_call(
            client,
            t_admin,
            "write_plugin_draft",
            {
                "plugin_id": "demo_ltx",
                "manifest": demo_manifest,
                "plugin_py": demo_plugin_py,
                "dry_run": False,
                "confirm": True,
            },
            req_id=6,
        )["result"]["structuredContent"]
        assert written["ok"] is True and written["written"] is True
        assert (tmp_path / "plugins" / "demo_ltx" / "manifest.json").is_file()
        assert (tmp_path / "plugins" / "demo_ltx" / "plugin.py").is_file()

        # 6) Sandbox test via MCP `test_plugin_sandbox` (dry-runs schedule without polluting live pool!)
        sb = _mcp_call(
            client,
            t_admin,
            "test_plugin_sandbox",
            {"plugin_id": "demo_ltx", "schedule_job_id": "demo_ltx_poll"},
            req_id=7,
        )["result"]["structuredContent"]
        assert sb["ok"] is True, sb
        assert sb["registered_schedules"] == ["demo_ltx_poll"]
        assert sb["registered_actions"] == ["push_115"]
        assert sb["callback_output"]["client_type"] == "Client"
        assert len(sb["sandbox_ingest_calls"]) == 1
        # Live pool was NOT polluted by sandbox dry-run!
        assert client.get("/api/v1/pool/items?source_channel=custom:demo_ltx", headers=hdrs).json()["total"] == 0

        # 7) Hot reload via MCP `reload_plugins` -> activates live actions, hooks & Caretaker schedule!
        rel = _mcp_call(client, t_admin, "reload_plugins", {}, req_id=8)["result"]["structuredContent"]
        assert rel["ok"] is True
        assert "demo_ltx_poll" in rel["registered_schedules"]
        assert "demo_ltx:push_115" in rel["registered_actions"]

        # 8) Configure `custom:demo_ltx` sub-pool to auto_push & run the Caretaker-registered plugin schedule!
        client.put(
            "/api/v1/pool/channels/custom:demo_ltx",
            headers=hdrs,
            json={"name": "Demo LTX 破解子池", "dispatch_mode": "auto_push"},
        )
        run_job = client.post("/api/v1/caretaker/jobs/demo_ltx_poll/run", headers=hdrs)
        assert run_job.status_code == 200, run_job.text
        rj = run_job.json()
        assert rj["ok"] is True
        assert rj["stats"]["auto_pushed"] == 1

        # Verify item entered live pool as `wanted`, sniffed link persisted, and plugin `api.get_resources` reads it!
        live_items = client.get("/api/v1/pool/items?source_channel=custom:demo_ltx", headers=hdrs).json()["items"]
        assert len(live_items) == 1
        assert live_items[0]["canonical_key"] == "PRED-901"
        assert live_items[0]["state"] == "wanted"

        act_res = client.post(
            "/api/v1/plugins/demo_ltx/actions/push_115",
            headers=hdrs,
            json={"payload": {"canonical_key": "PRED-901"}},
        )
        assert act_res.status_code == 200, act_res.text
        assert act_res.json()["result"]["resources_found"] == 1

        # Verify plugin schedule shows up in Caretaker Digest with category='plugin' and state='healthy'
        dig = client.get("/api/v1/caretaker/digest", headers=hdrs).json()
        demo_job = next((j for j in dig["jobs"] if j["job_id"] == "demo_ltx_poll"), None)
        assert demo_job is not None
        assert demo_job["category"] == "plugin"
        assert demo_job["state"] == "healthy"
