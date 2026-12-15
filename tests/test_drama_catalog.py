"""Text-only examples deliberately separate reported counts, player slots and episode labels."""
import pytest

from server.ingest import drama_catalog as cat


def detail(title, href, number, *, label=None):
    return (f'<h1>{title}</h1><div class="wk-ep-grid">'
            f'<a href="{href}" title="第{number}集">{label or number}</a></div>')


def test_calendar_is_not_an_episode_and_does_not_export_the_install_button():
    promo = """<article class="poster"><a href="https://install.example/app">
        <span class="episode">更新至 12 集</span></a><h3>雨的记忆</h3></article>"""
    rows = cat.parse_board("calendar", (f"<template>{promo}</template>{promo}").encode())
    assert len(rows) == 1
    row = rows[0]
    assert row["reported"] == 12 and not row["complete"] and not row["path"] and not row["rank"]
    assert "install" not in str(row)
    with pytest.raises(cat.Unavailable):
        cat.fetch_episodes(None, row)
    chart = '<ol class="ranking-board"><li><strong>02</strong><h3>雨的记忆</h3><small>全 16 集</small></li></ol>'
    other, = cat.parse_board("charts", chart.encode())
    assert other["rank"] == 2 and other["complete"] and other["reported"] == 16
    assert other["key"] != row["key"]


def test_fixed_directory_excludes_unrelated_media_and_urls_and_keeps_seasons():
    def card(title, path, kind="成人短剧"):
        return (f'<a class="card" href="{path}"><span class="eps-flag">更新中 · 7集</span>'
                f'<h3>{title}</h3><div class="meta">{kind} · 123 热度</div></a>')

    path = "/duanju/27-rain/"
    rows = cat.parse_board("ai", ("<h1>AI成人短剧</h1>" + card("雨", path) * 2
                                  + card("雨 第二季", "/duanju/29-rain/") + card("雨", "/duanju/30-rain/")
                                  + card("无关", "/duanju/4-else/", "成人漫剧")
                                  + card("错链", "//other.example/movie") + card("下载APP", path)
                                  + card("带参数", path + "?v=1")).encode())
    assert [r["title"] for r in rows] == ["雨", "雨 第二季", "雨"]
    assert len({r["key"] for r in rows}) == 3 and all(r["reported"] == 7 for r in rows)
    doc = ('<h1>雨</h1><div class="ep-grid"><a href="/duanju/27-rain/7/">7</a>'
           '<a href="/duanju/200-other/3/">3</a><a href="/duanju/27-rain/4/">5</a></div>')
    assert cat.parse_episodes(rows[0], doc.encode()) == [
        {"number": 7, "page_url": cat.BOARDS["ai"].origin + path + "7/"}
    ]
    with pytest.raises(cat.Unavailable):
        cat.parse_episodes(rows[1], doc.encode())


def test_player_index_is_not_an_episode_number():
    page = """<h1>最近更新</h1><article class="film-card wk-wide">
      <h3><a href="/vod/detail/id/7.html">《雨 第二季》</a></h3>
      <p class="wk-wide-m">短剧 / AI短 · 8 集 · <time>今天</time></p></article>"""
    series, = cat.parse_board("recent", page.encode())
    assert series["title"] == "雨 第二季" and series["reported"] == 8
    base = "/vod/play/id/7/sid/1/nid/"
    data = detail("雨 第二季", base+"6.html", 7).replace(
        "</div>", f'<a href="{base}7.html" title="第8集">8</a><a href="/other">6</a></div>')
    rows = cat.parse_episodes(series, data.encode())
    assert [ep["number"] for ep in rows] == [7, 8]
    assert rows[0]["page_url"].endswith("/nid/6.html")
    for bad in (data.replace("7.html", "6.html"), data.replace("雨 第二季", "雨 第一季"),
                detail("雨 第二季", base+"6.html", 7, label=6), detail("雨 第二季", "https://outside.example", 1)):
        with pytest.raises(cat.Unavailable):
            cat.parse_episodes(series, bad.encode())


def test_bounded_public_metadata_only(monkeypatch):
    called = []

    def fake(router, url, **kw):
        assert not kw["follow_redirects"] and kw["limit"] <= 1_000_000
        called.append(url)
        return 302, {"location": "https://install.example"}, b""

    monkeypatch.setattr(cat, "public_fetch", fake)
    with pytest.raises(cat.Unavailable):
        cat.fetch_board(None, "calendar")
    with pytest.raises(cat.Unavailable):
        cat.fetch_episodes(None, {"source": "ai", "path": "//else.example"})
    assert called == [cat.BOARDS["calendar"].origin + "/schedule/"]
    with pytest.raises(cat.Unavailable):
        cat.parse_board("ai", b"<div>" * 700)


