"""Home first paint, immutable facts and request-scoped still checks."""
import secrets
from types import SimpleNamespace

import pytest

from server import cache
from server.ai import daily_curator
from server.ai.gallery import library
from server.compat import router
from test_gallery_explorer import _review_batch, sample
from test_subscription_inventory import api, _catalog, _login, _source


def test_first_home_is_clickable_without_daily_or_catalog_work(api, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "FAST-01")
    _source(ctx, iid, "FAST-01")
    original = ctx.discovery.build_banners
    with monkeypatch.context() as patch:
        def unexpected(*_args, **_kwargs):
            pytest.fail("partial home entered an unbounded shelf or recommender")

        patch.setattr(router, "visible_categories", unexpected)
        patch.setattr(ctx.search_curate, "build_daily_decks", unexpected)
        patch.setattr(ctx.discovery, "build_banners", unexpected)
        patch.setattr(ctx.smart_groups, "list_groups", unexpected)
        first = c.get("/api/user/home?stage=first").raise_for_status().json()
        assert first["partial"] is True and first["hero"][0]["id"] == iid
        assert not first["is_empty_setup"] and not first["daily"]
        assert c.get("/api/user/home?stage=first&daily_mode=bad").status_code == 422

    # A failed follow-up cannot replace the preview or poison the single-flight key.
    def fail(**_kwargs):
        raise RuntimeError("deferred cards unavailable")

    monkeypatch.setattr(ctx.discovery, "build_banners", fail)
    with pytest.raises(RuntimeError, match="deferred cards"):
        c.get("/api/user/home")
    assert c.get("/api/user/home?stage=first").json() == first
    monkeypatch.setattr(ctx.discovery, "build_banners", original)
    full = c.get("/api/user/home").raise_for_status().json()
    assert "partial" not in full and full["total_items"] == 1 and full["daily"]
    assert full["hero"][0]["id"] == iid
    assert c.get("/api/user/home?stage=first").json() == full
    assert "partial" not in c.get("/api/user/home?stage=first&fresh=1").raise_for_status().json()


def test_home_facts_survive_idle_and_history_but_not_membership_change(api, monkeypatch):
    c, ctx = api
    iid = _catalog(ctx, "CACHE-01")
    _source(ctx, iid, "CACHE-01")
    now = [1000.0]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(router, "time", clock)
    monkeypatch.setattr(cache, "time", clock)
    calls = []
    original = router.visible_categories

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(router, "visible_categories", counted)
    first = c.get("/api/user/home").raise_for_status().json()
    catalog = ctx.search_curate._daily_snapshot(1)[0]
    now[0] += 65
    assert c.get("/api/user/home?stage=first").json()["partial"]
    again = c.get("/api/user/home").raise_for_status().json()
    assert again["category_rows"] == first["category_rows"]
    assert c.post("/api/user/history", json={"metadata_id": iid, "position": 122, "duration": 600}).is_success
    assert c.get("/api/user/home?stage=first").json()["continue"][0]["position"] == 122
    assert c.get("/api/user/home").json()["continue"][0]["id"] == iid
    assert len(calls) == 1 and catalog is ctx.search_curate._daily_snapshot(1)[0]
    _catalog(ctx, "CACHE-02")
    assert c.get("/api/user/home").json()["total_items"] == 2
    assert len(calls) == 2 and catalog is not ctx.search_curate._daily_snapshot(1)[0]


def test_same_request_reuses_verified_proof_and_owner_changes_keep_raw_index(api, monkeypatch):
    c, ctx = api
    _, path = sample(ctx, "SIGNAL-01", ["office"])
    parse = daily_curator._parse_observations
    valid = library.StillChecks.valid
    reads, checks = [], []

    def record_parse(db):
        reads.append(1)
        return parse(db)

    def record_proof(self, proof):
        checks.append(proof)
        return valid(self, proof)

    monkeypatch.setattr(daily_curator, "_parse_observations", record_parse)
    monkeypatch.setattr(library.StillChecks, "valid", record_proof)
    assert c.get("/api/user/home").raise_for_status().json()["daily"]
    assert len(checks) == 1 and checks[0] is not None
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'SIGNAL-01','today')")
    owner = daily_curator.load_visual_signals(ctx.db, 1, ["SIGNAL-01"])
    other = daily_curator.load_visual_signals(ctx.db, 2, ["SIGNAL-01"])
    assert owner["user_term_weights"]["office"] == 1
    assert not other["user_term_weights"] and len(reads) == 1
    path.write_bytes(b"replaced after the request")
    assert not daily_curator.load_visual_signals(ctx.db, 1, ["SIGNAL-01"])["ck_terms"]
    assert len(checks) == 4 and len(reads) == 1


