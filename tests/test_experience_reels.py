"""Verify real user routes with isolated accounts, with no remote requests."""
from test_subscription_inventory import api
from test_source_clues import viewer
from test_library_art import _register, _work


def seed_series(ctx):
    with ctx.db.catalog_db() as db:
        _register(db)
        for n in (1, 3):
            item = _work(db, f"TEST-{n}")
            db.execute("UPDATE catalog_items SET content_type='anime',episode_group_key='spring',"
                       "series_title='春日',episode_sort_num=?,episode_no=? WHERE id=?", (n, str(n), item))
        for n in range(161):
            item = _work(db, f"LAB{n:03d}-001")
            db.execute("UPDATE catalog_items SET content_type='western',studio=? WHERE id=?",
                       (f"Studio {n:03d}", item))


def test_dictionaries(api):
    client, ctx = api
    seed_series(ctx)
    path = "/api/v1/creators/studios?limit=160"
    first = client.get(path).json()
    assert len(first["items"]) == 160 and first["total"] == 161
    assert client.get(path + "&offset=160").json()["items"][0]["studio"] == "Studio 160"
    assert client.get(path + "&offset=161").json()["items"] == []
    assert client.get(path + "&q=160").json()["total"] == 1
    assert client.get("/api/v1/facets/top?kind=prefix&q=lab160").json()["items"][0]["count"] == 1
    browse = "/api/user/browse?"
    series = client.get(browse + "series_collapse=1&content_type=anime").json()
    cards = [it for it in series["items"] if it.get("series_episode_count")]
    assert len(cards) == 1
    assert cards[0]["series_episode_count"] == 2 and cards[0]["series_gaps"] == [2]
    assert client.get(browse + "episode_group_key=spring").json()["total"] == 2


def test_reel_account_and_moment(api):
    c, ctx = api
    second = viewer(c)
    route = "/api/v1/shorts/feedback"
    body = {"canonical_key": "LAB-42", "heat_level": 3, "watch_ms": 930}
    actions = ["skip_fast", "complete", "jump_full", "like", "like"]
    ids = [c.post(route, json={**body, "action": action}).json()["feedback_id"] for action in actions]
    assert len(set(ids)) == 5
    def signals():
        with ctx.db.user_db() as db:
            return [tuple(row) for row in db.execute(
                "SELECT id,action FROM shorts_feedback WHERE canonical_key=? ORDER BY id", ("LAB-42",))]
    undo = {"canonical_key": "LAB-42", "feedback_id": ids[-1]}
    assert c.post(route + "/withdraw", json=undo, headers=second).is_success
    assert c.post(route + "/withdraw", json={**undo, "feedback_id": ids[0]}).is_success
    assert c.post(route + "/withdraw", json={**undo, "canonical_key": "OTHER"}).is_success
    assert signals() == list(zip(ids, actions))
    for _ in range(2):
        assert c.post(route + "/withdraw", json=undo).is_success
    assert signals() == list(zip(ids, actions))[:-1]


def test_preview_and_edit_smart(api):
    client, ctx = api
    route = "/api/v1/collections/smart"
    with ctx.db.catalog_db() as db:
        _register(db)
        _work(db, "SKY-1")
    rules = {"actor": "小岚", "unwatched": True, "min_year": 2019, "min_score": 0}
    body = {"name": "漫步", "rules": rules}
    assert client.post(route + "/preview", json=body).json()["total"] == 1
    assert client.get(route).json()["items"] == []
    sid = client.post(route, json=body).json()["id"]
    with ctx.db.catalog_db() as db:
        _work(db, "SKY-2")
    def count():
        return client.get(route).json()["items"][0]["matched_count"]
    assert count() == 2
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES(1,'SKY-2',3,10,'2026-01-03')")
    assert count() == 1
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM history WHERE canonical_key='SKY-2' AND user_id=1")
    assert count() == 2
    body["rules"]["min_year"] = 2021
    assert client.put(f"{route}/{sid}", json=body).is_success
    assert client.get(route).json()["items"][0]["id"] == sid and count() == 0