def test_pagination_requires_exact_public_link_and_has_a_limit(monkeypatch):
    link = "/biaoqian/aichengrenduanju/page/2/"
    head = ('<h1>AI成人短剧</h1><a class="card" href="/duanju/8-moon/">'
            '<h3>月色</h3><div class="meta">成人短剧</div></a>')

    def page(next_link, num=1):
        return cat.parse_board("ai", (head + f'<a href="{next_link}">下一页 ›</a>').encode(), page=num)

    assert page(link).next_page == 2
    assert not page("//other.invalid" + link).next_page
    assert not page(link + "?alt=1").next_page
    assert not page(link, 2).next_page
    assert not page(link.replace("2", str(cat.MAX_PAGES + 1)), cat.MAX_PAGES).next_page
    calls = []

    def fake(router, url):
        calls.append(url)
        return head.encode()

    monkeypatch.setattr(cat, "_fetch", fake)
    assert len(cat.fetch_older(None, "ai", 2)) == 1
    for source, number in [("charts", 2), ("recent", 2), ("ai", 1), ("ai", 10_000), ("ai", True)]:
        with pytest.raises(cat.Unavailable):
            cat.fetch_older(None, source, number)
    assert calls == [cat.BOARDS["ai"].origin + link]


@pytest.mark.parametrize("source,head,grid,card,number", [
    ("net", "NetflavAI成人短剧", "episode-list",
     '<article class="film-card"><span class="poster-label">更新至第03集</span>'
     '<h3 class="film-title"><a href="/vod/detail/id/67.html">海边</a></h3>'
     '<div class="film-meta"><a href="/vod/type/id/2.html">类别</a></div></article>', 2),
    ("happ", "红果AI成人短剧", "play-episode-grid",
     '<a class="film-card drama-data-card" href="/vod/detail/id/67.html">'
     '<span class="drama-episodes">3集</span><h3>海边</h3><span class="drama-tags">'
     '<span>短剧</span><span>AI短剧</span></span></a>', 25),
])
def test_extra_directories_limit_by_specific_category_and_accept_numbered_labels(source, head, grid, card, number):
    page = f"<h1>{head}</h1>{card}"
    next_page = f'<a href="/vod/show/id/{number}/page/2.html">下一页</a>'
    rows = cat.parse_board(source, (page + next_page).encode())
    assert rows.next_page == 2
    assert len(rows) == 1 and rows[0]["reported"] == 3 and rows[0]["title"] == "海边"
    assert not cat.parse_board(source, (page + next_page.replace("/id/", "/wrong/")).encode()).next_page
    for bad in [page.replace(head, "相关"), page.replace("/vod/detail", "https://outside.invalid/vod/detail"),
                page.replace("/vod/type/id/2", "/vod/type/id/22") if source == "net"
                else page.replace("<span>AI短剧</span>", "<span>其他</span>")]:
        with pytest.raises(cat.Unavailable):
            cat.parse_board(source, bad.encode())
    path = "/vod/play/id/67/sid/1/nid/"
    detail = (f'<h1>海边</h1><a href="{path}4.html">第4集</a><div class="{grid}">'
              f'<a href="{path}1.html">第01集</a><a href="{path}2.html" title="第03集"><span>3</span></a>'
              f'<a href="{path}3.html" title="第07集">第5集</a>'
              '<a href="/vod/play/id/68/sid/1/nid/4.html">第04集</a></div>')
    episodes = cat.parse_episodes(rows[0], detail.encode())
    assert [e["number"] for e in episodes] == [1, 3]
    assert episodes[1]["page_url"] == cat.BOARDS[source].origin + path + "2.html"
    with pytest.raises(cat.Unavailable):
        cat.parse_episodes(rows[0], detail.replace(grid, "related").encode())


def test_relink_requires_same_source_id_and_title_and_no_offsite_url(monkeypatch):
    original = dict(source="ai", path="/duanju/2-moon/", title="星夜", key="e" * 24)
    changed = dict(original, path="/duanju/2-changed/")
    rows = [dict(changed, path="/duanju/3-changed/"), dict(changed, source="net"),
            dict(changed, title="星夜 第二季"), dict(changed, key="f" * 24),
            dict(changed, path="//example.com/duanju/2-other/")]
    monkeypatch.setattr(cat, "fetch_board", lambda router, name: rows)
    assert cat.refreshed_series(None, original) == original
    rows.append(changed)
    assert cat.refreshed_series(None, original) == changed
    assert cat.detail_board(dict(original, source="retired")) is None
    monkeypatch.setattr(cat, "fetch_board", lambda *args: (_ for _ in ()).throw(OSError))
    assert cat.refreshed_series(None, original) == original


@pytest.mark.parametrize("status,reason", [(404, "找不到"), (410, "找不到"), (302, "跳转"), (429, "限制")])
def test_page_unavailable_shows_local_reason_without_leaking_address(monkeypatch, status, reason):
    calls = []

    def respond(router, url, **options):
        calls.append(url)
        assert options["follow_redirects"] is False
        return status, {"location": "https://other.example/"}, b"not disclosed"

    monkeypatch.setattr(cat, "public_fetch", respond)
    with pytest.raises(cat.Unavailable, match=reason) as error:
        cat.fetch_board(None, "net")
    assert len(calls) == 1 and "example" not in str(error.value) and "disclosed" not in str(error.value)
