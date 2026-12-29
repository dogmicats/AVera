from __future__ import annotations

import datetime as dt
import json
from collections import Counter

from server.ai.daily_curator import build_daily_decks, daily_dismissals, load_visual_signals
from server.providers.base import upsert_catalog_item
from test_m3_audit_18_fixes import _login_headers, _make_app_client


def test_people_deck_excludes_male_credits_and_editorial_cliches(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,?,?)",
                         [("A", "female", "now"), ("B", "female", "now"), ("M", "male", "now")])
    solos = [{"id": i + 1, "canonical_key": f"S{i}", "actors": ["M", "A"]} for i in range(4)]
    pairs = [{"id": i + 10, "canonical_key": f"P{i}", "actors": ["M", "A", "B"]} for i in range(4)]
    context = {"actor_w": {"A": 5, "B": 5, "M": 20}, "followed_actors": {"M", "A", "B"}}
    draws = [build_daily_decks(ctx.db, solos + pairs, solos + pairs, context, "all", f"2026-12-{day:02}", 1, 0, 20) for day in range(1, 16)]
    decks = [deck for draw in draws for deck in draw]
    people = next(d for d in decks if d["kind"] == "people_universe")
    assert {item["canonical_key"] for item in people["items"]} == {f"P{i}" for i in range(4)}
    assert all(not item["deck_reason"].startswith("M") for d in decks for item in d["items"])
    text = json.dumps(decks, ensure_ascii=False)
    assert all(word not in text for word in ("居然", "梦幻同框", "熟人私藏", "穿出灵魂", "演绎到极致", "还没拆封", "未拆封", "撞上", "遇上", "同频延伸", "审美同频", "私密", "宝藏生面孔", "破圈盲盒", "顶配待拆", "心愿就位", "旧爱私藏", "慢热好戏"))
    only_solos = build_daily_decks(ctx.db, solos, solos, context, "all", "2026-12-24", 1, 0, 20)
    assert not any(d["kind"] == "people_universe" for d in only_solos)


def test_people_deck_requires_two_distinct_verified_female_profiles(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,gender,aliases_json,updated_at) VALUES(?,?,?,?)", [
            ("A", "female", '["Alias A"]', "now"),
            ("B", "female", "[]", "now"),
            ("U", "unknown", "[]", "now"),
            ("M", "male", "[]", "now"),
        ])
    def draw(names):
        rows = [{"id": i + 1, "canonical_key": f"P{i}", "actors": names} for i in range(4)]
        context = {"followed_actors": set(names)}
        return [d for day in range(1, 16)
                for d in build_daily_decks(ctx.db, rows, rows, context, "all", f"2026-12-{day:02}", 1, 0, 20)
                if d["kind"] == "people_universe"]
    for other in ("U", "unprofiled", "M", "Alias A"):
        assert not draw(["A", other])
    assert draw(["Alias A", "B"])


def test_dismiss_filters_recommendations_and_home_fallback(tmp_path):
    client, ctx = _make_app_client(tmp_path)
    headers = _login_headers(client)
    with ctx.db.catalog_db() as conn:
        upsert_catalog_item(conn, canonical_key="DAILY-1", number="DAILY-1", title="One")
    before = ctx.search_curate.build_daily_recommendations(user_id=1)
    assert any(x["canonical_key"] == "DAILY-1" for x in before)
    assert client.get("/api/home", headers=headers).status_code == 200
    response = client.post("/api/v1/daily/dismiss", json={"canonical_key": "DAILY-1"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    assert not ctx.search_curate.build_daily_recommendations(user_id=1)
    home = client.get("/api/home", headers=headers)
    assert home.status_code == 200, home.text
    assert all(x["canonical_key"] != "DAILY-1" for x in home.json()["recommend"])


def test_dismiss_expiry_and_account_isolation(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    now = dt.datetime.now(dt.timezone.utc)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?)", (
            "daily_dismiss_v1:1", json.dumps({"old": (now - dt.timedelta(days=8)).isoformat(),
                                              "new": now.isoformat(), "bad": "not-a-date"}), now.isoformat()))
    with ctx.db.user_db() as conn:
        assert set(daily_dismissals(conn, 1, now=now)) == {"new"}
        assert daily_dismissals(conn, 2, now=now) == {}


