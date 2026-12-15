"""Each adapter must actually consume the update, not merely display the new hostname."""
from __future__ import annotations

import json

import httpx
import pytest

from server.ai import search_and_curate, vision
from server.ai.subtitle_providers import AvsubtitlesSubtitleProvider, XunleiSubtitleProvider, SubtitleCatProvider
from server.ingest.sniffer import ResourceSnifferService
from server.plugins.site_adapters import DEFAULTS, sites
from server.plugins.site_updates import INDEX, canonical
from server.scraper.anime_dlsite import BangumiClient, DLsiteClient
from server.scraper.adapters import build_default_adapters
from test_site_rules import signer
from test_subscription_inventory import api
from tools.site_pack import template


def host(site):
    return "https://new-" + site.replace("_", "-") + ".example"


@pytest.fixture
def moved(api, signer, monkeypatch):
    _, ctx = api
    rules = ctx.site_rules
    plugins = [dict(template(site), origin=host(site), routes={"/search": "/find", "/v0/": "/next/"},
                    probe={"path": "/about", "contains": "sample"})
               for site in DEFAULTS if not site.startswith("drama.")]
    records = [signer(p) for p in plugins]
    monkeypatch.setattr(vision, "public_fetch", lambda *a, **kw: (200, {}, b"sample"))
    rules.check(content=canonical(dict(format=INDEX, packages=records)).decode())
    for row in rules.read()["pending"]:
        rules.review(row["id"], row["base"], row["digest"], row["fingerprint"], "apply")
    assert len(rules.snapshot.overrides) == len(plugins)
    seen = []

    def reply(request):
        seen.append(str(request.url))
        if request.url.host == "new-avsubtitles.example":
            return httpx.Response(200, text='<a href="/test.jp.srt">Subtitle</a>')
        if request.url.host == "new-subtitlecat.example":
            return httpx.Response(200, text='<a href="/subs/title.html">Subtitle</a>')
        if request.url.host == "new-dlsite.example":
            return httpx.Response(200, json=[{"work_name": "Sample"}])
        return httpx.Response(200, json={"data": []})

    from server.media import image_proxy
    monkeypatch.setattr(image_proxy, "is_safe_public_url", lambda u, **kw: (True, "fixture"))
    return ctx, seen, httpx.MockTransport(reply)


def test_all_scraper_domains_requests_mirrors_and_radar(moved, monkeypatch):
    ctx, seen, transport = moved
    adapters = build_default_adapters(ctx.rule_packs, ctx.proxy_router, transport=transport)
    expected = {site for site, p in DEFAULTS.items() if "刮削" in p["uses"]} - {"bangumi", "dlsite"}
    assert expected
    used = set()
    for adapter in adapters:
        if adapter.source_id == "metatube":  # personal endpoint
            continue
        used.add(adapter.source_id)
        base = adapter.source_config()["domains"][0]
        assert base == host(adapter.source_id)
        adapter._get(base + "/search?q=TEST")
        assert seen[-1] == base + "/find?q=TEST"
    assert used == expected
    assert ctx.rule_packs.active["sources"]["javdb"]["domains"][0] == "https://javdb.com"
    manifest = ctx.search_curate._manifest()
    assert manifest["javdb_mirrors"][0] == host("javdb")
    assert manifest["avbase_base"] == host("avbase")
    assert manifest["r18dev_base"] == host("r18dev")
    calls = []

    def request(proxy, url, **kw):
        calls.append(url)
        assert kw["follow_redirects"] is False
        return 200, {}, b"[]"

    monkeypatch.setattr(search_and_curate, "public_fetch", request)
    ctx.search_curate._http_fetch(manifest["javdb_mirrors"][0] + "/search?q=X")
    assert calls == [host("javdb") + "/find?q=X"]
    ctx.mirrors.update_pools(pools={"javdb": ["https://mine.example", "https://javdb.com"]},
                            active={"javdb": "https://mine.example"})
    assert ctx.search_curate._manifest()["javdb_mirrors"] == ["https://mine.example", host("javdb")]
    ctx.mirrors._transport = transport
    ctx.mirrors.speed_test_and_select(source="javdb", auto_switch=False)
    assert host("javdb") in {url.rstrip("/") for url in seen}
    assert ctx.mirrors.get_pools()["active"]["javdb"] == "https://mine.example"


