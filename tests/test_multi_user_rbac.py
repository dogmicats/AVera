"""Integration tests for Emby-grade Multi-User Management, Library Scoping & Capability Gates (DESIGN_CLIENTS_PARITY.md §4.2.1)."""

from __future__ import annotations

import base64
import io
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.config import AveraSettings
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.schema import USER_MIGRATIONS


def _make_png_bytes(color: tuple[int, int, int] = (200, 60, 110)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 500), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_settings(tmp_path: Path) -> AveraSettings:
    return AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="multi-user-rbac-test-secret",
        cookie_secure=False,
        trusted_proxies=["127.0.0.1", "::1", "testclient"],
        watchdog_interval_sec=3600.0,
        discovery_enabled=False,
        sandbox_mode=True,
        sandbox_limit=100,
    )


def _seed_two_libraries(tmp_path: Path, client: TestClient, admin_headers: dict[str, str]) -> dict[str, int | str]:
    alpha_dir = tmp_path / "media_alpha"
    beta_dir = tmp_path / "media_beta"
    alpha_dir.mkdir()
    beta_dir.mkdir()

    alpha_mp4 = alpha_dir / "ALPHA-001.mp4"
    alpha_mp4.write_bytes(b"FAKE-MP4-ALPHA-CONTENT-0001")
    alpha_jpg = alpha_dir / "ALPHA-001-poster.png"
    alpha_jpg.write_bytes(_make_png_bytes((220, 70, 120)))
    (alpha_dir / "ALPHA-001.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\n你好，这是阿尔法测试对白。\n\n",
        encoding="utf-8",
    )

    beta_mp4 = beta_dir / "BETA-002.mp4"
    beta_mp4.write_bytes(b"FAKE-MP4-BETA-CONTENT-0002")
    beta_jpg = beta_dir / "BETA-002-poster.png"
    beta_jpg.write_bytes(_make_png_bytes((40, 120, 210)))
    (beta_dir / "BETA-002.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\n这是贝塔机密库对白。\n\n",
        encoding="utf-8",
    )

    r1 = client.post(
        "/api/v1/libraries",
        json={"library_key": "lib-alpha", "name": "Alpha Library", "provider": "local", "root_path": str(alpha_dir)},
        headers=admin_headers,
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        "/api/v1/libraries",
        json={"library_key": "lib-beta", "name": "Beta Private", "provider": "local", "root_path": str(beta_dir)},
        headers=admin_headers,
    )
    assert r2.status_code == 200, r2.text

    assert client.post("/api/v1/libraries/lib-alpha/scan", headers=admin_headers).status_code == 200
    assert client.post("/api/v1/libraries/lib-beta/scan", headers=admin_headers).status_code == 200

    libs = client.get("/api/v1/libraries", headers=admin_headers).json()["items"]
    lib_id_map = {lib["library_key"]: int(lib["id"]) for lib in libs}

    alpha_item = client.get("/api/v1/catalog/items/ALPHA-001", headers=admin_headers).json()
    beta_item = client.get("/api/v1/catalog/items/BETA-002", headers=admin_headers).json()

    # Attach posters & distinct library-specific tags/series/actors for strict facet/suggest leak tests
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "UPDATE catalog_items SET poster_path = ?, fanart_path = ?, tags_json = ?, series = ?, actors_json = ? "
            "WHERE canonical_key = 'ALPHA-001'",
            (str(alpha_jpg), str(alpha_jpg), '["公开标签"]', "公开系列", '["公开演员"]'),
        )
        cconn.execute(
            "UPDATE catalog_items SET poster_path = ?, fanart_path = ?, tags_json = ?, series = ?, actors_json = ? "
            "WHERE canonical_key = 'BETA-002'",
            (str(beta_jpg), str(beta_jpg), '["私密专属标签"]', "私密系列", '["私密演员"]'),
        )

    return {
        "lib_alpha_id": lib_id_map["lib-alpha"],
        "lib_beta_id": lib_id_map["lib-beta"],
        "alpha_item_id": int(alpha_item["id"]),
        "beta_item_id": int(beta_item["id"]),
        "alpha_source_id": int(alpha_item["sources"][0]["id"]),
        "beta_source_id": int(beta_item["sources"][0]["id"]),
    }


