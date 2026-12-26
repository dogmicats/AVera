"""C18: public startup metadata and private migration defaults share one endpoint."""
from contextlib import closing
import secrets

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from test_subscription_inventory import _login, api

URL = "/api/v1/capabilities"
KEYS = ("db_dir", "assets_dir", "default_legacy_dir", "default_legacy_user_dir", "default_legacy_resources_dir")


def check(client, settings, *, admin=False, setup=False, headers=None, params=None):
    response = client.get(URL, headers=headers, params=params)
    assert response.status_code == 200
    assert {"private", "no-store"} <= {x.strip() for x in response.headers["cache-control"].split(",")}
    assert {"cookie", "authorization"} <= {x.strip().lower() for x in response.headers["vary"].split(",")}
    assert "set-cookie" not in response.headers
    data = response.json()
    assert data["version"] and data["setup_required"] is setup
    storage = data["storage"]
    assert storage["decoupled"] is (settings.db_dir.resolve() != settings.assets_dir.resolve())
    expected = (str(settings.db_dir), str(settings.assets_dir), settings.legacy_amane_dir,
                settings.legacy_user_dir, settings.legacy_resources_dir)
    assert all(storage.get(k) == (v if admin else "") for k, v in zip(KEYS, expected))
    if not admin:
        assert not any(value and value in response.text for value in ("fixture-private", *expected[2:]))
    return data["version"], data["features"], data["plugins"]


def test_setup_cookie_app_viewer_and_logout_share_only_public_metadata(tmp_path):
    cfg = AveraSettings(
        db_dir=tmp_path / "fixture-private" / "db", assets_dir=tmp_path / "fixture-private" / "assets",
        plugins_dir=tmp_path / "plugins", signing_secret=secrets.token_hex(32), discovery_enabled=False,
        sandbox_mode=True, legacy_amane_dir="fixture-private-A", legacy_user_dir="fixture-private-B",
        legacy_resources_dir="fixture-private-C",
    )
    app = create_app(cfg)
    with closing(TestClient(app)) as web, closing(TestClient(app)) as other:
        startup = check(web, cfg, setup=True)
        credentials = dict(username="admin", password=secrets.token_urlsafe(24))
        assert web.post("/api/v1/auth/setup", json=credentials).is_success
        native = _login(web, credentials)
        assert check(web, cfg, admin=True) == startup
        assert check(other, cfg, headers=native, admin=True) == startup
        assert check(other, cfg) == startup

        member = dict(username="viewer", password=secrets.token_urlsafe(24))
        assert other.post("/api/v1/users", headers=native, json=member).is_success
        viewer = _login(other, member)
        assert check(other, cfg) == startup
        # An explicit non-admin credential wins over the admin cookie in the same browser.
        assert check(web, cfg, headers=viewer) == startup
        assert check(web, cfg, headers={"Authorization": "Bearer expired-fixture"}) == startup
        assert check(web, cfg, params={"token": "ignored"}) == startup
        assert check(web, cfg, admin=True) == startup
        assert web.post("/api/v1/auth/logout", headers=native).is_success
        assert check(web, cfg) == startup
        assert check(other, cfg, headers=native) == startup


def test_probe_never_updates_activity_or_trusts_a_scope_or_stale_session(api):
    client, ctx = api
    cfg = ctx.settings
    scoped = ctx.auth.create_scoped_token(1, "fixture", "mcp:admin")
    with ctx.db.user_db() as db:
        db.execute("UPDATE device_sessions SET last_seen_at='2000-01-01T00:00:00Z'")
    with ctx.db.user_db() as db:
        version = db.execute("PRAGMA data_version").fetchone()[0]
        public = check(client, cfg, admin=True)
        assert check(client, cfg, headers={"Authorization": "Bearer " + scoped["token"]}) == public
        assert db.execute("PRAGMA data_version").fetchone()[0] == version
        assert db.execute("SELECT last_seen_at FROM device_sessions").fetchone()[0] == "2000-01-01T00:00:00Z"
        assert not db.execute("SELECT last_used_at FROM scoped_tokens").fetchone()[0]

    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET is_disabled=1 WHERE id=1")
    assert check(client, cfg) == public
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET is_disabled=0, role='viewer' WHERE id=1")
    assert check(client, cfg) == public
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET role='admin' WHERE id=1")
        db.execute("UPDATE device_sessions SET expires_at='2000-01-01T00:00:00Z'")
    assert check(client, cfg) == public
