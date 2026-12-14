"""Only an explicitly kept episode may enter that account's pool."""
import json
import threading

import pytest

from server.ingest import short_dramas as drama
from test_source_clues import HINT, companion, viewer
from test_subscription_inventory import api

BASE = "/api/v1/short-dramas"
ALT = "magnet:?xt=urn:btih:" + "d" * 40
SECOND = "ed2k://|file|sample.mp4|499400099|" + "e" * 32 + "|/"


def send(c, route, *, expected=200, headers=None, **body):
    r = c.post(f"{BASE}/{route}", json=body, headers=headers)
    assert r.status_code == expected, r.text
    if expected == 200:
        assert "no-store" in r.headers["cache-control"]
    return r.json()


def feed(c, label, content, **kw):
    return send(c, "import", name=label, content=content, **kw)


def test_rss_text_and_json_group_episodes_without_guessing_catalog_id(api, monkeypatch):
    c, ctx = api
    monkeypatch.setattr(drama, "public_fetch", lambda *a, **k: pytest.fail("implicit network"))
    before = c.get(BASE)
    assert before.json()["items"] == [] and before.json()["can_fetch"]
    assert "no-store" in before.headers["cache-control"]
    group = feed(c, "片单", f"星空 第2集 {SECOND}\n星空 第1集 {HINT}")["items"][0]
    assert group["title"] == "星空" and group["ranked"] is False
    assert [ep["label"] for ep in group["episodes"]] == ["第1集", "第2集"]
    rss = f"<rss><channel><item><title>星空 EP01</title><link>{HINT.replace('&', '&amp;')}</link></item></channel></rss>"
    feed(c, "乙榜", rss)
    state = feed(c, "甲榜", json.dumps({"items": [
        {"title": "星空 EP01 另一版", "magnet": ALT, "rank": 5},
        {"title": "落日", "link": "https://guide.example/series/22", "episode": "2", "rank": 1},
    ]}))
    assert "magnet:" not in json.dumps(state)
    sunset, star = state["items"]
    assert sunset["rank"] == 1 and sunset["ranked"]
    assert star["rank"] == 5 and star["rank_source"] == "甲榜"
    assert star["episode_count"] == 2 and sunset["episode_count"] == 1
    assert len(star["episodes"]) == 3 and len(star["sources"]) == 3
    assert star["episodes"][0]["sources"] == ["片单", "乙榜"]
    assert [ep["label"] for ep in star["episodes"]] == ["第1集", "第1集", "第2集"]
    assert star["episodes"][0]["id"] == group["episodes"][0]["id"]
    assert sunset["episodes"][0]["page_url"].startswith("https://guide.example/")
    send(c, "keep", id=sunset["episodes"][0]["id"], expected=409)
    out = send(c, "follow", key=star["key"], enabled=True)
    assert out["items"][0]["title"] == "星空" and out["items"][0]["following"]
    with ctx.db.user_db() as conn:
        assert not conn.execute("SELECT * FROM subscription_pool_items").fetchall()
    for ep in star["episodes"]:
        for _ in range(2):
            out = send(c, "keep", id=ep["id"])
    assert all(e["saved"] for e in out["items"][0]["episodes"])
    for source in out["feeds"]:
        send(c, "remove", id=source["id"])
    assert not c.get(BASE).json()["items"]
    with ctx.db.user_db() as conn:
        rows = conn.execute("SELECT canonical_key,decision,meta_json FROM subscription_pool_items").fetchall()
        assert len(rows) == 3
        assert all(r[0].startswith("CR-") and r[1] == "wanted" for r in rows)
        assert all(json.loads(r[2])["origins"] == ["热门短剧"] for r in rows)


