"""Legacy numeric palette reads share the v1 cache without inventing a fallback color."""
import secrets

import httpx
from fastapi.testclient import TestClient

from server.db.personal_catalog import new_id
from test_subscription_inventory import api, _catalog, _login, _source


URL = "/api/user/palette/"


def _cache(ctx, key, dominant):
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_palettes(canonical_key,dominant,secondary,muted_bg,glow,on_dominant,updated_at) "
                   "VALUES(?,?, '#227799','#123456','#7799AA','#FFFFFF','then')", (key, dominant))


def test_legacy_palette_identity_and_permissions(api, monkeypatch):
    c, ctx = api
    key = "UNIT-423"
    current = _catalog(ctx, key)
    _source(ctx, current, key, library="visible")
    other = _catalog(ctx, "UNIT-424")
    _source(ctx, other, "UNIT-424", library="private")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET legacy_metadata_id=623 WHERE id=?", (current,))
        db.execute("UPDATE catalog_items SET legacy_metadata_id=? WHERE id=?", (current, other))
    _cache(ctx, key, "#338899")
    _cache(ctx, "UNIT-424", "#994422")
    _cache(ctx, "LEGACY-ID-89999", "#445566")
    credentials = {"username": "reader", "password": secrets.token_urlsafe(18)}
    assert c.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["visible"]}).is_success
    viewer = _login(c, credentials)
    v1 = c.get("/api/v1/ai/palette/" + key, headers=viewer)
    assert v1.is_success and v1.json()["cached"] and v1.json()["dominant"] == "#338899"
    for ref in (current, 623):
        r = c.get(URL + str(ref), headers=viewer)
        assert r.is_success and r.json() == {"palette": v1.json()}
        assert "no-store" in r.headers["cache-control"]
    assert c.get(URL + str(other)).json()["palette"]["dominant"] == "#994422"
    personal = new_id()
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_works(id,user_id,canonical_key,first_origin,created_at,updated_at) "
                   "VALUES(?,1,'PERSONAL-410','feed','then','then')", (personal,))
    _cache(ctx, "PERSONAL-410", "#998855")
    assert c.get(URL + str(personal)).json()["palette"]["dominant"] == "#998855"

    def no_palette(*args, **kwargs):
        raise AssertionError("unauthorized or unresolved IDs must not trigger palette lookup")

    monkeypatch.setattr(ctx.palettes, "get_or_extract", no_palette)
    assert c.get(URL + str(other), headers=viewer).status_code == 403
    assert c.get(URL + str(personal), headers=viewer).status_code == 404
    for missing in (0, -1, 89999, 2**63):
        assert c.get(URL + str(missing)).status_code == 404
    assert c.get(URL + "not-a-number").status_code == 422
    anon = TestClient(c.app)
    try:
        assert anon.get(URL + str(current)).status_code in (401, 403)
    finally:
        anon.close()
    print("exact and legacy IDs match v1; foreign library 403; unowned personal and missing IDs 404")


def test_local_palette_and_theme_fallback(api, tmp_path, monkeypatch):
    c, ctx = api
    remote = _catalog(ctx, "REMOTE-321")
    local = _catalog(ctx, "LOCAL-321")
    empty = _catalog(ctx, "EMPTY-321")
    invalid = _catalog(ctx, "INVALID-321")
    _cache(ctx, "INVALID-321", "bad-hex")
    poster = tmp_path / "poster.ppm"
    poster.write_bytes(b"P6\n8 8\n255\n" + bytes((51, 136, 153)) * 64)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET poster_path='https://offline.invalid/image.jpg' WHERE id=?", (remote,))
        db.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(poster), local))

    def no_download(*args, **kwargs):
        raise AssertionError("palette reads must not request remote artwork or start warmup")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_download)
    monkeypatch.setattr(ctx.palettes, "warm_missing", no_download)
    for ref in (empty, remote, invalid):
        response = c.get(URL + str(ref))
        assert response.is_success and response.json() == {"palette": None}
    result = c.get(URL + str(local)).json()["palette"]
    assert not result["cached"] and result["updated_at"]
    v1 = c.get("/api/v1/ai/palette/LOCAL-321").json()
    assert v1["cached"] and v1["dominant"] == result["dominant"]
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM media_palettes WHERE canonical_key IN ('EMPTY-321','REMOTE-321')").fetchone()
    print("local extraction then v1 cache hit; missing, remote-only and invalid colors preserve theme")
