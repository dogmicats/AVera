import threading

import httpx

from server.ai.fanza_catalogue import match
from server.scraper.adapters import ScrapedRawRecord
from server.scraper.source_checks import safe_facts, review_display
from server.scraper.source_policy import SourcePolicy
from test_subscription_inventory import api, _catalog, _source


def test_official_match_and_scope(api, monkeypatch):
    c, ctx = api
    key = "SONE-855"
    iid = _catalog(ctx, key)
    _source(ctx, iid, key)
    url = f"/api/v1/items/{iid}/scrape-preview"
    src = ctx.scraper._adapters["official_s1"]
    assert src.is_enabled()
    hits = []
    code = "SONE855"

    def get(address, **kwargs):
        hits.append(address)
        body = (f'<p><span class="dvd">DVD</span>{code}</p>'
                '<h2 class="p-workPage__title">山间的春天</h2>'
                '<p class="p-workPage__text">三个朋友踏上旅途，重逢后重新认识彼此。</p>')
        return httpx.Response(200, text=body, request=httpx.Request("GET", address))
    monkeypatch.setattr(src, "_get", get)
    detail = "https://s1s1s1.com/works/detail/sone855"
    for link in ("https://invalid.example/", detail+"0", detail+"?a=1"):
        assert c.post(url, json=dict(fields=["plot"], detail_url=link)).status_code == 422
    assert not hits
    res = c.post(url, json=dict(fields=["plot"], detail_url=detail)).json()
    assert hits == [detail]
    assert res["lines"][0]["source"] == "official_s1"
    assert res["preview_id"]
    code = "SONE0855"
    assert src.fetch(key) is None
    assert src.fetch("SSX-855") is None
    assert c.get("/api/v1/scraper/sources/health").status_code == 200


def test_conflict_and_manual():
    raw = dict(title="【FANZA限定】测试影片。生写真与内裤套装", plot="【VR】另一作品")
    before = raw.copy()
    assert safe_facts(raw, "TEST-001") == {"title": "测试影片。"}
    assert raw == before
    review_display(raw, dict(raw, locked_fields_json='["title","plot"]'), "TEST-001")
    assert raw == before
    review_display(raw, before, "TEST-001")
    assert raw["plot_review"]["original"] == before["plot"]
    assert raw["title"] == "测试影片。" and raw["plot"] == ""


def test_fanza_identity():
    def movie(code, aid):
        return {"product_id": code, "title": "测试", "iteminfo":{"actress":[{"id":aid, "name":"样例"}]}}
    items = [movie("AAA-101",1),movie("AAA-102",1),movie("AAA-103",1),movie("abc00103",1)]
    pages = [{"result":{"items":items}}]
    known = {"AAA-101", "AAA-102"}
    assert len(match(pages,"样例",known)[0]) == 3
    assert match(pages,"样例",{"AAA-101"}) == ([], "identity")
    items.append(movie("AAA-104",2))
    assert match(pages,"样例",known) == ([], "identity")


def test_bounded_lookup():
    gate = threading.Event()

    def run(sid, ad):
        if sid == "slow":
            gate.wait(3)
        return sid, ad, ScrapedRawRecord(sid,"AAA-001",number="AAA-001",title="例",
                                         actors=["样例"],release_date="2025-01-01",
                                         poster_url="example",verified_synopsis=True,plot="剧情"), 5, None
    policy = SourcePolicy()
    try:
        found, skipped = policy.fetch([("slow",None),("a",None),("b",None)],run,"AAA-001",seconds=1)
        assert len(found) == 2 and skipped == ["slow"]
        found, skipped = policy.fetch([("avbase", None), ("r18dev", None), ("official_s1", None)],
                                      run, "AAA-001", seconds=1)
        assert len(found) == 3 and not skipped
    finally:
        gate.set()