def test_gallery_preferences_and_visual_deck(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    with ctx.db.user_db() as conn:
        for i in range(5):
            conn.execute("INSERT INTO still_attrs VALUES(?,?,?,?)", (f"V{i}", f"ref{i}", json.dumps({"gallery_v1": {"labels": ["office", "portrait", "neon"], "subjects": [["black-stockings"]]}}), now))
        state = {"owner": 1, "prefs": {}, "reduced": {"office": True}, "visits": {"v": {"query": {"groups": [["office"], ["black-stockings"]]}}}}
        conn.execute("INSERT INTO app_settings VALUES(?,?,1,?)", ("visual_gallery_v1:1", json.dumps(state), now))
    signals = load_visual_signals(ctx.db, 1, [f"V{i}" for i in range(5)])
    assert signals["ck_terms"]["V0"] == {"office", "black-stockings"}
    assert signals["reduced_terms"] == {"office"}
    rows = [{"id": i + 1, "canonical_key": f"V{i}", "actors": []} for i in range(5)]
    decks = build_daily_decks(ctx.db, rows, rows, {"visual_signals": signals}, "visual", "2026-12-24", 1, 0)
    assert decks[0]["kind"] == "visual_combo"
    assert decks[0]["save_rules"]["visual_terms"] == ["black-stockings"]
    state["prefs"]["paused"] = True
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE app_settings SET value_json=? WHERE key='visual_gallery_v1:1'", (json.dumps(state),))
    assert not load_visual_signals(ctx.db, 1, ["V0"])["user_term_weights"]


def test_showcase_rotates_between_adjacent_batches(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    rows = [{"id": i + 1, "canonical_key": f"ROT-{i}", "actors": [f"Actor-{i}"]} for i in range(10)]
    with ctx.db.catalog_db() as conn:
        for i in range(10):
            conn.execute("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,'female','now')", (f"Actor-{i}",))
    terms = {r["canonical_key"]: ({"ol"} if i < 5 else {"black-stockings"}) for i, r in enumerate(rows)}
    context = {"visual_signals": {"ck_terms": terms, "user_term_weights": {"ol": 8, "black-stockings": 4}}}
    def selected(batch):
        return next(d for d in build_daily_decks(ctx.db, rows, rows, context, "visual", "2026-12-24", 1, batch) if d["kind"] == "style_showcase")
    assert selected(0)["title"] != selected(1)["title"]
    assert selected(1)["title"] != selected(2)["title"]
    assert selected(0) == selected(0)


def test_daily_entry_points_share_snapshot(tmp_path, monkeypatch):
    _, ctx = _make_app_client(tmp_path)
    with ctx.db.catalog_db() as conn:
        upsert_catalog_item(conn, canonical_key="SNAP-1", number="SNAP-1", title="Snapshot")
    cache = ctx.search_curate._daily_snapshot_cache
    get = cache.get_or_create
    loads = []
    def instrument(key, load, **kwargs):
        def counted():
            loads.append(1)
            return load()
        return get(key, counted, **kwargs)
    monkeypatch.setattr(cache, "get_or_create", instrument)
    ctx.search_curate.build_daily_recommendations(user_id=1, date_iso="2026-12-24")
    ctx.search_curate.build_daily_decks(user_id=1, date_iso="2026-12-24")
    assert len(loads) == 1
    with ctx.db.catalog_db() as conn:
        upsert_catalog_item(conn, canonical_key="SNAP-2", number="SNAP-2", title="Second")
    ctx.search_curate.build_daily_decks(user_id=1, date_iso="2026-12-24")
    assert len(loads) == 2


def test_visual_parse_shared_across_candidate_sets(tmp_path, monkeypatch):
    import server.ai.daily_curator as curator
    _, ctx = _make_app_client(tmp_path)
    with ctx.db.user_db() as conn:
        for key in ("V1", "V2"):
            conn.execute("INSERT INTO still_attrs VALUES(?,?,?,?)", (key, key, json.dumps({"gallery_v1": {"labels": ["office"]}}), "now"))
    original = curator._load_visual_signals
    calls = []
    def counted(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(curator, "_load_visual_signals", counted)
    first = load_visual_signals(ctx.db, 1, ["V1"])
    second = load_visual_signals(ctx.db, 1, ["V2"])
    assert set(first["ck_terms"]) == {"V1"}
    assert set(second["ck_terms"]) == {"V2"}
    assert len(calls) == 1


def test_deck_large_tag_pool_is_bounded(tmp_path):
    import time
    from server.ai.gallery.terms import TERMS
    _, ctx = _make_app_client(tmp_path)
    terms = list(TERMS)[:30]
    plots = [f"plot-{i:04}" for i in range(1500)]
    rows = [{"id": i + 1, "canonical_key": f"PERF-{i}", "actors": [],
             "ptags": [plots[(i + n * 17) % 1500] for n in range(30)]} for i in range(5000)]
    visual = {r["canonical_key"]: {terms[(i + n * 3) % len(terms)] for n in range(6)} for i, r in enumerate(rows)}
    context = {"visual_signals": {"ck_terms": visual, "user_term_weights": Counter({t: 1 for t in terms})},
               "plot_w": Counter({p: 1 for p in plots})}
    start = time.perf_counter()
    result = build_daily_decks(ctx.db, rows, rows, context, "all", "2026-12-24", 1, 0)
    elapsed = time.perf_counter() - start
    assert result
    assert elapsed < 0.5, f"deck generation took {elapsed:.3f}s"


def test_consecutive_batches_never_repeat_primary_themes(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    rows = [{"id": i + 1, "canonical_key": f"THEME-{i}", "actors": [f"ThemeActor-{i}"]} for i in range(15)]
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,'female','now')",
                         [(f"ThemeActor-{i}",) for i in range(15)])
    terms = ("ol", "black-stockings", "maid")
    signals = {"ck_terms": {row["canonical_key"]: {terms[i // 5]} for i, row in enumerate(rows)},
               "user_term_weights": Counter({term: 5 for term in terms})}
    batches = [build_daily_decks(ctx.db, rows, rows, {"visual_signals": signals}, "all",
                                "2026-12-24", 1, batch, limit_decks=4) for batch in range(3)]
    tokens = [[(deck.get("formula_tags") or [deck["title"]])[0].casefold() for deck in batch] for batch in batches]
    assert all(tokens)
    assert all(len(t) == len(set(t)) for t in tokens)
    assert not set(tokens[0]) & set(tokens[1])
    assert not set(tokens[1]) & set(tokens[2])


def test_director_and_cloud_recipes_use_real_signals(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    rows = [{"id": i + 1, "canonical_key": f"GEM-{i}", "actors": [],
             "director": "Director" if i < 4 else "", "rating_val": 8,
             "no_local": 4 <= i < 8} for i in range(12)]
    decks = build_daily_decks(ctx.db, rows, rows, {"director_w": {"Director": 2}},
                              "all", "2026-12-24", 1, 0, limit_decks=20)
    by_kind = {d["kind"]: d for d in decks}
    assert {"director_gems", "cloud_gems"} <= set(by_kind)
    assert {x["canonical_key"] for x in by_kind["cloud_gems"]["items"]} == {f"GEM-{i}" for i in range(4, 8)}


def test_daily_endpoints_and_saved_rules(tmp_path, monkeypatch):
    client, ctx = _make_app_client(tmp_path)
    build_decks = ctx.search_curate.build_daily_decks
    def fixed_day(**kwargs):
        kwargs["date_iso"] = "2026-12-24"
        return build_decks(**kwargs)
    monkeypatch.setattr(ctx.search_curate, "build_daily_decks", fixed_day)
    headers = _login_headers(client)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    ids = []
    with ctx.db.catalog_db() as conn:
        for i in range(6):
            iid = upsert_catalog_item(conn, canonical_key=f"DECK-{i}", number=f"DECK-{i}", title=f"Film {i}")
            ids.append(iid)
            conn.execute("INSERT INTO catalog_sources(item_id,provider,external_id,library_key,version_tags_json,has_external_sub,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (iid, "test", str(i), "test", '["破解"]', 1, now, now))
    with ctx.db.user_db() as conn:
        for i in range(6):
            ck = f"DECK-{i}"
            conn.execute("INSERT INTO still_attrs VALUES(?,?,?,?)", (ck, f"r{i}", json.dumps({"gallery_v1": {"labels": ["office"], "subjects": [["black-stockings"]]}}), now))
            conn.execute("INSERT INTO media_plot_tags VALUES(?,?,1,?)", (ck, "剧情", now))
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'DECK-0',?)", (now,))
        conn.execute("INSERT INTO history(user_id,canonical_key,position,duration,finished,plays,played_at,client_ts) VALUES(1,'DECK-0',100,100,1,1,?,0)", (now,))
    home = client.get('/api/home?daily_mode=visual', headers=headers)
    assert home.status_code == 200, home.text
    assert home.json()["daily_mode"] == "visual"
    response = client.get('/api/v1/daily/decks?mode=visual&batch=1', headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "visual"
    assert any(d["kind"] == "visual_combo" for d in response.json()["decks"])
    rules = {"visual_terms": ["office", "black-stockings"], "plot_tags": ["剧情"], "has_sub": True, "unwatched": True}
    saved = client.post('/api/v1/daily/decks/save', headers=headers, json={"title": "Dynamic", "save_rules": rules})
    assert saved.status_code == 200, saved.text
    assert saved.json()["kind"] == "dynamic"
    items = client.get(f"/api/v1/collections/smart/{saved.json()['id']}/items", headers=headers)
    assert items.status_code == 200, items.text
    assert {x["canonical_key"] for x in items.json()["items"]} == {f"DECK-{i}" for i in range(1, 6)}
    snapshot = client.post('/api/v1/daily/decks/save', headers=headers, json={"title": "Snapshot", "item_ids": ids[:3]})
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["kind"] == "snapshot" and snapshot.json()["count"] == 3


def test_deck_types_filters_and_deterministic_modes(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    rows = [{"id": i + 1, "canonical_key": f"K{i:02}", "actors": [f"A{i}"], "ptags": [], "rating_val": 0} for i in range(40)]
    def group(start): return rows[start:start + 4]
    for row in group(4) + group(8): row["ptags"] = ["剧情"]
    for row in group(16): row["actors"] = ["寿星"]
    for row in group(36): row["rating_val"] = 8
    ck = lambda r: r["canonical_key"]
    visual = {ck(r): {"office", "black-stockings"} for r in group(0)}
    visual.update({ck(r): {"office"} for r in group(4)})
    context = {
        "visual_signals": {"ck_terms": visual, "user_term_weights": Counter({"office": 2, "black-stockings": 2}), "reduced_terms": set(), "liked_cks": set()},
        "plot_w": Counter({"剧情": 1}), "chapter_counts": {ck(r): 2 for r in group(8)},
        "story_cks": {ck(r) for r in group(12)}, "birthday_actors": ["寿星"],
        "watch_later_dates": {ck(r): "2026-01-01" for r in group(20)},
        "sub_cks": {ck(r) for r in group(20) + group(24)},
        "version_tags_by_ck": {ck(r): {"破解"} for r in group(24)},
        "favs": {ck(r) for r in group(28)}, "ratings": {}, "watched_actors": set(),
        "hist_rows": [{"canonical_key": ck(r), "position": 100, "duration": 100, "finished": 1, "played_at": "2026-01-01"} for r in group(28)],
    }
    def decks(mode, batch=0):
        return build_daily_decks(ctx.db, rows, rows, context, mode, "2026-12-24", 1, batch, limit_decks=20)
    for mode, expected in (("visual", {"visual_combo", "visual_plot"}), ("plot", {"visual_plot", "plot_night", "story_cinema"}), ("explore", {"explore_gem", "birthday"})):
        out = decks(mode)
        assert out[0]["kind"] in expected
        assert out == decks(mode)
    kinds = {d["kind"] for d in decks("all")}
    assert {"visual_combo", "visual_plot", "plot_night", "story_cinema", "birthday", "watch_later_ready", "high_spec", "rewatch", "explore_gem"} <= kinds
    first = build_daily_decks(ctx.db, rows, rows, context, "all", "2026-12-24", 1, 0)
    families = {"visual_combo": "visual", "visual_twin": "visual", "visual_plot": "plot", "plot_night": "plot", "story_cinema": "plot", "birthday": "people", "people_universe": "people", "explore_gem": "explore", "cloud_gems": "explore", "style_showcase": "showcase"}
    assert len({families.get(d["kind"], "spec") for d in first}) == len(first)
    assert all(d["subtitle"] and all(item["deck_reason"] != d["title"] for item in d["items"]) for d in first)
    assert decks("all", 0) != decks("all", 1)
    context["ratings"]["K00"] = 1
    assert all(item["canonical_key"] != "K00" for d in decks("all") for item in d["items"])


def test_style_showcase_uses_distinct_actresses_and_honors_reduced(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    names = [f'Actress-{i}' for i in range(6)]
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,'female','2026')", [(n,) for n in names])
    rows = [{'id': i + 1, 'canonical_key': f'S{i}', 'actors': [names[i % 6]]} for i in range(12)]
    signals = {'ck_terms': {r['canonical_key']: {'ol'} for r in rows}, 'user_term_weights': Counter({'ol': 5}), 'reduced_terms': set()}
    decks = build_daily_decks(ctx.db, rows, rows, {'visual_signals': signals}, 'visual', '2026-12-24', 1, 0, limit_decks=20)
    deck = next(d for d in decks if d['kind'] == 'style_showcase')
    assert deck['badge'] == '一人一作' and deck['subtitle'] and deck['save_mode'] == 'dynamic'
    assert all(item['deck_reason'] and item['deck_reason'] != deck['title'] for item in deck['items'])
    assert len(deck['items']) == 6
    by_key = {r['canonical_key']: r['actors'][0] for r in rows}
    assert len({by_key[x['canonical_key']] for x in deck['items']}) == 6
    signals['reduced_terms'] = {'ol'}
    assert all(d['kind'] != 'style_showcase' for d in build_daily_decks(ctx.db, rows, rows, {'visual_signals': signals}, 'visual', '2026-12-24', 1, 0, limit_decks=20))
