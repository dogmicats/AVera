"""Exercise the same MCP grant and authenticated HTTP router used by an external client."""
from __future__ import annotations

import json

import pytest

from server.mcp.capabilities import GROUPS, NEW
from server.mcp.server import MCP_TOOLS
from test_audit_hardening_batch_b import api
from test_download_center import HINT, put
from test_mcp_plugin_identity import _rpc


READ = set("""
search_smart get_item_detail get_actor_profile get_taste_profile inspect_scrape_diagnostics test_scraper_rules
get_caretaker_digest get_sanitized_incident get_plugin_sdk_spec query_catalog_advanced list_libraries_and_groups
get_client_context find_upgrade_and_dedup list_plugins get_access_guide search_library list_my_saved
get_my_progress list_continue_watching inspect_item_features browse_creators list_my_collections
list_subscription_pool read_subscriptions list_drama_updates get_download_queue get_download_receipts
inspect_offline_catalog list_background_jobs check_library_health
list_catalog_tags list_personal_updates get_viewing_summary get_related_items
""".split())
CURATE = set("""
manage_collections manage_wanted trigger_caretaker_job present_to_client manage_subscriptions search_and_fetch_subtitles
set_my_mark set_my_rating pause_download mark_drama_seen
""".split())
ADMIN = set("""
fix_item_match update_scraper_config write_plugin_draft test_plugin_sandbox reload_plugins run_housekeeping_preview
configure_plugin invoke_plugin_action
""".split())
KEY = "ALLOW-001"


def _grant(api, role, uid=2):
    issued = api.ctx.auth.create_scoped_token(uid, "local-demo", "mcp:" + role)
    return {"Authorization": "Bearer " + issued["token"]}


def test_exact_capability_sets_filter_before_discovery_and_execution(api):
    assert {s["name"] for s in MCP_TOOLS} == READ | CURATE | ADMIN
    all_tools = [name for g in GROUPS for name in g["tools"]]
    assert len(set(all_tools)) == len(all_tools) == len(MCP_TOOLS) == 52
    assert set(all_tools) == READ | CURATE | ADMIN
    for level, names in (("read", READ), ("curate", CURATE), ("admin", ADMIN)):
        assert {t for g in GROUPS if g["level"] == level for t in g["tools"]} == names
    for scope, expected in (("read", READ), ("curate", READ | CURATE), ("admin", READ | CURATE | ADMIN)):
        headers = _grant(api, scope, 1)
        client = api.client
        data = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
        assert data.status_code == 200 and "no-store" in data.headers["Cache-Control"]
        assert {t["name"] for t in data.json()["result"]["tools"]} == expected
        guide = client.get("/api/v1/mcp/capabilities", headers=headers)
        assert {t for g in guide.json()["groups"] for t in g["tools"]} == expected
        for forbidden in (READ | CURATE | ADMIN) - expected:
            assert _rpc(client, forbidden, {}, headers)["error"]["code"] == -32003
        for method, path in (("GET", "/api/v1/auth/me"), ("GET", "/api/v1/libraries"),
                             ("PUT", "/api/v1/mcp/settings"), ("GET", "/api/v1/downloads"),
                             ("GET", "/api/v1/plugins"), ("POST", "/api/v1/auth/tokens")):
            assert client.request(method, path, json={}, headers=headers).status_code == 403, path
        assert not api.ctx.settings.mcp_allow_plugin_write
    assert api.client.get("/api/v1/mcp/capabilities").status_code == 401


def _sensitive_fixture(api):
    with api.ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET actors_json=?,tags_json=? WHERE canonical_key='DENY-002'",
                  (json.dumps(["NotAvailable"]), json.dumps(["NeverVisible"])))
        c.execute("UPDATE catalog_items SET actors_json=? WHERE canonical_key=?", (json.dumps(["PublicActor"]), KEY))
        c.execute("UPDATE catalog_sources SET version_tags_json='[\"private-quality\"]' WHERE library_key='forbidden'")
        c.execute("UPDATE catalog_items SET poster_path='/obscure/do-not-print/c.jpg' WHERE canonical_key=?", (KEY,))
        c.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                  "VALUES('hidden-test','secret group','private','','')")
        c.execute("INSERT INTO group_members(group_id,item_id) SELECT id,? FROM smart_groups WHERE group_key='hidden-test'",
                  (api.items["SHARED-003"],))
    with api.ctx.db.user_db() as c:
        c.executemany("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(?,?,'now')",
                      [(2, KEY), (2, "DENY-002"), (2, "SHARED-003"), (1, "DENY-002")])
        c.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at,plays) "
                  "VALUES(2,?,60,240,'2026-01-01',2)", (KEY,))
        c.execute("INSERT INTO caretaker_incidents(job_id,severity,title,reason_human,impact_scope,created_at,updated_at) "
                  "VALUES('ai_warmup','degraded','sample','/do-not-print/path/','only','now','now')")
        incident = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    return incident


