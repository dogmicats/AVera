"""Shorts scope filtering through both authenticated HTTP entry points."""

import pytest

from test_source_clues import viewer
from test_subscription_inventory import api, _catalog, _source


@pytest.mark.parametrize("route", ["/api/user/shorts", "/api/v1/shorts/feed"])
def test_shorts_scope(api, route, monkeypatch):
    client, ctx = api
    other = viewer(client)
    ids = {key: _catalog(ctx, key) for key in ("LOCAL", "CLOUD", "OTHER", "PRIVATE")}
    for key, iid in ids.items():
        _source(ctx, iid, key, library="sample")
    with ctx.db.catalog_db() as conn:
        lib_id = conn.execute(
            "INSERT INTO libraries(library_key,name,provider,created_at,updated_at) VALUES('sample','Sample','local','','')"
        ).lastrowid
        conn.execute("UPDATE catalog_sources SET is_strm=1 WHERE item_id=?", (ids["CLOUD"],))
        for key, ctype, tag, actor in [("LOCAL", "jav", "drama", "Alice"),
                                       ("CLOUD", "cn_selfie", "drama", "Alice"),
                                       ("OTHER", "jav", "other", "Bob"),
                                       ("PRIVATE", "jav", "drama", "Alice")]:
            conn.execute("UPDATE catalog_items SET content_type=?, tags_json=?, actors_json=? WHERE id=?",
                         (ctype, '["' + tag + '"]', '["' + actor + '"]', ids[key]))
        for name, visibility, members in [("selected", "normal", ["LOCAL", "CLOUD"]),
                                           ("empty", "normal", []), ("secret", "private", ["PRIVATE"])]:
            gid = conn.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                               "VALUES(?,?,?,'','')", (name, name, visibility)).lastrowid
            for key in members:
                conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, ids[key]))
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'LOCAL','')")
    monkeypatch.setattr(ctx.shorts.palettes, "get_or_extract", lambda _: {})
    monkeypatch.setattr(ctx.shorts.subtitles, "load_cues", lambda _: ([], "", False))

    def get(params, headers=None):
        response = client.get(route, params={"limit": 20, "seed": 42, **params}, headers=headers)
        assert response.status_code == 200, response.text
        return {item["canonical_key"] for item in response.json()["items"]}

    assert get({"group_key": "selected"}) == {"LOCAL"}
    assert get({"group_key": "selected", "allow_cloud": "true"}) == {"LOCAL", "CLOUD"}
    assert get({"group_key": "selected", "allow_cloud": "true", "content_type": "CN_SELFIE"}) == {"CLOUD"}
    assert get({"group_key": "selected", "allow_cloud": "true", "content_type": "JAV, cn_selfie"}) == {"LOCAL", "CLOUD"}
    assert get({"group_key": "selected", "allow_cloud": "true", "pstate": "fav", "ptag": "dram", "pactor": "alice"}) == {"LOCAL"}
    assert get({"group_key": "selected", "pactor": "nobody"}) == set()
    assert get({"group_key": "selected", "content_type": "unmatched"}) == set()
    assert get({"group_key": "empty"}) == set()
    assert get({"group_key": "secret"}, other) == set()
    assert get({"group_key": "missing"}) == set()
    assert get({"plib": str(lib_id)}) == get({"plib": "sample"}) == {"LOCAL", "OTHER"}
    assert {item["canonical_key"] for item in ctx.shorts.build_feed(group_key="selected", user_id=1)["items"]} == {"LOCAL"}
    assert not ctx.shorts.build_feed(group_key="secret", user_id=2)["items"]
    assert not ctx.shorts.build_feed(group_key="empty", user_id=1)["items"]
    first = client.get(route, params={"group_key": "selected", "seed": 21}).json()["items"]
    repeat = client.get(route, params={"group_key": "selected", "seed": 21}).json()["items"]
    rotated = client.get(route, params={"group_key": "selected", "seed": 22}).json()["items"]
    assert first == repeat and first != rotated

@pytest.mark.parametrize("route", ["/api/user/shorts", "/api/v1/shorts/feed"])
def test_clips_full_play_creator_and_duration(api, route, monkeypatch):
    client, ctx = api
    specs = [("SHORT", "cn_selfie", 45), ("BOUNDARY", "clip", 300),
             ("LONG", "clip", 301), ("UNKNOWN", "clip", 0), ("OTHER", "jav", 100)]
    ids = {}
    for key, kind, duration in specs:
        ids[key] = _catalog(ctx, key)
        _source(ctx, ids[key], key)
        with ctx.db.catalog_db() as conn:
            conn.execute("UPDATE catalog_items SET content_type=?, runtime_sec=? WHERE id=?", (kind, duration, ids[key]))
            conn.execute("UPDATE catalog_sources SET duration_sec=? WHERE item_id=?", (duration, ids[key]))
    with ctx.db.catalog_db() as conn:
        actor = conn.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('Creator', '')").lastrowid
        for key in ("SHORT", "LONG", "UNKNOWN", "OTHER"):
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (ids[key], actor))
    monkeypatch.setattr(ctx.shorts.palettes, "get_or_extract", lambda _: {})
    monkeypatch.setattr(ctx.shorts.subtitles, "load_cues", lambda _: ([], "", False))

    def get(**params):
        response = client.get(route, params={"limit": 60, **params})
        assert response.status_code == 200, response.text
        return response.json()["items"]

    rows = get(mode="cn_clips", seed=5)
    by_key = {row["canonical_key"]: row for row in rows}
    assert set(by_key) == {"SHORT", "BOUNDARY", "LONG", "UNKNOWN"}
    short = by_key["SHORT"]
    assert short["full_play"] and short["content_type"] == "cn_selfie"
    assert short.get("start", short.get("start_sec")) == 0
    assert short.get("dur", short.get("duration_sec")) == 45
    assert by_key["BOUNDARY"]["full_play"]
    assert not by_key["LONG"]["full_play"]
    assert by_key["UNKNOWN"].get("dur", by_key["UNKNOWN"].get("duration_sec")) == 0
    assert all(row["full_play"] for row in get(mode="cn_clips", play_full="true"))
    creator = get(mode="cn_clips", creator_id=actor)
    assert [row["canonical_key"] for row in creator] == ["OTHER", "UNKNOWN", "LONG", "SHORT"]
    assert get(mode="cn_clips", creator_id=actor + 999) == []
    limited = get(mode="cn_clips", creator_id=actor, max_dur_sec=300, play_full="true")
    assert [row["canonical_key"] for row in limited] == ["OTHER", "UNKNOWN", "SHORT"]
    assert all(row["full_play"] for row in limited)
    assert {row["canonical_key"] for row in get(max_dur_sec=300)} == {"SHORT", "BOUNDARY", "OTHER"}
    highlights = {row["canonical_key"]: row for row in get(content_type="jav")}
    assert highlights["OTHER"]["full_play"] and highlights["OTHER"].get("start", highlights["OTHER"].get("start_sec")) == 0
    assert client.get(route, params={"creator_id": -1}).status_code == 422
    assert client.get(route, params={"max_dur_sec": -1}).status_code == 422
