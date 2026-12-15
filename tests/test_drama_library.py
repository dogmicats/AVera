"""Public catalog and personal lists use the same scope, seasons and exact playback keys."""
import json
from pathlib import PurePosixPath

import pytest

from server.media.classifier import (
    infer_dir_default_content_type, parse_short_episode, short_series_span,
)
from test_cn_western_metadata_engine import _library, engine
from test_short_dramas import feed
from test_source_clues import viewer
from test_subscription_inventory import _catalog, _source, api

BASE = "/api/v1/short-dramas"
KEY = "c" * 24


@pytest.mark.parametrize("filename, title, season, numbers", [
    ("晨光航线/第二季/03.mp4", "晨光航线", 2, (3,)),
    ("晨光航线/Season 02/EP03.mp4", "晨光航线", 2, (3,)),
    ("【方窗】晨光航线.S02E03[1080p].mp4", "晨光航线", 2, (3,)),
    ("晨光航线-第十二集(高清).mp4", "晨光航线", 0, (12,)),
    ("晨光航线 第2季 第03集.mp4", "晨光航线", 2, (3,)),
    ("晨光航线 第2季 第04-06集合集.mp4", "晨光航线", 2, (4, 5, 6)),
    ("晨光航线/第二季/EP01-EP03.mp4", "晨光航线", 2, (1, 2, 3)),
    ("晨光航线.05.mp4", "晨光航线", 0, (5,)),
    ("Night Blue 3.mp4", "Night Blue", 0, (3,)),
    ("星海/第０３集.mp4", "星海", 0, (3,)),
])
def test_explicit_parts(filename, title, season, numbers):
    path = PurePosixPath("短剧") / filename
    assert short_series_span(path.name, str(path.parent)) == (title, season, numbers)


@pytest.mark.parametrize("name", [
    "晨光航线/第二季/S01E01.mp4", "晨光航线/全集.mp4", "晨光航线 2026.mp4",
    "晨光航线/1080p.mp4", "晨光航线/720.mp4", "晨光航线预告第3集.mp4",
    "晨光航线-预告01.mp4", "晨光航线/EP03.5.mp4", "晨光航线/第4-2集.mp4",
    "晨光航线/第4-6集预告.mp4", "晨光航线 第5集 第7集.mp4", "03.mp4", "晨光航线 全12集.mp4",
])
def test_do_not_guess_from_noise(name):
    path = PurePosixPath("短剧") / name
    assert short_series_span(path.name, str(path.parent)) is None


def test_scan_and_rescan_keep_season_parent_and_embedded_title_separate(engine, tmp_path):
    db, provider, service = engine
    root = tmp_path / "短剧"
    _library(db, root, "")
    assert infer_dir_default_content_type("熱門短劇") == "comic_3d"
    paths = [root / "晨光航线" / "第二季" / "01.mp4", root / "【方窗】晨光航线.S02E02[高清].mp4"]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.name.encode() * 3)
    for _ in range(2):
        provider.scan_library("library", root)
        with db.catalog_db() as conn:
            rows = list(conn.execute("SELECT title,series,content_type,episode_no,episode_group_key FROM catalog_items "
                                     "ORDER BY episode_sort_num"))
        assert [r["episode_no"] for r in rows] == ["S02E01", "S02E02"]
        assert all(r["series"] == "晨光航线" and r["content_type"] == "comic_3d" for r in rows)
        assert rows[0]["episode_group_key"] == rows[1]["episode_group_key"] != ""
        assert rows[0]["title"].startswith("晨光航线")


def _board(ctx, title="晨光航线 第二季", numbers=(1, 2, 3, 4, 5, 7, 8, 9), duplicate=False):
    row = dict(key=KEY, source="ai", title=title, path="/duanju/15-sun/", rank=1, reported=12, complete=False)
    rows = [row]
    if duplicate:
        rows.append(dict(row, key="e"*24, path="/duanju/16-sun/"))
    episodes = [dict(number=i, page_url=f"https://www.ysttv.com/duanju/15-sun/{i}/") for i in numbers]
    with ctx.db.user_db() as conn:
        uid = conn.execute("SELECT id FROM users WHERE role='admin'").fetchone()[0]
        conn.execute("INSERT INTO drama_boards(source,items_json) VALUES('ai',?)", (json.dumps(rows),))
        conn.execute("INSERT INTO drama_tracking(user_id,series_key,series_json,following,episodes_json,unread_json) "
                     "VALUES(?,?,?,1,?,'[7]')", (uid, KEY, json.dumps(row), json.dumps(episodes)))


