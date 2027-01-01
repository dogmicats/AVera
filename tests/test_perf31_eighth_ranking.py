"""Home ranking must keep all draws, ties, scopes, and fallback behavior."""
import hashlib
import random

from server.ai import daily_curator, search_and_curate
from test_subscription_inventory import api, _catalog, _source


DAY = "2026-12-31"


def test_rating_projection_keeps_the_two_reader_rules():
    ratings = search_and_curate._daily_ratings
    assert ratings({"a": "9e0", "b": 7.5, "c": None, "d": -1}) == (9, 7.5)
    assert ratings({"a": "bad", "b": " 8 "}) == (8, 0)
    assert ratings({"a": "²", "b": "7.2"}) == (7.2, None)
    assert ratings([]) == (0, None)
    assert ratings({}) == (0, 0)


def test_single_draw_ranks_only_the_needed_theme_with_stable_ties(api, monkeypatch):
    _, ctx = api
    directors = {f"D{j}": 2 for j in range(12)}
    rows = [{"id": j * 20 + i, "canonical_key": f"{name}-{i:02}", "director": name}
            for j, name in enumerate(directors) for i in reversed(range(20))]
    rank_calls = []
    original = daily_curator.nsmallest

    def record(n, pool, **kwargs):
        rank_calls.append(len(pool))
        return original(n, pool, **kwargs)

    monkeypatch.setattr(daily_curator, "nsmallest", record)
    previous = None
    ranked = set()
    for batch in range(3):
        # Reference draw over every eligible theme, including the prior batch.
        rng = random.Random(int(hashlib.sha256(f"{DAY}:1:all:b{batch}:decks".encode()).hexdigest(), 16))
        order = list(directors)
        rng.shuffle(order)
        order.sort(key=lambda _: rng.expovariate(1))
        expected = next(d for d in order if d != previous)
        ranked.add(expected)
        rank_calls.clear()
        deck, = daily_curator.build_daily_decks(ctx.db, rows, rows, {"director_w": directors},
                                               "all", DAY, 1, batch, limit_decks=1)
        assert rank_calls == [20] * len(ranked)
        assert deck["save_rules"]["director"] == expected
        assert not any(field.startswith("_") for field in deck)
        assert deck["count"] == 14
        assert [r["canonical_key"] for r in deck["items"]] == [f"{expected}-{i:02}" for i in range(14)]
        previous = expected


def test_echo_requires_two_distinct_features_even_outside_top_interests(api):
    _, ctx = api
    anchor = dict(id=1, canonical_key="source", actors=["A"], ptags=["rare"], studio="S", director="D")
    rows = [dict(id=2, canonical_key="a", actors=["A"], ptags=["rare"]),
            dict(id=3, canonical_key="b", actors=["A"], director="D"),
            dict(id=4, canonical_key="c", studio="S", director="D"),
            dict(id=5, canonical_key="d", ptags=["rare"], studio="S"),
            dict(id=6, canonical_key="duplicate", actors=["A", "A"]),
            dict(id=7, canonical_key="hidden", studio="S", director="D", home_hidden=True),
            dict(id=8, canonical_key="disliked", studio="S", director="D"),
            dict(id=9, canonical_key="clip", studio="S", director="D", content_type="clip")]
    history = {"canonical_key": "source", "position": 35, "duration": 100, "played_at": DAY}
    signals = {"hist_rows": [history], "ratings": {"disliked": 2}}

    def draw():
        return daily_curator.build_daily_decks(ctx.db, rows, [anchor, *rows], signals, "all", DAY, 1, 0)

    deck, = draw()
    assert deck["kind"] == "recent_echo"
    assert [r["id"] for r in deck["items"]] == [2, 3, 4, 5]
    history["position"] = 34
    assert draw() == []


def test_popular_and_fresh_windows_keep_scope_history_shuffle_and_fallback(api, monkeypatch):
    _, ctx = api
    svc = ctx.search_curate
    keys = [f"{i:04}" for i in range(44)]
    for i, ck in enumerate(keys):
        _source(ctx, _catalog(ctx, ck), ck, library="b" if i == 43 else "a")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET scores_json=?,created_at=?", ('{"local":8}', DAY))
        conn.execute("UPDATE catalog_items SET scores_json=? WHERE canonical_key=?", ('{"local":10}', keys[43]))
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO media_palettes VALUES(?,?,'','','','','now')",
                         [(ck, "#ff0000") for ck in keys])
        conn.execute("INSERT INTO history(canonical_key,played_at) VALUES(?,?)", (keys[42], DAY))
        conn.execute("INSERT INTO user_ratings VALUES(1,?,1,'now')", (keys[41],))
    colors = []
    classify = search_and_curate.classify_palette_mood

    def observe(color):
        colors.append(color)
        return classify(color)

    monkeypatch.setattr(search_and_curate, "classify_palette_mood", observe)
    opts = dict(date_iso=DAY, limit=10)
    assert svc.build_daily_recommendations(**opts, allowed_library_keys=set()) == []
    assert svc.build_daily_decks(date_iso=DAY, allowed_library_keys=set()) == []
    for batch, reason in enumerate(("top", "fresh")):
        monkeypatch.setattr(svc, "compute_daily_quotas", lambda n, **_: {reason: n})
        rows = svc.build_daily_recommendations(**opts, batch=batch, allowed_library_keys={"a"})
        # Both tied windows start from descending catalog ID before shuffling.
        expected = list(reversed(keys[:41]))[:30]
        salt = f"b{batch}:{reason}" if batch else reason
        seed = int(hashlib.sha256(f"{DAY}:1:balanced:{salt}".encode()).hexdigest()[:12], 16)
        random.Random(seed).shuffle(expected)
        assert [r["canonical_key"] for r in rows] == expected[:10]
        assert {r["reason"] for r in rows} == {reason}
    assert colors == ["#ff0000"]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_palettes SET dominant='#000000'")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET series='one'")
    fallback = svc.build_daily_recommendations(**opts, batch=1, allowed_library_keys={"a"})
    assert len({r["canonical_key"] for r in fallback}) == 10
    assert [r["reason"] for r in fallback] == ["fresh"] + ["explore"] * 9
    assert {r["mood"] for r in fallback} == {"mono"}
    assert colors == ["#ff0000", "#000000"]
    only_b = svc.build_daily_recommendations(**opts, allowed_library_keys={"b"})
    assert [r["canonical_key"] for r in only_b] == [keys[43]]
