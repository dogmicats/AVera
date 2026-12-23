"""Cards stay useful when the user has not chosen anything or installed a downloader."""

import json
import threading
from types import SimpleNamespace

import pytest

from server.scraper.adapters import ScrapedRawRecord
from test_subscription_inventory import api, _catalog, _source
from test_work_library import POOL, check, decision, feed, full, listing, second


@pytest.fixture
def gateway(api, monkeypatch):
    c, ctx = api
    calls = []

    def deliver(k, **opts):
        calls.append((k, opts))
        return fake.respond(k)

    def complete(k):
        return {"javbus": ScrapedRawRecord("javbus", k, k, title="入海之前", actors=["孙雨"],
                                          plot="沿河从源头走到入海口。", tags=["旅行"],
                                          release_date="2021-04-03", community_score=8.1)}, {}

    fake = SimpleNamespace(calls=calls, respond=complete, complete=complete)
    monkeypatch.setattr(ctx.scraper, "_adapters", {"javbus": SimpleNamespace(is_enabled=lambda: True)})
    monkeypatch.setattr(ctx.scraper, "fetch_sources", deliver)
    try:
        yield fake
    finally:
        ctx.pool.reviews.close()


def review(c, action, *ids, confirm=True, headers=None):
    return c.post(POOL + "/review", json={"action": action, "ids": list(ids), "confirm": confirm},
                  headers=headers or {})


def idle(ctx):
    q = ctx.pool.reviews
    with q._condition:
        assert q._condition.wait_for(lambda: not q._pending and not q._active, timeout=8)


def test_auto_keeps_only_confirmed_sources_across_adapter_changes(api, gateway):
    c, ctx = api
    viewer = second(c, admin=False)
    feed(c, [{"number": "PIER-121"}, {"number": "PIER-122"}])
    assert review(c, "enable", headers=viewer).status_code == 403
    assert c.post(POOL + "/review", json={"action": "enable", "confirm": True}).json()["enabled"]
    adapters = ctx.scraper._adapters
    adapters["avbase"] = SimpleNamespace(is_enabled=lambda: True)
    page = check(c)
    assert page["review_settings"]["enabled"]
    first, second_row = page["items"]
    assert first["review"]["auto"]
    assert review(c, "visible", first["id"], confirm=False).json()["queued"] == 1
    idle(ctx)
    assert gateway.calls[0][1]["only_sources"] == ["javbus"]
    original = adapters.pop("javbus")
    assert not check(c)["review_settings"]["enabled"]
    assert review(c, "visible", second_row["id"], confirm=False).status_code == 409
    adapters["javbus"] = original
    assert check(c)["review_settings"]["enabled"]
    assert review(c, "enable").json()["enabled"]
    del adapters["javbus"]
    assert check(c)["review_settings"]["enabled"]
    assert review(c, "visible", second_row["id"], confirm=False).json()["queued"] == 1
    idle(ctx)
    assert gateway.calls[-1][1]["only_sources"] == ["avbase"]
    adapters.clear()
    assert review(c, "enable").status_code == 409
    assert review(c, "disable").is_success
    adapters["javbus"] = original
    assert not check(c)["review_settings"]["enabled"]


def test_legacy_source_consent_requires_a_known_match(api, gateway):
    from server.domains.work_review import _revision

    c, ctx = api
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO work_review_options VALUES(1,1,?)", (_revision(("javbus",)),))
    assert check(c)["review_settings"]["enabled"]
    ctx.scraper._adapters["avbase"] = SimpleNamespace(is_enabled=lambda: True)
    assert not check(c)["review_settings"]["enabled"]
    assert review(c, "enable").is_success
    assert check(c)["review_settings"]["enabled"]
    assert not gateway.calls