def test_read_tools_work_on_real_services_without_side_effects_or_leaks(api, monkeypatch):
    incident = _sensitive_fixture(api)
    auth = _grant(api, "read")
    task = put(api.ctx, uid=2, ck=KEY)
    def never(*args, **kwargs):
        pytest.fail("read tool must not trigger maintenance, rendering, or provider access")
    monkeypatch.setattr(api.ctx.palettes, "get_or_extract", never)
    monkeypatch.setattr(api.ctx.pool, "reconcile_fulfilled", never)
    monkeypatch.setattr(api.ctx.caretaker, "evaluate_sla_watchdog", never)
    monkeypatch.setattr(api.ctx.vision, "build_actor_wardrobe", never)
    options = {name: {"canonical_key": KEY} for name in (
        "get_item_detail", "get_my_progress", "inspect_item_features", "test_scraper_rules", "get_related_items")}
    options.update(search_library={"query": "needle"}, query_catalog_advanced={"query": "needle"},
                   search_smart={"query": "needle"}, get_actor_profile={"actor_name": "PublicActor"},
                   get_download_receipts={"task_id": task["task_id"]}, get_sanitized_incident={"incident_id": incident})
    results = {}
    for name in sorted(READ):
        reply = _rpc(api.client, name, options.get(name, {}), auth)
        assert "error" not in reply, (name, reply)
        raw = json.dumps(reply, ensure_ascii=False)
        for private in ("SHARED-003", "DENY-002", "NeverVisible", "NotAvailable", "secret group", "private-quality",
                        "do-not-print", "forbidden", "magnet:?", "file_path", "source_path", "account_ref", "https://"):
            assert private not in raw, (name, private)
        results[name] = reply
    assert results["get_actor_profile"]["film_count"] == 1
    assert results["inspect_item_features"]["online"] == 1
    assert results["list_continue_watching"]["items"][0]["position"] == 60
    assert results["get_download_receipts"]["items"][0]["event"] == "selected"
    assert results["get_my_progress"]["favorite"]
    assert results["list_my_saved"]["total"] == 1
    assert results["query_catalog_advanced"]["total"] == results["search_library"]["total"] == 1
    assert len(results["check_library_health"]["libraries"]) == 1
    rest = api.client.get("/api/v1/catalog/items", headers=auth, params={"group_key": "hidden-test"})
    assert rest.is_success and "SHARED-003" not in rest.text and "urls" not in rest.text
    for key in ("SHARED-003", "DENY-002"):
        assert _rpc(api.client, "get_item_detail", {"canonical_key": key}, auth)["error"]["code"] == -32003