def _login_bearer(client: TestClient, username: str, password: str, device_name: str = "Test Device") -> tuple[int, dict]:
    r = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "device_name": device_name, "device_type": "desktop"},
    )
    return r.status_code, r.json()


def test_smooth_user_db_v5_to_v6_migration(tmp_path: Path) -> None:
    """Existing v5 user.db without the 11 new users columns upgrades smoothly with hot pre-upgrade backup."""
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    # Initialize up to v5 only
    v1_to_v5 = [m for m in USER_MIGRATIONS if m[0] <= 5]
    vers = db.init_and_migrate(user_migrations=v1_to_v5)
    assert vers["user_version"] == 5

    now = utc_now_iso()
    with db.user_db() as conn:
        conn.execute(
            "INSERT INTO users(username, role, password_hash, salt, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            ("legacy_admin", "admin", "deadbeef", "salt1", now, now),
        )
        conn.execute(
            "INSERT INTO users(username, role, password_hash, salt, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            ("legacy_viewer", "viewer", "cafebabe", "salt2", now, now),
        )

    # Upgrade to latest schema (>= v6)
    vers2 = db.init_and_migrate()
    assert vers2["user_version"] >= 6
    snaps = list((tmp_path / "backups").glob("pre_upgrade_user_v5_*.db"))
    assert len(snaps) == 1

    with db.user_db() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        expected_cols = {
            "display_name",
            "avatar_url",
            "is_disabled",
            "hidden_on_login",
            "allowed_library_ids_json",
            "can_download",
            "can_use_ai",
            "ai_daily_budget_usd",
            "can_cast",
            "can_edit_meta",
            "max_concurrent_sessions",
        }
        assert expected_cols.issubset(cols)
        llm_cols = {r[1] for r in conn.execute("PRAGMA table_info(llm_usage_log)").fetchall()}
        assert "user_id" in llm_cols

        adm = conn.execute("SELECT role, can_edit_meta, is_disabled FROM users WHERE username='legacy_admin'").fetchone()
        vw = conn.execute("SELECT role, can_edit_meta, can_download, can_use_ai, can_cast FROM users WHERE username='legacy_viewer'").fetchone()
        assert adm["can_edit_meta"] == 1
        assert adm["is_disabled"] == 0
        assert vw["can_edit_meta"] == 0
        assert vw["can_download"] == 1
        assert vw["can_use_ai"] == 1
        assert vw["can_cast"] == 1


