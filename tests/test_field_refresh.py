import io
import json
import httpx
from PIL import Image
from test_subscription_inventory import api, _catalog, _source
from server.scraper.adapters import ScrapedRawRecord
from server.scraper.cropper import smart_crop_poster
from server.scraper.source_checks import jav321_plot

KEY = "TEST-123"
SYNOPSIS = "旅途中的一场意外让两位老友重逢。他们决定回到故乡，重新找回曾经丢失的那一段记忆。"


def test_long_synopsis_and_vr_boundaries():
    from server.scraper.source_checks import risky_plot
    assert risky_plot("来自推荐栏的另一部作品…", "Film", KEY)
    assert not risky_plot("彼女は故郷に戻り新たな生活を始める。" * 5 + "……", "Film", KEY)
    assert not risky_plot("Everywhere there are memories.", "Film", KEY)
    assert risky_plot("【VR】別バージョンの作品", "Film", KEY)


def test_placeholder_image_and_gradient():
    from PIL import ImageDraw
    from server.scraper.cropper import is_placeholder_image_bytes
    img = Image.new("RGB", (800, 538), "white")
    ImageDraw.Draw(img).text((300, 260), "NOW PRINTING", fill="gray")
    out = io.BytesIO()
    img.save(out, format="BMP")
    assert is_placeholder_image_bytes(out.getvalue())
    assert not is_placeholder_image_bytes(art())


def test_stills_drop_placeholder_and_failed_download(api, monkeypatch):
    _, ctx = api
    real = httpx.Client
    def handle(req):
        if req.url.path == "/dead":
            return httpx.Response(404)
        if req.url.path == "/blank":
            out = io.BytesIO()
            Image.new("RGB", (800, 538), "white").save(out, format="BMP")
            return httpx.Response(200, content=out.getvalue())
        return httpx.Response(200, content=art())
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle)))
    result = ctx.scraper._localize_stills_webp(KEY, ["https://invalid.example/dead", "https://invalid.example/blank", "https://invalid.example/good"])
    assert len(result) == 1 and result[0].endswith(".webp")


def test_rescrape_keeps_existing_art_when_downloads_fail(api, monkeypatch):
    from types import SimpleNamespace
    _, ctx = api
    iid = _catalog(ctx, KEY)
    old = ["/existing/still.webp"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path=?,fanart_path=?,extrafanart_json=? WHERE id=?",
                  ("/existing/poster.webp", "/existing/wide.webp", json.dumps(old), iid))
    record = ScrapedRawRecord("javdb", KEY, number=KEY, title="Film", actors=["Actor"],
                              poster_url="https://invalid.example/bad.jpg",
                              extrafanart=["https://invalid.example/bad-still.jpg"])
    monkeypatch.setattr(ctx.scraper, "fetch_sources_with_telemetry", lambda *a, **kw: ({"javdb": record}, {}, {}))
    monkeypatch.setattr(ctx.scraper, "_download_and_crop_cover", lambda *a, **kw: None)
    monkeypatch.setattr(ctx.scraper, "_localize_stills_webp", lambda *a: [])
    monkeypatch.setattr(ctx.scraper, "_still_localize_pool", SimpleNamespace(submit=lambda fn, *args: fn(*args)), raising=False)
    assert ctx.scraper.scrape_number(KEY, persist=True)["ok"]
    with ctx.db.catalog_db() as c:
        row = c.execute("SELECT poster_path,fanart_path,extrafanart_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert row[0] == "/existing/poster.webp" and row[1] == "/existing/wide.webp"
        assert json.loads(row[2]) == old


def art(size=(800, 600)):
    out = io.BytesIO()
    Image.linear_gradient("L").resize(size).convert("RGB").save(out, format="PNG")
    return out.getvalue()


def seed(ctx):
    iid = _catalog(ctx, KEY)
    _source(ctx, iid, KEY)
    folder = ctx.scraper.assets_dir / "posters"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "raw_sample.jpg"
    path.write_bytes(art((125,125)))
    bad = ScrapedRawRecord("jav321", KEY, title="原片名", plot="来自推荐栏的另一部作品…",
                           fanart_url="https://invalid.example/mono/actjpgs/01.jpg")
    ctx.scraper._save_cached_raw(bad)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET title=?,plot=?,poster_path=?,locked_fields_json=? WHERE id=?",
                  ("手工片名", bad.plot, str(path), '["title"]', iid))
    good = ScrapedRawRecord("sample", KEY, number=KEY, title="新片名", plot=SYNOPSIS, actors=["样例演员"],
                            studio="样例发行方", poster_url="https://invalid.example/test.jpg")
    ctx.scraper.fetch_sources = lambda *a, **kw: ({"sample":good}, {})
    return iid