def test_curate_idempotent_personal_writes_and_receipts(api):
    c, ctx = api.client, api.ctx
    headers = _grant(api, "curate")
    read = _grant(api, "read")
    other = _grant(api, "curate", 1)
    data = dict(canonical_key=KEY, mark="later", previous=False, selected=True)
    assert _rpc(c, "set_my_mark", data, headers)["changed"]
    assert not _rpc(c, "set_my_mark", data, headers)["changed"]
    assert _rpc(c, "get_my_progress", {"canonical_key": KEY}, read)["later"]
    assert not _rpc(c, "get_my_progress", {"canonical_key": KEY}, other)["later"]
    assert _rpc(c, "set_my_mark", {**data, "canonical_key": "DENY-002"}, headers)["error"]["code"] == -32003
    assert _rpc(c, "set_my_mark", {**data, "user_id": 1}, headers)["error"]
    score = dict(canonical_key=KEY, previous=0, score=4)
    assert _rpc(c, "set_my_rating", score, headers)["score"] == 4
    assert _rpc(c, "set_my_rating", {**score, "score": 2}, headers)["error"]
    assert _rpc(c, "get_my_progress", {"canonical_key": KEY}, read)["score"] == 4
    task = put(ctx, uid=2, ck=KEY)
    pause = dict(task_id=task["task_id"], revision=task["revision"])
    assert _rpc(c, "pause_download", pause, other)["error"]
    assert _rpc(c, "pause_download", pause, headers)["paused"]
    assert _rpc(c, "pause_download", pause, headers)["error"]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO drama_tracking(user_id,series_key,series_json,following,unread_json,revision) "
                   "VALUES(2,'regular','{}',1,'[2,3]',4)")
    info = dict(key="regular", revision=4)
    assert not _rpc(c, "mark_drama_seen", info, other)["ok"]
    assert not _rpc(c, "mark_drama_seen", {**info, "revision": 3}, headers)["ok"]
    assert _rpc(c, "mark_drama_seen", info, headers)["ok"]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT unread_json FROM drama_tracking WHERE user_id=2").fetchone()[0] == "[]"
    assert set(NEW) - READ == {"mark_drama_seen", "set_my_mark", "set_my_rating", "pause_download"}


def test_blocked_actions_no_network_secret_echo_or_mcp_escalation(api):
    client = api.client
    token = _grant(api, "admin", 1)
    for tool, data in (
        ("configure_plugin", {"plugin_id": "download_bridge", "config": {"to_other": "https://private.invalid/"}}),
        ("invoke_plugin_action", {"plugin_id": "download_bridge", "action_id": "send", "payload": {"links": [HINT]}}),
        ("invoke_plugin_action", {"plugin_id": "custom", "action_id": "overview", "payload": {"arg": [{"token": "no-echo"}]}}),
        ("search_and_fetch_subtitles", {"canonical_key": KEY, "action": "translate"}),
        ("trigger_caretaker_job", {"job_id": "external-runtime"}),
        ("get_download_receipts", {"task_id": "invalid"}),
    ):
        out = _rpc(client, tool, data, token)
        assert "error" in out and "no-echo" not in str(out) and HINT not in str(out)
    assert not _rpc(client, "trigger_caretaker_job", {"job_id": "file_organizer"}, token)["executed"]
    assert not _rpc(client, "get_download_queue", {}, token)["items"]

def test_direct_owner_only_history_cannot_clobber_later_choices(api):
    c = api.client
    token = _grant(api, "curate")
    path = "/api/v1/mcp/history"
    assert not c.get(path, headers=api.viewer).json()["items"]
    for mark in ("favorite", "later"):
        data = dict(canonical_key=KEY, mark=mark, previous=False, selected=True)
        assert _rpc(c, "set_my_mark", data, token)["changed"]
    assert _rpc(c, "set_my_rating", dict(canonical_key=KEY, score=3, previous=0), token)["score"] == 3
    assert not c.get(path, headers=api.admin).json()["items"]
    assert c.get(path, headers=token).status_code == 403
    rows = c.get(path, headers=api.viewer).json()["items"]
    assert len(rows) == 3 and all(r["can_undo"] for r in rows)
    def undo(row, auth):
        return c.post(f"{path}/{row['id']}/undo", headers=auth, json={})
    assert undo(rows[1], token).status_code == 403
    assert undo(rows[1], api.admin).status_code == 409
    assert undo(rows[1], api.viewer).is_success
    assert undo(rows[1], api.viewer).status_code == 409
    # A newer manual edit, even back to the identical value, wins.
    for score in (4, 3):
        api.ctx.discovery.set_rating(KEY, score, user_id=2)
    assert undo(rows[0], api.viewer).status_code == 409
    assert undo(rows[2], api.viewer).is_success
    personal = _rpc(c, "get_my_progress", dict(canonical_key=KEY), token)
    assert personal["score"] == 3 and not personal["later"] and not personal["favorite"]
    for n in range(25):
        data = dict(previous=3 if n == 0 else (n-1) % 2 + 1, score=n % 2 + 1, canonical_key=KEY)
        assert _rpc(c, "set_my_rating", data, token)["changed"]
    kept = c.get(path, headers=api.viewer).json()["items"]
    assert len(kept) == 20 and sum(x["can_undo"] for x in kept) == 1


