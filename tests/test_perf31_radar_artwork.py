"""Actor gap artwork stays scoped to the same provider record and account."""
import json

from server.ai import radar_catalogue as catalogue
from test_radar_gaps import feed, sample
from test_radar_participation import NAME, catalogues, prepare, check
from test_subscription_inventory import api


ROOT = "https://pics.dmm.co.jp/digital/video/doc00011/"
FULL, SMALL = ROOT + "doc00011pl.jpg", ROOT + "doc00011ps.jpg"
STILL, PREVIEW = ROOT + "doc00011jp-1.jpg", ROOT + "doc00011-1.jpg"
DIRECTORY = "https://www.javdatabase.com/covers/thumb/do/doc00011ps.webp"


def test_actor_sync_keeps_only_selected_product_and_never_refetches(api, monkeypatch):
    client, ctx = api
    service, aid = prepare(ctx, monkeypatch)
    requests = []
    fixture = catalogues(requests)
    products = [
        dict(title="特典", image_url=ROOT + "bonus.jpg", thumbnail_url=ROOT + "bonus-small.jpg"),
        dict(work_id="DOC-011", image_url=FULL, thumbnail_url=SMALL, sample_image_urls=[
            dict(l=STILL, s=PREVIEW), dict(l=STILL, s=SMALL), dict(l=STILL, s=STILL),
            dict(l=STILL, s="https://invalid.example/offsite.jpg")]),
    ]

    def fetch(*args, **kwargs):
        status, body = fixture(*args, **kwargs)
        body = body.replace('"work_id": "TEST-001"', '"work_id": "DOC-011", "products": ' + json.dumps(products))
        return status, body.replace("2026-12-09", "2018-01-01")

    monkeypatch.setattr(service, "_http_fetch", fetch)
    check(service, ctx)
    with ctx.db.user_db() as db:
        row = db.execute("SELECT data_json FROM radar_card_media WHERE user_id=1 AND target=? AND number=?",
                         (NAME, "DOC-011")).fetchone()
        assert json.loads(row[0]) == dict(cover=FULL, stills=[STILL], runtime_sec=0,
                                         cover_alternatives=[SMALL, PREVIEW])
        assert not db.execute("SELECT 1 FROM subscription_pool_items").fetchone()
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()
    assert requests
    requests.clear()
    for compact in (True, False):
        resp = client.get("/api/user/radar", params=dict(actor_id=aid, collection=True, compact=compact,
                          include_picks=True, tab="missing_old"))
        assert resp.is_success
        assert "dmm.co.jp" not in resp.text
        items = resp.json()["items"]
        assert len(items) == 6
        card = next(i for i in items if i["number"] == "DOC-011")
        assert card["cover"] == ctx.public_image_url(FULL)
        assert card["stills"] == [ctx.public_image_url(STILL)]
        assert card["cover_alternatives"] == [ctx.public_image_url(u) for u in (SMALL, PREVIEW)]
    assert requests == []


def test_no_unpaired_guesses_wrong_packages_or_malformed_urls():
    thumbs = catalogue.avbase_thumbnails
    assert not thumbs("DOC-011", dict(work_id="DOC-012", image_url=FULL, thumbnail_url=SMALL))
    assert not thumbs("DOC-011", dict(thumbnail_url=SMALL, sample_image_urls=[dict(s=PREVIEW)]))
    for bad in [None, [], {}, "http://[", "/api/v1/pool/art/private", "https://invalid.example/x.jpg",
                ROOT + "doc00122ps.jpg", PREVIEW.replace("doc00011", "doc00999"), SMALL + "?token=secret"]:
        assert not thumbs("DOC-011", dict(image_url=FULL, thumbnail_url=bad,
                                          sample_image_urls=[dict(l=STILL, s=bad)]))
    samples = [dict(l=STILL, s=ROOT + f"detail{i}.jpg") for i in range(40)]
    assert len(thumbs("DOC-011", dict(image_url=FULL, thumbnail_url=SMALL, sample_image_urls=samples))) == 9
    assert len(catalogue.public_alternatives("DOC-011", [r["s"] for r in samples])) == 12


def test_other_providers_survive_primary_only_when_eligible():
    key = "DOC-011"
    source = dict(number=key, release_date="2018-01-01", source="avbase", cover=FULL, stills=[STILL],
                  _thumbnails=[SMALL, PREVIEW])
    second = dict(number=key, release_date="2018-01-01", source="javdatabase", cover=DIRECTORY)
    batches = [[source], [second]]
    rows = catalogue.capture(batches, None)
    variants = catalogue.card_variants(batches, rows)
    data = json.loads(catalogue.card_media({key: source}, rows, variants)[key])
    assert "_thumbnails" not in source
    assert data["cover"] == FULL and data["stills"] == [STILL]
    assert data["cover_alternatives"] == [SMALL, PREVIEW, DIRECTORY]
    assert DIRECTORY not in catalogue.card_variants(batches, rows[:1])[key]
    second.update(release_date="2019-01-01")
    assert DIRECTORY not in catalogue.card_variants(batches, catalogue.capture(batches, None))[key]


def test_displaced_public_art_scoped_and_rechecked_before_signing(api, monkeypatch):
    from test_work_library import second
    client, ctx = api
    aid = sample(ctx, monkeypatch)
    other = second(client, admin=False)
    key = "DOC-011"
    preferred = ROOT + "chosen.jpg"
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_works(user_id,canonical_key,fields_json,first_origin,created_at,updated_at) "
                   "VALUES(1,?,?,'manual','now','now')", (key, json.dumps(dict(cover=preferred))))
        db.execute("INSERT INTO work_review_cache VALUES(1,?,'ok',?,1,9999999999)",
                   (key, json.dumps(dict(cover=DIRECTORY))))
        catalogue.store_media(db, 1, NAME, {key: json.dumps(dict(cover=FULL, stills=[], cover_alternatives=[
            SMALL, SMALL, "/api/v1/pool/art/private", {}, "https://invalid.example/image.jpg", preferred]))})
        catalogue.store_media(db, 1, "other", {key: json.dumps(dict(cover=PREVIEW, stills=[]))})
    card = next(i for i in feed(client, aid)["items"] if i["number"] == key)
    assert card["cover"] == ctx.public_image_url(preferred)
    assert card["cover_alternatives"] == [ctx.public_image_url(u) for u in (SMALL, DIRECTORY, FULL)]
    other_feed = client.get("/api/user/radar", headers=other, params=dict(actor_id=aid, collection=True))
    assert other_feed.is_success and not other_feed.json()["items"] and "sig=" not in other_feed.text
    other_target = client.get("/api/user/radar", headers=other, params=dict(actor_name=NAME, collection=True))
    assert other_target.status_code == 404
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_hidden_metadata VALUES(1,8,?,'now')", (key,))
    hidden = [i for i in feed(client, aid)["items"] if i["number"] == key]
    assert all(not i.get("cover") and not i.get("cover_alternatives") for i in hidden)
