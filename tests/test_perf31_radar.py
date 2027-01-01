"""Opt-in compact radar must keep every decision, count and original item."""
import json
from test_radar_gaps import sample, feed
from test_subscription_inventory import api


def test_collection_prefix_keeps_totals_and_legacy_response(api, monkeypatch):
    client, ctx = api
    aid = sample(ctx, monkeypatch)
    for tab in ("all", "wanted", "missing_new", "upcoming", "missing_old", "noise", "owned", "new"):
        original = feed(client, aid, tab)
        for take in (1, 36):
            new = client.get("/api/user/radar", params=dict(actor_id=aid, collection=True, include_picks=True,
                                                        tab=tab, compact=True, take=take)).json()
            assert new["tab_counts"] == original["tab_counts"]
            assert new["items_total"] == len(original["items"])
            assert new["items"] == original["items"][:take]
            assert new["collection"] == original["collection"]
            assert "regular_items" not in new and "folded_compilations" not in new
        assert "regular_items" in feed(client, aid, tab)


def test_compact_scope_signs_returned_art_only(api, monkeypatch):
    client, ctx = api
    with ctx.db.catalog_db() as con:
        con.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES(1,'P1','now'),(2,'P2','now')")
    with ctx.db.user_db() as con:
        for i in range(8):
            con.execute("INSERT INTO radar_items(canonical_key,actor_key,user_id,meta_json,updated_at) "
                        "VALUES(?,?,1,?,'now')", (f'AC-{i:03}', f'P{i%2+1}', json.dumps(
                            {"legit":True,"cover_url":f"/api/user/test/{i}", "stills":[f"/api/user/art/{i}"]})))
    args = dict(tab="all", actor_id=1, include_picks=True)
    url = "/api/user/radar"
    baseline = client.get(url, params=args).json()
    calls = []
    sign = ctx.public_image_url
    def meter(value):
        if value:
            calls.append(value)
        return sign(value)
    monkeypatch.setattr(ctx, "public_image_url", meter)
    result = client.get(url, params=dict(args, compact=True, take=2)).json()
    assert result["items"] == baseline["items"][:2]
    assert result["items_total"] == 4
    assert len(calls) == 4 and len(baseline["regular_items"]) == 8
    assert "regular_items" not in result and "folded_compilations" not in result

    deep_link = client.get(url, params=dict(args, collection=True, compact=True, take=2)).json()
    assert not deep_link.get("collection")
    assert deep_link["items"] == baseline["items"]


def test_alternate_art_is_signed_private_deduplicated_and_outside_stills(api, monkeypatch):
    from server.ai import radar_gaps

    client, ctx = api
    aid = sample(ctx, monkeypatch)
    cover = "https://pics.dmm.co.jp/demo.jpg"
    thumb = "https://pics.dmm.co.jp/thumb.jpg"
    still = "https://pics.dmm.co.jp/detail.jpg"
    monkeypatch.setattr(radar_gaps, "offline_cards", lambda *args: {
        "DOC-011": dict(cover=cover, thumbnail=thumb, stills=[still])
    })
    for compact in (True, False):
        resp = client.get("/api/user/radar", params=dict(actor_id=aid, collection=True,
                          include_picks=True, compact=compact, tab="all"))
        assert resp.status_code == 200
        card = next(r for r in resp.json()["items"] if r["number"] == "DOC-011")
        assert card["cover"] == ctx.public_image_url(cover)
        assert card["stills"] == [ctx.public_image_url(still)]
        assert card["cover_alternatives"] == [ctx.public_image_url(thumb)]
        assert "sig=" in card["cover_alternatives"][0] and "dmm.co.jp" not in resp.text


def test_thumbnail_must_match_record_key_year_and_visibility():
    from types import SimpleNamespace
    from server.ai.radar_gaps import offline_cards
    entry = dict(number="DOC-011", released="2018-01-01", sources=["r18dev_local"], state="history")
    row = dict(release_date="2018-01-01", jacket_full_url="digital/video/doc00011/doc00011pl",
               jacket_thumb_url="digital/video/doc00011/doc00011ps")
    idx = SimpleNamespace(card_records=lambda keys: {entry["number"]: row})
    result = offline_cards(idx, [entry], set())["DOC-011"]
    assert result["thumbnail"].endswith("doc00011ps.jpg")
    assert result["stills"] == []
    assert not offline_cards(idx, [entry], {"DOC-011"})
    row["jacket_thumb_url"] = "digital/video/doc00122/doc00122ps"
    assert "thumbnail" not in offline_cards(idx, [entry], set())["DOC-011"]
    row["release_date"] = "2019-02-01"
    assert not offline_cards(idx, [entry], set())
