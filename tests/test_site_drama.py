"""Move a site with old records, a missing slot, private unread and an in-flight check."""
import json
import threading

import pytest

from server.ingest import drama_catalog as catalog
from test_subscription_inventory import api
from test_drama_tracker import send, settled, age
from test_source_clues import viewer
from test_site_api import post, review
from test_site_rules import signer
from tools.site_pack import template


def moved(source="recent"):
    rule = template("drama.recent")
    rule.update(id="drama." + source, origin="https://spring.example")
    if source != "recent":
        rule.update(name="新目录")
    rule["board"].update(path="/shows/", card="section.series", grid="section.slots",
                         detail="/show/{id}/", episode="/go/{id}/{index}/")
    return rule


@pytest.fixture
def scenario(api, monkeypatch):
    c, ctx = api
    world = dict(title="窗外", calls=[], numbers=[1, 3], entered=threading.Event(), release=threading.Event())
    old = catalog.BOARDS["recent"]
    new = moved()

    def page(router, url):
        world["calls"].append(url)
        fresh = url.startswith(new["origin"] + "/")
        title = world["title"]
        link = "/show/12/" if fresh else "/vod/detail/id/12.html"
        if url == old.origin + old.path or url == new["origin"] + new["board"]["path"]:
            tag = "section" if fresh else "article"
            cls = "series" if fresh else "film-card"
            return (f'<h1>最近更新</h1><{tag} class="{cls}"><h3><a href="{link}">{title}</a></h3>'
                    f'<p class="wk-wide-m">AI短剧 · 5集</p></{tag}>').encode()
        if url not in (old.origin + link, new["origin"] + link):
            raise catalog.Unavailable("没有该来源")
        numbers = world["numbers"]
        if world.get("hold") and not fresh:
            world["entered"].set()
            assert world["release"].wait(timeout=12)
        tag = "section" if fresh else "div"
        cls = "slots" if fresh else "wk-ep-grid"
        raw = f'<h1>{title}</h1><{tag} class="{cls}">'
        for index, number in enumerate(numbers, 1):
            path = f"/go/12/{index}/" if fresh else f"/vod/play/id/12/sid/1/nid/{index}.html"
            raw += f'<a href="{path}" title="第{number}集">{number}</a>'
        return (raw + f"</{tag}>").encode()

    monkeypatch.setattr(catalog, "_fetch", page)
    try:
        send(c, "visit")
        first, = settled(c)["items"]
        send(c, "follow", key=first["key"], enabled=True)
        now, = settled(c)["items"]
        assert len(now["episodes"]) == 2
        world["numbers"] = [1, 3, 4]
        age(ctx)
        ctx.drama_tracker.tick()
        before, = settled(c)["items"]
        assert before["new_numbers"] == [4]
        yield c, ctx, world, before
    finally:
        world["release"].set()
        ctx.drama_tracker.close()


def state(data, site):
    return next(r for r in data["items"] if r["id"] == site)


def test_new_origin_paths_and_markup_without_restart_and_with_legacy_rows(scenario, signer):
    c, ctx, w, before = scenario
    other = viewer(c)
    with ctx.db.user_db() as db:
        record = json.loads(db.execute("SELECT series_json FROM drama_tracking").fetchone()[0])
        record.pop("locator", None)
        record.pop("slots", None)
        db.execute("UPDATE drama_tracking SET series_json=?", (json.dumps(record),))
    new = moved()
    action = review(c, signer(new))
    w["calls"].clear()
    installed = post(c, "decide", action="apply", **action)
    assert w["calls"] == [new["origin"] + "/shows/", new["origin"] + "/show/12/"]
    entry, = settled(c)["items"]
    assert entry["page_url"] == "https://spring.example/show/12/"
    assert entry["site_origin"] == "https://spring.example"
    assert entry["key"] == before["key"] and entry["following"] and entry["new_numbers"] == [4]
    assert [ep["number"] for ep in entry["episodes"]] == [1, 3, 4]
    assert entry["episodes"][1]["page_url"] == "https://spring.example/go/12/2/"
    assert not settled(c, other)["items"][0]["episodes"]
    w["numbers"] = [1, 3, 4, 6]
    age(ctx)
    assert ctx.drama_tracker.tick() == 1
    updated, = settled(c)["items"]
    assert updated["new_numbers"] == [4, 6] and w["calls"][-1] == new["origin"] + "/show/12/"
    paused = post(c, "decide", action="pause", site=new["id"], base=state(installed, new["id"])["base"])
    keep, = settled(c)["items"]
    assert keep["disabled"] and not keep["page_url"] and keep["new_numbers"] == [4, 6]
    assert not any(ep["page_url"] for ep in keep["episodes"])
    resumed = post(c, "decide", action="resume", site=new["id"], base=state(paused, new["id"])["base"])
    post(c, "decide", action="rollback", site=new["id"], base=state(resumed, new["id"])["base"])
    restored, = settled(c)["items"]
    assert restored["page_url"] == before["page_url"]
    assert restored["episodes"][:3] == before["episodes"] and restored["new_numbers"] == [4, 6]