def test_offline_full_jacket_beats_cached_thumbnails_and_respects_edits(api, gateway, monkeypatch, tmp_path):
    c, ctx = api
    key = "SNIS-151"
    base = "https://pics.dmm.co.jp/digital/video/snis00151/snis00151"
    thumb, hd = base + "ps.jpg", base + "pl.jpg"
    feed(c, [dict(full(key), poster_url=thumb)])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO work_review_cache VALUES(1,?,'ok',?,1,9999999999)",
                   (key, json.dumps({"cover": thumb, "art_v": 2})))
    before, = check(c)["items"]
    offline = {"title": "归程", "dvd_id": key, "jacket_thumb_url": thumb, "jacket_full_url": hd}
    monkeypatch.setattr(ctx.scraper, "r18", SimpleNamespace(ready=True, lookup=lambda k: offline))
    after, = check(c)["items"]
    assert after["cover"] != before["cover"]
    assert after["review"]["field_sources"]["cover"] == "离线资料"
    assert not gateway.calls
    fetched = []
    image = tmp_path / "jacket.jpg"
    image.write_bytes(b"fixture")

    def fetch(url, context, *, public_art_only):
        fetched.append(url)
        return image, "image/jpeg"

    monkeypatch.setattr("server.media.image_proxy.fetch_remote_image_cached", fetch)
    assert c.get(after["cover"]).is_success
    assert fetched == [hd]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,?)",
                   (key, json.dumps({"poster_path": thumb}), "2026-01-01"))
    edited, = check(c)["items"]
    assert edited["review"]["field_sources"]["cover"] == "本人修订"
    assert c.get(edited["cover"]).is_success and fetched[-1] == thumb


def test_refresh_upgrades_personal_thumbnail_and_review_cache(api, gateway, monkeypatch, tmp_path):
    c, ctx = api
    key = "JUQ-978"
    base = "https://pics.dmm.co.jp/digital/video/juq00978/juq00978"
    thumb, hd = base + "ps.jpg", base + "pl.jpg"
    feed(c, [dict(full(key), poster_url=thumb)])
    before, = check(c)["items"]
    gateway.respond = lambda k: ({"javbus": ScrapedRawRecord(
        "javbus", k, k, title="归程", poster_url=thumb, fanart_url=hd)}, {})
    warmed = []
    monkeypatch.setattr("server.media.image_proxy.fetch_remote_image_cached",
                        lambda url, *a, **kw: warmed.append(url) or (tmp_path / "fixture", "image/jpeg"))
    assert review(c, "refresh", before["id"]).json()["queued"] == 1
    idle(ctx)
    assert warmed == [hd]
    with ctx.db.user_db() as db:
        fields = json.loads(db.execute("SELECT fields_json FROM personal_works WHERE canonical_key=?", (key,)).fetchone()[0])
        cache = json.loads(db.execute("SELECT data_json FROM work_review_cache WHERE canonical_key=?", (key,)).fetchone()[0])
    assert fields["pictures"][fields["cover"].rsplit("/", 1)[-1]] == cache["cover"] == hd
    after, = check(c)["items"]
    assert after["cover"] != before["cover"]