def test_first_home_and_full_home_use_same_permission_scope(api):
    c, ctx = api
    _source(ctx, _catalog(ctx, "PRIVATE-01"), "PRIVATE-01", library="restricted")
    assert c.get("/api/user/home?stage=first").json()["hero"]
    assert c.get("/api/user/home").json()["daily"]
    profile = dict(username="other", password=secrets.token_urlsafe(20), allowed_library_ids=["elsewhere"])
    assert c.post("/api/v1/users", json=profile).is_success
    headers = _login(c, profile)
    for path in ["/api/user/home?stage=first", "/api/user/home"]:
        response = c.get(path, headers=headers).raise_for_status()
        assert "PRIVATE-01" not in response.text
        assert not response.json()["hero"] and not response.json()["daily"]


def test_shared_source_facts_are_library_scoped_and_refresh_on_file_change(api):
    _, ctx = api
    iid = _catalog(ctx, "MIX-01")
    _source(ctx, iid, "MIX-01-A", tags=["4K"], library="a", sub=True)
    _source(ctx, iid, "MIX-01-B", tags=["HD"], library="b")
    facts = ctx.search_curate._daily_source_facts
    assert not facts(set())[0]
    assert facts({"a"})[0][iid] == ({"4K"}, True)
    assert facts({"b"})[0][iid] == ({"HD"}, False)
    both = facts(None)
    assert both[0][iid] == ({"4K", "HD"}, True)
    assert iid not in both[1] and iid in both[2] and iid not in facts({"b"})[2]
    assert facts(None) is both
    with ctx.db.catalog_db() as db:
        db.execute("DELETE FROM catalog_sources WHERE library_key='a'")
    assert facts(None)[0][iid] == ({"HD"}, False) and iid not in facts(None)[2]


def test_expired_home_does_not_reverify_unchanged_daily_rankings(api, monkeypatch):
    c, ctx = api
    sample(ctx, "FIRST-01", ["hotel"])
    clock = [cache.time.monotonic()]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    verify = library.StillChecks.valid
    calls = []
    def record(self, proof):
        calls.append(proof)
        return verify(self, proof)
    monkeypatch.setattr(library.StillChecks, "valid", record)
    assert c.get("/api/user/home").json()["daily"]
    assert len(calls) == 1
    clock[0] += 65
    assert c.get("/api/user/home").json()["daily"]
    assert len(calls) == 1
    assert c.get("/api/user/home?fresh=1").json()["daily"]
    assert len(calls) > 1


def test_history_refreshes_personal_weights_without_walking_all_stills(api, monkeypatch):
    c, ctx = api
    iid, path = sample(ctx, "HIST-01", ["office"])
    sample(ctx, "HIST-02", ["hotel"], i=2)
    locate = library.StillChecks.locate
    visited = []

    def count(self, ref):
        visited.append(ref)
        return locate(self, ref)

    monkeypatch.setattr(library.StillChecks, "locate", count)
    assert c.get("/api/user/home").json()["daily"]
    assert len(visited) == 2
    assert c.post("/api/user/history", json={"metadata_id": iid, "position": 400, "duration": 600}).is_success
    assert c.get("/api/user/home").json()["continue"][0]["id"] == iid
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        signals = daily_curator.load_visual_signals(ctx.db, 1, ["HIST-01", "HIST-02"])
    assert signals["user_term_weights"]["office"] == 1 and len(visited) == 2

    # Exact reads and a forced refresh see an in-place file replacement immediately.
    path.write_bytes(b"changed")
    assert not daily_curator.load_visual_signals(ctx.db, 1, ["HIST-01"])["ck_terms"]
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None, refresh=True):
        assert not daily_curator.load_visual_signals(ctx.db, 1, ["HIST-01"])["ck_terms"]