def test_catalog_tags_distinct_private_labels_and_real_watch_time(api):
    with api.ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET runtime_sec=1500,tags_json='[\"comedy\"]',"
                     "actors_json='[\"Studio Sample\"]' WHERE canonical_key=?", (KEY,))
    with api.ctx.db.user_db() as c:
        c.execute("INSERT INTO personal_tags(user_id,canonical_key,name,updated_at) VALUES(2,?,'mine only','now')", (KEY,))
        import datetime
        for uid, ck, source, seconds in ((2, KEY, 'real', 63), (1, KEY, 'real', 7),
                                        (2, 'DENY-002','real',18), (2, KEY, 'test', 150)):
            c.execute("INSERT INTO stats_daily(user_id,date,canonical_key,scope,secs) VALUES(?,?,?,?,?)",
                      (uid, datetime.date.today().isoformat(), ck, source, seconds))
    auth = _grant(api, "read")
    def use(name, **args):
        return _rpc(api.client, name, args, auth)
    labels = use("list_catalog_tags")
    assert labels["items"] == [{"name": "comedy", "works": 1}]
    assert use("get_viewing_summary")["seconds"] == 63
    search = dict(query="Studio needle", unwatched_only=True, tag="comedy", max_minutes=26)
    assert use("query_catalog_advanced", **search)["items"][0]["canonical_key"] == KEY
    assert use("query_catalog_advanced", **{**search, "max_minutes": 21})["total"] == 0

def test_public_http_inventory_has_no_unreviewed_methods(api):
    from tools.check_mcp_surface import verify
    table = verify(api.client.app)
    assert table["GET /api/v1/downloads/activity"]["access"] == "owner"
    for route in (
        "POST /api/user/radar/cover-recovery",
        "GET /api/v1/cloud-permissions/{key}",
        "PUT /api/v1/cloud-permissions/{key}",
        "GET /api/v1/cloud-permissions/{key}/sources",
        "POST /api/v1/cloud-permissions/{key}/prepare",
        "POST /api/v1/cloud-permissions/{key}/read",
        "GET /api/v1/cloud-permissions/{key}/wash",
        "POST /api/v1/cloud-permissions/{key}/wash",
        "GET /api/v1/local-copies/batch-history", "GET /api/v1/scraper/quality-check",
        "POST /api/v1/items/{item_id}/scrape-preview", "POST /api/v1/items/{item_id}/scrape-apply",
        "POST /api/v1/radar/check-selected", "POST /api/v1/downloads/work-status",
        "POST /api/v1/downloads/rotation", "POST /api/v1/downloads/tasks/{task_id}/alternatives",
        "POST /api/v1/downloads/review-batch", "POST /api/v1/downloads/review/batch",
        "POST /api/v1/local-copies/{job_id}/unlock", "POST /api/v1/source-review/batch",
        "POST /api/v1/catalog/sources/{source_id}/correction-apply", "POST /api/v1/catalog/corrections/{op_id}/undo",
        "POST /api/v1/creator-maintenance/claim", "POST /api/v1/scraper/sources/enable-new",
    ):
        assert table[route]["access"] == "owner" and not table[route]["tools"]
    assert table["POST /api/v1/downloads/providers/{provider}/login"]["access"] == "owner"
    assert table["PUT /api/v1/mcp/settings"]["access"] == "blocked"
    assert table["GET /api/v1/media/play/{source_id}"]["access"] == "blocked"
    assert table["POST /api/v1/downloads/tasks/{task_id}"]["tools"] == ["pause_download"]
    assert table["GET /api/v1/mcp/history"]["access"] == "owner"
    for route in ("GET /api/v1/update/server", "POST /api/v1/update/server", "POST /api/v1/update/enrollment",
                  "PUT /api/v1/network/home", "GET /api/v1/creators/cn-feed", "GET /api/v1/creators/discover/stream",
                  "GET /api/v1/update/client/android", "GET /api/v1/update/client/android/{digest}",
                  "GET /api/user/update/harmony/{digest}", "HEAD /api/user/update/harmony/{digest}",
                  "GET /api/v1/gallery/images/{iid}/{pid}", "GET /api/v1/pool/art/{item_id}/{token}",
                  "GET /api/user/story/{item_id}/clip/{idx}", "HEAD /api/user/story/{item_id}/clip/{idx}"):
        assert table[route]["access"] == "blocked" and not table[route]["tools"]
    for route in ("POST /api/v1/gallery/first-pictures", "POST /api/v1/gallery/tag-existing",
                  "POST /api/v1/gallery/maintenance",
                  "POST /api/v1/preview-limits",
                  "GET /api/v1/creators/unassigned-folders", "POST /api/v1/shorts/feedback/withdraw",
                  "POST /api/v1/downloads/tasks/{task_id}/remote-cancel", "POST /api/v1/downloads/retarget/confirm",
                  "POST /api/v1/pool/intake/sync", "POST /api/v1/pool/items/{item_id}/sniff",
                  "POST /api/v1/subtitles/translation/{item_id}", "POST /api/v1/media/play/{source_id}/facts",
                  "POST /api/v1/items/{item_id}/sources/{source_id}/remove"):
        assert table[route]["access"] == "owner" and not table[route]["tools"]
    for name in ("list", "restore"):
        rule = table[f"POST /api/v1/hidden-metadata/{name}"]
        assert rule["access"] == "owner" and not rule["tools"]