def test_confirm_only_selected_and_stale(api):
    client, ctx = api
    iid = seed(ctx)
    url = f"/api/v1/items/{iid}/scrape-"
    issues = client.get("/api/v1/scraper/quality-check").json()["items"]
    assert set(issues[0]["issues"]) == {"poster","plot"}
    def preview():
        return client.post(url+"preview", json={"fields":["plot","title","actors","director","studio"]}).json()
    def apply(token, *fields):
        return client.post(url+"apply", json={"fields":fields,"preview_id":token})
    assert client.post(url+"preview", json={"fields":["number"]}).status_code == 422
    p = preview()
    assert p["lines"][1]["reason"] and p["lines"][3]["reason"]
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT plot FROM catalog_items").fetchone()[0] != SYNOPSIS
        c.execute("UPDATE catalog_items SET studio='手动修正'")
    assert apply(p["preview_id"], "plot").status_code == 409
    p = preview()
    assert apply(p["preview_id"], "title").status_code == 422
    assert apply(p["preview_id"], "plot", "actors").is_success
    assert apply(p["preview_id"], "plot").status_code == 409
    with ctx.db.catalog_db() as c:
        assert tuple(c.execute("SELECT plot, title, studio FROM catalog_items").fetchone()) == (SYNOPSIS,"手工片名","手动修正")
        assert c.execute("SELECT COUNT(*) FROM item_actors").fetchone()[0] == 1
        assert c.execute("SELECT plot FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0] == SYNOPSIS
    with ctx.db.user_db() as c:
        assert c.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 0


def test_source_evidence_and_avatar(api):
    _, ctx = api
    seed(ctx)
    old = ctx.scraper._get_cached_raw("jav321",KEY)
    merged = ctx.scraper.normalizer.merge_records(KEY, {"jav321":old})
    assert not merged.plot and not merged.fanart_url
    html = '<div class="row"><div class="col-md-12">unrelated work with enough text</div></div>'
    assert not jav321_plot(html,"",KEY)
    assert jav321_plot(html+'<div class="description"><p>'+SYNOPSIS+'</p><aside>推荐</aside></div>',"",KEY) == SYNOPSIS
    assert not jav321_plot('<div class="description">ZZZ-322 '+SYNOPSIS+'</div>',"",KEY)


def test_art_relay(api, monkeypatch, tmp_path):
    _, ctx = api
    seen = []
    real = httpx.Client
    def handle(req):
        seen.append(req.url.path)
        data = {"bad":b"x"*4000,"small":art((125,125)),"good":art()}[req.url.path[1:]]
        return httpx.Response(200,content=data)
    monkeypatch.setattr(httpx,"Client",lambda **kw:real(transport=httpx.MockTransport(handle)))
    base = "https://invalid.example/"
    result = ctx.scraper._download_and_crop_cover(KEY,"","",backup_urls=[
        base+name for name in ["mono/actjpgs/01.jpg","small","bad","good"]])
    assert result and seen == ["/small","/bad","/good"]
    file = tmp_path/"raw.bmp"
    Image.new("RGB",(320,480),"red").save(file)
    one = smart_crop_poster(file,tmp_path)
    Image.new("RGB",(320,480),"blue").save(file)
    assert smart_crop_poster(file,tmp_path)["output_path"] != one["output_path"]


def test_structured_synopsis():
    from server.scraper.source_checks import structured_plot
    html = '<script type="application/ld+json">' + json.dumps({"@graph":[
        {"@type":"Movie", "sku":"TEST-321","description":"wrong"*30},
        {"@type":"Movie", "sku":KEY,"description":SYNOPSIS}]}) + '</script>'
    assert structured_plot(html,"Film",KEY) == SYNOPSIS
    assert not structured_plot(html,"Film","TEST-500")


def test_temp_to_real_and_asset_revision(api,monkeypatch):
    client, ctx = api
    iid = seed(ctx)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path=''")
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO temp_cover(user_id,canonical_key,file_id,ms,ready,updated_at) "
                  "VALUES(1,?,1,0,1,'2026-01-01')",(KEY,))
    def card():
        return ctx.query_builder.query_items({},sign_fn=ctx.sign_media_urls)["items"][0]["poster"]
    assert 'tempcover' in card()
    path = f"/api/v1/items/{iid}/scrape-"
    import types
    import server.scraper.engine as engine
    def deliver(req):
        return httpx.Response(200,content=art())
    monkeypatch.setattr(engine,"httpx",types.SimpleNamespace(
        Client=lambda **kw:httpx.Client(transport=httpx.MockTransport(deliver))))
    fields = ["poster","plot"]
    response = client.post(path+"preview",json={"fields":fields}).json()
    assert "tempcover" in card()
    assert client.post(path+"apply",json={"fields":fields,"preview_id":response["preview_id"]}).is_success
    url = card()
    assert "tempcover" not in url and "&rev=" in url
    assert client.get(url).is_success
    assert "&rev=" in client.get(f"/api/user/item/{iid}").json()["poster"]
    assert not client.get("/api/v1/scraper/quality-check").json()["items"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path='another.webp'")
    assert card().split("&rev=")[1] != url.split("&rev=")[1]


def test_locked_empty_and_wrong_work(api):
    client,ctx = api
    iid = seed(ctx)
    url = f"/api/v1/items/{iid}/scrape-preview"
    wrong = ScrapedRawRecord("sample", KEY, number="TEST-122", plot=SYNOPSIS)
    ctx.scraper.fetch_sources = lambda *a,**kw: ({"sample":wrong}, {})
    result = client.post(url,json={"fields":["title","plot"]}).json()
    assert result["incomplete"] and not result["preview_id"]
    ctx.scraper.fetch_sources = lambda *a,**kw: ({}, {"example":"timeout"})
    assert not client.post(url,json={"fields":["plot"]}).json()["preview_id"]
    assert client.post(url,json={"fields":[]}).status_code == 422
    client.headers.clear()
    client.cookies.clear()
    assert client.post(url,json={"fields":["plot"]}).status_code in (401,403)
    assert client.get("/api/v1/scraper/quality-check").status_code in (401,403)

def test_expiry_account_and_restart(api,monkeypatch):
    from server.scraper import field_refresh as f
    from fastapi import HTTPException
    import pytest
    _,ctx = api
    iid = seed(ctx)
    def new():
        return f.preview(ctx,1,iid,["plot"])["preview_id"]
    token = new()
    with pytest.raises(HTTPException):
        f.commit(ctx,2,iid,token,["plot"])
    entry = ctx._field_previews[token]
    ctx._field_previews[token]=(0,*entry[1:])
    with pytest.raises(HTTPException):
        f.commit(ctx,1,iid,token,["plot"])
    token = new()
    del ctx._field_previews
    with pytest.raises(HTTPException):
        f.commit(ctx,1,iid,token,["plot"])


def test_health_pagination(api):
    client,ctx = api
    url="/api/v1/scraper/quality-check"
    assert client.get(url).json()["checked"]==0
    with ctx.db.catalog_db() as c:
        from server.providers.base import upsert_catalog_item
        for i in range(101):
            k = f"TEST-{i+100}"
            upsert_catalog_item(c,canonical_key=k,number=k,title=k)
    page=client.get(url).json()
    assert page["next"] and page["checked"]==100
    end=client.get(url+"?after="+str(page["next"])).json()
    assert end["checked"]==1 and not end["next"]


def test_preview_pass_two_must_not_learn_or_cache(api, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, KEY)
    _source(ctx, iid, KEY)
    calls = []

    class Source:
        tier = 1

        def __init__(self, name):
            self.source_id = name

        def is_enabled(self):
            return True

        def source_config(self):
            return {}

        def applies_to(self, key):
            return self.source_id != "giga"

        def fetch(self, key, *, force_apply=False):
            calls.append((self.source_id, force_apply))
            return ScrapedRawRecord(self.source_id, key, number=key, studio="GIGA", title="新资料")

    engine = ctx.scraper
    monkeypatch.setattr(engine, "_adapters", {name: Source(name) for name in ("jav321", "giga")})
    draft = c.post(f"/api/v1/items/{iid}/scrape-preview", json={"fields": ["studio"]})
    assert draft.is_success and draft.json()["preview_id"]
    assert calls == [("jav321", False), ("giga", True)]
    assert "TEST" not in engine._load_learned_giga_prefixes()
    with ctx.db.user_db() as u, ctx.db.catalog_db() as cat:
        assert not u.execute("SELECT 1 FROM app_settings WHERE key='learned_giga_prefixes_v1'").fetchone()
        assert not cat.execute("SELECT 1 FROM scrape_raw_cache").fetchone()
    engine.fetch_sources(KEY, use_cache=False, cache_results=False)
    assert "TEST" in engine._load_learned_giga_prefixes()


def test_tampered_value_locked_account_and_invalid_locks(api):
    c, ctx = api
    iid = seed(ctx)
    url = f"/api/v1/items/{iid}/scrape-"
    payload = {"fields": ["plot"]}
    draft = c.post(url+"preview", json=payload).json()
    payload["preview_id"] = draft["preview_id"]
    assert c.post(url+"apply", json={**payload,"plot": "自造值"}).status_code == 422
    with ctx.db.user_db() as u:
        u.execute("BEGIN IMMEDIATE")
        from server.scraper.field_refresh import commit
        import pytest
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            commit(ctx, 1, iid, payload["preview_id"], ["plot"])
        assert error.value.status_code == 409
    with ctx.db.catalog_db() as cat:
        assert cat.execute("SELECT plot FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] != SYNOPSIS
        cat.execute("UPDATE catalog_items SET locked_fields_json='{}' WHERE id=?", (iid,))
    assert c.post(url+"preview", json={"fields": ["plot"]}).status_code == 409
    info = c.get("/api/v1/scraper/quality-check").json()["items"][0]
    assert set(info["locked"]) == {"poster", "plot"}