def test_ranking_proofs_do_not_cross_scope_or_survive_version_and_time(api, monkeypatch):
    _, ctx = api
    _, path = sample(ctx, "SCOPE-01", ["office"])
    now = [1000.0]
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: now[0]))
    original = library.StillChecks.locate
    calls = []

    def locate(self, ref):
        calls.append(ref)
        return original(self, ref)

    monkeypatch.setattr(library.StillChecks, "locate", locate)

    def check(uid=1, allowed=None):
        with daily_curator.daily_evidence_scope(ctx.db, uid, allowed_library_keys=allowed):
            return daily_curator.load_visual_signals(ctx.db, uid, ["SCOPE-01"])["ck_terms"]

    assert check() and check() and len(calls) == 1
    assert check(2) and check(1, {"studio"}) and len(calls) == 3
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET updated_at='changed' WHERE canonical_key='SCOPE-01'")
    assert check() and len(calls) == 4
    now[0] += 20
    assert check() and len(calls) == 4
    path.write_bytes(b"replaced")
    now[0] += 11
    assert not check() and len(calls) == 5


def test_home_ranking_uses_posix_review_only_for_unchanged_stills(api, monkeypatch):
    c, ctx = api
    paths = _review_batch(ctx, monkeypatch, 3)
    exact = library._sha
    reads = []

    def record(path, stamp):
        reads.append(path)
        return exact(path, stamp)

    monkeypatch.setattr(library, "_sha", record)
    keys = [p.stem for p in paths]
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        ranked = daily_curator.load_visual_signals(ctx.db, 1, keys)
    assert not reads and len(ranked["ck_terms"]) == 3
    assert ranked == daily_curator.load_visual_signals(ctx.db, 1, keys)
    assert set(reads) == set(paths)
    reads.clear()
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None, refresh=True):
        assert ranked == daily_curator.load_visual_signals(ctx.db, 1, keys)
    assert set(reads) == set(paths)

    # New scope forces a fresh review. A newer file or an ambiguous record
    # goes through the exact verifier even though its index still exists.
    import os
    paths[0].write_bytes(b"replacement")
    changed = int(library.time.time()) + 2
    os.utime(paths[0], (changed, changed))
    with ctx.db.user_db() as db:
        db.execute("UPDATE still_attrs SET updated_at='ambiguous' WHERE canonical_key=?", (keys[1],))
    reads.clear()
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        checked = daily_curator.load_visual_signals(ctx.db, 1, keys)
    assert set(reads) == set(paths[:2])
    assert keys[0] not in checked["ck_terms"]
    assert checked == daily_curator.load_visual_signals(ctx.db, 1, keys)


def test_home_duplicate_witnesses_preserve_likes_and_history_multiplicity(api, monkeypatch):
    c, ctx = api
    key = "MULTI-01"
    paths = [sample(ctx, f"MULTI-{n}", ["office"], key=key, i=n)[1] for n in range(4)]
    with ctx.db.catalog_db() as db:
        iid = db.execute("SELECT id FROM catalog_items WHERE canonical_key=?", (key,)).fetchone()[0]
    verify = library.StillChecks.valid
    calls = []

    def record(self, proof):
        calls.append(proof[0])
        return verify(self, proof)

    monkeypatch.setattr(library.StillChecks, "valid", record)

    def read():
        with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
            return daily_curator.load_visual_signals(ctx.db, 1, [key])

    first = read()
    assert len(calls) == 1 and first["ck_terms"][key] == {"office"}
    assert first == daily_curator.load_visual_signals(ctx.db, 1, [key])
    assert len(calls) == 5
    liked = next(str(p) for p in paths if str(p) != calls[0])
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) VALUES(1,?,?,'today')",
                   (key, liked))
    liked_signals = read()
    assert liked_signals["user_term_weights"]["office"] == 1
    assert liked_signals == daily_curator.load_visual_signals(ctx.db, 1, [key])
    for position in (450, 490):
        assert c.post("/api/user/history", json={"metadata_id": iid, "position": position,
                                                   "duration": 600}).is_success
        from_history = read()
        assert from_history["user_term_weights"]["office"] == 4
        assert from_history == daily_curator.load_visual_signals(ctx.db, 1, [key])


def test_home_bad_first_witness_does_not_hide_another_still(api, monkeypatch):
    _, ctx = api
    key = "WITNESS-01"
    for n in range(3):
        sample(ctx, f"PROOF-{n}", ["hotel"], key=key, i=n)
    verify = library.StillChecks.valid
    calls = []

    def fail_first(self, proof):
        calls.append(proof)
        return len(calls) > 1 and verify(self, proof)

    monkeypatch.setattr(library.StillChecks, "valid", fail_first)
    with daily_curator.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None):
        features = daily_curator.load_visual_signals(ctx.db, 1, [key])
    assert len(calls) == 2 and features["ck_terms"][key] == {"hotel"}