@pytest.mark.parametrize("first", ["companion", "short_drama"])
def test_file_identity_and_owner_isolation(api, first):
    c, ctx = api
    other = viewer(c)
    if first == "companion":
        companion(c, "已知")
    group = feed(c, "我的榜单", f"银河 第1集 {HINT}")["items"][0]
    ep = group["episodes"][0]
    assert ep["saved"] == (first == "companion")
    send(c, "keep", id=ep["id"])
    if first == "short_drama":
        companion(c, "已知")
    with ctx.db.user_db() as conn:
        rows = conn.execute("SELECT meta_json,ingest_note FROM subscription_pool_items").fetchall()
        assert len(rows) == 1
        assert rows[0][1] == "已知" and set(json.loads(rows[0][0])["origins"]) == {"浏览器伴侣", "热门短剧"}
    assert c.get(BASE, headers=other).json()["items"] == []
    assert not c.get(BASE, headers=other).json()["can_fetch"]
    send(c, "keep", id=ep["id"], headers=other, expected=409)
    send(c, "follow", key=group["key"], enabled=True, headers=other, expected=409)
    send(c, "sniff", headers=other, expected=403)
    feed(c, "", "https://chart.example/rss", headers=other, expected=403)
    out = feed(c, "", f"银河 第1集 {HINT}", headers=other)
    assert not out["items"][0]["episodes"][0]["saved"] and len(c.get(BASE).json()["feeds"]) == 1


def test_multiple_public_lists_and_failed_refresh_preserve_good_rows(api, monkeypatch):
    c, ctx = api
    first = "https://alpha.example/chart"
    second = "https://beta.example/chart"
    calls = []
    broken = set()

    def fetch(router, url, *, limit, timeout):
        calls.append(url)
        assert limit <= 1_000_000 and timeout <= 5
        if url in broken:
            raise OSError(url)
        item = {"title": "星空 第1集", "uri": ALT} if url == first else {"title": "星空 第2集", "uri": SECOND}
        return 200, {}, json.dumps([item]).encode()

    def sniff(name, **params):
        assert name == "成人短剧" and params["kind"] == "short_drama"
        return {"sources_tried": ["plugin:example"], "items": [{"title": "另一部", "uri": HINT}]}

    monkeypatch.setattr(drama, "public_fetch", fetch)
    monkeypatch.setattr(ctx.sniffer, "sniff_creator_resources", sniff)
    state = feed(c, "摘选", first + "\n" + second + "\n" + first)
    assert len(state["feeds"]) == 2 and len(state["items"]) == 1
    assert "alpha.example" not in json.dumps(state)
    assert sorted(calls) == sorted([first, second])
    follow = send(c, "follow", key=state["items"][0]["key"], enabled=True)
    assert follow["items"][0]["following"]
    broken.add(second)
    out = send(c, "sniff")
    assert out["feeds"][1]["warning"] and not out["feeds"][0]["warning"]
    assert len(out["items"]) == 2 and len(out["items"][0]["episodes"]) == 2
    assert out["items"][0]["following"]
    assert "beta.example" not in json.dumps(out)
    assert len(calls) == 4
    broken.clear()
    out = send(c, "sniff")
    assert len(out["feeds"]) == 3 and all(not f["warning"] for f in out["feeds"])


def test_rejects_non_public_or_malformed_and_bounds_the_shelf(api, monkeypatch):
    c, ctx = api
    monkeypatch.setattr(drama, "public_fetch", lambda *a, **kw: pytest.fail("unsafe external request"))
    for url in ("http://127.0.0.1/chart", "http://[::1]/rss", "https://u@chart.example/",
                "https://example.org/rss?api_key=private", "https://example.org/?%74oken=private",
                "https://example.org/#access_token=private", "file:///local", "javascript:alert(1)",
                "http://192.168.1.10/x", "https://local.lan/feed"):
        r = feed(c, "", url, expected=409)
        assert url not in str(r)
    feed(c, "", "示例 " + ALT + "&xl=12", expected=409)
    feed(c, "", "<!DOCTYPE foo><rss/>", expected=409)
    for i in range(drama.SOURCE_LIMIT):
        feed(c, str(i), "剧目 " + ALT)
    feed(c, "新的", "剧目 " + ALT, expected=409)
    state = feed(c, "0", "剧目 " + SECOND)
    assert len(state["feeds"]) == drama.SOURCE_LIMIT


