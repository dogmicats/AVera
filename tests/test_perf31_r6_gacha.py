"""Do not access files or mint URLs for stills that never leave the server."""
import json

from test_subscription_inventory import api


def test_discovery_signs_only_visible_stills_after_ranking(api, monkeypatch):
    client, ctx = api
    calls = []
    publish = ctx.media_exp.image_url_fn

    def sign(ref):
        calls.append(ref)
        return publish(ref)

    monkeypatch.setattr(ctx.media_exp, "image_url_fn", sign)
    with ctx.db.catalog_db() as conn:
        for i in range(72):
            key = f"TEST-{i:03}"
            refs = [str(ctx.media_exp.assets_dir / f"{key}-{n}.jpg") for n in range(4)]
            conn.execute("INSERT INTO catalog_items(canonical_key,number,title,extrafanart_json,created_at,updated_at) "
                         "VALUES(?,?,?,?,'now','now')", (key, key, key, json.dumps(refs)))
    for route in ("/api/user/stills", "/api/v1/stills"):
        calls.clear()
        data = client.get(route, params={"limit": 36}).raise_for_status().json()
        assert data["candidates"] == 72
        assert len(data["items"]) == 36
        assert len(calls) == len(data["items"])
        assert [x["url"] for x in data["items"]] == [publish(ref) for ref in calls]
        assert all("sig=" in item["url"] and item["canonical_key"] in ref
                   for item, ref in zip(data["items"], calls))


def test_gacha_skips_signing_rejected_earlier_candidates(api, monkeypatch):
    client, ctx = api
    calls = []
    monkeypatch.setattr(ctx.media_exp, "image_url_fn", lambda url: calls.append(url) or "signed")
    monkeypatch.setattr("server.domains.media_experience.random.shuffle", lambda rows: None)
    refs = ["portrait", "unknown", "wide"]
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO catalog_items(canonical_key,number,title,extrafanart_json,created_at,updated_at) "
                     "VALUES('TEST-001','TEST-001','Test',?,'now','now')", (json.dumps(refs),))
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO still_attrs VALUES('TEST-001',?,?,'now')",
                         [("portrait", json.dumps(dict(w=480, h=640))), ("wide", json.dumps(dict(w=960, h=540)))])
    data = client.get("/api/user/stills", params={"limit": 1}).raise_for_status().json()
    assert [item["ratio"] for item in data["items"]] == [1.778]
    assert calls == ["wide"]
    calls.clear()
    assert not ctx.media_exp.get_stills_gacha(allowed_item_ids=set())["items"]
    assert not calls