def _data(c, **opts):
    result = c.get(BASE + "/catalog", **opts)
    assert result.is_success and "no-store" in result.headers["cache-control"]
    return next(x for x in result.json()["items"] if x["key"] == KEY)


def _ready(ctx, folder):
    _library(ctx.db, folder, "comic_3d", key="sample")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE libraries SET last_scan_at='2026-01-01' WHERE library_key='sample'")


def _episode(ctx, name, *, online=True, series="晨光航线", marker=""):
    iid = _catalog(ctx, "FP-" + str(len(name)) + "-" + str(sum(map(ord, name))))
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET content_type='comic_3d',series=?,episode_no=? WHERE id=?",
                     (series, marker, iid))
    return iid, _source(ctx, iid, name, online=online)


def test_membership_versions_multi_episode_and_no_implicit_notifications(api, tmp_path):
    c, ctx = api
    _board(ctx)
    item = _data(c)
    assert item["library"]["state"] == "unconfigured" and not item["library"]["missing"]
    _ready(ctx, tmp_path / "短剧")
    iid, first = _episode(ctx, "晨光航线/第二季/01")
    second = _source(ctx, iid, "晨光航线/第二季/第1集", tags=["1080p"])
    _episode(ctx, "晨光航线 S01E02")
    _episode(ctx, "晨光航线 第2季 第03集")
    _episode(ctx, "晨光航线 第2季 第4-5集合集")
    _episode(ctx, "晨光航线/第二季/EP07", online=False)
    _episode(ctx, "晨光航线 第2季 第8集预告")
    _episode(ctx, "晨光航线归来 第2季 第08集", series="晨光航线归来")
    item = _data(c)
    lib = item["library"]
    assert item["new_numbers"] == [7] and item["reported"] == 12
    assert lib["state"] == "ready" and lib["summary"] == "本地 5 集"
    assert lib["missing"] == "本地缺第 2 季第 2、8、9 集"
    eps = {ep["number"]: ep["versions"] for ep in lib["episodes"]}
    assert list(eps) == [1, 2, 3, 4, 5, 7, 8, 9] and not eps[2]
    assert eps[4] == eps[5] and "合集 4–5" in eps[4][0]["label"]
    assert eps[7][0]["online"] is False
    assert [v["file_key"] for v in eps[1]] == [f"f{first}", f"f{second}"]
    assert "1080p" in eps[1][1]["label"]
    assert "file_path" not in str(lib) and "page_url" not in str(lib)
    assert c.get(BASE + "/catalog").json()["unread"] == 1


def test_distinguish_pending_unavailable_and_missing(api, tmp_path):
    c, ctx = api
    _board(ctx, numbers=())
    _library(ctx.db, tmp_path / "短剧", "comic_3d", key="sample")
    lib = _data(c)["library"]
    assert lib["state"] == "pending" and not lib["missing"] and not lib["episodes"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE libraries SET last_scan_at='2026-01-01' WHERE library_key='sample'")
    _episode(ctx, "晨光航线 第二季 第4集")
    lib = _data(c)["library"]
    assert lib["state"] == "ready" and not lib["missing"] and not lib["episodes"][0]["listed"]
    _episode(ctx, "晨光航线 第二季 第5集", marker="S02E06")
    lib = _data(c)["library"]
    assert lib["state"] == "pending" and len(lib["episodes"]) == 1


def test_no_cross_account_private_or_cloud_evidence(api, tmp_path):
    c, ctx = api
    _board(ctx)
    _ready(ctx, tmp_path / "短剧")
    iid, _ = _episode(ctx, "晨光航线 第二季 第1集")
    other = viewer(c)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    restricted = _data(c, headers=other)
    assert restricted["library"]["state"] == "unconfigured" and not restricted["library"]["episodes"]
    assert not restricted["following"] and not restricted["new_numbers"] and not restricted["poster_url"]
    with ctx.db.catalog_db() as conn:
        gid = conn.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                           "VALUES('quiet','私密','private','1','1')").lastrowid
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, iid))
    assert not any(ep["versions"] for ep in _data(c)["library"]["episodes"])
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM group_members WHERE group_id=?", (gid,))
        conn.execute("""UPDATE libraries SET config_json='{"is_cloud_mount":true}' WHERE library_key='sample'""")
    assert _data(c)["library"]["state"] == "unconfigured"