def test_safe_undo(api):
    from test_field_refresh import seed
    c, ctx = api
    iid = seed(ctx)
    url = f"/api/v1/items/{iid}/scrape-"
    with ctx.db.catalog_db() as conn:
        before = conn.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0]
    token = c.post(url+"preview", json={"fields":["plot"]}).json()["preview_id"]
    result = c.post(url+"apply", json=dict(fields=["plot"], preview_id=token)).json()
    restore = dict(fields=["plot"], preview_id=result["undo_id"])
    assert c.post(url+"apply", json=restore).is_success
    assert c.post(url+"apply", json=restore).status_code == 409
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == before
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM download_tasks").fetchone()[0] == 0


def test_directory_filters_ads(api, monkeypatch):
    _, ctx = api
    adapter = ctx.scraper._adapters["javdatabase"]
    base = "https://www.javdatabase.com"
    page = base + "/idols/sample/?ipage=2"
    html = f"""<link rel="canonical" href="{page}"><b>JP:</b> 演员  - <b>Alt:</b>
    <p class="display-6 pcard"><a href="https://invalid.example/">ad</a><!-- card-body -->
    <p class="display-6 pcard"><a href="{base}/movies/aaa-123/" class="cut-text">AAA-123</a>
    <a href="{base}/movies/aaa-123/"><img src="{base}/covers/thumb/aa/aaa00123ps.webp"></a>
    2025-07-21<!-- card-body -->
    <p class="display-6 pcard"><a href="{base}/movies/aaa-123-2/" class="cut-text">AAA-123-2</a>
    <!-- card-body -->"""
    monkeypatch.setattr(adapter, "_get", lambda *a, **kw: httpx.Response(
        200, text=html, request=httpx.Request("GET", page)))
    rows, more, skipped = adapter.directory("sample", "演员", 2)
    assert skipped == 1 and not more and len(rows) == 1 and rows[0]["number"] == "AAA-123"
    from server.ingest.work_records import artwork
    assert rows[0]["cover"] == base + "/covers/thumb/aa/aaa00123ps.webp"
    assert not artwork(rows[0]["cover"], "AAA-124")
    assert not artwork(rows[0]["cover"] + "?token=x", "AAA-123")
    import pytest
    with pytest.raises(ValueError):
        adapter.directory("sample", "另一位", 2)


def test_independent_evidence():
    from server.scraper.source_policy import corroborated
    raw = [("javdb", "A"), ("avbase", "B"), ("r18dev", "B"), ("javtrailers", "B")]
    assert corroborated(raw)[0][1] == "A"
    assert corroborated(raw + [("javbus", "B")])[0][1] == "B"


def test_mismatched_cache_cannot_replace_existing_metadata(api):
    _, ctx = api
    key = "SONE-855"
    _catalog(ctx, key)
    ctx.scraper._save_cached_raw(ScrapedRawRecord(
        canonical_key=key, source_id="javdb", number="SONE-856", title="Wrong record"))
    assert ctx.scraper._get_cached_raw("javdb", key) is None
    assert not ctx.scraper.recompute_from_cache(key, persist=True)["ok"]


def test_upgrade_opt_in_and_route_ownership(api):
    import copy
    from server.scraper.rule_packs import RulePackManager
    c, ctx = api
    rules = ctx.rule_packs
    sites = rules.active["sources"]
    extra = {s for s in sites if s.startswith("official_") or s == "javdatabase"}
    assert len(extra) == 13 and all(sites[k]["enabled"] for k in extra)
    for key, brand in [("MIMK-294", "moodyz"), ("MIAA-917", "moodyz"), ("MVSD-710", "mvg"),
                       ("ROE-300", "madonna"), ("RKI-745", "rookie")]:
        assert [sid for sid, a in ctx.scraper._adapters.items()
                if sid.startswith("official_") and a.applies_to(key)] == ["official_" + brand]
    old = copy.deepcopy(rules.active)
    old["version"] = "2026.12.20.1"
    for k in extra - {"official_s1"}:
        del old["sources"][k]
    old["sources"]["official_s1"]["enabled"] = False
    rules.hot_reload(old)
    rules._active = RulePackManager(ctx.db).active
    assert all(not rules.active["sources"][k]["enabled"] for k in extra)
    url = "/api/v1/scraper/sources/"
    assert c.put(url+"official_mvg", json={"enabled": False}).is_success
    enabled = c.post(url+"enable-new").json()["enabled"]
    assert set(enabled) == extra - {"official_s1", "official_mvg"}
    assert c.post(url+"enable-new").json()["enabled"] == []
    reread = RulePackManager(ctx.db).active
    assert {k for k in extra if reread["sources"][k]["enabled"]} == set(enabled)


