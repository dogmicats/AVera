"""V1 short dramas, using only temporary catalogs, synthetic files and cached boards."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest
from PIL import Image

from server.domains import drama_hub, drama_watching
from server.media.classifier import parse_short_episode
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_drama_watching import add
from test_file_facts import library
from test_source_clues import viewer
from test_subscription_inventory import api

BASE = "/api/v1/short-dramas"
HUB = BASE + "/hub"
RENAME = BASE + "/library/rename"


@pytest.mark.parametrize("prefix", [
    "97d.org@", "sis001@", "2048.cc@", "www.xxx.com@", "xxx.cc-", "auto_create@", "@",
    "【AI短剧】", "[AI短剧]", "【成人短剧】", "【短剧】", "[漫剧]", "[漫剧]97d.org@",
])
def test_prefix_and_parent(prefix):
    parsed = parse_short_episode(prefix + "都市迷情 第03集 1080p.mp4", "短剧/都市迷情")
    assert (parsed["series_title"], parsed["episode_no"]) == ("都市迷情", "E03")
    assert parse_short_episode("01.mp4", "短剧/某剧 1-10全集")["series_title"] == "某剧"
    sequel = parse_short_episode("Night Blue 2 S02E03.mp4")
    assert (sequel["series_title"], sequel["episode_no"]) == ("Night Blue 2", "S02E03")


def _scan(ctx, tmp_path):
    root = tmp_path / "短剧"
    series = root / "【AI短剧】狼人游戏1-6"
    series.mkdir(parents=True)
    with ctx.db.catalog_db() as conn:
        library(conn, "home", root)
    for n in range(1, 7):
        (series / f"97d.org@狼人游戏 ({n}).mp4").write_bytes(bytes([n]) * 2000)
    assert ctx.local_provider.scan_library("home", root)["ok"]
    return root


def test_clean_scan_and_explicit_non_drama_never_enters_even_in_drama_folder(api, tmp_path):
    client, ctx = api
    parsed = parse_short_episode("97d.org@狼人游戏 (1).mp4", "短剧/【AI短剧】狼人游戏1-6")
    assert (parsed["series_title"], parsed["episode_no"]) == ("狼人游戏", "E01")
    _scan(ctx, tmp_path)
    with ctx.db.catalog_db() as conn:
        for n in range(5):
            iid = upsert_catalog_item(conn, canonical_key=f"FOREST-{n}", title="玩偶姐姐", series="森林系列",
                                      episode_group_key="forest", episode_no=f"E{n:02}", content_type="cn_selfie")
            upsert_catalog_source(conn, item_id=iid, provider="local", library_key="home",
                                  file_path=f"/短剧/玩偶姐姐/森林系列 第{n}集.mp4", is_online=True)
    item, = client.get(BASE + "/library").json()["items"]
    assert item["title"] == "狼人游戏" and item["available"] == item["total"] == 6
    assert [ep["number"] for ep in item["episodes"]] == list(range(1, 7))
    assert all(ep["versions"][0]["online"] for ep in item["episodes"])
    result = client.get(HUB)
    assert result.json()["library_items"] == [item]
    assert "森林系列" not in result.text and "97d org@" not in result.text
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET series='97d org@狼人游戏' WHERE content_type='comic_3d'")
    assert client.get(HUB).json()["library_items"] == [item]


def test_plot_blurb_markers_and_cjk_thresholds():
    assert drama_hub._noise("繁华都市的霓虹灯下隐藏着不为人知的秘密")
    assert drama_hub._noise("隐藏在医疗档案背后的秘密逐渐浮出水面")
    assert drama_hub._noise("隐藏在医疗档案背后的秘密")
    assert not drama_hub._noise("隐藏着" + "星" * 8 + "2026")
    assert drama_hub._noise("隐藏着" + "星" * 9)
    assert not drama_hub._noise("没想到" + "星" * 19)
    assert drama_hub._noise("没想到" + "星" * 20)


def _boards(ctx):
    ai = dict(key="a"*24, title="通勤", source="ai", rank=0, reported=5, complete=False, path="/duanju/15-sun/")
    red = dict(ai, key="b"*24, title="《通 勤》", source="recent", reported=10,
               complete=True, path="/vod/detail/id/16.html")
    chart = dict(ai, key="c"*24, source="charts", rank=2, path="")
    bad = dict(ai, key="d"*24, title="他们在这座看似平静的小城中隐藏着不为人知的秘密直到真相逐渐浮出水面")
    anime = dict(ai, key="e"*24, title="回复术士的重启人生")
    second = dict(ai, key="f"*24, title="通勤 第二季")
    episodes = [dict(number=n, page_url=f"https://www.ysttv.com/duanju/15-sun/{n}/") for n in range(1, 6)]
    with ctx.db.user_db() as conn:
        for src, rows in (("ai", [ai, bad, anime, second]), ("recent", [red]), ("charts", [chart])):
            conn.execute("INSERT INTO drama_boards(source,items_json,checked_at) VALUES(?,?,?)",
                         (src, json.dumps(rows), 200 if src == "recent" else 100))
        conn.execute("INSERT INTO drama_tracking(user_id,series_key,series_json,following,episodes_json,"
                     "unread_json,revision) VALUES(1,?,?,1,?,'[4,5]',7)",
                     (ai["key"], json.dumps(ai), json.dumps(episodes)))
    art = ctx.drama_tracker.art
    art.directory.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 180), "navy").save(art._file(red["key"]))
    return bad


def test_hub_merge_poster_actions_filters_isolation_and_followed_noise(api):
    client, ctx = api
    bad = _boards(ctx)
    iid, sid = add(ctx, 1)
    assert client.post("/api/user/history", json=dict(metadata_id=iid, file_key=f"f{sid}", position=32,
                                                      duration=150, client_ts=101)).is_success
    key = client.get(BASE + "/library").json()["items"][0]["key"]
    assert client.post(BASE + "/library/follow", json=dict(key=key, enabled=True)).is_success
    add(ctx, 2)
    response = client.get(HUB)
    assert response.is_success and "no-store" in response.headers["cache-control"]
    result = response.json()
    assert result["hot_total"] == 2 and result["boards_meta"]["total_boards"] == 6
    card, second = result["hot_items"]
    assert card["title"] == "通勤" and not second["local_key"]
    assert card["local_available"] == 2 and card["local_resume"]["position"] == 32
    assert card["rank"] == 2 and card["reported"] == 10 and card["status"] == "全 10 集"
    assert card["cover_state"] == "ready" and "sig=" in card["poster_url"]
    assert client.get(card["poster_url"]).is_success
    assert len(card["episodes"]) == 5 and {s["source"] for s in card["sources"]} == {"ai", "recent", "charts"}
    assert card["following_key"] == "a"*24 and card["revision"] == 7
    assert result["updates"] == [card] and result["updates_unread"] == 3 and result["library_unread"] == 1
    for filt in ("owned", "complete", "following"):
        assert client.get(HUB, params={"filter": filt}).json()["hot_items"] == [card]
    assert client.get(HUB + "?filter=serial&sort=random").json()["hot_items"] == [second]
    assert client.get(HUB + "?sort=recent").json()["hot_items"][0]["key"] == card["key"]
    assert client.get(HUB, params={"q": "第二季"}).json()["hot_items"] == [second]
    assert client.get(HUB + "?filter=other").status_code == 422
    other = viewer(client)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
        conn.execute("INSERT INTO drama_tracking(user_id,series_key,series_json,following) VALUES(1,?,?,1)",
                     (bad["key"], json.dumps(bad)))
    assert client.get(HUB).json()["hot_total"] == 3
    restricted = client.get(HUB, headers=other).json()
    assert not restricted["updates"] and not restricted["library_items"] and restricted["hot_total"] == 2
    assert not any(c["local_key"] or c["new_numbers"] or c["episodes"] for c in restricted["hot_items"])
    with ctx.db.catalog_db() as conn:
        gid = conn.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                           "VALUES('quiet','私密','private','1','1')").lastrowid
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, iid))
    visible = client.get(HUB).json()["hot_items"][0]
    assert visible["local_available"] == 1 and visible["local_resume"] is None


def test_local_only_update_and_signed_frame(api):
    client, ctx = api
    _, sid = add(ctx, 1)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO temp_cover(user_id,canonical_key,file_id,ms,ready,updated_at) "
                     "VALUES(1,'DRV-0-0001',?,5000,1,'2026-11-01T00:00:00Z')", (sid,))
    item, = client.get(HUB).json()["library_items"]
    assert "tempcover" in item["poster_url"] and "sig=" in item["poster_url"]
    assert client.post(BASE + "/library/follow", json=dict(key=item["key"], enabled=True)).is_success
    add(ctx, 2)
    update, = client.get(HUB).json()["updates"]
    assert update["local_key"] == item["key"] and not update["following_key"] and update["unread"] == 1


def test_normalization_and_compliance_are_display_only(api):
    client, ctx = api
    rows = [dict(key=f"{n:024x}", source="ai", title=title, rank=0, reported=0, complete=False,
                 path=f"/duanju/{n}-sun/") for n, title in enumerate(
        ["狼人游戏", "《狼人·遊戲》", "狼人游戏2", "狼人游戏 第二季", "普通剧"], 1)]
    rows[-1]["theme"] = "male_romance"
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO drama_boards(source,items_json) VALUES('ai',?)", (json.dumps(rows),))
    result = client.get(HUB, params={"q": "遊戲", "sort": "random"}).json()
    assert sorted(len(c["merged_keys"]) for c in result["hot_items"]) == [1, 1, 2]
    assert client.get(HUB).json()["hot_total"] == 3
    with ctx.db.user_db() as conn:
        assert json.loads(conn.execute("SELECT items_json FROM drama_boards").fetchone()[0]) == rows


def test_ticket_redeems_only_for_authorized_discovery(api, monkeypatch):
    client, ctx = api
    other = viewer(client)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET can_download=0")
    uri = "magnet:?xt=urn:btih:" + "f"*40 + "&dn=sample.mp4"
    ed = "ed2k://|file|sample.mp4|8100|" + "c"*32 + "|/"
    cached = dict(items=[dict(uri=value, title="通勤", source="public") for value in (uri, ed)])

    def fake(title, **kwargs):
        assert kwargs["kind"] == "short_drama"
        return cached

    monkeypatch.setattr(ctx.sniffer, "sniff_creator_resources", fake)
    path = BASE + "/catalog/sniff"
    offers = client.post(path, json={"title": "通勤"}).json()["items"]
    ticket = offers[0]["download_ticket"]
    assert offers[1]["download_ticket"] and offers[1]["download_ticket"] != ticket
    assert "download_ticket" not in client.post(path, headers=other, json={"title": "通勤"}).text
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET can_download=1 WHERE username='viewer'")
    assert client.post(path, headers=other, json={"title": "通勤"}).json()["items"][0]["download_ticket"] != ticket
    save = dict(origin="discovery", title="通勤", selected_uri=uri, download_ticket=ticket)
    assert not client.post("/api/v1/downloads/links/save", headers=other, json=save).is_success
    assert client.post("/api/v1/downloads/links/save", json=save).json()["id"]
    with ctx.db.user_db() as conn:
        assert not conn.execute("SELECT 1 FROM download_tasks").fetchone()


def test_rename_locks_fts_and_rescan_without_disk_change(api, tmp_path):
    client, ctx = api
    root = _scan(ctx, tmp_path)
    def files():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}
    before = files()
    key = client.get(HUB).json()["library_items"][0]["key"]
    body = dict(key=key, new_title="月夜游戏")
    assert client.post(RENAME, headers=viewer(client), json=body).status_code == 403
    for invalid in ("   ", "换\n行", "\t剧名", "a"*81):
        assert client.post(RENAME, json=dict(body, new_title=invalid)).status_code == 422
    result = client.post(RENAME, json=body).json()
    assert files() == before
    assert client.post(RENAME, json=body).status_code == 404
    assert ctx.local_provider.scan_library("home", root)["ok"]
    item, = client.get(BASE + "/library").json()["items"]
    assert item["title"] == "月夜游戏" and item["available"] == 6
    assert result == dict(ok=True, old_key=key, new_key=item["key"], title=item["title"], updated_items=6)
    with ctx.db.catalog_db() as conn:
        rows = conn.execute("SELECT series,locked_fields_json FROM catalog_items").fetchall()
        assert len(rows) == 6 and all(r[0] == item["title"] and "series" in json.loads(r[1]) for r in rows)
        assert conn.execute("SELECT count(*) FROM catalog_fts WHERE series=?", (item["title"],)).fetchone()[0] == 6


def test_rename_rolls_back_and_serializes_competing_writers(api, monkeypatch):
    client, ctx = api
    add(ctx, 1)
    add(ctx, 2)
    key = client.get(HUB).json()["library_items"][0]["key"]
    def rename(title):
        return client.post(RENAME, json=dict(key=key, new_title=title)).status_code
    def fail(*args):
        raise RuntimeError("synthetic FTS failure")
    with monkeypatch.context() as patch:
        patch.setattr(drama_watching, "refresh_local_fts", fail)
        with pytest.raises(RuntimeError, match="synthetic FTS failure"):
            rename("新剧")
    with ctx.db.catalog_db() as conn:
        assert all(r[0] == "通勤" and not json.loads(r[1]) for r in conn.execute(
            "SELECT series,locked_fields_json FROM catalog_items"))
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(rename, ["甲剧", "乙剧"])) == [200, 404]


def test_parse_sniff_episodes_distinguishes_single_bundle_clip_and_noise():
    assert drama_watching.parse_sniff_episodes("《通勤》第31集 1080p x265") == ("single", 0, {31})
    assert drama_watching.parse_sniff_episodes("通勤 S02E05 2026 4K") == ("single", 2, {5})
    assert drama_watching.parse_sniff_episodes("通勤 EP12 720p") == ("single", 0, {12})
    assert drama_watching.parse_sniff_episodes("通勤 (9) [1080p]") == ("single", 0, {9})
    assert drama_watching.parse_sniff_episodes("通勤 第1-10集 合集") == ("bundle", 0, set(range(1, 11)))
    assert drama_watching.parse_sniff_episodes("通勤 1-10集 高光精剪 3分钟速看") == ("clip", 0, set())
    assert drama_watching.parse_sniff_episodes("通勤 全集无水印 2026 1080p") == ("unknown", 0, set())


def test_local_sniff_diff_ranking_and_download_dedup(api, monkeypatch):
    client, ctx = api
    # Local series owns episodes 1, 2, 4, 5 -> gap is episode 3, max is 5.
    for ep in (1, 2, 4, 5):
        add(ctx, ep)
    local_item, = client.get(BASE + "/library").json()["items"]
    key = local_item["key"]
    assert "3" in local_item["missing"]

    mag = lambda ch: f"magnet:?xt=urn:btih:{ch * 40}&dn=sample.mp4"
    from server.downloads.queue import resource_key
    queued_uri = mag("a")
    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,resource_id,uri,"
            "provider,origin,title,state,created_at,updated_at) "
            "VALUES(1,'t-exist','','',?,?,'mock','discovery','通勤 第03集','queued','2026-12-23','2026-12-23')",
            (resource_key(queued_uri), queued_uri),
        )

    candidates = [
        {"uri": mag("1"), "title": "通勤 1-5集 精剪高光预告", "source": "sukebei", "size_text": "120 MB"},
        {"uri": mag("2"), "title": "通勤 全集无水印 1080p", "source": "sukebei", "size_text": "3.2 GB"},
        {"uri": mag("3"), "title": "通勤 第1-5集 合集", "source": "sukebei", "size_text": "2.1 GB"},
        {"uri": mag("4"), "title": "通勤 第1-8集 合集", "source": "sukebei", "size_text": "4.0 GB"},
        {"uri": mag("5"), "title": "通勤 第6集 1080p", "source": "sukebei", "size_text": "420 MB"},
        {"uri": mag("6"), "title": "通勤 第3集 1080p", "source": "sukebei", "size_text": "400 MB"},
        {"uri": queued_uri, "title": "通勤 第3集 重压版", "source": "sukebei", "size_text": "390 MB"},
    ]

    def fake_sniff(title, **kwargs):
        assert title == "通勤" and kwargs["kind"] == "short_drama"
        return {"ok": True, "creator_name": title, "queries": [title], "items": list(candidates),
                "source_report": [], "sources_tried": ["sukebei"], "failed_sources": []}

    monkeypatch.setattr(ctx.sniffer, "sniff_creator_resources", fake_sniff)
    resp = client.post(BASE + "/library/sniff", json={"key": key})
    assert resp.status_code == 200
    data = resp.json()
    assert data["local_summary"]["key"] == key
    assert data["local_summary"]["max_episode"] == 5
    assert data["local_summary"]["suggested_folder"] == "短剧 / 通勤"

    items = data["items"]
    by_uri = {it["uri"]: it for it in items}
    assert by_uri[mag("6")]["match_kind"] == "fill_gap" and by_uri[mag("6")]["fills_gaps"] == [3]
    assert by_uri[mag("5")]["match_kind"] == "new_episode" and by_uri[mag("5")]["new_episodes"] == [6]
    assert by_uri[mag("4")]["match_kind"] == "fill_gap" and by_uri[mag("4")]["fills_gaps"] == [3]
    assert set(by_uri[mag("4")]["new_episodes"]) == {3, 6, 7, 8} and by_uri[mag("4")]["overlap_count"] == 4
    assert by_uri[mag("3")]["match_kind"] == "fill_gap" and by_uri[mag("3")]["fills_gaps"] == [3]
    assert by_uri[mag("2")]["match_kind"] == "unknown"
    assert by_uri[mag("1")]["match_kind"] == "clip"
    assert by_uri[queued_uri]["already_in_downloads"] is True
    # Already-queued item sinks behind fresh candidates even though it also fills gap 3.
    assert items[0]["uri"] in {mag("6"), mag("4"), mag("3")}
    assert items[-1]["uri"] == queued_uri
    assert items[0].get("download_ticket")

    # Viewer without access to the library gets 404.
    other = viewer(client)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert client.post(BASE + "/library/sniff", headers=other, json={"key": key}).status_code == 404

    # Fill gap episode 3 so local owns 1..5 continuously: 1-5 becomes 'owned', 1-8 becomes 'bundle_with_new'.
    add(ctx, 3)
    resp2 = client.post(BASE + "/library/sniff", json={"key": key})
    assert resp2.status_code == 200
    by_uri2 = {it["uri"]: it for it in resp2.json()["items"]}
    assert by_uri2[mag("3")]["match_kind"] == "owned" and by_uri2[mag("3")]["match_label"] == "片库已有"
    assert by_uri2[mag("4")]["match_kind"] == "bundle_with_new" and by_uri2[mag("4")]["new_episodes"] == [6, 7, 8]
    assert by_uri2[mag("6")]["match_kind"] == "owned"