def test_removing_during_sniff_cannot_revive_a_feed(api, monkeypatch):
    c, ctx = api
    running, done = threading.Event(), threading.Event()

    def fetch(*a, **kw):
        if running.is_set():
            done.wait(3)
        return 200, {}, json.dumps([{"title": "星空", "uri": HINT}]).encode()

    monkeypatch.setattr(drama, "public_fetch", fetch)
    monkeypatch.setattr(ctx.sniffer, "sniff_creator_resources", lambda *a, **kw: {})
    row = feed(c, "", "https://chart.example/feed")["feeds"][0]

    def refresh(*a, **kw):
        running.set()
        return fetch()

    monkeypatch.setattr(drama, "public_fetch", refresh)
    result = []
    bg = threading.Thread(target=lambda: result.append(send(c, "sniff")))
    bg.start()
    assert running.wait(4)
    send(c, "remove", id=row["id"])
    done.set()
    bg.join(5)
    assert result and result[0]["feeds"] == []


def test_rss_page_ignores_image_attachment_and_uses_actual_source_rank(api):
    c, _ = api
    snapshot = feed(c, "源榜", """<rss><channel><item>
      <title>第2话</title><rank>3</rank><series>望海</series><episode>2</episode><season>1</season>
      <link>https://sample.example/2</link>
      <enclosure type="image/jpeg" url="https://sample.example/poster.jpg" length="30556"/>
    </item></channel></rss>""")
    show, = snapshot["items"]
    ep, = show["episodes"]
    assert show["title"] == "望海" and show["rank"] == 3
    assert ep["label"] == "第1季 第2集" and ep["page_url"] == "https://sample.example/2"


def test_two_enabled_indexes_retain_episode_and_rank_without_counting_a_duplicate_twice(api, monkeypatch):
    from types import SimpleNamespace

    c, ctx = api
    rows = {
        "east": [
            {"series": "绿灯以后", "title": "意外再会", "rank": 7, "season": 2, "episode": 3, "uri": HINT},
            {"series": "绿灯以后", "title": "海港", "season": 2, "episode": 4, "uri": ALT},
        ],
        "west": [
            {"series": "绿灯以后", "title": "意外再会", "rank": 3, "season": 2, "episode": 3, "uri": HINT},
            {"series": "星空来客", "title": "原点", "season": 1, "episode": 1, "uri": "https://sample.example/star"},
        ],
    }
    with ctx.db.user_db() as conn:
        conn.executemany(
            "INSERT INTO plugin_registry(plugin_id,name,version,slot,source_path,manifest_json,updated_at) "
            "VALUES(?,?,'1.0','sources','','{}','2026-12-15')", [("east", "东岸周榜"), ("west", "西岸新剧")],
        )
    plugins = {k: SimpleNamespace(sniff_creator_resources=lambda payload, k=k: rows[k]) for k in rows}
    monkeypatch.setattr(ctx.plugins, "_loaded_modules", plugins)
    monkeypatch.setattr(ctx.plugins, "emit_event", lambda *a: [])
    initial = send(c, "sniff")
    ranked, unranked = initial["items"]
    east, west = initial["feeds"]
    assert [east["name"], west["name"]] == ["东岸周榜", "西岸新剧"]
    assert east["count"] == west["count"] == 2
    assert ranked["title"] == "绿灯以后" and ranked["rank"] == 3 and ranked["rank_source"] == "西岸新剧"
    assert ranked["sources"] == ["东岸周榜", "西岸新剧"] and ranked["episode_count"] == 2
    current, upcoming = ranked["episodes"]
    assert current["label"] == "第2季 第3集" and current["sources"] == ranked["sources"]
    assert "绿灯以后" in current["title"] and "意外再会" in current["title"]
    assert upcoming["label"] == "第2季 第4集" and upcoming["sources"] == ["东岸周榜"]
    assert not unranked["ranked"] and unranked["sources"] == ["西岸新剧"]
    send(c, "follow", enabled=True, key=ranked["key"])
    send(c, "keep", id=current["id"])
    rows["east"] = rows["east"][:1]
    rows["west"] = None
    state = send(c, "sniff")
    healthy, delayed = state["feeds"]
    assert not healthy["warning"] and delayed["warning"]
    assert delayed["updated_at"] == west["updated_at"] and delayed["id"] == west["id"]
    first, second = state["items"]
    assert first["following"] and first["rank_source"] == "西岸新剧"
    assert len(first["episodes"]) == 1 and first["episodes"][0]["saved"]
    assert second["title"] == "星空来客"
    removed = send(c, "remove", id=west["id"])
    assert "手动嗅探" in removed["message"] and len(removed["feeds"]) == 1
    assert removed["feeds"][0]["id"] == east["id"]
    assert removed["items"][0]["following"] and removed["items"][0]["episodes"][0]["saved"]
    rows["west"] = []
    first, = send(c, "sniff")["items"]
    assert first["rank"] == 7 and first["sources"] == ["东岸周榜"]