def test_only_authorized_visible_incomplete_cards_get_lookup(api, gateway):
    c, ctx = api
    other = second(c)
    feed(c, [full(), {"number": "PIER-121", "score": 99}, {"number": "PIER-122"}])
    items = check(c)["items"]
    assert not any(i["review"]["auto"] for i in items)
    assert not any(i["review"].get("rating") for i in items)
    ids = {i["canonical_key"]: i["id"] for i in items}
    miss = ids["PIER-121"]
    assert review(c, "visible", miss, confirm=False).status_code == 409
    assert review(c, "enable", confirm="false").status_code == 422
    assert review(c, "refresh", True).status_code == 422
    assert review(c, "enable", confirm=False).status_code == 409
    assert review(c, "enable").is_success
    assert review(c, "visible", miss, confirm=False).json()["queued"] == 0
    assert review(c, "refresh", miss, headers=other).status_code == 409
    items = check(c)["items"]
    assert {i["id"] for i in items if i["review"]["auto"]} == {miss, ids["PIER-122"]}
    assert not gateway.calls
    assert review(c, "visible", ids["PIER-120"], miss, miss, confirm=False).json()["queued"] == 1
    idle(ctx)
    assert gateway.calls == [("PIER-121", {"use_cache": True, "cache_results": False, "only_sources": ["javbus"]})]
    record = next(i for i in check(c)["items"] if i["id"] == miss)
    assert record["title"] == "入海之前" and record["review"]["status"] == "ready"
    assert record["work"]["first_seen"] and record["review"]["received_at"]
    assert record["review"]["available_at"] == ""
    assert record["review"]["rating"] == "8.1" and record["review"]["field_sources"]["rating"] == "javbus"
    assert review(c, "visible", miss, confirm=False).json()["queued"] == 0
    assert listing(c, "/api/v1/catalog/items/PIER-121")["actors"] == ["孙雨"]
    assert listing(c, headers=other)["total"] == 0
    assert not check(c, "wanted")["total"]
    assert check(c)["total"] == 3 and len(gateway.calls) == 1
    with ctx.db.user_db() as db:
        for table in ("download_tasks", "work_decisions", "watch_later", "tombstone_ledger"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0


def test_late_answers_cannot_revive_choice_or_disabled_queue(api, gateway):
    c, ctx = api
    started = threading.Event()
    release = threading.Event()

    def slow(k):
        started.set()
        assert release.wait(6)
        return gateway.complete(k)

    gateway.respond = slow
    feed(c, [{"number": "PIER-121"}, {"number": "PIER-122"}])
    assert review(c, "enable").is_success
    rows = check(c)["items"]
    try:
        assert review(c, "visible", *(r["id"] for r in rows), confirm=False).json()["queued"] == 2
        assert started.wait(4)
        assert review(c, "disable").is_success
        assert review(c, "enable").is_success
    finally:
        release.set()
    idle(ctx)
    assert len(gateway.calls) == 1
    assert not any(r.get("actors") for r in check(c)["items"])
    started.clear()
    release.clear()
    try:
        assert review(c, "refresh", rows[0]["id"]).is_success
        assert started.wait(5)
        decision(c, [rows[0]], "defer")
    finally:
        release.set()
    idle(ctx)
    assert check(c, "deferred")["total"] == 1 and check(c)["total"] == 1
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM work_review_cache").fetchone()[0] == 0


def test_error_retry_no_leak_no_overwrite_and_no_incorrect_identity(api, gateway):
    c, ctx = api
    name = "PIER-123"
    feed(c, [{"number": name}])
    row, = check(c)["items"]

    def error(k):
        raise OSError("private upstream credential")

    gateway.respond = error
    assert review(c, "refresh", row["id"]).json()["queued"] == 1
    idle(ctx)
    assert check(c)["items"][0]["review"]["status"] == "error"
    assert "credential" not in str(check(c))
    assert review(c, "refresh", row["id"]).status_code == 409
    assert review(c, "enable").is_success
    assert not check(c)["items"][0]["review"]["auto"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE work_review_cache SET checked_at=0")
        db.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,?)",
                   (name, '{"title":"本人修订标题"}', "2026-01-01"))
    gateway.respond = lambda k: gateway.complete("PIER-124")
    assert review(c, "refresh", row["id"]).is_success
    idle(ctx)
    item, = check(c)["items"]
    assert item["review"]["status"] == "miss" and not item.get("actors")
    with ctx.db.user_db() as db:
        db.execute("UPDATE work_review_cache SET checked_at=0")
    gateway.respond = gateway.complete
    assert review(c, "refresh", row["id"]).is_success
    idle(ctx)
    item, = check(c)["items"]
    assert item["title"] == "本人修订标题" and item["actors"] == ["孙雨"]
    assert item["review"]["field_sources"]["title"] == "本人修订"
    assert listing(c, POOL + "/summary")["review"] == 1


def test_unauthorized_art_broken_cover_and_fallback(api, monkeypatch, tmp_path):
    c, ctx = api
    other = second(c)
    calls = []
    image = tmp_path / "still.png"
    image.write_bytes(b"png fixture")
    poster = "https://pics.dmm.co.jp/digital/video/pier120/pier120pl.jpg"
    still = "https://c0.jdbstatic.com/samples/pier120.jpg"

    def fetch(url, context, *, public_art_only):
        assert public_art_only and context is ctx
        calls.append(url)
        return (image, "image/png") if url == still else None

    monkeypatch.setattr("server.media.image_proxy.fetch_remote_image_cached", fetch)
    feed(c, [dict(full(), poster_url=poster, stills=[still])])
    item, = check(c)["items"]
    path = item["cover"]
    assert c.get(path, headers=other).status_code == 404
    assert not calls
    assert c.get(path).status_code == c.get(path).status_code == 404
    assert calls == [poster]
    item, = check(c)["items"]
    assert item["cover"] and item["cover"] != path
    assert c.get(item["cover"], headers=other).status_code == 404
    result = c.get(item["cover"] + "?inline=true")
    assert result.is_success and result.json()["url"].startswith("data:image/png;base64,")
    assert "no-store" in result.headers["cache-control"]
    assert calls == [poster, still]


