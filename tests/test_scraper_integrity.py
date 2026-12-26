import json
import httpx
from server.config import ProxyRouter, TRAILERS_ENABLED_DEFAULT
from server.scraper.adapters import Jav321Adapter, AVBaseAdapter, ScrapedRawRecord
from server.scraper.rule_packs import RulePackManager
from server.scraper.source_checks import jav321_plot
from test_subscription_inventory import api, _catalog


def test_jav321_main_panel_and_trailer(api):
    _, ctx = api
    story = "\u5f7c\u5973\u306f\u6545\u90f7\u306b\u623b\u308a\u3001\u65b0\u305f\u306a\u751f\u6d3b\u3092\u59cb\u3081\u308b\u3002" * 2
    page = ('<h3>Film</h3><b>\u54c1\u756a</b>: ABW-265<br><div class="panel panel-default"><div class="panel-body">'
            '<div class="row"><div class="col-md-9">metadata</div></div>'
            '<video><source src="https://sample.mgstage.com/a.mp4"></video>'
            '<div class="row"><div class="col-md-12">' + story + ' <ins>advert</ins>\u203b \u914d\u4fe1\u65b9\u6cd5\u306b\u3088\u3063\u3066 disclaimer</div></div></div></div>'
            '<div class="panel panel-default"><div class="panel-body"><div class="row"><div class="col-md-12">ZZZ-999 related content</div></div></div></div>'
            '<a href="/snapshot/1"><img src="//images/prestige/cap_e_1.jpg"></a>'
            '<a href="/snapshot/2"><img src="//images/prestige/pb_e_1.jpg"></a>')
    def handler(req):
        return httpx.Response(302, headers={"Location":"/video/abw-265"}) if req.url.path == "/search" else httpx.Response(200, text=page)
    rec = Jav321Adapter(ctx.rule_packs, ProxyRouter(), transport=httpx.MockTransport(handler)).fetch("ABW-265")
    assert rec.plot == story
    assert rec.trailer_urls == ["https://sample.mgstage.com/a.mp4"]
    assert rec.extrafanart == ["https://www.jav321.com/images/prestige/cap_e_1.jpg"]
    assert not jav321_plot('<div class="panel-body"></div><div class="panel-body"><div class="row"><div class="col-md-12">' + story + '</div></div></div>', 'Film', 'ABW-265')


def test_avbase_structured_trailers():
    record = AVBaseAdapter.from_work("ABW-265", {"title":"Film", "products":[{"image_url":"https://x.test/a.jpg"}, {"sample_movie_url":{"hd":["https://x.test/a.mp4", "https://x.test/stream"]}}]})
    assert record.trailer_urls == ["https://x.test/a.mp4", "https://x.test/stream"]


