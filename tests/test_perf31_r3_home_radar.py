"""PERF31-R3. Exercise complete HTTP replies and exact read model boundaries."""
from contextlib import contextmanager
import os
from types import SimpleNamespace

from server import cache
from server.ai import daily_curator as daily, radar_catalogue
from server.ai.gallery import library, manifest
from server.compat import router
from server.ingest.work_index import WorkIndex
from test_gallery_explorer import _review_batch, sample
from test_radar_gaps import sample as radar_sample
from test_radar_participation import NAME
from test_subscription_inventory import api


def test_home_unrelated_writes_survive_idle_changes_in_owner_inputs_do_not(api, monkeypatch):
    client, ctx = api
    iid, _ = sample(ctx, "HOME-001", ["office"])
    sample(ctx, "HOME-002", ["hotel"])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO personal_works(id,user_id,canonical_key,first_origin,created_at,updated_at) "
                     "VALUES(?,1,'OWNER-001','sample','today','today')", (1 << 46,))
    now = [1000.]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(cache, "time", clock)
    monkeypatch.setattr(router, "time", clock)
    locate = library.StillChecks.locate
    calls = []
    def seen(self, ref):
        calls.append(ref)
        return locate(self, ref)
    monkeypatch.setattr(library.StillChecks, "locate", seen)
    endpoint = "/api/user/home"
    first = client.get(endpoint).raise_for_status().json()
    assert len(calls) == 2
    overlay = ctx.search_curate._daily_snapshot(1)[2]
    assert [r["canonical_key"] for r in overlay] == ["OWNER-001"]
    for key in ("background_task", "visual_gallery_v1:2"):
        with ctx.db.user_db() as conn:
            conn.execute("INSERT INTO app_settings VALUES(?,'{}',1,'today')", (key,))
        now[0] += 65
        again = client.get(endpoint).raise_for_status().json()
        assert [r["id"] for r in first["daily"]] == [r["id"] for r in again["daily"]]
        assert len(calls) == 2
    daily.dismiss_item(ctx.db, 1, "HOME-001")
    after = client.get(endpoint).raise_for_status().json()
    assert all(row["id"] != iid for row in after["daily"])
    assert client.post("/api/user/history", json={"metadata_id": iid, "position": 252, "duration": 600}).is_success
    assert client.get(endpoint).json()["continue"][0]["position"] == 252
    assert ctx.search_curate._daily_snapshot(1)[2] is overlay
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM personal_works WHERE user_id=1")
    assert not ctx.search_curate._daily_snapshot(1)[2]


def test_home_summaries_are_only_hints_and_visible_replacements_rerank(api, monkeypatch):
    _, ctx = api
    paths = _review_batch(ctx, monkeypatch, 5)
    saved = {str(path): (path, library._stamp(path.lstat())) for path in paths}
    # Simulate pre-deployment evidence surviving an overwrite with no live event.
    monkeypatch.setattr(manifest.Batch, "hint", lambda self, raw, *, summary=False: saved[raw])
    paths[0].write_bytes(b"not the original picture")
    changed = int(library.time.time()) + 4
    os.utime(paths[0], (changed, changed))
    keys = [path.stem for path in paths]
    passes = []
    def rank():
        signals = daily.load_visual_signals(ctx.db, 1, keys)
        candidates = [k for k in keys if k in signals["ck_terms"]]
        passes.append(candidates)
        return [{"items": [{"canonical_key": candidates[0]}]}]
    stamp = daily.home_inputs(ctx.db, 1)
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None, stamp=stamp):
        decks = daily.checked_ranking(ctx.db, 1, rank, decks=True)
    assert passes == [keys, keys[1:]]
    assert decks[0]["items"][0]["canonical_key"] == keys[1]
    assert daily.home_inputs(ctx.db, 1) != stamp
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None, refresh=True):
        assert rank() == decks


def test_home_verifies_selected_works_and_all_weighted_evidence(api, monkeypatch):
    _, ctx = api
    paths = _review_batch(ctx, monkeypatch, 6)
    saved = {str(path): (path, library._stamp(path.lstat())) for path in paths}
    monkeypatch.setattr(manifest.Batch, "hint", lambda self, raw, *, summary=False: saved[raw])
    keys = [path.stem for path in paths]
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,?,'today')", (keys[-1],))
        conn.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) VALUES(1,?,?,'today')",
                     (keys[-2], str(paths[-2])))
    expected = daily.load_visual_signals(ctx.db, 1, keys)
    calls = []
    locate = library.StillChecks.locate
    def seen(self, ref):
        calls.append(ref)
        return locate(self, ref)
    monkeypatch.setattr(library.StillChecks, "locate", seen)
    def rank():
        assert daily.load_visual_signals(ctx.db, 1, keys) == expected
        return [{"canonical_key": keys[0]}]
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None, stamp=daily.home_inputs(ctx.db, 1)):
        assert daily.checked_ranking(ctx.db, 1, rank)[0]["canonical_key"] == keys[0]
    assert sorted(calls) == sorted(map(str, (paths[0], paths[-1], paths[-2])))