def test_fulfilled_notes_remain_personal_with_shared_file(api):
    c, ctx = api
    other = second(c)
    name = "PIER-216"
    for headers, body in [({}, "甲的备注"), (other, "乙的备注")]:
        assert c.post(POOL + "/import-batch", json={"items": [{"number": name, "ingest_note": body}]},
                      headers=headers).is_success
        record, = check(c, headers=headers)["items"]
        assert c.post(f"{POOL}/items/{record['id']}/decide", headers=headers,
                      json={"decision": "want", "revision": record["work"]["revision"]}).is_success
    iid = _catalog(ctx, name)
    _source(ctx, iid, name)
    with ctx.db.catalog_db() as db:
        for source, body in [("scraped", "公开评价"), ("subscription_pool", "旧版未知归属")]:
            db.execute("INSERT INTO catalog_comments(canonical_key,source,body,created_at,updated_at) VALUES(?,?,?,?,?)",
                       (name, source, body, "2021-01-01", "2021-01-01"))
    for uid, headers, own in [(1, {}, "甲的备注"), (2, other, "乙的备注")]:
        record, = check(c, "fulfilled", headers=headers)["items"]
        assert record["review"]["available_at"]
        rows = ctx.media_exp.list_catalog_comments(name, user_id=uid)
        assert {r["body"] for r in rows} == {own, "公开评价"}
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT count(*) FROM catalog_comments").fetchone()[0] == 2

def test_real_feed_labels_filter_before_counting_no_spill_or_broken_links(api):
    c, ctx = api
    other = second(c)
    feed(c, [full(), full("PIER-121")], "rss:weekly")
    feed(c, [full(), full("PIER-122"), full("PIER-123")], "rss:海岸行")
    assert listing(c)["total"] == check(c)["total"] == 4
    names = {f["label"]: f for f in listing(c, POOL + "/intake")["feeds"]}
    assert set(names) == {"weekly", "海岸行"}
    assert (names["weekly"]["total"], names["海岸行"]["review"]) == (2, 3)
    selection = names["weekly"]["key"]
    first = listing(c, POOL + "/items", source_channel=selection, state="review", limit=1)
    assert first["total"] == first["counts"]["review"] == 2 and first["selected_source"] == "weekly"
    second_page = listing(c, POOL + "/items", source_channel=selection, state="review", limit=1, offset=1)
    assert first["items"][0]["id"] != second_page["items"][0]["id"]
    assert not second_page["has_more"] and first["has_more"]
    assert not listing(c, POOL + "/intake", headers=other)["feeds"]
    assert "weekly" not in str(listing(c, POOL + "/channels", headers=other))
    assert not check(c, source_channel=selection, headers=other)["total"]
    row = next(r for r in check(c)["items"] if r["canonical_key"] == "PIER-120")
    decision(c, [row], "defer")
    assert check(c, source_channel=selection)["total"] == 1
    assert check(c, source_channel=names["海岸行"]["key"])["total"] == 2
    assert listing(c, POOL + "/summary")["review"] == 3