def test_short_series_metadata_through_normal_rss_index_only(api, monkeypatch):
    import httpx

    c, ctx = api
    rss = """<rss><channel><item><title>短剧 · 暮色</title><series>望海</series>
    <season>1</season><episode>8</episode><rank>9</rank>
    <link>https://sample.example/8</link>
    <enclosure type="image/jpeg" url="https://sample.example/8.jpg" length="4096"/>
    </item></channel></rss>"""
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", json.dumps(["https://sample.example/feed"]))
    monkeypatch.setattr(ctx.sniffer, "_transport", httpx.MockTransport(lambda _: httpx.Response(200, text=rss)))
    monkeypatch.setattr(ctx.plugins, "emit_event", lambda *a: [])
    show, = send(c, "sniff")["items"]
    assert show["rank"] == 9 and show["title"] == "望海"
    ep, = show["episodes"]
    assert ep["label"] == "第1季 第8集" and ep["page_url"] == "https://sample.example/8"
    assert ctx.sniffer.sniff_creator_resources("暮色")["items"] == []


def test_each_index_can_contribute_when_one_chart_already_fills_the_shelf(api, monkeypatch):
    from types import SimpleNamespace

    _, ctx = api
    crowded = [{"title": f"剧集 {i}", "uri": f"https://sample.example/{i}"} for i in range(100)]
    fresh = [{"title": "另一部", "uri": HINT, "episode": 8, "rank": 2}]
    plugins = SimpleNamespace(_loaded_modules={
        "many": SimpleNamespace(sniff_creator_resources=lambda request: crowded),
        "other": SimpleNamespace(sniff_creator_resources=lambda request: fresh),
    })
    monkeypatch.setenv("AVERA_CREATOR_SNIFF_INDEXERS", "[]")
    results = ctx.sniffer.sniff_creator_resources("成人短剧", plugin_manager=plugins, kind="short_drama", limit=3)
    assert [item["title"] for item in results["items"]] == ["剧集 0", "另一部", "剧集 1"]
    assert results["items"][1]["rank"] == 2


def test_atom_artwork_and_self_link_do_not_replace_the_episode_page(api):
    c, _ = api
    result = feed(c, "新剧", """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>望海 EP03</title>
      <link rel="alternate" type="text/html" href="https://sample.example/play/3"/>
      <link rel="enclosure" type="image/jpeg" href="https://sample.example/art/3"/>
      <link rel="self" href="https://sample.example/feed/3"/>
    </entry></feed>""")
    show, = result["items"]
    ep, = show["episodes"]
    assert ep["page_url"] == "https://sample.example/play/3"
    assert ep["number"] == 3


def test_the_first_title_only_source_cannot_hide_a_confirmed_episode_or_change_a_follow(api):
    c, ctx = api
    initial = feed(c, "简表", f"绿灯以后 {HINT}")["items"][0]
    send(c, "follow", key=initial["key"], enabled=True)
    show, = feed(c, "详表", json.dumps([
        {"series": "绿灯以后", "title": "再会", "episode": 3, "season": 2, "uri": HINT},
        {"series": "绿灯以后", "title": "海港", "episode": 4, "season": 2, "uri": SECOND},
    ]))["items"]
    assert show["following"] and show["episode_count"] == 2
    ep, later = show["episodes"]
    assert ep["label"] == "第2季 第3集" and ep["sources"] == ["简表", "详表"]
    assert later["label"] == "第2季 第4集"
    send(c, "keep", id=ep["id"])
    with ctx.db.user_db() as conn:
        note, meta = conn.execute("SELECT ingest_note,meta_json FROM subscription_pool_items").fetchone()
    assert note == "" and json.loads(meta)["title"] == ep["title"]
    assert "绿灯以后" in ep["title"] and "第3集" in ep["title"]
