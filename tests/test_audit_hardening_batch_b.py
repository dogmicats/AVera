"""Security Batch B regressions against isolated databases and HTTP transports."""

from __future__ import annotations

import json
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.media import image_proxy
from server.providers.base import upsert_catalog_item, upsert_catalog_source


@pytest.fixture
def api(tmp_path):
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db", assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins", sandbox_mode=True, sandbox_limit=0,
        signing_secret="batch-b-regression-secret-0123456789", cookie_secure=False,
        watchdog_interval_sec=3600, discovery_enabled=False,
    ))
    with TestClient(app) as client:
        credentials = {"username": "admin", "password": "BatchBPassword123!"}
        assert client.post("/api/v1/auth/setup", json=credentials).status_code == 200
        login = client.post("/api/v1/auth/login", json=credentials).json()
        admin = {"Authorization": f"Bearer {login['bearer_token']}"}
        response = client.post("/api/v1/users", headers=admin, json={
            "username": "viewer", "password": "ViewerPassword123!", "role": "viewer",
            "allowed_library_ids": ["allowed"], "can_cast": True, "can_edit_meta": False,
        })
        assert response.status_code == 200, response.text
        uid = int(response.json()["user"]["id"])
        assert uid == 2
        login = client.post("/api/v1/auth/login", json={
            "username": "viewer", "password": "ViewerPassword123!",
        }).json()
        viewer = {"Authorization": f"Bearer {login['bearer_token']}"}
        client.cookies.clear()
        ctx = app.state.ctx
        items, sources = {}, {}
        with ctx.db.catalog_db() as conn:
            for lib in ("allowed", "forbidden"):
                conn.execute(
                    "INSERT INTO libraries(library_key, name, provider, root_path, created_at, updated_at) "
                    "VALUES(?, ?, 'local', ?, '', '')", (lib, lib, str(tmp_path)),
                )
            for ck, libs in (("ALLOW-001", ["allowed"]), ("DENY-002", ["forbidden"]),
                             ("SHARED-003", ["forbidden", "allowed"])):
                items[ck] = upsert_catalog_item(conn, canonical_key=ck, title=f"needle {ck}")
                for lib in libs:
                    media = tmp_path / f"{ck}-{lib}.mp4"
                    media.write_bytes(b"test-media" * 10)
                    sources[ck, lib] = upsert_catalog_source(
                        conn, item_id=items[ck], provider="local", library_key=lib,
                        file_path=str(media), file_size=100 if lib == "forbidden" else 10,
                    )
        yield SimpleNamespace(ctx=ctx, client=client, admin=admin, viewer=viewer,
                              uid=uid, items=items, sources=sources)


def _jpeg():
    import io
    from PIL import Image
    output = io.BytesIO()
    Image.linear_gradient("L").resize((256, 160)).save(output, format="JPEG")
    return output.getvalue()


def image_ctx(tmp_path, monkeypatch, handler, *, proxy=None):
    monkeypatch.setattr(image_proxy, "configured_emby_bases", lambda ctx, *, allowed_library_keys=None: [] if allowed_library_keys == set() else [
        ("https://emby.local", "test-emby-secret"),
    ])
    monkeypatch.setattr(image_proxy.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
    ])
    original_client = httpx.Client
    monkeypatch.setattr(image_proxy.httpx, "Client", lambda **kw: original_client(
        transport=httpx.MockTransport(handler), follow_redirects=False,
    ))
    return SimpleNamespace(
        settings=SimpleNamespace(assets_dir=tmp_path),
        proxy_router=SimpleNamespace(resolve=lambda *a, **k: ("test", proxy)),
    )


@pytest.mark.parametrize("url,expected", [
    ("https://EMBY.local:443/media/cover", True),
    ("https://emby.local/media", True),
    ("https://emby.local/media2/cover", False),
    ("https://emby.local.attacker.test/media/cover", False),
    ("http://emby.local/media/cover", False),
    ("https://emby.local:8443/media/cover", False),
])
def test_origin_boundary(url, expected):
    assert image_proxy._url_matches_origin_base(url, "https://emby.local/media/") is expected