def test_clues_and_creator_indexes_keep_opt_in_and_custom_urls(moved, monkeypatch):
    ctx, seen, transport = moved
    service = ResourceSnifferService(ctx.db, proxy_router=ctx.proxy_router, transport=transport)
    service.sniff_for_item("TEST-123")
    assert host("javdb") + "/find?q=TEST-123&f=all" in seen
    assert any(x.startswith(host("javbus") + "/TEST-123") for x in seen)
    assert any(x.startswith(host("sukebei") + "/?page=rss") for x in seen)
    seen.clear()
    service.sniff_for_item("TEST-123", extra_urls=["https://personal.example/own"])
    assert seen == ["https://personal.example/own"]
    seen.clear()
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", "[]")
    service.sniff_creator_resources("Example")
    assert not seen
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", json.dumps([
        "sukebei", "btdig", "bt4g", "https://personal.example/path?q={query}"]))
    service.sniff_creator_resources("Example")
    assert {httpx.URL(u).host for u in seen} == {
        "personal.example", "new-btdig.example", "new-sukebei.example", "new-bt4g.example"}


def test_public_subtitles_and_metadata_do_not_redirect_authorized_connections(moved):
    ctx, seen, transport = moved
    proxy = ctx.proxy_router
    x = XunleiSubtitleProvider(proxy_router=proxy, transport=transport)
    x.search("TEST-123")
    assert seen[0].startswith(host("xunlei") + "/oracle/subtitle?")
    a = AvsubtitlesSubtitleProvider(proxy_router=proxy, transport=transport)
    assert a.search("TEST-123")[0].ref_payload["url"] == host("avsubtitles") + "/test.jp.srt"
    cat = SubtitleCatProvider(proxy_router=proxy, transport=transport)
    assert cat.search("TEST-123")[0].ref_payload["page"] == host("subtitlecat") + "/subs/title.html"
    assert not cat._link(cat.base, "https://other.example/subs/2.html")
    bangumi = BangumiClient(proxy_router=proxy, transport=transport)
    bangumi.search_anime("sample")
    assert seen[-1].startswith(host("bangumi") + "/next/search/subjects?")
    own = BangumiClient(proxy_router=proxy, transport=transport, access_token="fixture")
    own.search_anime("sample")
    assert seen[-1].startswith("https://api.bgm.tv/v0/search/subjects?")
    dl = DLsiteClient(proxy_router=proxy, transport=transport)
    dl.fetch_work("RJ01000001")
    assert seen[-1].startswith(host("dlsite") + "/maniax/api/=/product.json?")
    assert not any("javzimu" in url for url in seen)


def test_artwork_scopes_and_guarded_replacements(moved, monkeypatch):
    ctx, seen, transport = moved
    rules = sites(ctx)
    assert rules.asset("https://www.javbus.com/x.jpg") == host("javbus") + "/x.jpg"
    for url in ("https://www.javbus.com/x.jpg?x=1", "https://www.javbus.com/movie.mp4",
                "https://www.javbus.com.example/x.jpg", "https://cdn.jsdelivr.net/some_other_site/profile.png"):
        assert rules.asset(url) == url
    assert rules.asset("https://cdn.jsdelivr.net/gh/gfriends/a.jpg") == host("gfriends") + "/gh/gfriends/a.jpg"
    opts = rules.client_options("javdb", host("javdb"), {"transport": transport, "cookies": httpx.Cookies()})
    assert not opts.get("cookies") and not opts["follow_redirects"]
    with httpx.Client(**opts) as client:
        with pytest.raises(httpx.RequestError):
            client.get("https://other.example/actor")
        with pytest.raises(httpx.RequestError):
            client.get(host("javdb") + "/actor", headers={"Authorization": "fixture"})
        monkeypatch.setattr("server.media.image_proxy.is_safe_public_url", lambda *a, **kw: (False, "offline"))
        with pytest.raises(httpx.RequestError):
            client.get(host("javdb") + "/actor")
    assert not seen


