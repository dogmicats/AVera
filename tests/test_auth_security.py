"""Security base tests: Session Cookie + CSRF, zero ?token=, 429 lockout, RBAC, session revoke, HMAC signing."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings


def _make_client(tmp_path: Path) -> TestClient:
    cfg = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        signing_secret="test-signing-secret-key",
        admin_password_init="AdminPass123!",
        trusted_proxies=["127.0.0.1", "::1", "testclient"],
    )
    app = create_app(cfg)
    return TestClient(app)


def test_session_cookie_csrf_and_no_query_token(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # URL ?token= MUST always be rejected
    r_bad = client.get("/api/v1/auth/me?token=anything")
    assert r_bad.status_code == 401
    assert "query ?token=" in r_bad.json()["detail"]

    # Login sets HttpOnly SameSite=Strict cookie + returns csrf_token
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AdminPass123!", "device_name": "TestBrowser"},
    )
    assert login.status_code == 200
    assert "avera_session" in login.cookies
    csrf = login.json()["csrf_token"]
    bearer = login.json()["bearer_token"]

    # GET works via Session Cookie
    assert client.get("/api/v1/auth/me").status_code == 200

    # Mutating Cookie request WITHOUT CSRF MUST fail 403
    no_csrf = client.put("/api/v1/user/favorites/SSIS-406")
    assert no_csrf.status_code == 403

    # Mutating Cookie request WITH CSRF succeeds
    with_csrf = client.put("/api/v1/user/favorites/SSIS-406", headers={"X-AVera-CSRF": csrf})
    assert with_csrf.status_code == 200
    assert with_csrf.json()["favorite"] is True

    # Native Bearer client works without CSRF and can be revoked via device sessions
    client2 = TestClient(client.app)
    assert client2.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bearer}"}).status_code == 200

    sessions = client.get("/api/v1/auth/sessions").json()["items"]
    assert len(sessions) == 1
    assert "session_id" not in sessions[0]
    sid = sessions[0]["session_ref"]
    assert len(sid) == 12

    rev = client.delete(f"/api/v1/auth/sessions/{sid}", headers={"X-AVera-CSRF": csrf})
    assert rev.status_code == 200
    # Immediately revoked!
    assert client2.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bearer}"}).status_code == 401


def test_bruteforce_429_lockout_and_rbac(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 5 failed logins from same IP -> 5th returns 429 with Retry-After
    for attempt in range(4):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": f"wrong-{attempt}"},
            headers={"X-Forwarded-For": "10.0.0.99"},
        )
        assert r.status_code == 401

    r5 = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "wrong-final"},
        headers={"X-Forwarded-For": "10.0.0.99"},
    )
    assert r5.status_code == 429
    assert int(r5.headers.get("retry-after", "0")) > 0

    # Even correct password from locked IP gets 429
    r6 = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AdminPass123!"},
        headers={"X-Forwarded-For": "10.0.0.99"},
    )
    assert r6.status_code == 429

    # Different IP can login as admin, create viewer, and test RBAC + secret masking
    adm = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "AdminPass123!"},
        headers={"X-Forwarded-For": "10.0.0.10"},
    )
    assert adm.status_code == 200
    adm_hdr = {"Authorization": f"Bearer {adm.json()['bearer_token']}"}

    # Save proxy with password -> verify masked output never echoes plaintext password
    px = client.put(
        "/api/v1/network/proxies",
        json={"scraper_proxy": "http://alice:SuperSecret99@127.0.0.1:7890"},
        headers=adm_hdr,
    )
    assert px.status_code == 200
    assert "SuperSecret99" not in str(px.json())
    assert "****" in px.json()["channels"]["scraper_proxy"]

    # Create viewer user
    cu = client.post(
        "/api/v1/auth/users",
        json={"username": "guest", "password": "ViewerPass123!", "role": "viewer"},
        headers=adm_hdr,
    )
    assert cu.status_code == 200

    v_login = client.post(
        "/api/v1/auth/login",
        json={"username": "guest", "password": "ViewerPass123!"},
        headers={"X-Forwarded-For": "10.0.0.11"},
    )
    v_hdr = {"Authorization": f"Bearer {v_login.json()['bearer_token']}"}

    # Viewer allowed to browse catalog & favorite, but BLOCKED from admin proxy/backup routes
    assert client.get("/api/v1/catalog/items", headers=v_hdr).status_code == 200
    assert client.get("/api/v1/network/proxies", headers=v_hdr).status_code == 403
    assert client.post("/api/v1/backup/hot", headers=v_hdr).status_code == 403