def test_emby_credentials_stay_on_configured_origin(tmp_path, monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.host == "emby.local":
            return httpx.Response(302, headers={"Location": "https://emby.local.attacker.test/redirected"})
        return httpx.Response(200, content=_jpeg())

    ctx = image_ctx(tmp_path, monkeypatch, handle)
    assert image_proxy.fetch_remote_image_cached("https://emby.local.attacker.test/direct", ctx)
    assert "X-Emby-Token" not in requests[-1].headers
    with pytest.raises(PermissionError):
        image_proxy.fetch_remote_image_cached("https://emby.local/cover", ctx)
    allowed = "https://emby.local/Items/123/Images/Primary"
    with pytest.raises(PermissionError):
        image_proxy.fetch_remote_image_cached(allowed, ctx, allowed_library_keys=set())
    assert image_proxy.fetch_remote_image_cached(allowed, ctx)
    assert requests[-2].headers["X-Emby-Token"] == "test-emby-secret"
    assert "X-Emby-Token" not in requests[-1].headers
    monkeypatch.setattr(image_proxy.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
    ])
    assert not image_proxy.is_safe_public_url(
        "https://emby.local.attacker.test/a", allowed_internal_bases=("https://emby.local",),
    )[0]


def test_image_dns_failure_requires_proxy(tmp_path, monkeypatch):
    ctx = image_ctx(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=_jpeg()))

    def fail_dns(*a, **k):
        raise socket.gaierror("unresolved")

    monkeypatch.setattr(image_proxy.socket, "getaddrinfo", fail_dns)
    url = "https://unresolved.example/cover"
    assert image_proxy.is_safe_public_url(url)[0]
    assert not image_proxy.is_safe_public_url(url, fail_closed_on_dns=True)[0]
    with pytest.raises(PermissionError):
        image_proxy.fetch_remote_image_cached(url, ctx)
    ctx.proxy_router.resolve = lambda *a, **k: ("test", "http://proxy.example:8080")
    assert image_proxy.fetch_remote_image_cached(url, ctx)


def test_transparent_proxy_fake_ip_allowed_for_public_fqdn_only(tmp_path, monkeypatch):
    ctx = image_ctx(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=b"\xff\xd8\xff\xe0" + b"0" * 64))
    monkeypatch.setattr(image_proxy.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.23", 443)),
    ])
    # Public FQDN resolved via Clash/Mihomo/Sing-box Fake-IP pool (198.18.0.0/15) must succeed
    assert image_proxy.is_safe_public_url("https://www.giga-web.jp/db_titles/ghmt/ghmt36/pac_s.jpg")[0]
    fetched = image_proxy.fetch_remote_image_cached("https://www.giga-web.jp/db_titles/ghmt/ghmt36/pac_s.jpg", ctx)
    assert fetched is not None and fetched[0].is_file()
    # Literal Fake-IP, single-label internal host, and reserved suffixes must remain blocked
    assert not image_proxy.is_safe_public_url("http://198.18.0.23/internal")[0]
    assert not image_proxy.is_safe_public_url("http://redis/dump")[0]
    assert not image_proxy.is_safe_public_url("https://nas.local./cover.jpg")[0]
    # True private/loopback/metadata DNS targets must remain blocked
    for forbidden_ip in ("127.0.0.1", "192.168.1.1", "10.0.0.1", "169.254.169.254"):
        monkeypatch.setattr(image_proxy.socket, "getaddrinfo", lambda *a, _ip=forbidden_ip, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (_ip, 443)),
        ])
        assert not image_proxy.is_safe_public_url("https://www.giga-web.jp/cover.jpg")[0]


def test_image_cache_concurrent_writers_have_distinct_temp_files(tmp_path, monkeypatch):
    ctx = image_ctx(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=_jpeg()))
    barrier = Barrier(2)
    original_write = Path.write_bytes

    def write(path, data):
        result = original_write(path, data)
        if ".tmp" in path.name:
            barrier.wait(timeout=5)
        return result

    monkeypatch.setattr(Path, "write_bytes", write)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: image_proxy.fetch_remote_image_cached(
            "https://images.example/cover", ctx), range(2)))
    assert all(results)
    assert results[0][0] == results[1][0]
    assert not list((tmp_path / "img_proxy_cache").glob("*.tmp*"))


