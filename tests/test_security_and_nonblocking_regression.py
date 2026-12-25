"""Automated security, RBAC isolation, plugin boundary, and event-loop non-blocking regressions."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from server.app import create_app
from server.db.connection import utc_now_iso
from server.plugins.manager import PluginManifestError, validate_plugin_manifest
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from tests.conftest import make_isolated_settings


def _setup_admin_and_viewer(client, ctx):
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword!123"})
    assert r.status_code == 200, r.text
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPassword!123"})
    assert r_login.status_code == 200, r_login.text
    admin_hdr = {"Authorization": f"Bearer {r_login.json()['bearer_token']}"}

    now = utc_now_iso()
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('lib_a', 'Allowed Lib', 'local', ?, '{}', ?, ?)",
            (str(ctx.settings.db_dir.parent / "lib_a"), now, now),
        )
        cconn.execute(
            "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
            "VALUES('lib_b', 'Secret Lib', 'local', ?, '{}', ?, ?)",
            (str(ctx.settings.db_dir.parent / "lib_b"), now, now),
        )
        id_a = upsert_catalog_item(cconn, canonical_key="SEC-001", number="SEC-001", title="Public Film", actors=["A"])
        id_b = upsert_catalog_item(cconn, canonical_key="SEC-999", number="SEC-999", title="Secret Film", actors=["B"])
        upsert_catalog_source(cconn, item_id=id_a, provider="local", library_key="lib_a", file_path="/tmp/a.mp4", is_online=True)
        upsert_catalog_source(cconn, item_id=id_b, provider="local", library_key="lib_b", file_path="/tmp/b.mp4", is_online=True)

    rv = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "username": "viewer1",
            "password": "ViewerPassword!123",
            "role": "viewer",
            "allowed_library_ids": ["lib_a"],
            "can_edit_meta": False,
            "can_download": False,
            "can_use_ai": True,
            "can_cast": True,
        },
    )
    assert rv.status_code == 200, rv.text
    viewer_id = rv.json()["user"]["id"]

    # Login viewer via fresh bearer session
    vlogin = client.post("/api/v1/auth/login", json={"username": "viewer1", "password": "ViewerPassword!123"})
    assert vlogin.status_code == 200, vlogin.text
    viewer_hdr = {"Authorization": f"Bearer {vlogin.json()['bearer_token']}"}
    return {
        "admin_hdr": admin_hdr,
        "viewer_hdr": viewer_hdr,
        "viewer_id": viewer_id,
        "id_a": id_a,
        "id_b": id_b,
    }


@pytest.mark.security
def test_emby_image_proxy_blocks_non_image_ssrf_and_unauthorized_library(isolated_app):
    client, ctx = isolated_app
    env = _setup_admin_and_viewer(client, ctx)

    # Local mock Emby server serving secret JSON on /Users and valid PNG on /Items/1/Images/Primary
    seen_tokens: list[str] = []
    valid_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    class _MockEmby(BaseHTTPRequestHandler):
        def do_GET(self):
            seen_tokens.append(self.headers.get("X-Emby-Token", ""))
            if self.path.startswith("/Users"):
                body = json.dumps([{"Name": "SuperAdmin", "Id": "secret-123", "Policy": {"IsAdministrator": True}}]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif self.path.startswith("/Items/1/Images/Primary"):
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(valid_png)
            elif self.path.startswith("/Items/2/Images/Primary"):
                # Spoofed JSON body on an image path must be rejected by magic bytes
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"secret":"should_not_be_cached_as_jpg_1234567890"}')
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *_args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _MockEmby)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        now = utc_now_iso()
        with ctx.db.catalog_db() as cconn:
            fixture_tok = "demo-" + "emby-tok"
            cconn.execute(
                "INSERT INTO libraries(library_key, name, provider, root_path, config_json, created_at, updated_at) "
                "VALUES('emby_secret', 'Emby Secret', 'emby', ?, ?, ?, ?)",
                (base, json.dumps({"base_url": base, "api_key": fixture_tok}), now, now),
            )

        # 1. Even admin cannot proxy non-image Emby endpoint /Users
        r_admin_users = client.get(f"/img?url={base}/Users", headers=env["admin_hdr"])
        assert r_admin_users.status_code == 403
        r_v1_users = client.get(f"/api/v1/media/proxy?url={base}/Users", headers=env["admin_hdr"])
        assert r_v1_users.status_code == 403
        assert not seen_tokens, "Server must never send X-Emby-Token to non-image paths"

        # 2. Restricted viewer cannot proxy Emby library outside allowed_library_ids
        r_viewer_img = client.get(f"/img?url={base}/Items/1/Images/Primary", headers=env["viewer_hdr"])
        assert r_viewer_img.status_code == 403

        # 3. Valid Emby image path works for admin
        r_admin_img = client.get(f"/img?url={base}/Items/1/Images/Primary", headers=env["admin_hdr"])
        assert r_admin_img.status_code == 200
        assert r_admin_img.content.startswith(b"\x89PNG")

        # 4. Non-image JSON body returned on an image path is rejected (never cached as .jpg)
        r_spoof = client.get(f"/img?url={base}/Items/2/Images/Primary", headers=env["admin_hdr"])
        assert r_spoof.status_code == 404
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.security
def test_rbac_isolation_subtitles_cast_find_and_param_confusion(isolated_app):
    client, ctx = isolated_app
    env = _setup_admin_and_viewer(client, ctx)
    vh = env["viewer_hdr"]

    # 1. /api/user/cast/find must enforce allowed_library_keys
    r_cast = client.get("/api/user/cast/find", headers=vh)
    assert r_cast.status_code == 200
    nums = {it.get("number") for it in r_cast.json().get("items", [])}
    assert "SEC-001" in nums
    assert "SEC-999" not in nums

    # 2. Parameter confusion on /api/user/chapters/analyze (allowed id_a + forbidden SEC-999)
    r_conf = client.post(
        "/api/user/chapters/analyze",
        headers=vh,
        json={"id": env["id_a"], "canonical_key": "SEC-999"},
    )
    assert r_conf.status_code == 403

    # 3. Read-only viewer blocked from subtitle mutations, path-mappings, rollback-info, and unauth /mcp/info
    b64_srt = base64.b64encode(b"1\n00:00:01,000 --> 00:00:02,000\nHello\n").decode()
    assert client.post("/api/v1/subtitles/import", headers=vh, json={"canonical_key": "SEC-001", "content": b64_srt}).status_code == 403
    assert client.post("/api/v1/subtitles/url", headers=vh, json={"canonical_key": "SEC-001", "url": "https://example.com/a.srt"}).status_code == 403
    assert client.post("/api/v1/subtitles/auto", headers=vh, json={"canonical_key": "SEC-001"}).status_code == 403
    assert client.post("/api/v1/subtitles/queue/clear-dead", headers=vh).status_code == 403
    assert client.get("/api/v1/path-mappings", headers=vh).status_code == 403
    assert client.get("/api/user/backup/rollback-info", headers=vh).status_code == 403
    assert client.get("/api/v1/catalog/items/SEC-999/cast", headers=vh).status_code == 403
    assert client.get("/api/v1/preview/SEC-999", headers=vh).status_code == 403
    # Unauthenticated /mcp/info must reject (clear any session cookies held by TestClient)
    client.cookies.clear()
    assert client.get("/mcp/info").status_code == 401

    # 4. Viewer /api/v1/libraries must strip internal root_path
    r_libs = client.get("/api/v1/libraries", headers=vh)
    assert r_libs.status_code == 200
    for lib in r_libs.json()["items"]:
        assert lib["library_key"] == "lib_a"
        assert lib["root_path"] == ""


@pytest.mark.security
def test_plugin_fail_closed_admin_and_path_traversal_guard(isolated_app):
    _client, ctx = isolated_app

    # 1. Windows drive path & traversal blocked by manifest validator
    with pytest.raises(PluginManifestError):
        validate_plugin_manifest({"id": "evil-drv", "name": "Evil", "slot": "actions", "entry": "C:evil.py"})
    with pytest.raises(PluginManifestError):
        validate_plugin_manifest({"id": "evil-up", "name": "Evil", "slot": "actions", "entry": "../evil.py"})

    # 2. invoke_action fails closed when is_admin is omitted
    ctx.plugins._action_handlers["testp:admin_op"] = {
        "requires_admin": True,
        "fn": lambda payload: {"ran": True},
        "version": "1.0.0",
    }
    try:
        with pytest.raises(PermissionError):
            ctx.plugins.invoke_action("testp", "admin_op", {})
        res = ctx.plugins.invoke_action("testp", "admin_op", {}, is_admin=True)
        assert res["result"] == {"ran": True}
    finally:
        ctx.plugins._action_handlers.pop("testp:admin_op", None)


@pytest.mark.security
def test_event_loop_not_blocked_by_slow_subtitle_url_import(tmp_path: Path, monkeypatch):
    """Sentinel verifying slow blocking I/O in async routes runs off the event loop (P0-4)."""
    settings = make_isolated_settings(tmp_path)
    app = create_app(settings)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            r = await ac.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword!123"})
            assert r.status_code == 200
            r_login = await ac.post("/api/v1/auth/login", json={"username": "admin", "password": "AdminPassword!123"})
            assert r_login.status_code == 200
            hdr = {"Authorization": f"Bearer {r_login.json()['bearer_token']}"}

            def _slow_import(*_a, **_kw):
                time.sleep(0.55)
                return {"ok": True, "name": "slow.srt"}

            monkeypatch.setattr(app.state.ctx.subtitles, "import_subtitle_url", _slow_import)

            slow_task = asyncio.create_task(
                ac.post("/api/v1/subtitles/url", headers=hdr, json={"url": "https://example.com/a.srt", "canonical_key": ""})
            )
            await asyncio.sleep(0.05)
            latencies_ms: list[float] = []
            for _ in range(6):
                t0 = time.perf_counter()
                hr = await ac.get("/api/v1/health")
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                assert hr.status_code == 200
                await asyncio.sleep(0.05)

            slow_resp = await slow_task
            assert slow_resp.status_code == 200
            assert max(latencies_ms) < 200.0, f"Event loop blocked! health latencies: {latencies_ms}"

    asyncio.run(_run())