def test_never_disambiguate_two_separate_shows_by_popularity(api, tmp_path):
    c, ctx = api
    _ready(ctx, tmp_path / "短剧")
    _board(ctx, duplicate=True)
    _episode(ctx, "晨光航线 第二季 第1集")
    for item in c.get(BASE + "/catalog").json()["items"]:
        assert item["library"]["state"] == "ambiguous" and not item["library"]["missing"]
        assert not any(e["versions"] for e in item["library"]["episodes"])


def test_personal_import_and_actions_share_local_inventory(api, tmp_path):
    c, ctx = api
    _ready(ctx, tmp_path / "短剧")
    iid, _ = _episode(ctx, "晨光航线/第二季/03")
    payload = json.dumps([{"title": "晨光航线", "link": f"https://guide.example/s/2/{i}", "episode": i, "season": 2}
                          for i in (2, 3)], ensure_ascii=False)
    item = feed(c, "新剧", payload)["items"][0]
    for info in (item, c.get(BASE).json()["items"][0],
                 c.post(BASE + "/follow", json={"key": item["key"], "enabled": True}).json()["items"][0]):
        lib = info["library"]
        assert lib["missing"] == "本地缺第 2 季第 2 集"
        assert lib["episodes"][1]["versions"][0]["item_id"] == iid


def test_first_page_shares_space_after_reminders_and_follows(api):
    c, ctx = api
    _board(ctx)
    with ctx.db.user_db() as conn:
        uid = conn.execute("SELECT id FROM users WHERE role='admin'").fetchone()[0]
        original = json.loads(conn.execute("SELECT items_json FROM drama_boards").fetchone()[0])[0]
        extra = [dict(original, key=f"{i:024x}", title=f"晨光{i}", rank=i, path=f"/duanju/{i}-sun/")
                 for i in (11, 12, 13)]
        other = [dict(original, source="recent", key=f"{i:024x}", title=f"港口{i}", rank=i,
                      path=f"/vod/detail/id/{i}.html") for i in (21, 22, 23)]
        conn.execute("UPDATE drama_boards SET items_json=?", (json.dumps(extra + [original]),))
        conn.execute("INSERT INTO drama_boards(source,items_json) VALUES('recent',?)", (json.dumps(other),))
        conn.execute("INSERT INTO drama_tracking(user_id,series_key,series_json,following) VALUES(?,?,?,1)",
                     (uid, extra[1]["key"], json.dumps(extra[1])))
    for _ in range(2):
        items = c.get(BASE + "/catalog").json()["items"]
        assert items[0]["key"] == KEY and items[0]["new_numbers"] == [7]
        assert items[1]["following"] and not items[1]["new_numbers"]
        assert [x["rank"] for x in items[2:]] == [11, 21, 13, 22, 23]
        assert "来源标注 12 集" in items[0]["status"] and "来源缺第 6 集" in items[0]["status"]


def test_broken_library_config_cannot_supply_local_files_or_break_discovery(api, tmp_path):
    c, ctx = api
    _board(ctx, duplicate=True)
    _ready(ctx, tmp_path / "短剧")
    _episode(ctx, "晨光航线 第二季 第1集")
    for bad in ("{", "[]", "null"):
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE libraries SET config_json=? WHERE library_key='sample'", (bad,))
        lib = _data(c)["library"]
        assert lib["state"] == "unconfigured" and not lib["missing"] and not any(e["versions"] for e in lib["episodes"])


def test_gap_summary_respects_distinct_seasons_and_long_runs():
    from server.ingest.drama_library import _missing
    assert _missing([(0, i) for i in range(1, 65)]) == "本地缺第 1–64 集"
    assert _missing([(2, i) for i in range(1, 13, 2)]) == "本地缺第 2 季共 6 集"
    assert _missing([(1, 2), (2, 2)]) == "本地缺第 1 季第 2 集、第 2 季第 2 集"