def test_thumbnail_uses_guarded_image_fetch(api, monkeypatch):
    with api.ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET poster_path = ? WHERE id = ?",
                     ("http://127.0.0.1/private", api.items["ALLOW-001"]))
    def unexpected_client(**kwargs):
        pytest.fail("thumbnail attempted an unsafe HTTP fetch")
    monkeypatch.setattr(image_proxy.httpx, "Client", unexpected_client)
    response = api.client.get(f"/api/v1/media/thumb/{api.items['ALLOW-001']}", headers=api.viewer)
    assert response.status_code == 403


def test_cast_owner_library_scope_and_binding(api):
    token = api.ctx.search_stats_tier.create_cast_token(user_id=api.uid)["token"]
    allowed, denied = api.items["ALLOW-001"], api.items["DENY-002"]
    assert api.ctx.search_stats_tier.validate_cast_token(token)["user_id"] == api.uid
    assert api.client.get(f"/api/user/streams/local/{allowed}?ct={token}").status_code == 200
    for path in (f"streams/local/{denied}", f"play/local/{denied}", f"cast/cover/{denied}",
                 f"play/local/{allowed}?key=f{api.sources['DENY-002', 'forbidden']}"):
        separator = "&" if "?" in path else "?"
        assert api.client.get(f"/api/user/{path}{separator}ct={token}").status_code == 403
    shared = api.items["SHARED-003"]
    forbidden_source = api.sources["SHARED-003", "forbidden"]
    assert api.client.get(f"/api/user/play/local/{shared}?ct={token}&key=f{forbidden_source}").status_code == 403
    with api.ctx.db.user_db() as conn:
        conn.execute("UPDATE cast_tokens SET canonical_key = 'ALLOW-001' WHERE token = ?", (token,))
    for path in (f"streams/local/{shared}", f"cast/cover/{shared}",
                 f"play/local/{allowed}?key=f{api.sources['SHARED-003', 'allowed']}"):
        separator = "&" if "?" in path else "?"
        assert api.client.get(f"/api/user/{path}{separator}ct={token}").status_code == 403


@pytest.mark.parametrize("column,status", [("is_disabled", 401), ("can_cast", 403)])
def test_cast_rechecks_owner_capabilities(api, column, status):
    token = api.ctx.search_stats_tier.create_cast_token(user_id=api.uid)["token"]
    with api.ctx.db.user_db() as conn:
        conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (column == "is_disabled", api.uid))
    assert api.client.get(f"/api/user/streams/local/{api.items['ALLOW-001']}?ct={token}").status_code == status


def test_catalog_and_compat_never_sign_forbidden_sources(api, monkeypatch):
    signed = []
    original_sign = api.ctx.sign_media_urls

    def sign(item_id, source_id=None):
        if source_id is not None:
            signed.append(source_id)
        return original_sign(item_id, source_id)

    monkeypatch.setattr(api.ctx, "sign_media_urls", sign)
    response = api.client.get("/api/v1/catalog/items", headers=api.viewer)
    assert response.status_code == 200
    shared = next(x for x in response.json()["items"] if x["canonical_key"] == "SHARED-003")
    assert shared["source_count"] == 1
    response = api.client.get(f"/api/user/streams/local/{api.items['SHARED-003']}", headers=api.viewer)
    assert response.status_code == 200
    assert [x["file_id"] for x in response.json()["items"]] == [api.sources["SHARED-003", "allowed"]]
    assert signed and set(signed) <= {sid for (ck, lib), sid in api.sources.items() if lib == "allowed"}


def test_mcp_item_scope_and_personal_collection_isolation(api):
    mcp = api.ctx.mcp
    with pytest.raises(PermissionError):
        mcp.call_tool("get_item_detail", {"canonical_key": "DENY-002"},
                      user_id=api.uid, allowed_library_keys={"allowed"})
    detail = mcp.call_tool("get_item_detail", {"canonical_key": "SHARED-003"},
                           user_id=api.uid, allowed_library_keys={"allowed"})
    assert {s["library_key"] for s in detail["item"]["sources"]} == {"allowed"}
    with pytest.raises(PermissionError):
        mcp.call_tool("get_item_detail", {"canonical_key": "ALLOW-001"}, allowed_library_keys=set())
    api.ctx.search_curate.create_smart_collection("admin private", {}, user_id=1)
    api.ctx.search_curate.create_moment_playlist("admin moments", user_id=1)
    for action in ("list_smart", "list_moments"):
        assert mcp.call_tool("manage_collections", {"action": action}, scope="curate", user_id=2)["items"] == []
    created = mcp.call_tool("manage_collections", {"action": "create_smart", "name": "viewer private"},
                            scope="curate", user_id=2)
    assert created["ok"]
    assert [c["name"] for c in api.ctx.search_curate.list_smart_collections(user_id=1)] == ["admin private"]
    assert [c["name"] for c in api.ctx.search_curate.list_smart_collections(user_id=2)] == ["viewer private"]