def test_resource_failures_keep_working_results_and_retry_one(moved):
    ctx, _, _ = moved
    seen = []

    def fetch(req):
        key = req.url.host.split(".")[0].removeprefix("new-")
        seen.append(key)
        if key == "javdb":
            raise httpx.ConnectError("private connection detail")
        if key == "javbus":
            return httpx.Response(403, text="denied")
        return httpx.Response(200, text="<rss><channel><item><title>TEST-123 [HD]</title>"
                              "<nyaa:infoHash>" + "a"*40 + "</nyaa:infoHash>"
                              "<nyaa:size>2 GiB</nyaa:size></item></channel></rss>")

    service = ResourceSnifferService(ctx.db, proxy_router=ctx.proxy_router, transport=httpx.MockTransport(fetch))
    data = service.sniff_for_item("TEST-123")
    assert data["failed_sources"] == ["javdb", "javbus"] and len(data["links"]) == 1
    assert "private connection" not in str(data)
    seen.clear()
    second = service.sniff_for_item("TEST-123", source="javdb")
    assert seen == ["javdb"] and second["links"] == data["links"] and second["failed_sources"] == ["javdb"]
    seen.clear()
    with pytest.raises(ValueError):
        service.sniff_for_item("TEST-123", source="something-else")
    assert not seen
    assert service.sniff_for_item("TEST-999", source="javdb", release_date="2099-12-31")["skipped_unreleased"]
    assert not seen


def test_update_markers_paths_and_generated_urls_in_the_actual_reader(moved, signer, monkeypatch):
    ctx, _, _ = moved
    rules = ctx.site_rules
    p = dict(template("javdb"), origin=host("javdb"), routes={"/search": "/find", "/v/": "/work/"},
             markers={"current-title": "primary-title", "video-title": "work-code"}, version=3,
             probe={"path": "/about", "contains": "sample"})
    rules.check(content=canonical(signer(p)).decode())
    row, = rules.read()["pending"]
    rules.review(row["id"], row["base"], row["digest"], row["fingerprint"], "apply")
    seen = []
    listing = '<a href="/work/ABC"><div class="work-code"><strong>TEST-123</strong></div></a>'
    detail = '<strong class="primary-title">TEST-123 夜景</strong>'

    def reply(req):
        seen.append(req.url.path)
        return httpx.Response(200, text=listing if req.url.path == "/find" else detail)
    transport = httpx.MockTransport(reply)
    adapters = build_default_adapters(ctx.rule_packs, ctx.proxy_router, transport=transport)
    reader = next(a for a in adapters if a.source_id == "javdb")
    result = reader.fetch("TEST-123")
    assert seen == ["/find", "/work/ABC"] and "夜景" in result.title
    assert result.source_url == host("javdb") + "/work/ABC"
    seen.clear()
    service = ResourceSnifferService(ctx.db, proxy_router=ctx.proxy_router, transport=transport)
    service.sniff_for_item("TEST-123", source="javdb")
    assert seen == ["/find", "/work/ABC"]
    monkeypatch.setattr(search_and_curate, "public_fetch", lambda *a, **kw: (200, {}, listing.encode()))
    _, page = ctx.search_curate._http_fetch(host("javdb") + "/search?q=TEST-123")
    assert 'href="/v/ABC"' in page and 'class="video-title"' in page
    untouched = '<a href="https://other.example/work/ABC">work-code</a>'
    assert rules.snapshot.page("javdb", host("javdb") + "/", untouched) == untouched
    assert rules.snapshot.page("javdb", "https://custom.example/", listing) == listing
