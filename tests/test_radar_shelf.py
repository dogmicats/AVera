"""A follow is a private preview until a real file arrives."""
import json
import secrets

import pytest

from server.domains.radar_shelf import credits
from server.scraper.adapters import ScrapedRawRecord
from test_subscription_inventory import _catalog, _item, _login, _source, api

BASE = "/api/v1/radar/shelf"
CK = "SAIL-888"


def _seed(ctx, ck=CK, who="站台甲", uid=1):
    ctx.search_curate.follow_actor(who, user_id=uid)
    return ctx.search_curate.ingest_radar_candidate(
        who, ck, "归程", release_date="2026-03-07", actors=["群星"], tags=["列车"],
        cover_url="https://example.invalid/preview.jpg",
        stills=["https://example.invalid/frame.jpg"], user_id=uid,
    )


def _counts(ctx):
    with ctx.db.user_db() as u, ctx.db.catalog_db() as c:
        return (c.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0],
                u.execute("SELECT COUNT(*) FROM personal_updates").fetchone()[0],
                u.execute("SELECT COUNT(*) FROM radar_items").fetchone()[0],
                u.execute("SELECT COUNT(*) FROM subscription_pool_items").fetchone()[0])


def _raw(n=CK):
    return ScrapedRawRecord("avbase", n, number=n, title="渡轮", actors=["船长"],
                            plot="最后一次渡轮", tags=["秋天"], runtime_sec=3720, studio="船舶",
                            publisher="海报", poster_url="https://example.invalid/cover.jpg")


def test_r18_credits_keep_full_jacket_and_fall_back_to_thumbnail():
    from server.ingest.work_records import normalized_fields

    base = "https://pics.dmm.co.jp/digital/video/snis00151/snis00151"
    thumb, full = base + "ps.jpg", base + "pl.jpg"
    record = {"title": "归程", "dvd_id": "SNIS-151", "jacket_thumb_url": thumb}
    assert credits("r18dev", "SNIS-151", record)["cover"] == thumb
    record["jacket_full_url"] = full
    assert credits("r18dev", "SNIS-151", record)["cover"] == full
    raw = {"cover_url": thumb, "poster_url": thumb, "fanart_url": full}
    assert normalized_fields(raw, "SNIS-151")["cover"] == full
    raw["fanart_url"] = "https://pics.dmm.co.jp/digital/video/snis00170/snis00170pl.jpg"
    assert normalized_fields(raw, "SNIS-151")["cover"] == thumb


def test_companion_reads_are_local_deduplicated_and_do_not_create_items(api, monkeypatch):
    client, ctx = api
    _seed(ctx)
    _seed(ctx, who="站台乙")
    _seed(ctx, "SAIL-889")
    _seed(ctx, "WSC-192332")
    ctx.search_curate.set_radar_state("SAIL-889", "folded_compilation")
    monkeypatch.setattr(ctx.scraper, "fetch_sources", lambda *_: pytest.fail("unexpected external request"))
    before = _counts(ctx)
    shelf = client.get(BASE).json()
    assert shelf["counts"] == {"missing": 1, "owned": 0, "wanted": 0, "folded": 1}
    assert len(shelf["items"][0]["matches"]) == 2
    assert "plot" not in shelf["items"][0]
    assert client.get(BASE, params={"q": "站台乙"}).json()["total"] == 1
    assert client.get(BASE, params={"q": "找不到"}).json()["items"] == []
    detail = client.get(f"{BASE}/{CK}").json()
    assert detail["actors"] == ["群星"] and not detail["item_id"]
    assert detail["cover"].startswith("/api/v1/media/") and "example.invalid" not in json.dumps(detail)
    assert len(detail["stills"]) == 1
    assert _counts(ctx) == before and before[0] == 0
    ctx.search_curate.set_radar_state(CK, "wanted")
    assert client.get(BASE + "?section=wanted").json()["total"] == 1
    ctx.search_curate.set_radar_state(CK, "ignored")
    assert client.get(BASE + "/" + CK).status_code == 404
    assert client.get(BASE).json()["counts"]["wanted"] == 0


def test_single_lookup_retains_inputs_on_failure_and_never_makes_diagnostics(api, monkeypatch):
    client, ctx = api
    _seed(ctx)
    before = _counts(ctx)
    path = f"{BASE}/{CK}/refresh"
    monkeypatch.setattr(ctx.scraper, "fetch_sources", lambda _, **kw: ({"avbase": _raw("SAIL-889")}, {}))
    res = client.post(path).json()
    assert res["status"] == "empty" and res["item"]["title"] == "归程"
    monkeypatch.setattr(ctx.scraper, "fetch_sources", lambda _, **kw: ({"avbase": _raw()}, {"a": "opaque"}))
    res = client.post(path)
    assert res.is_success and res.json()["status"] == "partial"
    assert "opaque" not in res.text
    row = res.json()["item"]
    assert row["runtime_sec"] == 3720 and row["plot"] == "最后一次渡轮" and row["studio"] == "船舶"
    assert row["stills"] and row["enriched"]
    monkeypatch.setattr(ctx.scraper, "fetch_sources", lambda _, **kw: ({}, {"a": "offline"}))
    assert client.post(path).json()["status"] == "offline"
    assert client.get(f"{BASE}/{CK}").json()["plot"] == "最后一次渡轮"
    assert _counts(ctx) == before