def test_different_title_fewer_episodes_and_old_request(scenario, signer):
    c, ctx, w, before = scenario
    args = review(c, signer(moved()))
    w["title"] = "门里"
    assert "不同剧名" in post(c, "decide", 409, **args, action="apply")["detail"]
    w["title"] = "窗外"
    w["numbers"] = [1]
    assert "旧集数" in post(c, "decide", 409, **args, action="apply")["detail"]
    assert not ctx.site_rules.snapshot.overrides
    w.update(hold=True, numbers=[1, 3, 4, 9])
    age(ctx)
    assert ctx.drama_tracker.tick() == 1
    assert w["entered"].wait(timeout=4)
    w["numbers"] = [1, 3, 4]
    post(c, "decide", **args, action="apply")
    w["release"].set()
    ctx.drama_tracker.close()
    after, = settled(c)["items"]
    assert after["new_numbers"] == before["new_numbers"] == [4]
    assert after["page_url"].startswith("https://spring.example/")


def test_new_plugin_removal_keeps_personal_records(scenario, signer):
    c, ctx, w, before = scenario
    new = moved("alt")
    result = post(c, "decide", action="apply", **review(c, signer(new)))
    both = settled(c)["items"]
    assert len(both) == 2 and not both[1]["following"] and both[1]["key"] != before["key"]
    send(c, "follow", key=both[1]["key"], enabled=True)
    assert len(settled(c)["items"][1]["episodes"]) == 3
    post(c, "decide", action="reset", site=new["id"], base=state(result, new["id"])["base"])
    first, second = settled(c)["items"]
    assert second["following"] and second["disabled"] and not second["page_url"]
    assert first["new_numbers"] == [4] and not first["disabled"]


def test_restores_earlier_pages_offline_without_stale_duplicate(scenario, signer):
    c, ctx, w, _ = scenario
    with ctx.db.user_db() as db:
        first = json.loads(db.execute("SELECT items_json FROM drama_boards WHERE source='recent'").fetchone()[0])[0]
        second = dict(first, key="b"*24, title="更早的目录", path="/vod/detail/id/22.html", locator={"id": "22"})
        older = json.dumps([second], ensure_ascii=False)
        db.execute("UPDATE drama_boards SET older_json=?,next_page=4 WHERE source='recent'", (older,))
    assert len(settled(c)["items"]) == 2
    result = post(c, "decide", action="apply", **review(c, signer(moved())))
    assert len(settled(c)["items"]) == 1
    w["calls"].clear()
    post(c, "decide", site="drama.recent", action="rollback", base=state(result, "drama.recent")["base"])
    assert not w["calls"]
    with ctx.db.user_db() as db:
        stored = db.execute("SELECT older_json,next_page FROM drama_boards WHERE source='recent'").fetchone()
        assert tuple(stored) == (older, 4)
    assert len(settled(c)["items"]) == 2


def test_absolute_link_and_fallback_are_bound_to_the_reviewed_origin():
    old = catalog.BOARDS["recent"]
    rule = template("drama.recent")
    rule["board"].update(absolute_links=True, title_fallback="h2", grid_fallback="section.wk-ep-grid")
    listing = ('<h1>最近更新</h1><article class="film-card"><h2><a href="' + old.origin
               + '/vod/detail/id/12.html">样本</a></h2><p class="wk-wide-m">AI短剧 · 5集</p></article>')
    episodes = ('<h1>样本</h1><section class="wk-ep-grid"><a href="' + old.origin
                + '/vod/play/id/12/sid/1/nid/1.html" title="第1集">1</a></section>')
    with pytest.raises(catalog.Unavailable):
        catalog.parse_board("recent", listing.encode())
    with catalog.using({"drama.recent": rule}):
        entry, = catalog.parse_board("recent", listing.encode())
        assert catalog.parse_episodes(entry, episodes.encode())[0]["number"] == 1
        for wrong in [old.origin + ".example", old.origin + "@other.example", old.origin + "/..", "https://other.example"]:
            with pytest.raises(catalog.Unavailable):
                catalog.parse_board("recent", listing.replace(old.origin, wrong).encode())
            with pytest.raises(catalog.Unavailable):
                catalog.parse_episodes(entry, episodes.replace(old.origin, wrong).encode())
    calendar = template("drama.calendar")
    calendar["board"]["progress_fallback"] = "small.episode"
    with catalog.using({"drama.calendar": calendar}):
        entry, = catalog.parse_board("calendar", '<article class="poster"><h3>晨光</h3><small class="episode">第9集</small></article>'.encode())
        assert entry["reported"] == 9


