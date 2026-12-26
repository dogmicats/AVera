"""Keep the default folded library and ordinary API pages equal to a full read."""
import json
from collections import Counter

from server.domains import query_builder
from server.domains.file_facts import Evidence
from test_catalog_visibility import apply
from test_source_clues import viewer
from test_subscription_inventory import api
from tools.swarm26_scale import DEFAULT, V1, WEB, seed


def test_folded_web_measures_only_representatives_on_page(api, monkeypatch):
    client, ctx = api
    seed(ctx.db, 122)
    measured = []
    original = Evidence.measure

    def count(self, row, *args, **kwargs):
        measured.append(row["item_id"])
        return original(self, row, *args, **kwargs)

    monkeypatch.setattr(Evidence, "measure", count)
    pages = [client.get(WEB, params=dict(DEFAULT, limit=4, offset=offset)).json() for offset in (0, 4)]
    assert [p["total"] for p in pages] == [118, 118]
    assert pages[0]["items"][0]["series_episode_count"] == 2
    ids = [card["id"] for p in pages for card in p["items"]]
    assert ids == list(range(121, 113, -1))
    # 122 is folded into 121. Only 120 has a second file on these pages.
    assert Counter(measured) == Counter(ids + [120])


def test_search_and_tag_do_not_expand_stats_on_unreturned_items(api, monkeypatch):
    client, ctx = api
    seed(ctx.db, 122)
    with ctx.db.catalog_db() as conn:
        conn.execute("""UPDATE catalog_items SET scores_json='{"avg":8.5}'""")
    scored = []
    original = query_builder._best_score_of

    def count(raw):
        scored.append(raw)
        return original(raw)

    monkeypatch.setattr(query_builder, "_best_score_of", count)
    for params, expected in (({"tag": "晨光"}, 121), ({"q": "雪桥"}, 101), ({}, 122)):
        card, = client.get(V1, params=dict(params, limit=1)).json()["items"]
        assert card["id"] == expected and card["score"] == 8.5 and card["cast_total"] == 1
    assert len(scored) == 3


def test_folding_filters_and_owner_metadata_match_full_snapshot(api):
    client, ctx = api
    other = viewer(client)
    uid = client.get("/api/v1/auth/me", headers=other).json()["user_id"]
    seed(ctx.db, 122)
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources WHERE item_id=118")
    assert apply(ctx, [(118, "SCL-000118")]) == 1
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) "
                     "VALUES(1,'SCL-000120',?,'now')",
                     (json.dumps({"actors": ["甲", "乙"], "tags": ["专属"], "title": "校正标题"}),))

    qb = ctx.query_builder
    for user, allowed in ((1, None), (uid, None), (1, {"east"})):
        full = qb._catalog_snapshot(owner=user, allowed=allowed)
        for params in ({}, DEFAULT, dict(DEFAULT, offset=4), {"stock": "missing"},
                       {"stock": "offline"}, {"stock": "online", "sort": "file_count"},
                       {"tag": "专属"}, {"q": "校正标题"}, {"q": "雪桥", "stock": "all"},
                       {"sort": "release", "order": "asc", "offset": 11},
                       {"tag": "晨光", "library_key": "east", "online_only": "1"},
                       {"file_min_bytes": "1000000015"}, {"non_standard": 0}):
            options = dict(user_id=user, allowed_library_keys=allowed, card_style="v1")
            query = dict(params, limit=4)
            expected = qb._query_items_uncached(query, snapshot=full, **options)
            assert qb.query_items(query, **options) == expected, (user, allowed, params)

    assert client.get(WEB, params={"stock": "missing"}).json()["total"] == 0
    assert client.get(WEB, params={"stock": "missing"}, headers=other).json()["total"] == 1
    assert client.get(WEB, params={"tag": "专属"}, headers=other).json()["total"] == 0
    mine, = client.get(WEB, params={"tag": "专属"}).json()["items"]
    assert mine["id"] == 120 and mine["cast_total"] == 2 and mine["actors"] == ["甲", "乙"]
    plain = client.get(V1, params={"limit": 4}).json()["items"][2]
    assert plain["id"] == 120 and plain["cast_total"] == 2 and plain["actors"] == ["甲", "乙"]


def test_actor_filters_follow_personal_cast_without_changing_other_accounts(api):
    client, ctx = api
    other = viewer(client)
    seed(ctx.db, 4)
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,gender,birthday,updated_at) VALUES(?,?,?,'now')",
                         [("甲", "male", "1999-01-01"), ("乙", "male", "1998-01-01"),
                          ("丙", "female", "1994-01-01")])
        conn.execute("""UPDATE catalog_items SET actors_json='["甲","乙"]' WHERE id=4""")
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                         [("SCL-000004", json.dumps({"actors": ["丙"]})),
                          ("SCL-000003", json.dumps({"actors": ["甲", "丙"]}))])

    age = {"cast_age_gender": "male", "cast_age_min": 25, "cast_age_max": 25}
    for path, params in ((V1, {}), (WEB, DEFAULT), (WEB, {"file_min_bytes": 1})):
        cards = client.get(path, params=params).json()["items"]
        assert [(r["id"], r["male_count"], r["female_count"], r["cast_total"])
                for r in cards[:2]] == [(4, 0, 1, 1), (3, 1, 1, 2)]
    for params in (age, {"male_n": 1}):
        assert [r["id"] for r in client.get(WEB, params=params).json()["items"]] == [3]
    assert [r["id"] for r in client.get(WEB, params=age, headers=other).json()["items"]] == [4]