def test_refresh_response_after_unfollow_not_saved(api, monkeypatch):
    client, ctx = api
    _seed(ctx)
    def cancel(_, **kw):
        ctx.search_curate.unfollow_actor("站台甲")
        return {"avbase": _raw()}, {}
    monkeypatch.setattr(ctx.scraper, "fetch_sources", cancel)
    assert client.post(f"{BASE}/{CK}/refresh").status_code in (404, 409)
    assert client.get(BASE).json()["total"] == 0
    with ctx.db.user_db() as u:
        assert not any("shelf" in json.loads(v) for v, in u.execute("SELECT meta_json FROM radar_items"))


def test_new_arrival_does_not_get_counted_as_a_missing_file(api):
    client, ctx = api
    _seed(ctx)
    iid = _catalog(ctx, CK)
    assert client.get(f"{BASE}/{CK}").json()["item_id"] == iid
    assert client.get(BASE).json()["total"] == 1
    _source(ctx, iid, "boat", online=False)
    assert client.get(BASE).json()["total"] == 0
    assert client.get(BASE + "?section=owned").json()["items"][0]["item_id"] == iid
    assert client.get(f"{BASE}/{CK}/files").status_code == 409


def test_separate_accounts_and_restricted_inventory(api):
    client, ctx = api
    _seed(ctx)
    auth = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**auth, "allowed_library_ids": ["sample"]}).is_success
    limited = _login(client, auth)
    assert client.get(BASE, headers=limited).json()["total"] == 0
    path = f"{BASE}/{CK}"
    assert client.get(path, headers=limited).status_code == 404
    _seed(ctx, who="站台丙", uid=2)
    iid = _catalog(ctx, CK)
    _source(ctx, iid, CK, library="other")
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET plot='unlisted' WHERE id=?", (iid,))
    res = client.get(path, headers=limited)
    assert res.is_success and res.json()["item_id"] == 0 and "unlisted" not in res.text
    assert res.json()["matches"] == [{"kind": "actor", "target_value": "站台丙"}]
    assert client.post(path + "/refresh", headers=limited).status_code == 403
    assert client.get(path + "/files", headers=limited).status_code == 403


def test_file_match_and_undo_are_explicit_and_stale_assignment_rolls_back(api):
    client, ctx = api
    _seed(ctx)
    origin = _catalog(ctx, "OTHER-333")
    sid = _source(ctx, origin, "a-ferry")
    before = _counts(ctx)
    path = f"{BASE}/{CK}/files"
    info = client.get(path, params={"q": "ferry"}).json()
    file, = info["items"]
    assert file["id"] == sid
    payload = {"target": CK, "version": "0"*24, "source_id": sid}
    assert client.post(path, json=payload).status_code == 409
    assert _counts(ctx) == before
    payload["version"] = file["version"]
    res = client.post(path, json=payload)
    assert res.status_code == 200
    iid = res.json()["item_id"]
    assert iid != origin and _counts(ctx)[0] == before[0] + 1
    assert client.post(path, json=payload).status_code == 409
    assert client.get(BASE).json()["total"] == 0
    item_path = f"/api/v1/catalog/items/{iid}/files"
    file, = client.get(item_path).json()["assigned"]
    undo = client.post(item_path, json={**payload, "undo": True, "version": file["version"]})
    assert undo.json()["item_id"] == origin
    assert client.get(BASE).json()["total"] == 1


def test_keep_individually_wanted_only_and_never_copy_links(api):
    client, ctx = api
    data = {"items": [{"number": CK}, {"number": "SAIL-112"}]}
    assert client.post("/api/v1/pool/import-batch", json=data).is_success
    assert client.get(BASE).json()["total"] == 0
    pick = _item(client, CK)
    assert client.post("/api/v1/pool/items/%s/decide" % pick["id"], json={"decision": "want"}).is_success
    assert client.get(BASE + "?section=wanted").json()["items"][0]["number"] == CK
    assert "links" not in client.get(f"{BASE}/{CK}").json()


def test_reuse_actor_page_data_without_guessing_from_follow_name(api):
    client, ctx = api
    who = "站台丙"
    ctx.search_curate.follow_actor(who)
    payload = {"work_id": CK, "title": "渡船", "casts": [{"actor": {"name": "新海"}}],
               "products": [{"source": "DMM", "maker": {"name": "海上"}, "series": {"name": "归来"},
                              "iteminfo": {"description": "新年第一班船", "director": "舵手"}}]}
    auto = credits("avbase", CK, payload)
    assert credits("avbase", CK, {**payload, "work_id": "SAIL-999"}) == {}
    ctx.search_curate.ingest_radar_candidate(who, CK, "渡船", actors=[who], credits=auto)
    card = client.get(BASE + "/" + CK).json()
    assert card["actors"] == ["新海"] and card["plot"] == "新年第一班船"
    assert card["director"] == "舵手" and card["series"] == "归来"


