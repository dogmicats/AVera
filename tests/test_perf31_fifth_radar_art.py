"""On-demand, account-scoped recovery from a provider's actual product response."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

from server.ai import radar_artwork as recovery, radar_catalogue
from test_perf31_radar_artwork import FULL, SMALL, STILL, PREVIEW, ROOT
from test_radar_gaps import sample, feed
from test_radar_participation import NAME
from test_subscription_inventory import api


ROUTE = "/api/user/radar/cover-recovery"
KEY = "DOC-011"
DAY = "2018-01-01"
REQUEST = {"actor": NAME, "number": KEY}


def page(**changes):
    product = dict(work_id=KEY, image_url=FULL, thumbnail_url=SMALL, sample_image_urls=[
        dict(l=STILL, s=PREVIEW), dict(l=STILL, s=SMALL), dict(l=STILL, s="https://invalid.example/no.jpg")])
    work = dict(work_id=KEY, min_date=DAY, title=KEY, casts=[{"actor": {"name": NAME}}],
                products=[dict(image_url=ROOT + "other.jpg", thumbnail_url=ROOT + "other-small.jpg"), product])
    work.update(changes)
    data = json.dumps({"props": {"pageProps": {"work": work}}})
    return 200, {}, ('<script id="__NEXT_DATA__">' + data + '</script>').encode()


@pytest.fixture()
def radar(api, monkeypatch):
    client, ctx = api
    aid = sample(ctx, monkeypatch)
    calls = []
    def request(router, url, **kwargs):
        calls.append((url, kwargs))
        return page()
    monkeypatch.setattr(recovery, "public_fetch", request)
    with ctx.db.user_db() as conn:
        radar_catalogue.store_media(conn, 1, NAME, {KEY: json.dumps(dict(cover=FULL, stills=[STILL]))})
    return client, ctx, aid, calls


def test_only_explicit_recovery_targets_the_original_work(radar):
    client, ctx, aid, calls = radar
    old = feed(client, aid)
    assert calls == []
    with ctx.db.user_db() as db:
        before = db.execute("SELECT data_json FROM radar_card_media").fetchone()[0]
    resp = client.post(ROUTE, json=REQUEST)
    assert resp.status_code == 200 and resp.headers["cache-control"] == "private, no-store"
    assert resp.json() == dict(ok=True, state="candidates",
                              cover_alternatives=[ctx.public_image_url(u) for u in (SMALL, PREVIEW)])
    assert "dmm.co.jp" not in resp.text and NAME not in resp.text
    assert client.post(ROUTE, json=REQUEST).json() == resp.json()
    assert feed(client, aid)["tab_counts"] == old["tab_counts"]
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "https://www.avbase.net/works/" + KEY
    assert not kwargs["follow_redirects"] and not kwargs.get("headers")
    with ctx.db.user_db() as db:
        assert db.execute("SELECT data_json FROM radar_card_media").fetchone()[0] == before
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()
        assert not db.execute("SELECT 1 FROM subscription_pool_items WHERE canonical_key=?", (KEY,)).fetchone()


def test_missing_has_no_provider_probe_and_denied_or_unrelated_records_cannot_enumerate(radar):
    from test_work_library import second
    client, ctx, _, calls = radar
    assert client.post(ROUTE, json=dict(REQUEST, number="DOC-012")).json() == dict(
        ok=True, state="missing", cover_alternatives=[])
    for bad in (dict(REQUEST, actor="other"), dict(REQUEST, number="DOC-016"),
                dict(REQUEST, number="DOC-013"), dict(REQUEST, number="DOC-011?a=b")):
        assert client.post(ROUTE, json=bad).status_code == 404
    denied = client.post(ROUTE, json=REQUEST, headers=second(client, admin=False))
    assert denied.status_code == 404
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO personal_hidden_metadata VALUES(1,1,?,'now')", (KEY,))
    assert client.post(ROUTE, json=REQUEST).status_code == 404
    assert not calls


def test_reject_wrong_work_date_cast_package_and_provider_failure(radar, monkeypatch):
    client, ctx, _, calls = radar
    for response in [page(work_id="DOC-012"), page(min_date="2019-01-01"), page(casts=[]),
                     page(products=[dict(image_url=ROOT + "other.jpg", thumbnail_url=SMALL)]),
                     (200, {}, b"malformed"), (403, {}, b"blocked"), (302, {}, b"redirect")]:
        recovery._attempts.clear()
        monkeypatch.setattr(recovery, "public_fetch", lambda *_a, **_kw: response)
        assert client.post(ROUTE, json=REQUEST).json() == dict(ok=True, state="unavailable", cover_alternatives=[])
    recovery._attempts.clear()
    monkeypatch.setattr(ctx.scraper._adapters["avbase"], "is_enabled", lambda: False)
    monkeypatch.setattr(recovery, "public_fetch", lambda *_a, **_kw: pytest.fail("disabled provider"))
    assert client.post(ROUTE, json=REQUEST).json()["state"] == "unavailable"
    assert not calls


def test_local_proof_before_remote(radar):
    client, ctx, _, calls = radar
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,"
                   "created_at,updated_at) VALUES(1,?,'actor_radar','pending',?,'now','now')",
                   (KEY, json.dumps(dict(cover=SMALL, stills=[STILL], release_date=DAY))))
    result = client.post(ROUTE, json=REQUEST).json()
    assert result == dict(ok=True, state="candidates", cover_alternatives=[ctx.public_image_url(SMALL)])
    assert not calls


def test_newer_installed_offline_metadata_needs_exact_number_date_and_actor(radar, monkeypatch):
    from types import SimpleNamespace
    client, ctx, _, calls = radar
    data = dict(dvd_id=KEY, release_date=DAY, actresses=[{"name_kanji": NAME}],
                jacket_full_url=FULL, jacket_thumb_url=SMALL, gallery=[dict(image_full=PREVIEW)])
    index = SimpleNamespace(ready=True, card_records=lambda keys: {KEY: data}, lookup=lambda key: data)
    monkeypatch.setattr(ctx.scraper, "r18", index)
    assert client.post(ROUTE, json=REQUEST).json()["cover_alternatives"] == [
        ctx.public_image_url(url) for url in (SMALL, PREVIEW)]
    for change in [dict(dvd_id="DOC-012"), dict(release_date="2018-02-02"), dict(actresses=[])]:
        index.lookup = lambda key: {**data, **change}
        assert not recovery._offline(index, KEY, NAME, recovery._proof(ctx.db, 1, NAME, KEY))
    assert not calls


def test_private_picture_routes_are_never_resigned_or_accepted_for_a_different_record(radar):
    from server.ingest.work_records import remember
    from test_work_library import second
    client, ctx, aid, calls = radar
    with ctx.db.user_db() as db:
        db.execute("BEGIN")
        remember(db, 1, KEY, dict(cover=SMALL, stills=[PREVIEW]), "fixture", "now")
        fields = json.loads(db.execute("SELECT fields_json FROM personal_works WHERE user_id=1 "
                                       "AND canonical_key=?", (KEY,)).fetchone()[0])
    for compact in (True, False):
        resp = client.get("/api/user/radar", params=dict(actor_id=aid, collection=True, compact=compact))
        card = next(c for c in resp.json()["items"] if c["number"] == KEY)
        assert card["cover"] == fields["cover"] and card["stills"] == fields["stills"]
        assert card["cover"].startswith("/api/v1/pool/art/") and "sig=" not in card["cover"]
        assert "dmm.co.jp" not in resp.text and ctx.public_image_url(FULL) in card["cover_alternatives"]
    forbidden = client.get(fields["cover"], headers=second(client, admin=False))
    assert forbidden.status_code == 404
    with ctx.db.user_db() as db:
        fields["pictures"][fields["cover"].split("/")[-1]] = STILL
        db.execute("UPDATE personal_works SET fields_json=? WHERE canonical_key=?", (json.dumps(fields), KEY))
    invalid = next(c for c in feed(client, aid)["items"] if c["number"] == KEY)
    assert invalid["cover"] != fields["cover"] and fields["cover"] not in invalid.get("cover_alternatives", ())
    assert not calls


def test_concurrent_requests_share_one_read_but_unfollow_before_reply_revokes_it(radar, monkeypatch):
    client, ctx, _, calls = radar
    entered = threading.Event()
    release = threading.Event()
    def blocked(*args, **kwargs):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return page()
    monkeypatch.setattr(recovery, "public_fetch", blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, ROUTE, json=REQUEST)
        assert entered.wait(5)
        other = pool.submit(client.post, ROUTE, json=REQUEST)
        try:
            ctx.search_curate.unfollow_actor(NAME, user_id=1)
        finally:
            release.set()
        assert first.result().status_code == other.result().status_code == 404
    assert len(calls) == 1