def test_check_ambiguous_clue_no_assumed_metadata_or_download(api):
    c, ctx = api
    other = second(c)
    author = "rss:周一推荐"
    clue = dict(title="无编号新作", body="预告", actors=["别串档"],
                links=["magnet:?xt=urn:btih:" + "b" * 40])
    assert feed(c, [clue], author)["unresolved"] == 1
    assert not check(c)["total"] and not listing(c)["total"]
    rows = listing(c, POOL + "/intake")
    assert not listing(c, POOL + "/intake", headers=other)["items"]
    assert rows["total"] == 1 and "magnet" not in str(rows)
    row, = rows["items"]
    assert row["source"] == "周一推荐" and row["can_confirm"]
    url = POOL + "/intake/confirm"
    req = dict(ref=row["ref"], revision=row["revision"], number="PIER-131", confirm=True)
    assert c.post(url, json=req, headers=other).status_code == 409
    assert c.post(url, json=dict(req, confirm=False)).status_code == 403
    assert c.post(url, json=dict(req, number="PIER-131 PIER-132")).status_code == 409
    assert c.post(url, json=dict(req, revision="0" * 64)).status_code == 409
    assert listing(c, POOL + "/summary")["issues"] == 1
    assert c.post(url, json=req).json() == {"added": True, "canonical_key": "PIER-131"}
    assert c.post(url, json=req).status_code == 409
    assert not feed(c, [clue], author)["unresolved"]
    assert not listing(c, POOL + "/intake")["items"] and not listing(c, POOL + "/summary")["issues"]
    assert listing(c)["total"] == 1 and listing(c, headers=other)["total"] == 0
    item, = check(c)["items"]
    assert item["canonical_key"] == "PIER-131" and item["work"]["archived"]
    assert not item["work"]["resource_count"] and not item.get("actors")
    assert not check(c, "wanted")["items"]
    with ctx.db.user_db() as db:
        for table in ("download_tasks", "work_decisions", "watch_later", "tombstone_ledger", "sniff_scoped"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()


def test_permissions_and_user_skips_also_gate_issue_recovery(api):
    c, ctx = api
    viewer = second(c, admin=False)
    key = "PIER-155"
    payload = {"source_channel": "rss:weekly", "items": [full(key)]}
    assert c.post(POOL + "/import-batch", headers=viewer, json=payload).is_success
    row, = listing(c, POOL + "/intake", headers=viewer)["items"]
    assert not row["can_confirm"] and row["suggested"] == key
    url = POOL + "/intake/confirm"
    req = dict(ref=row["ref"], revision=row["revision"], number=key, confirm=True)
    assert c.post(url, json=req, headers=viewer).status_code == 403
    feed(c, [full(key)])
    decision(c, check(c)["items"], "tombstone")
    feed(c, [{"title": "转车的人"}])
    row, = listing(c, POOL + "/intake")["items"]
    protected = dict(req, ref=row["ref"], revision=row["revision"])
    assert c.post(url, json=protected).status_code == 409
    assert check(c)["total"] == 0 and check(c, "tombstoned")["total"] == 1


def test_artwork_allowlist_prefers_hd_cover_and_prewarms_on_lookup(api, gateway, monkeypatch, tmp_path):
    from server.ingest import work_records
    c, ctx = api
    # Verify http->https upgrade, expanded CDN hosts, actor-headshot rejection, and number guard
    assert work_records.artwork(
        "http://pics.dmm.co.jp/digital/video/maan01056/maan01056ps.jpg", "MAAN-1056"
    ) == "https://pics.dmm.co.jp/digital/video/maan01056/maan01056ps.jpg"
    assert work_records.artwork("https://www.javbus.com/pics/cover/b6xh_b.jpg", "MAAN-1056")
    assert work_records.artwork("https://images.javtrailers.com/digital/video/avsa00409/avsa00409pl.w800.webp", "AVSA-409")
    assert not work_records.artwork("https://pics.dmm.co.jp/mono/actjpgs/aoyama_aina.jpg", "MAAN-1056")
    assert not work_records.artwork("https://www.jav321.com/images/prestige/abf/372/pf_o1_abf-372.jpg", "ABF-373")
    assert not work_records.artwork("https://evil.example/cover.jpg", "MAAN-1056")

    # Verify _lookup pre-warms cover candidates and skips broken 302/404 covers
    img = tmp_path / "hd.webp"
    img.write_bytes(b"RIFF" + b"0" * 64)
    broken = "https://images.javtrailers.com/digital/video/pier301/pier301pl.w800.webp"
    working = "https://www.javbus.com/pics/cover/p301_b.jpg"
    warmed = []

    def fake_fetch(url, context, *, public_art_only):
        assert public_art_only and context is ctx
        warmed.append(url)
        return (img, "image/webp") if url == working else None

    monkeypatch.setattr("server.media.image_proxy.fetch_remote_image_cached", fake_fetch)
    gateway.respond = lambda k: (
        {
            "javbus": ScrapedRawRecord(
                "javbus", k, k, title="海湾夜行", actors=["林岚"],
                poster_url=working, fanart_url=broken,
                extrafanart=["https://pics.dmm.co.jp/digital/video/pier00301/pier00301jp-1.jpg"],
            )
        },
        {},
    )
    feed(c, [{"number": "PIER-301"}])
    row, = check(c)["items"]
    assert review(c, "refresh", row["id"]).json()["queued"] == 1
    idle(ctx)
    assert warmed == [broken, working]
    updated, = check(c)["items"]
    assert updated["cover"] and updated["cover"].startswith("/api/v1/pool/art/")
    assert c.get(updated["cover"]).is_success

    # Verify legacy still-cover cache row (no art_v) auto-backfills once and upgrades personal_works cover
    still_url = "https://pics.dmm.co.jp/digital/video/pier00302/pier00302jp-1.jpg"
    hd_url = "https://www.javbus.com/pics/cover/p302_b.jpg"
    feed(c, [dict(full("PIER-302"), poster_url=still_url)])
    with ctx.db.user_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO work_review_cache VALUES(1,'PIER-302','ok',?,?,?)",
            (f'{{"title":"旧资料","cover":"{still_url}"}}', 1, 9999999999),
        )
    assert review(c, "enable").is_success
    before = next(i for i in check(c)["items"] if i["canonical_key"] == "PIER-302")
    assert before["review"]["auto"] is True
    warmed.clear()
    gateway.respond = lambda k: (
        {"javbus": ScrapedRawRecord("javbus", k, k, title="旧资料", actors=["林岚"], poster_url=hd_url)},
        {},
    )
    monkeypatch.setattr(
        "server.media.image_proxy.fetch_remote_image_cached",
        lambda u, context, *, public_art_only: (img, "image/webp") if u == hd_url else None,
    )
    assert review(c, "visible", before["id"], confirm=False).json()["queued"] == 1
    idle(ctx)
    after = next(i for i in check(c)["items"] if i["canonical_key"] == "PIER-302")
    assert after["cover"] and after["cover"] != before["cover"]
    assert after["review"]["auto"] is False
    assert c.get(after["cover"]).is_success