def test_radar_index_media_and_edition_selection(api, monkeypatch):
    from server.ai.radar_catalogue import store
    from test_radar_gaps import feed, choice
    from test_radar_participation import prepare, NAME
    c, ctx = api
    _, aid = prepare(ctx, monkeypatch)
    fact = dict(actress=[1], maker_id="42", release_date="2019-01-01", runtime_mins="120",
                title_ja="A long example")
    fields = {"DOC-011": fact,
              "FTKTDOC-011": dict(fact, title_ja="【FANZA限定】A long example 特典DVD付き",
                                 jacket_full_url="mono/movie/adult/118ftktdoc011/118ftktdoc011pl"),
              "TKTDOC-011": dict(fact, actress=[2], title_ja="【数量限定】A long example 特典付き")}
    with ctx.db.user_db() as db:
        store(db, 1, NAME, [(k,"r18dev_local",v["title_ja"],"2019-01-01",int("TKT" in k),"") for k,v in fields.items()], "now")
    monkeypatch.setattr(ctx.scraper.r18, "card_records", lambda keys: fields)
    rows = {r["number"]:r for r in feed(c, aid)["items"]}
    assert rows["FTKTDOC-011"]["edition_of"] == "DOC-011"
    assert rows["FTKTDOC-011"]["cover"]
    assert "edition_of" not in rows["TKTDOC-011"]
    assert rows["TKTDOC-011"]["pick_state"] == "uncertain"
    assert choice(c, "TKTDOC-011").status_code == 409
    assert choice(c, "FTKTDOC-012").status_code == 409
    assert feed(c, aid)["collection"]["total"] == 1
    fields["FTKTDOC-011"]["runtime_mins"] = "130"
    assert choice(c, "FTKTDOC-011").status_code == 409
    fields["FTKTDOC-011"]["runtime_mins"] = "120"
    assert choice(c, "FTKTDOC-011").is_success
    assert choice(c, "FTKTDOC-011").json()["created"] is False
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT canonical_key FROM subscription_pool_items")] == ["FTKTDOC-011"]
        assert not db.execute("SELECT 1 FROM download_tasks").fetchone()


def test_missing_art_only_for_verified_actor_and_number(api, monkeypatch):
    from server.ai.radar_gaps import repair_covers
    from server.ingest.work_records import artwork
    from test_radar_gaps import sample, feed
    from test_radar_participation import NAME
    c, ctx = api
    aid = sample(ctx, monkeypatch)
    service = ctx.search_curate
    adapter = ctx.scraper._adapters["javbus"]
    called = []

    def fetch(k):
        called.append(k)
        return ScrapedRawRecord("javbus", k, number=k,
                                actors=[NAME if k == "DOC-011" else "another actor"],
                                release_date="2018-01-01" if k == "DOC-011" else "2020-01-01",
                                source_url="https://www.javbus.com/" + k,
                                fanart_url="https://www.javbus.com/demo.jpg")

    monkeypatch.setattr(adapter, "fetch", fetch)
    assert not feed(c, aid)["items"][0]["cover"] and not called
    recovered = repair_covers(service, 1, NAME, {})
    assert list(recovered) == ["DOC-011"]
    assert set(called) == {"DOC-011", "DOC-012"}
    url = "https://image.mgstage.com/images/sample/sp/502sei/008/pake-03_sp-502sei-008.jpg"
    assert artwork(url, "502SEI-008") == url
    assert not artwork(url, "502SEI-009")
    assert not artwork(url.replace("/008/", "/009/"), "502SEI-008")