def test_admin_preview_binds_contents_subject_and_no_implicit_resubmit(api):
    owner = _grant(api, "admin", 1)
    c = api.client
    assert c.put("/api/v1/mcp/settings", headers=api.admin, json={"allow_plugin_write": True}).is_success
    sample = {"plugin_id": "unit-preview", "manifest": {"id": "unit-preview", "name": "Unit", "slot": "actions"},
              "plugin_py": "def setup(api): pass"}
    change = dict(dry_run=False, confirm=True)
    def run(**opts):
        return _rpc(c, "write_plugin_draft", {**sample, **opts}, owner)
    assert "error" in run(**change)
    assert run()["dry_run"]
    assert "error" in run(**change, plugin_py="def setup(api): return 2")
    assert "error" in run(extra_files={"MANIFEST.json": "{}"})
    assert "error" in run(extra_files={"../neighbor": "hello"})
    root = api.ctx.settings.plugins_dir / sample["plugin_id"]
    assert not root.exists()
    assert run()["dry_run"] and run(**change)["written"]
    assert (root / "plugin.py").read_text() == sample["plugin_py"]
    assert "error" in run(**change)
    assert run()["dry_run"]
    (root / "plugin.py").write_text("def setup(api): return 3", encoding="utf8")
    assert "error" in run(**change)
    assert (root / "plugin.py").read_text().endswith("3")


def test_concurrent_admin_confirmation_cannot_restore_old_permission_or_borrow_preview(api):
    c = api.client
    route = "/api/v1/mcp/settings"
    auth, other = _grant(api, "admin", 1), _grant(api, "admin", 1)
    sample = {"plugin_id": "confirm-owner", "manifest": {"id": "confirm-owner", "slot": "actions", "name": "One"},
              "plugin_py": "def setup(api): pass"}
    confirm = dict(dry_run=False, confirm=True)

    def run(grant, **opts):
        return _rpc(c, "write_plugin_draft", {**sample, **opts}, grant)

    def update(value, prev):
        return c.put(route, headers=api.admin, json={"allow_plugin_write": value, "previous": prev})

    first = c.get(route, headers=api.admin)
    assert first.is_success and "no-store" in first.headers["cache-control"]
    now = first.json()
    assert not now["env_locked"] and not now["allow_plugin_write"]
    assert update("false", now["revision"]).status_code == 400
    granted = update(True, now["revision"]).json()
    assert granted["allow_plugin_write"] and run(auth)["dry_run"]
    assert "error" in run(other, **confirm)
    off = update(False, granted["revision"]).json()
    assert not off["allow_plugin_write"]
    assert update(True, now["revision"]).status_code == 409
    assert update(True, off["revision"]).is_success
    assert "error" in run(auth, **confirm)
    assert not (api.ctx.settings.plugins_dir / sample["plugin_id"]).exists()
    assert run(auth)["dry_run"] and run(auth, **confirm)["written"]
    api.ctx.settings.mcp_allow_plugin_write = True
    assert c.put(route, headers=api.admin, json={"allow_plugin_write": False}).status_code == 409
