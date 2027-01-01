"""A shown image is never a recovery result. Only verified local art can avoid a provider."""
import json
import threading
from types import SimpleNamespace

from server.ai import radar_artwork as recovery, radar_catalogue
from test_perf31_fifth_radar_art import (
    radar, KEY, DAY, ROUTE, REQUEST, FULL, SMALL, STILL, PREVIEW, ROOT, NAME,
)
from test_radar_gaps import feed
from test_subscription_inventory import api


def _index(ctx, monkeypatch, **changes):
    raw = dict(release_date=DAY, jacket_full_url="digital/video/doc00011/doc00011pl",
               jacket_thumb_url="digital/video/doc00011/doc00011ps",
               gallery_full_first="digital/video/doc00011/doc00011jp-1")
    item = dict(dvd_id=KEY, release_date=DAY, actresses=[{"name_kanji": NAME}],
                jacket_full_url=FULL, jacket_thumb_url=SMALL, gallery=[dict(image_full=STILL)])
    item.update(changes)
    index = SimpleNamespace(ready=True, card_records=lambda keys: {KEY: raw} if KEY in keys else {},
                            lookup=lambda key: item)
    monkeypatch.setattr(ctx.scraper, "r18", index)
    return index


def _media(ctx, **fields):
    with ctx.db.user_db() as db:
        db.execute("UPDATE radar_card_media SET data_json=? WHERE user_id=1 AND target=? AND number=?",
                   (json.dumps(fields), NAME, KEY))


def test_already_shown_offline_thumbnail_does_not_block_provider(radar, monkeypatch):
    client, ctx, aid, calls = radar
    _index(ctx, monkeypatch)
    with ctx.db.user_db() as db:
        radar_catalogue.store(db, 1, NAME, [(KEY, "r18dev_local", "Old", DAY, 0, "")], "now")
    card = next(c for c in feed(client, aid)["items"] if c["number"] == KEY)
    assert ctx.public_image_url(SMALL) in card["cover_alternatives"]
    assert not calls
    assert client.post(ROUTE, json=REQUEST).json() == dict(
        ok=True, state="candidates", cover_alternatives=[ctx.public_image_url(PREVIEW)])
    assert len(calls) == 1


def test_hidden_product_fields_and_verified_local_index_merged_before_network(radar, monkeypatch):
    client, ctx, _, calls = radar
    _index(ctx, monkeypatch)
    more = [ROOT + "doc00011jp-2.jpg", ROOT + "doc00011jp-3.jpg"]
    _media(ctx, cover=FULL, stills=[STILL], cover_url=PREVIEW, fanart_url=more[0],
           extrafanart=[more[1], FULL, "/api/v1/pool/art/private", "https://invalid.example/photo.jpg"])
    assert client.post(ROUTE, json=REQUEST).json() == dict(
        ok=True, state="candidates", cover_alternatives=[
            ctx.public_image_url(url) for url in (PREVIEW, *more, SMALL)])
    assert not calls


def test_busy_does_not_poison_the_next_request(radar, monkeypatch):
    client, _, _, calls = radar
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(recovery, "_slots", slots)
    with slots:
        assert client.post(ROUTE, json=REQUEST).json() == dict(ok=True, state="unavailable", cover_alternatives=[])
    assert not calls
    assert client.post(ROUTE, json=REQUEST).json()["state"] == "candidates"
    assert len(calls) == 1


def test_local_lookup_cannot_outlive_permission(radar, monkeypatch):
    client, ctx, _, calls = radar
    index = _index(ctx, monkeypatch)
    lookup = index.lookup

    def revoke(key):
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO personal_hidden_metadata VALUES(1,1,?,'now')", (key,))
        return lookup(key)

    index.lookup = revoke
    assert client.post(ROUTE, json=REQUEST).status_code == 404
    assert not calls


def test_empty_card_needs_unambiguous_exact_local_index_no_provider_probe(radar, monkeypatch):
    client, ctx, _, calls = radar
    _media(ctx)
    _index(ctx, monkeypatch, actresses=[{"name_kanji": "Another"}])
    assert client.post(ROUTE, json=REQUEST).json()["state"] == "missing"
    _index(ctx, monkeypatch).card_records = lambda keys: {}
    assert client.post(ROUTE, json=REQUEST).json()["state"] == "missing"
    _index(ctx, monkeypatch)
    assert client.post(ROUTE, json=REQUEST).json() == dict(
        ok=True, state="candidates", cover_alternatives=[ctx.public_image_url(u) for u in (FULL, SMALL, STILL)])
    assert not calls


def test_ordinary_alert_takes_only_matching_visible_collection_art(radar):
    client, ctx, _, calls = radar
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO radar_items(user_id,kind,canonical_key,actor_key,meta_json,state,updated_at) "
                   "VALUES(1,'actor',?,?,?,'new','now')", (KEY, NAME, json.dumps(
                       dict(release_date=DAY, cover_url=FULL, stills=[STILL], title="Old"))))
    _media(ctx, cover=FULL, stills=[STILL], cover_alternatives=[SMALL, PREVIEW, "/api/v1/pool/art/private"])

    def alert(compact=True):
        result = client.get("/api/user/radar", params=dict(compact=compact, take=1))
        assert result.status_code == 200 and "dmm.co.jp" not in result.text
        data = result.json()
        assert data["tab_counts"]["all"] == 1 and len(data["items"]) == 1
        card = data["items"][0]
        assert card["number"] == KEY and card["cover"] == ctx.public_image_url(FULL)
        return card.get("cover_alternatives")

    for compact in (True, False):
        assert alert(compact) == [ctx.public_image_url(u) for u in (SMALL, PREVIEW)]
    _media(ctx, cover=PREVIEW, cover_alternatives=[SMALL])
    assert not alert()
    _media(ctx, cover=FULL, cover_alternatives=[SMALL], actors=["Another"])
    assert not alert()
    _media(ctx, cover=FULL, cover_alternatives=[SMALL], release_date="2019-01-01")
    assert not alert()
    _media(ctx, cover=FULL, cover_alternatives=[SMALL])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_hidden_metadata VALUES(1,1,?,'now')", (KEY,))
    assert not alert()
    assert not calls
