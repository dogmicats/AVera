"""Metadata-only cards must name a supported origin without exposing raw provider data."""
import json
import secrets

import pytest
from test_subscription_inventory import api, _catalog, _login, _source


def _imported(ctx, code="FIELD-51"):
    iid = _catalog(ctx, code)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET legacy_metadata_id=97 WHERE id=?", (iid,))
        raw = {"source_urls": {"javbus": "https://private.invalid/?token=never",
                               "jav321": "https://mirror.invalid/",
                               "https://leak.invalid": "private"},
               "field_sources": json.dumps({"title": "javdb", "studio": "javbus", "plot": "/data/private"})}
        c.execute("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) "
                  "VALUES('legacy_amane',?,?, '2026')", (code, json.dumps(raw)))
    return iid


def test_origin_distinguishes_import_from_sites_on_both_lists_and_details(api):
    client, ctx = api
    iid = _imported(ctx)
    for path in ("/api/user/browse", "/api/v1/catalog/items",
                 f"/api/user/item/{iid}", "/api/v1/catalog/items/FIELD-51"):
        response = client.get(path, params={"stock": "missing"})
        assert response.is_success
        row = response.json()
        if "items" in row:
            row = row["items"][0]
        origin = row["metadata_origin"]
        assert origin["via"] == "旧 Amane 迁入"
        assert origin["sites"] == ["JavDB", "JavBus", "JAV321"]
        assert origin["title_source"] == "JavDB"
        assert "JavDB" in origin["label"] and "旧 Amane" in origin["label"]
        assert all(v not in str(origin) for v in ("invalid", "private", "token", "/data"))
    _source(ctx, iid, "offline", online=False)
    for path in ("/api/user/browse", "/api/v1/catalog/items",
                 f"/api/user/item/{iid}", "/api/v1/catalog/items/FIELD-51"):
        row = client.get(path, params={"stock": "all"}).json()
        assert not (row["items"][0] if "items" in row else row).get("metadata_origin")


def test_origin_is_evidence_based_handles_missing_broken_and_stale_data(api):
    client, ctx = api
    iid = _catalog(ctx, "ENTER-01")
    def show():
        return client.get("/api/user/browse?stock=missing").json()["items"][0]["metadata_origin"]
    assert show()["label"] == "来源未记录"
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) "
                  "VALUES('javbus', 'ENTER-01', '{}', '2026')")
    assert show()["label"] == "JavBus"
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) "
                  "VALUES('legacy_amane', 'ENTER-01', '{', '2026')")
    assert show()["title_source"] == ""
    assert show()["via"] == "旧 Amane 迁入"
    assert show()["sites"] == ["JavBus"]
    with ctx.db.catalog_db() as c:
        c.execute("DELETE FROM scrape_raw_cache")
        c.execute("UPDATE catalog_items SET legacy_metadata_id=7 WHERE id=?", (iid,))
    assert show()["label"] == "旧 Amane 迁入"


def test_restricted_account_cannot_learn_unscoped_origins(api):
    client, ctx = api
    iid = _imported(ctx)
    credentials = {"username": "limited", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["sample"]}).is_success
    limited = _login(client, credentials)
    assert not client.get("/api/user/browse?stock=missing", headers=limited).json()["items"]
    assert client.get(f"/api/user/item/{iid}", headers=limited).status_code in (403, 404)