def test_still_relay_and_field_trailer(api, monkeypatch):
    client, ctx = api
    key = "ABW-265"
    iid = _catalog(ctx, key)
    ctx.rule_packs.active["field_priority"]["extrafanart"] = ["javbus", "javdb"]
    records = {sid: ScrapedRawRecord(sid, key, number=key, title="Film", extrafanart=[f"https://{sid}.test/a.jpg"], trailer_urls=["https://video.test/a.mp4"]) for sid in ("javbus", "javdb")}
    monkeypatch.setattr(ctx.scraper, "fetch_sources", lambda *a, **k: (records, {}))
    seen = []
    def localize(_key, urls):
        seen.append(urls[0])
        return [] if "javbus" in urls[0] else ["/managed/good.webp"]
    monkeypatch.setattr(ctx.scraper, "_localize_stills_webp", localize)
    url = f"/api/v1/items/{iid}/scrape-"
    response = client.post(url + "preview", json={"fields":["extrafanart", "trailer_urls"]})
    assert response.status_code == 200
    preview = response.json()
    assert len(seen) == 2 and preview["lines"][0]["source"] == "javdb"
    assert client.post(url + "apply", json={"fields":["extrafanart", "trailer_urls"], "preview_id":preview["preview_id"]}).is_success
    with ctx.db.catalog_db() as conn:
        row = conn.execute("SELECT extrafanart_json,trailer_urls_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert json.loads(row[0]) == ["/managed/good.webp"]
        assert json.loads(row[1]) == ["https://video.test/a.mp4"]


def test_trailer_setting(api):
    client, ctx = api
    assert TRAILERS_ENABLED_DEFAULT is False
    assert client.put("/api/v1/settings/trailers", json={"enabled":True}).json() == {"enabled":True}
    assert ctx.trailers.enabled and ctx.settings.trailers_enabled
    assert client.get("/api/v1/settings/trailers").json() == {"enabled":True}
    from copy import copy
    from server.context import AppContext
    settings = copy(ctx.settings)
    settings.trailers_enabled = False
    restarted = AppContext(settings)
    assert restarted.settings.trailers_enabled and restarted.trailers.enabled
    from fastapi.testclient import TestClient
    anonymous = TestClient(client.app)
    assert anonymous.put("/api/v1/settings/trailers", json={"enabled":False}).status_code in (401, 403)
    anonymous.close()
    with ctx.db.user_db() as conn:
        assert json.loads(conn.execute("SELECT value_json FROM app_settings WHERE key='trailers_enabled'").fetchone()[0]) is True
    assert client.put("/api/v1/settings/trailers", json={"enabled":False}).json() == {"enabled":False}
    assert not ctx.trailers.enabled


def test_official_rule_migration(api):
    import copy
    _, ctx = api
    old = copy.deepcopy(ctx.rule_packs.active)
    old["version"] = "2026.12.23.1"
    old["sources"]["mgstage"]["channel"] = "site_proxy"
    old["field_priority"]["extrafanart"] = ["fanza", "giga", "avbase", "r18dev", "javbus", "javdb", "jav321", "mgstage", "1pondo", "caribbeancom", "fc2_market", "metatube"]
    old["field_priority"]["trailer_urls"] = ["javdb", "avbase", "r18dev", "giga", "1pondo", "caribbeancom", "javbus", "javtrailers"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE rule_pack_versions SET payload_json=? WHERE active=1", (json.dumps(old),))
    new = RulePackManager(ctx.db).active
    assert new["sources"]["mgstage"]["channel"] == "scraper_proxy"
    assert new["field_priority"]["extrafanart"].index("javdb") < new["field_priority"]["extrafanart"].index("javbus")
    assert {"jav321", "mgstage", "fanza"} <= set(new["field_priority"]["trailer_urls"])


def test_real_still_download_relay(api, monkeypatch):
    import io
    from types import SimpleNamespace
    from PIL import Image
    _, ctx = api
    key = "ABW-265"
    iid = _catalog(ctx, key)
    ctx.rule_packs.active["field_priority"]["extrafanart"] = ["javbus", "javdb"]
    records = {sid: ScrapedRawRecord(sid, key, number=key, title="Film", extrafanart=[f"https://{sid}.test/a.jpg"]) for sid in ("javbus", "javdb")}
    output = io.BytesIO()
    Image.linear_gradient("L").resize((800,600)).convert("RGB").save(output, format="JPEG")
    visited = []
    def handler(req):
        visited.append(req.url.host)
        return httpx.Response(403, content=b"blocked") if req.url.host == "javbus.test" else httpx.Response(200, headers={"content-type":"image/jpeg"}, content=output.getvalue())
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(ctx.scraper, "fetch_sources_with_telemetry", lambda *a, **k: (records, {}, {}))
    monkeypatch.setattr(ctx.scraper, "_download_and_crop_cover", lambda *a, **k: None)
    monkeypatch.setattr(ctx.scraper, "_still_localize_pool", SimpleNamespace(submit=lambda fn, *args: fn(*args)), raising=False)
    assert ctx.scraper.scrape_number(key, use_cache=False)["ok"]
    with ctx.db.catalog_db() as conn:
        saved = json.loads(conn.execute("SELECT extrafanart_json FROM catalog_items WHERE id=?", (iid,)).fetchone()[0])
    assert visited == ["javbus.test", "javdb.test"] and len(saved) == 1 and saved[0].endswith(".webp")


def test_clear_corrupt_plot_respects_locks(api, monkeypatch):
    _, ctx = api
    key = "ABW-265"
    iid = _catalog(ctx, key)
    monkeypatch.setattr(ctx.scraper, "fetch_sources_with_telemetry", lambda *a, **k: ({"javdb":ScrapedRawRecord("javdb", key, number=key, title="Film")}, {}, {}))
    monkeypatch.setattr(ctx.scraper, "_download_and_crop_cover", lambda *a, **k: None)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET plot='ZZZ-999 wrong plot',locked_fields_json='[]' WHERE id=?", (iid,))
    assert ctx.scraper.scrape_number(key, use_cache=False)["ok"]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == ""
        assert conn.execute("SELECT plot FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0] == ""
        conn.execute("UPDATE catalog_items SET plot='ZZZ-999 locked',locked_fields_json='[\"plot\"]' WHERE id=?", (iid,))
    assert ctx.scraper.scrape_number(key, use_cache=False)["ok"]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == "ZZZ-999 locked"


def test_rescrape_clears_cached_translation_of_legacy_jav321_plot(api, monkeypatch):
    import hashlib
    _, ctx = api
    key = "ABW-265"
    iid = _catalog(ctx, key)
    raw = "別の作品の紹介文 MGSだけのおまけ映像"
    translated = "和久井美兔的超最新上瘾按摩服务 53 【附赠仅限MGS的额外影像】"
    monkeypatch.setattr(ctx.scraper, "fetch_sources_with_telemetry", lambda *a, **k: ({"javdb": ScrapedRawRecord("javdb", key, number=key, title="Film")}, {}, {}))
    monkeypatch.setattr(ctx.scraper, "_download_and_crop_cover", lambda *a, **k: None)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET plot=?,locked_fields_json='[]' WHERE id=?", (translated, iid))
        conn.execute("INSERT OR REPLACE INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at,expires_at) VALUES('jav321',?,?,?,?)", (key, json.dumps({"plot": raw}), "now", ""))
        conn.execute("INSERT INTO translation_cache(src_hash,target_lang,field_type,prompt_ver,translated_text,provider,created_at) VALUES(?,?,?,?,?,?,?)", (hashlib.sha256(raw.encode('utf-8')).hexdigest(), "zh-CN", "plot", "v1", translated, "test", "now"))
    assert ctx.scraper.scrape_number(key, use_cache=False)["ok"]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == ""
        assert conn.execute("SELECT plot FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0] == ""


def test_retail_bonus_title_is_not_a_synopsis():
    from server.scraper.source_checks import risky_plot
    assert risky_plot("和久井美兔的超最新上瘾按摩服务 53 【附赠仅限MGS的额外影像】", "Film", "ABW-265")
    assert not risky_plot("她回到了故乡，开始新的生活。附赠仅限MGS的额外影像。", "Film", "ABW-265")


def test_javtrailers_prestige_fallback_and_fanza_videoobject(api):
    from server.scraper.adapters import JavTrailersAdapter, _detail_record
    _, ctx = api
    seen = []
    def handler(req):
        seen.append(req.url.path)
        if len(seen) == 1:
            return httpx.Response(404)
        return httpx.Response(200, text='<h1>Film</h1><script>"https:\\/\\/video.test\\/a.mp4"</script>')
    rec = JavTrailersAdapter(ctx.rule_packs, ProxyRouter(), transport=httpx.MockTransport(handler)).fetch("ABW-265")
    assert seen == ["/video/abw00265", "/video/118abw00265"]
    assert rec.trailer_urls == ["https://video.test/a.mp4"]
    page = '<h1>ABW-265 Film</h1><script type="application/ld+json">{"@type":"VideoObject","contentUrl":"https://video.test/stream"}</script>'
    rec = _detail_record("fanza", "ABW-265", "https://example.test/", page)
    assert rec.trailer_urls == ["https://video.test/stream"]