def test_last_admin_protection_and_disable_immediate_kickout(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code == 200
        code, login_data = _login_bearer(client, "admin", "AdminPassword1!")
        assert code == 200
        admin_id = int(login_data["user"]["id"])
        admin_hdrs = {"Authorization": f"Bearer {login_data['bearer_token']}"}

        # Last active admin CANNOT be deleted, disabled, or demoted
        assert client.delete(f"/api/v1/users/{admin_id}", headers=admin_hdrs).status_code == 409
        assert client.post(f"/api/v1/users/{admin_id}/disable", json={"disabled": True}, headers=admin_hdrs).status_code == 409
        assert client.patch(f"/api/v1/users/{admin_id}", json={"role": "viewer"}, headers=admin_hdrs).status_code == 409
        assert client.patch(f"/api/v1/users/{admin_id}", json={"is_disabled": True}, headers=admin_hdrs).status_code == 409

        # Create a second admin -> now first admin can be demoted, and second becomes protected
        r_a2 = client.post(
            "/api/v1/users",
            json={"username": "admin2", "password": "Admin2Password!", "role": "admin", "display_name": "副管理员"},
            headers=admin_hdrs,
        )
        assert r_a2.status_code == 200
        admin2_id = int(r_a2.json()["user"]["id"])
        assert client.patch(f"/api/v1/users/{admin2_id}", json={"role": "viewer"}, headers=admin_hdrs).status_code == 200
        # Back to single active admin -> admin_id protected again!
        assert client.delete(f"/api/v1/users/{admin_id}", headers=admin_hdrs).status_code == 409

        # Create a viewer and log in on 2 devices
        r_v = client.post(
            "/api/v1/users",
            json={"username": "alice", "password": "AlicePassword1!", "role": "viewer", "display_name": "Alice"},
            headers=admin_hdrs,
        )
        assert r_v.status_code == 200
        alice_id = int(r_v.json()["user"]["id"])

        c1, d1 = _login_bearer(client, "alice", "AlicePassword1!", "Alice Phone")
        c2, d2 = _login_bearer(client, "alice", "AlicePassword1!", "Alice Tablet")
        assert c1 == 200 and c2 == 200
        h1 = {"Authorization": f"Bearer {d1['bearer_token']}"}
        h2 = {"Authorization": f"Bearer {d2['bearer_token']}"}
        assert client.get("/api/v1/auth/me", headers=h1).status_code == 200
        assert client.get("/api/v1/auth/me", headers=h2).status_code == 200

        # Admin disables Alice -> IMMEDIATELY kicks all online sessions offline!
        r_dis = client.post(f"/api/v1/users/{alice_id}/disable", headers=admin_hdrs)
        assert r_dis.status_code == 200
        assert r_dis.json()["revoked_sessions"] == 2
        assert client.get("/api/v1/auth/me", headers=h1).status_code == 401
        assert client.get("/api/v1/auth/me", headers=h2).status_code == 401

        # Disabled user cannot log in (403)
        c3, _ = _login_bearer(client, "alice", "AlicePassword1!", "Alice Laptop")
        assert c3 == 403

        # Re-enable Alice -> fresh login succeeds
        assert client.post(f"/api/v1/users/{alice_id}/disable", json={"disabled": False}, headers=admin_hdrs).status_code == 200
        c4, _ = _login_bearer(client, "alice", "AlicePassword1!", "Alice Laptop")
        assert c4 == 200


def test_public_users_zero_leakage_and_wan_auto_hide(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code == 200
        _, login_data = _login_bearer(client, "admin", "AdminPassword1!")
        admin_hdrs = {"Authorization": f"Bearer {login_data['bearer_token']}"}

        # Create visible, hidden, and disabled users
        assert client.post(
            "/api/v1/users",
            json={"username": "bob", "password": "BobPassword1!", "display_name": "Bob 客厅", "avatar_url": "/api/v1/media/photo/bob.jpg"},
            headers=admin_hdrs,
        ).status_code == 200
        assert client.post(
            "/api/v1/users",
            json={"username": "secret_guest", "password": "GuestPassword1!", "hidden_on_login": True},
            headers=admin_hdrs,
        ).status_code == 200
        assert client.post(
            "/api/v1/users",
            json={"username": "banned_user", "password": "BannedPassword1!", "is_disabled": True},
            headers=admin_hdrs,
        ).status_code == 200

        # LAN zero-login picker: returns ONLY admin & bob with minimal fields
        r_lan = client.get("/api/v1/auth/public-users")
        assert r_lan.status_code == 200
        items = r_lan.json()["items"]
        names = [u["username"] for u in items]
        assert names == ["admin", "bob"]
        for u in items:
            assert set(u.keys()) == {"id", "username", "display_name", "avatar_url"}
            assert "role" not in u
            assert "last_seen_at" not in u
            assert "created_at" not in u

        # WAN IP via trusted proxy header -> auto-hidden by default (hide_users_on_wan=True)
        r_wan = client.get("/api/v1/auth/public-users", headers={"X-Forwarded-For": "8.8.8.8"})
        assert r_wan.status_code == 200
        assert r_wan.json()["items"] == []
        assert r_wan.json()["hidden_reason"] == "wan_auto_hidden"

        # Admin disables hide_users_on_wan -> WAN sees public users
        r_set = client.put("/api/v1/admin/auth-settings", json={"hide_users_on_wan": False}, headers=admin_hdrs)
        assert r_set.status_code == 200
        assert len(client.get("/api/v1/auth/public-users", headers={"X-Forwarded-For": "8.8.8.8"}).json()["items"]) == 2

        # Global hide_all_public_users -> even LAN gets empty list
        assert client.put("/api/v1/admin/auth-settings", json={"hide_all_public_users": True}, headers=admin_hdrs).status_code == 200
        r_glob = client.get("/api/v1/auth/public-users")
        assert r_glob.json()["items"] == []
        assert r_glob.json()["hidden_reason"] == "globally_hidden"


def test_library_scoping_and_capability_switches_hard_enforcement(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code == 200
        _, adm_login = _login_bearer(client, "admin", "AdminPassword1!")
        admin_hdrs = {"Authorization": f"Bearer {adm_login['bearer_token']}"}
        env = _seed_two_libraries(tmp_path, client, admin_hdrs)

        # Create restricted viewer: ONLY lib-alpha allowed (by library ID!), no download, no AI, no cast, no edit_meta
        r_u = client.post(
            "/api/v1/users",
            json={
                "username": "kid",
                "password": "KidPassword1!",
                "role": "viewer",
                "display_name": "客厅访客",
                "allowed_library_ids": [env["lib_alpha_id"]],
                "can_download": False,
                "can_use_ai": False,
                "ai_daily_budget_usd": 0.01,
                "can_cast": False,
                "can_edit_meta": False,
            },
            headers=admin_hdrs,
        )
        assert r_u.status_code == 200, r_u.text
        kid_id = int(r_u.json()["user"]["id"])

        _, kid_login = _login_bearer(client, "kid", "KidPassword1!")
        kid_hdrs = {"Authorization": f"Bearer {kid_login['bearer_token']}"}

        # /auth/me exposes capabilities for client UI gating
        me = client.get("/api/v1/auth/me", headers=kid_hdrs).json()
        assert me["display_name"] == "客厅访客"
        assert me["can_download"] is False
        assert me["can_use_ai"] is False
        assert me["can_cast"] is False
        assert me["can_edit_meta"] is False
        assert me["capabilities"]["can_download"] is False

        # --- Library Scoping Hard Filtering ---
        libs_v1 = client.get("/api/v1/libraries", headers=kid_hdrs).json()["items"]
        assert [l["library_key"] for l in libs_v1] == ["lib-alpha"]
        libs_compat = client.get("/api/user/libraries", headers=kid_hdrs).json()["items"]
        assert [l["key"] for l in libs_compat] == ["lib-alpha"]

        cat_items = client.get("/api/v1/catalog/items", headers=kid_hdrs).json()["items"]
        assert [it["canonical_key"] for it in cat_items] == ["ALPHA-001"]

        # Explicit attempt to query lib-beta yields 0 items
        cat_beta_try = client.get("/api/v1/catalog/items?library_key=lib-beta", headers=kid_hdrs).json()["items"]
        assert cat_beta_try == []

        # Compat browse & home also strictly filtered
        browse_items = client.get("/api/user/browse", headers=kid_hdrs).json()["items"]
        assert [it["canonical_key"] for it in browse_items] == ["ALPHA-001"]
        home_data = client.get("/api/user/home", headers=kid_hdrs).json()
        for bucket in ("hero", "recommend", "daily", "banners"):
            for it in home_data.get(bucket) or []:
                assert it.get("canonical_key") != "BETA-002"

        # Smart 3D Search (v1 + compat), Suggest (v1 + compat), Facets (top + v1 + compat) & Search Expand strictly filtered
        s_beta = client.get("/api/v1/search/smart?q=BETA", headers=kid_hdrs).json()
        assert s_beta["films"] == []
        s_alpha = client.get("/api/v1/search/smart?q=ALPHA", headers=kid_hdrs).json()
        assert [f["canonical_key"] for f in s_alpha["films"]] == ["ALPHA-001"]

        compat_s_beta = client.get("/api/user/search/smart?q=BETA", headers=kid_hdrs).json()
        assert compat_s_beta["films"] == []
        compat_s_alpha = client.get("/api/user/search/smart?q=ALPHA", headers=kid_hdrs).json()
        assert [f["canonical_key"] for f in compat_s_alpha["films"]] == ["ALPHA-001"]

        # Suggest (v1 & compat): restricted user cannot see BETA films or private-only tags/series/actors
        for sug_path in ("/api/v1/suggest", "/api/user/suggest"):
            sug_beta = client.get(f"{sug_path}?q=BETA&types=film,tag,series,actor", headers=kid_hdrs).json()
            assert sug_beta["items"] == []
            sug_priv = client.get(f"{sug_path}?q=私密&types=film,tag,series,actor", headers=kid_hdrs).json()
            assert sug_priv["items"] == []
            sug_alpha = client.get(f"{sug_path}?q=ALPHA&types=film", headers=kid_hdrs).json()
            assert [it["canonical_key"] for it in sug_alpha["items"]] == ["ALPHA-001"]
            # Admin CAN still see BETA via suggest
            sug_adm = client.get(f"{sug_path}?q=BETA&types=film", headers=admin_hdrs).json()
            assert [it["canonical_key"] for it in sug_adm["items"]] == ["BETA-002"]

        # Facets (top + v1 + compat): private-only tags & series MUST NOT leak to restricted user
        top_tags = [x["name"] for x in client.get("/api/v1/facets/top?kind=tag", headers=kid_hdrs).json()["items"]]
        assert "公开标签" in top_tags
        assert "私密专属标签" not in top_tags
        for f_path in ("/api/v1/facets/tag", "/api/user/facets/tag"):
            f_names = [x["name"] for x in client.get(f_path, headers=kid_hdrs).json()["items"]]
            assert "公开标签" in f_names
            assert "私密专属标签" not in f_names
        for s_path in ("/api/v1/facets/series", "/api/user/facets/series"):
            s_names = [x["name"] for x in client.get(s_path, headers=kid_hdrs).json()["items"]]
            assert "公开系列" in s_names
            assert "私密系列" not in s_names
        # Admin sees private facets
        adm_tags = [x["name"] for x in client.get("/api/v1/facets/tag", headers=admin_hdrs).json()["items"]]
        assert "私密专属标签" in adm_tags

        # Search expand (v1 + compat): 200 OK (no 500 crash!) AND zero private tag/series leakage
        for exp_path in ("/api/v1/search/expand", "/api/user/search/expand"):
            r_exp_priv = client.get(f"{exp_path}?q=私密", headers=kid_hdrs)
            assert r_exp_priv.status_code == 200, r_exp_priv.text
            assert r_exp_priv.json()["matched"] == []
            r_exp_pub = client.get(f"{exp_path}?q=公开", headers=kid_hdrs)
            assert r_exp_pub.status_code == 200
            assert any(m["target"] == "公开标签" for m in r_exp_pub.json()["matched"])
            r_exp_adm = client.get(f"{exp_path}?q=私密", headers=admin_hdrs)
            assert r_exp_adm.status_code == 200
            assert any(m["target"] == "私密专属标签" for m in r_exp_adm.json()["matched"])

        shorts = client.get("/api/v1/shorts/feed?limit=10", headers=kid_hdrs).json()["items"]
        assert all(it["canonical_key"] == "ALPHA-001" for it in shorts)

        # Batch check does NOT disclose BETA-002 as owned
        chk = client.post("/api/v1/catalog/check-batch", json={"numbers": ["ALPHA-001", "BETA-002"]}, headers=kid_hdrs).json()["results"]
        assert chk["ALPHA-001"]["status"] == "owned"
        assert chk["BETA-002"]["status"] == "missing"

        # Direct access to unauthorized item / stream / thumb / subtitles -> 403!
        assert client.get("/api/v1/catalog/items/ALPHA-001", headers=kid_hdrs).status_code == 200
        assert client.get("/api/v1/catalog/items/BETA-002", headers=kid_hdrs).status_code == 403
        assert client.get(f"/api/user/item/{env['beta_item_id']}", headers=kid_hdrs).status_code == 403
        assert client.get(f"/api/v1/media/play/{env['alpha_source_id']}", headers=kid_hdrs).status_code == 200
        assert client.get(f"/api/v1/media/play/{env['beta_source_id']}", headers=kid_hdrs).status_code == 403
        assert client.get(f"/api/v1/media/thumb/{env['alpha_item_id']}", headers=kid_hdrs).status_code == 200
        assert client.get(f"/api/v1/media/thumb/{env['beta_item_id']}", headers=kid_hdrs).status_code == 403
        assert client.get("/api/v1/ai/subtitles/ALPHA-001", headers=kid_hdrs).status_code == 200
        assert client.get("/api/v1/ai/subtitles/BETA-002", headers=kid_hdrs).status_code == 403

        # --- Capability Gates ---
        # 1. can_download=0 -> 403 on download endpoint & play?download=1
        assert client.get(f"/api/v1/media/download/{env['alpha_source_id']}", headers=kid_hdrs).status_code == 403
        assert client.get(f"/api/v1/media/play/{env['alpha_source_id']}?download=1", headers=kid_hdrs).status_code == 403

        # 2. can_cast=0 -> 403 on cast link & cast tokens
        assert client.post("/api/v1/cast/link", json={"canonical_key": "ALPHA-001"}, headers=kid_hdrs).status_code == 403
        assert client.post("/api/v1/cast/tokens", json={"hours": 4}, headers=kid_hdrs).status_code == 403
        assert client.post("/api/user/cast/token", json={"hours": 4}, headers=kid_hdrs).status_code == 403

        # 3. can_edit_meta=0 -> 403 on meta-override & cover upload
        assert client.put("/api/v1/user/meta-override/ALPHA-001", json={"fields": {"title": "New"}}, headers=kid_hdrs).status_code == 403
        png_b64 = base64.b64encode(_make_png_bytes()).decode("ascii")
        assert client.post("/api/v1/cover/ALPHA-001", json={"data": png_b64, "ext": ".png"}, headers=kid_hdrs).status_code == 403

        # 4. can_use_ai=0 -> 403 on consumable AI endpoints
        assert client.post("/api/v1/ai/story/ALPHA-001", json={"style": "cinematic"}, headers=kid_hdrs).status_code == 403
        assert client.post("/api/v1/ai/chapters/ALPHA-001/analyze", headers=kid_hdrs).status_code == 403

        # Flip capabilities ON via PATCH -> authorized item works, unauthorized item STILL 403!
        r_upd = client.patch(
            f"/api/v1/users/{kid_id}",
            json={"can_download": True, "can_cast": True, "can_edit_meta": True, "can_use_ai": True},
            headers=admin_hdrs,
        )
        assert r_upd.status_code == 200

        dl_ok = client.get(f"/api/v1/media/download/{env['alpha_source_id']}", headers=kid_hdrs)
        assert dl_ok.status_code == 200
        assert "attachment" in dl_ok.headers.get("content-disposition", "")
        assert client.get(f"/api/v1/media/download/{env['beta_source_id']}", headers=kid_hdrs).status_code == 403

        assert client.post("/api/v1/cast/link", json={"canonical_key": "ALPHA-001"}, headers=kid_hdrs).status_code == 200
        assert client.post("/api/v1/cast/link", json={"canonical_key": "BETA-002"}, headers=kid_hdrs).status_code == 403
        assert client.post("/api/v1/cast/tokens", json={"hours": 4}, headers=kid_hdrs).status_code == 200

        assert client.put("/api/v1/user/meta-override/ALPHA-001", json={"fields": {"title": "手修正标题"}}, headers=kid_hdrs).status_code == 200
        assert client.put("/api/v1/user/meta-override/BETA-002", json={"fields": {"title": "越权修改"}}, headers=kid_hdrs).status_code == 403

        # 5. Per-user ai_daily_budget_usd enforcement (429 when daily spend >= budget)
        ctx = client.app.state.ctx
        ctx.llm._log_usage("story_novel", 1000, 1000, "ok", "ck:ALPHA-001", user_id=kid_id)
        with ctx.db.user_db() as uconn:
            uconn.execute("UPDATE llm_usage_log SET cost = 0.02 WHERE user_id = ?", (kid_id,))
        assert client.post("/api/v1/ai/story/ALPHA-001", json={"style": "cinematic"}, headers=kid_hdrs).status_code == 429
        assert client.post("/api/v1/ai/chapters/ALPHA-001/analyze", headers=kid_hdrs).status_code == 429

        # Explicitly clearing allowed_library_ids to null restores full library access
        assert client.patch(f"/api/v1/users/{kid_id}", json={"allowed_library_ids": None}, headers=admin_hdrs).status_code == 200
        assert client.get("/api/v1/catalog/items/BETA-002", headers=kid_hdrs).status_code == 200


def test_concurrent_sessions_self_service_and_admin_session_kick(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/setup", json={"username": "admin", "password": "AdminPassword1!"}).status_code == 200
        _, adm = _login_bearer(client, "admin", "AdminPassword1!")
        admin_hdrs = {"Authorization": f"Bearer {adm['bearer_token']}"}

        r_u = client.post(
            "/api/v1/users",
            json={
                "username": "charlie",
                "password": "CharliePassword1!",
                "role": "viewer",
                "max_concurrent_sessions": 2,
            },
            headers=admin_hdrs,
        )
        assert r_u.status_code == 200
        cid = int(r_u.json()["user"]["id"])

        # Login 1 & 2 -> both active
        c1, d1 = _login_bearer(client, "charlie", "CharliePassword1!", "Device-1")
        c2, d2 = _login_bearer(client, "charlie", "CharliePassword1!", "Device-2")
        assert c1 == 200 and c2 == 200
        h1 = {"Authorization": f"Bearer {d1['bearer_token']}"}
        h2 = {"Authorization": f"Bearer {d2['bearer_token']}"}
        assert client.get("/api/v1/auth/me", headers=h1).status_code == 200
        assert client.get("/api/v1/auth/me", headers=h2).status_code == 200

        # Login 3 -> default evict_oldest kicks Device-1 immediately with explicit notice!
        c3, d3 = _login_bearer(client, "charlie", "CharliePassword1!", "Device-3")
        assert c3 == 200
        assert d3["evicted_sessions"] == 1
        assert "上限" in d3["session_notice"]
        h3 = {"Authorization": f"Bearer {d3['bearer_token']}"}
        assert client.get("/api/v1/auth/me", headers=h1).status_code == 401
        assert client.get("/api/v1/auth/me", headers=h2).status_code == 200
        assert client.get("/api/v1/auth/me", headers=h3).status_code == 200

        # Switch policy to reject -> Login 4 rejected with 429
        assert client.put("/api/v1/admin/auth-settings", json={"session_limit_policy": "reject"}, headers=admin_hdrs).status_code == 200
        c4, _ = _login_bearer(client, "charlie", "CharliePassword1!", "Device-4")
        assert c4 == 429

        # Admin views all active sessions (no plaintext session_id leaked!) and kicks Device-2
        sess_res = client.get("/api/v1/admin/sessions", headers=admin_hdrs)
        assert sess_res.status_code == 200
        all_sessions = sess_res.json()["items"]
        assert all("session_id" not in s for s in all_sessions)
        dev2_sess = next(s for s in all_sessions if s["username"] == "charlie" and s["device_name"] == "Device-2")
        assert client.delete(f"/api/v1/auth/sessions/{dev2_sess['session_ref']}", headers=admin_hdrs).status_code == 200
        assert client.get("/api/v1/auth/me", headers=h2).status_code == 401

        # Self-service profile update & password change on Device-3
        r_prof = client.put(
            "/api/v1/users/me/profile",
            json={"display_name": "查理新昵称", "avatar_url": "https://example.com/a.png"},
            headers=h3,
        )
        assert r_prof.status_code == 200
        me = client.get("/api/v1/auth/me", headers=h3).json()
        assert me["display_name"] == "查理新昵称"
        assert me["avatar_url"] == "https://example.com/a.png"

        # Wrong old password rejected (400)
        assert client.post(
            "/api/v1/users/me/password",
            json={"old_password": "WrongPassword!", "new_password": "NewCharliePassword2!"},
            headers=h3,
        ).status_code == 400

        # Correct old password succeeds, keeps Device-3 alive, new password works
        assert client.post(
            "/api/v1/users/me/password",
            json={"old_password": "CharliePassword1!", "new_password": "NewCharliePassword2!"},
            headers=h3,
        ).status_code == 200
        assert client.get("/api/v1/auth/me", headers=h3).status_code == 200
        assert _login_bearer(client, "charlie", "CharliePassword1!", "OldPass")[0] == 401
        c_new, _ = _login_bearer(client, "charlie", "NewCharliePassword2!", "NewPass")
        assert c_new == 200

        # Admin reset password revokes Charlie's sessions
        r_rst = client.post(
            f"/api/v1/users/{cid}/reset-password",
            json={"new_password": "AdminResetPass3!"},
            headers=admin_hdrs,
        )
        assert r_rst.status_code == 200
        assert client.get("/api/v1/auth/me", headers=h3).status_code == 401
        assert _login_bearer(client, "charlie", "AdminResetPass3!", "AfterReset")[0] == 200


def test_initial_admin_ignores_placeholder_passwords(tmp_path: Path) -> None:
    """DESIGN_CLIENTS_PARITY.md §4.2.1(1): placeholder AVERA_ADMIN_PASSWORD must never auto-create admin or skip setup wizard."""
    for bad_pw in ("", "   ", "<SET_YOUR_PASSWORD>", "<YOUR_ADMIN_PASS>", "changeme", "short"):
        sub = tmp_path / f"case_{abs(hash(bad_pw))}"
        settings = _make_settings(sub)
        settings.admin_password_init = bad_pw
        app = create_app(settings)
        with TestClient(app) as client:
            st = client.get("/api/v1/auth/status").json()
            assert st["setup_required"] is True, f"Placeholder {bad_pw!r} should NOT auto-create admin"
            assert client.get("/api/v1/capabilities").json()["setup_required"] is True

    # A genuine unattended-deploy password (>= 6 chars, non-placeholder) still bootstraps admin and locks /auth/setup
    real_sub = tmp_path / "case_real"
    real_settings = _make_settings(real_sub)
    real_settings.admin_password_init = "RealStrongPassword9!"
    app_real = create_app(real_settings)
    with TestClient(app_real) as client_real:
        assert client_real.get("/api/v1/auth/status").json()["setup_required"] is False
        assert client_real.post(
            "/api/v1/auth/setup",
            json={"username": "hijack", "password": "HijackPassword1!"},
        ).status_code == 409
        code, _ = _login_bearer(client_real, "admin", "RealStrongPassword9!")
        assert code == 200