def test_ordinary_poll_keeps_full_credits_with_no_extra_request(api, monkeypatch):
    client, ctx = api
    radar = ctx.search_curate
    radar.upsert_radar_subscription(kind="actor", target_value="候车人", mode="full_backfill", fetch_avwiki=False)
    calls = []
    lookups = []

    def fetch(url, **kw):
        # Actor searches are independent. Neither may trigger work detail fetches.
        if "/search?" in url or "/searchstar/" in url:
            lookups.append("javdb" if "/search?" in url else "javbus")
            return 200, "No results"
        calls.append(url)
        assert "/talents/" in url
        data = {"props": {"pageProps": {"total": 1, "works": [
            {"work_id": CK, "title": "渡轮", "casts": [{"actor": {"name": "正式演职员"}}],
             "products": [{"source": "DMM", "iteminfo": {"description": "终点站", "volume": "87"},
                           "maker": {"name": "渡船工作室"}, "sample_image_urls": [{"l": "https://example.invalid/a.jpg"}]}]}
        ]}}}
        return 200, '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>'

    monkeypatch.setattr(radar, "_http_fetch", fetch)
    monkeypatch.setattr(radar, "_provider_ok", lambda _: True)
    assert radar.poll_followed_actors(pool_service=ctx.pool)["ok"]
    card = client.get(f"{BASE}/{CK}").json()
    assert len(calls) == 1
    assert sorted(lookups) == ["javbus", "javdb"]
    assert card["actors"] == ["正式演职员"] and card["plot"] == "终点站"
    assert card["runtime_sec"] == 87 * 60 and card["studio"] == "渡船工作室"


def test_private_group_suppresses_the_entire_card(api):
    client, ctx = api
    _seed(ctx)
    iid = _catalog(ctx, CK)
    with ctx.db.catalog_db() as conn:
        gid = conn.execute(
            "INSERT INTO smart_groups(group_key,name,filter_json,include_keys_json,exclude_keys_json,"
            "visibility_mode,item_count,created_at,updated_at) VALUES('silent','silent','{}','[]','[]',"
            "'private',1,'old','old')").lastrowid
        conn.execute("INSERT INTO group_members VALUES(?,?,?)", (gid, iid, "pinned"))
    assert client.get(BASE).json()["total"] == 0
    assert client.get(f"{BASE}/{CK}").status_code == 404
    assert client.post(f"{BASE}/{CK}/refresh").status_code == 404


def test_only_return_to_requesting_user_no_shared_scrape_cache(api, monkeypatch):
    client, ctx = api
    _seed(ctx)
    calls = []
    adapter = ctx.scraper._adapters["avbase"]
    monkeypatch.setattr(ctx.scraper, "_adapters", {"avbase": adapter})
    monkeypatch.setattr(adapter, "is_enabled", lambda: True)
    monkeypatch.setattr(adapter, "applies_to", lambda _: True)
    monkeypatch.setattr(adapter, "fetch", lambda n: calls.append(n) or _raw(n))
    response = client.post(f"{BASE}/{CK}/refresh")
    assert calls == [CK] and response.json()["item"]["plot"] == "最后一次渡轮"
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT * FROM scrape_raw_cache WHERE canonical_key=?", (CK,)).fetchone() is None


def test_identifier_and_text_terms_must_match_the_same_preview(api):
    client, ctx = api
    _seed(ctx)
    ctx.search_curate.ingest_radar_candidate("站台甲", "BOAT-121", "快船")
    result = client.get(BASE, params={"q": "站台甲 归程 sail888"}).json()
    assert [r["number"] for r in result["items"]] == [CK]
    assert client.get(BASE, params={"q": "快船 sail888"}).json()["total"] == 0
    assert client.get(BASE + "/sail888").json()["number"] == CK
    assert client.get(BASE + "/WSC223").status_code == 404
    assert credits("avbase", CK, {"work_id": "sail888", "title": "归程"})["title"] == "归程"


def test_refresh_does_not_undo_a_newer_answer(api, monkeypatch):
    client, ctx = api
    _seed(ctx)
    path = f"{BASE}/{CK}/refresh"

    def delayed(_, **kw):
        with ctx.db.user_db() as conn:
            conn.execute(
                "UPDATE radar_items SET meta_json=json_set(meta_json,'$.shelf',json(?)) "
                "WHERE user_id=? AND canonical_key=?",
                (json.dumps({"plot": "新收到的资料"}), 1, CK),
            )
        return {"avbase": _raw()}, {}

    monkeypatch.setattr(ctx.scraper, "fetch_sources", delayed)
    assert client.post(path).status_code == 409
    assert client.get(f"{BASE}/{CK}").json()["plot"] == "新收到的资料"


def test_canonical_key_follows_library_not_display_number(api):
    client, ctx = api
    _seed(ctx)
    iid = _catalog(ctx, "LOCAL-973")
    _source(ctx, iid, "船")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET number=? WHERE id=?", (CK, iid))
    row = client.get(f"{BASE}/{CK}").json()
    assert row["owned"] and row["item_id"] == iid
    assert row["canonical_key"] == "LOCAL-973" and row["number"] == CK