def test_unreadable_page_cache_cannot_block_offline_rollback(scenario, signer):
    c, ctx, w, before = scenario
    result = post(c, "decide", action="apply", **review(c, signer(moved())))
    with ctx.db.user_db() as db:
        key = "site_adapters.v1.pages.recent"
        cache = json.loads(db.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()[0])
        page, = cache.values()
        del page["older_json"]
        db.execute("UPDATE app_settings SET value_json=? WHERE key=?", (json.dumps(cache), key))
    w["calls"].clear()
    restored = post(c, "decide", site="drama.recent", action="rollback", base=state(result, "drama.recent")["base"])
    assert not w["calls"] and state(restored, "drama.recent")["version"] == 1
    series, = settled(c)["items"]
    assert series["key"] == before["key"] and series["following"] and series["new_numbers"] == [4]


def test_new_poster_hosts_are_opt_in_reversible_and_scoped_to_reviewed_board(api, monkeypatch):
    from server.ingest import drama_art as art
    from server.plugins.site_rules import SiteRules
    from test_drama_art import _image
    from test_site_api import BASE
    c, ctx = api
    site, origin = "drama.ai", "https://cover.example"
    root = catalog.BOARDS["ai"].origin
    html = (
        '<h1>AI成人短剧</h1><a class="card" href="/duanju/1-rain/">'
        '<h3>春日</h3><div class="meta">成人短剧</div>'
        '<img data-src="https://cover.example/spring.jpg"></a>'
        '<img src="https://not-a-card.example/a.jpg">'
        '<a class="card" href="/duanju/2-rain/"><h3>小路</h3><div class="meta">成人短剧</div>'
        '<img src="https://third.example/a.jpg?hidden=x">'
        '<img src="http://local.invalid/a.jpg"></a>'
    ).encode()
    directories, photos = [], []
    def board(router, url):
        assert url == root + catalog.BOARDS["ai"].path
        directories.append(url)
        return html
    status = 200
    def photo(router, url, **kw):
        assert url == origin + "/spring.jpg"
        assert kw["follow_redirects"] is False and kw["headers"]["Referer"] == root + "/"
        assert not set(map(str.lower, kw["headers"])) - {"accept", "referer", "user-agent"}
        photos.append(url)
        return status, {}, _image()
    monkeypatch.setattr(catalog, "_fetch", board)
    monkeypatch.setattr(art, "public_fetch", photo)
    endpoint = BASE + "/covers"
    def version():
        return next(x for x in ctx.site_rules.read()["items"] if x["id"] == site)
    def saved():
        with ctx.db.user_db() as conn:
            return [tuple(r) for r in conn.execute("SELECT * FROM drama_boards")]
    before = saved()
    body = dict(site=site, base=version()["base"])
    assert c.post(endpoint, headers=viewer(c), json=dict(body, action="scan")).status_code == 403
    post(c, "covers", 409, action="allow", origins=[origin], **body)
    assert not directories
    scan = post(c, "covers", action="scan", **body)
    trial = scan["cover_trial"]
    assert trial["candidates"] == [{"origin": origin, "count": 1}] and not photos
    assert "/spring.jpg" not in str(scan) and "hidden=x" not in str(scan)
    request = dict(**body, action="allow", receipt=trial["receipt"])
    for forbidden in ("https://another.example", "http://cover.example", "https://127.0.0.1",
                      "https://cover.example/a", "https://cover.example:999", "https://me@cover.example"):
        post(c, "covers", 409, origins=[forbidden], **request)
    assert not photos
    status = 302
    post(c, "covers", 409, origins=[origin], **request)
    assert not version()["approved_covers"]
    status = 200
    post(c, "covers", origins=[origin], **request)
    assert len(photos) == 2 and version()["approved_covers"] == [origin]
    assert not version()["installed"] and not version()["can_rollback"]
    post(c, "covers", 409, origins=[origin], **request)
    assert saved() == before and len(photos) == 2
    with catalog.using(SiteRules(ctx.db, ctx.proxy_router).snapshot.overrides):
        assert list(catalog.parse_board("ai", html).covers.values()) == [origin + "/spring.jpg"]
        assert origin not in catalog.boards()["recent"].rule["cover_origins"]
    assert not catalog.parse_board("ai", html).covers
    post(c, "decide", action="pause", site=site, base=version()["base"])
    post(c, "covers", 409, action="scan", site=site, base=version()["base"])
    post(c, "covers", action="remove", site=site, base=version()["base"], origins=[origin])
    assert version()["approved_covers"] == [] and version()["paused"]
    assert len(photos) == 2
    post(c, "decide", action="resume", site=site, base=version()["base"])
    with catalog.using(SiteRules(ctx.db, ctx.proxy_router).snapshot.overrides):
        assert not catalog.parse_board("ai", html).covers


def test_image_host_permission_invalid_after_origin_or_rule_change():
    from server.plugins import site_covers
    from server.plugins.site_updates import digest
    s = "drama.ai"
    entry = {"active": None, "extra_images": ["https://poster.example"]}
    entry["image_version"] = digest(site_covers._definition(s, entry))
    site_covers.validate(s, entry)
    assert entry["extra_images"]
    entry["address"] = "https://next.example"
    site_covers.validate(s, entry)
    assert "extra_images" not in entry and "image_version" not in entry