def test_radar_detail_queries_only_missing_names_and_never_shares_mutable_rows(api, monkeypatch):
    _, ctx = api
    radar_sample(ctx, monkeypatch)
    other = "SampleTwo"
    ctx.search_curate.follow_actor(other)
    with ctx.db.user_db() as db:
        radar_catalogue.store(db, 1, other, [("DOC-801", "local", "old", "2018-01-01", 0, "")], "now")
    names = [NAME, other]
    summaries = radar_catalogue.projections(ctx.db, 1, names)
    user_db = ctx.db.user_db
    reads = []
    @contextmanager
    def traced():
        with user_db() as conn:
            conn.set_trace_callback(lambda sql: reads.append(sql) if "FROM radar_catalogue " in sql else None)
            yield conn
    monkeypatch.setattr(ctx.db, "user_db", traced)
    def detail():
        return radar_catalogue.projections(ctx.db, 1, names, detail=NAME)
    first = detail()
    assert first[other] == summaries[other]
    assert len(reads) == 1 and other not in reads[0]
    first[NAME]["items"][0]["sources"].append("stale")
    first[NAME]["counts"]["owned"] += 20
    second = detail()
    assert len(reads) == 1
    assert second[NAME]["counts"] == summaries[NAME]["counts"]
    assert "stale" not in second[NAME]["items"][0]["sources"]
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM radar_catalogue WHERE user_id=1 AND target=? AND number='DOC-011'", (NAME,))
        live = radar_catalogue.projections(ctx.db, 1, names, detail=NAME, transaction=conn)
        assert len(live[NAME]["items"]) < len(second[NAME]["items"])
    assert detail() == live
    assert radar_catalogue.projections(ctx.db, 1, names)[NAME]["sites"] == {}


def test_compact_work_scope_preserves_each_choice_and_conflict(api, monkeypatch):
    _, ctx = api
    radar_sample(ctx, monkeypatch)
    with ctx.db.user_db() as db:
        for key, decision in (("DOC-011","pending"), ("DOC-012","wanted"), ("DOC-013","pending")):
            db.execute("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,created_at,updated_at) "
                       "VALUES(1,?,'actor_radar',?,'now','now')", (key, decision))
        db.execute("UPDATE radar_catalogue SET folded=-1 WHERE number='DOC-014'")
        keys = {"DOC-012", "DOC-014", "DOC-811"}
        all_groups = WorkIndex(db, 1).groups
        part = WorkIndex(db, 1, work_keys=keys).groups
        assert part == {key: group for key, group in all_groups.items() if key in keys}
        assert part["DOC-014"].history == "uncertain"
        assert not WorkIndex(db, 1, work_keys=set()).groups


def test_full_home_matches_forced_query_with_manifest_and_owner_history(api, monkeypatch):
    client, ctx = api
    paths = _review_batch(ctx, monkeypatch, 22)
    saved = {str(path): (path, library._stamp(path.lstat())) for path in paths}
    monkeypatch.setattr(manifest.Batch, "hint", lambda self, raw, *, summary=False: saved[raw])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,?,'today')",
                     (paths[0].stem,))
    endpoint = "/api/user/home"
    def read(query):
        result = client.get(endpoint + query).raise_for_status().json()
        return ([(row["id"], row.get("reason_text")) for row in result["daily"]],
                [(deck["kind"], [row["id"] for row in deck["items"]]) for deck in result["daily_decks"]])
    ordinary = read("")
    assert ordinary[0] and ordinary == read("?fresh=1")
    selected = ordinary[0][0][0]
    assert client.post("/api/user/history", json={"metadata_id": selected, "position": 290, "duration": 500}).is_success
    after = read("")
    assert all(iid != selected for iid, _ in after[0])
    assert after == read("?fresh=1")


def test_radar_next_page_reuses_only_unchanged_pick_states(api, monkeypatch):
    from server.ai.radar_gaps import pick_states
    _, ctx = api
    radar_sample(ctx, monkeypatch)
    keys = {"DOC-012", "DOC-014"}
    first = pick_states(ctx.pool, 1, keys)
    assert "DOC-014" in first and not hasattr(first["DOC-014"], "rows")
    assert pick_states(ctx.pool, 1, keys) is first
    assert not pick_states(ctx.pool, 2, keys)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE subscription_pool_items SET decision='wanted' WHERE canonical_key='DOC-014'")
    assert pick_states(ctx.pool, 1, keys)["DOC-014"].state == "wanted"
    assert not pick_states(ctx.pool, 1, {"DOC-012"})