@pytest.mark.parametrize("kind,channel,label,search", [
    ("actor", "actor_radar", "演员", ""),
    ("studio", "actor_radar", "厂牌", ""),
    ("series", "actor_radar", "系列", ""),
    ("actor", "western_radar", "欧美/创作者", "shore scene"),
])
def test_radar_origin_is_not_a_review_or_a_reason_to_remove_real_notes(api, kind, channel, label, search):
    import json

    c, ctx = api
    guest = second(c)
    key, target, when = "DEMO-484", "Shore", "2026-11-01T16:00:00Z"
    iid = _catalog(ctx, key)
    _source(ctx, iid, key)
    generated = f"{label}追更：{target}" + (f" · 搜词：{search}" if search else "")
    origin = f"{label}追更 · {target}"
    with ctx.db.user_db() as db:
        for uid in (1, 2):
            db.execute(
                "INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,ingest_note,"
                "meta_json,created_at,updated_at) VALUES(?,?,?,'fulfilled',?,'{}',?,?)",
                (uid, key, channel, generated, when, when))
        db.execute("INSERT INTO radar_items(user_id,kind,actor_key,canonical_key,source,meta_json,state,updated_at) "
                   "VALUES(1,?,?,?,'demo',?,'new',?)", (kind, target, key, json.dumps({"search_query": search}), when))

    def comments(headers=None):
        response = c.get(f"/api/user/item/{iid}", headers=headers)
        assert response.is_success
        return [(v["body"], v["mine"]) for v in response.json()["comments"]]

    # Text alone is not proof, nor is the other account's subscription.
    assert comments() == [(generated, False)]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO work_origins(user_id,canonical_key,channel,origin,notes_json,first_seen,last_seen) "
                   "VALUES(1,?,?,?,?,?,?)", (key, channel, origin, json.dumps([generated]), when, when))
    assert comments() == []
    assert comments(guest) == [(generated, False)]
    with ctx.db.user_db() as db:
        assert db.execute("SELECT ingest_note FROM subscription_pool_items WHERE user_id=1").fetchone()[0] == generated
        assert json.loads(db.execute("SELECT notes_json FROM work_origins WHERE user_id=1").fetchone()[0]) == [generated]
        db.execute("INSERT INTO user_comments(user_id,canonical_key,body,created_at,updated_at) VALUES(1,?,?,?,?)",
                   (key, generated, when, when))
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO catalog_comments(canonical_key,source,body,created_at,updated_at)"
                   " VALUES(?,'scraped','真实摘录',?,?)", (key, when, when))
    assert set(comments()) == {(generated, True), ("真实摘录", False)}
    note = generated + "，我喜欢结尾那段"
    with ctx.db.user_db() as db:
        db.execute("UPDATE subscription_pool_items SET ingest_note=? WHERE user_id=1", (note,))
    assert set(comments()) == {(generated, True), ("真实摘录", False), (note, False)}
    assert set(comments(guest)) == {(generated, False), ("真实摘录", False)}
    with ctx.db.user_db() as db:
        db.execute("UPDATE subscription_pool_items SET ingest_note=? WHERE user_id=1", (generated,))
        db.execute("UPDATE work_origins SET notes_json='not json' WHERE user_id=1")
    assert (generated, False) in comments()