def test_mcp_taste_and_wanted_use_authenticated_user(api, monkeypatch):
    monkeypatch.setattr(api.ctx.search_curate, "build_taste_profile", lambda *, user_id: {"user_id": user_id})
    assert api.ctx.mcp.call_tool("get_taste_profile", {}, user_id=2) == {"user_id": 2}
    mcp = api.ctx.mcp
    mcp.call_tool("manage_wanted", {"action": "add", "number": "TEST-901"}, scope="curate", user_id=1)
    assert mcp.call_tool("manage_wanted", {}, scope="curate", user_id=2)["items"] == []
    mcp.call_tool("manage_wanted", {"action": "tombstone", "number": "TEST-902"}, scope="curate", user_id=2)
    assert {x["canonical_key"] for x in api.ctx.pool.list_pool(user_id=1)["items"]} == {"TEST-901"}
    assert {x["canonical_key"] for x in api.ctx.pool.list_pool(user_id=2, state="tombstoned")["items"]} == {"TEST-902"}


def test_visual_channel_excludes_forbidden_items_and_stills(api):
    with api.ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json = ? WHERE canonical_key = 'DENY-002'",
                     (json.dumps(["https://private.example/still.jpg"]),))
    response = api.client.get("/api/v1/ai/visual-channels/query?q=needle", headers=api.viewer)
    assert response.status_code == 200
    assert {x["canonical_key"] for x in response.json()["items"]} == {"ALLOW-001", "SHARED-003"}
    assert "private.example" not in response.text
    assert api.ctx.vision.query_visual_channel("needle", allowed_library_keys=set())["items"] == []


def test_moment_playlist_owner_and_item_checks(api):
    playlist = api.ctx.search_curate.create_moment_playlist("admin playlist", user_id=1)["id"]
    body = {"canonical_key": "ALLOW-001", "start_ms": 0, "end_ms": 1000}
    assert api.client.post(f"/api/v1/collections/moments/{playlist}/items", json=body, headers=api.viewer).status_code == 403
    assert api.ctx.search_curate.list_moment_playlists(user_id=1)[0]["items"] == []
    own = api.ctx.search_curate.create_moment_playlist("viewer playlist", user_id=2)["id"]
    assert api.client.post(f"/api/v1/collections/moments/{own}/items", json={**body, "canonical_key": "DENY-002"},
                           headers=api.viewer).status_code == 403
    assert api.client.post(f"/api/v1/collections/moments/{own}/items", json=body, headers=api.viewer).status_code == 200


def test_shared_subtitles_require_item_scope_and_edit_meta(api):
    name = "shared.srt"
    subtitle = api.ctx.subtitles.subtitles_dir / name
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nshared\n", encoding="utf-8")
    with api.ctx.db.user_db() as conn:
        conn.execute("INSERT INTO subtitle_owned(canonical_key, filename, source, provider, created_at) "
                     "VALUES('ALLOW-001', ?, 'test', '', '')", (name,))
    for path in (f"/api/v1/subtitles/owned?canonical_key=ALLOW-001&filename={name}",
                 f"/api/user/subtitles/owned?item_id={api.items['ALLOW-001']}&name={name}"):
        assert api.client.delete(path, headers=api.viewer).status_code == 403
        assert subtitle.is_file()
    for path in ("/api/v1/subtitles/owned?canonical_key=DENY-002",
                 f"/api/user/subtitles/owned?item_id={api.items['DENY-002']}"):
        assert api.client.get(path, headers=api.viewer).status_code == 403


def test_userscript_token_rejected_at_mcp(api):
    token = api.ctx.auth.create_scoped_token(api.uid, "userscript", "userscript")["token"]
    response = api.client.post("/mcp", headers={"Authorization": f"Bearer {token}"},
                               json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response.status_code == 403
