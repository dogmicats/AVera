"""The existing idle worker can reconsider its own finished attempts after an input change."""
import time

import pytest

from server.domains import discovery
from server.domains.actor_warmup import ActorWarmup, _KEY
from server.providers.base import upsert_catalog_source
from test_scene_art import seed
from test_subscription_inventory import _catalog, api


def _local(ctx, root, aid, name, *, remote=False):
    mid = _catalog(ctx, name)
    path = root / (name + (".strm" if remote else ".mp4"))
    path.write_bytes(b"synthetic")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (mid, aid))
        upsert_catalog_source(db, item_id=mid, library_key="local", provider="local",
                              file_path=str(path), is_strm=remote)
    return mid


def _wait(queue, actor, expected):
    end = time.monotonic() + 4
    while time.monotonic() < end:
        row = queue.get(actor)
        if not queue._active and row["state"] == expected:
            return row
        time.sleep(.01)
    pytest.fail(str(queue.get(actor)))


def _setup(ctx, tmp_path, monkeypatch, *, missing):
    iid, aid = seed(ctx, tmp_path)
    movie = tmp_path / "synthetic.mp4"
    movie.write_bytes(b"sample")
    with ctx.db.catalog_db() as db:
        upsert_catalog_source(db, item_id=iid, library_key="local", provider="local", file_path=str(movie))
    owner = ctx.discovery
    queue = owner.warmup
    queue.interval = .01
    queue.resume(allow_automatic=True)
    calls = []

    def probe(db, assets, actor, **kw):
        assert kw["automatic"] and actor == aid
        calls.append(actor)
        if missing:
            return {"reason": "no_reference"}
        films = discovery.local_actor_films(db, aid, exclude=kw["exclude"])
        if films:
            kw["sampled"](films[0][0], True)
            return {"reason": "no_match"}
        return {"reason": "exhausted"}

    monkeypatch.setattr(owner, "_get_actor_ref_features", lambda *a: [])
    monkeypatch.setattr(discovery, "generate_actor_live_portrait", probe)
    owner._prewarm_live_portraits()
    _wait(queue, aid, "error" if missing else "miss")
    assert calls
    calls.clear()
    return aid, calls


def test_new_reference_can_wake_an_automatic_miss_after_restart(api, tmp_path, monkeypatch):
    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=True)
    d = ctx.discovery
    q = d.warmup
    q.close()
    q = d.warmup = ActorWarmup(ctx.db, ctx.settings.assets_dir, d.generate_live_portrait, interval=.01)
    q.resume(allow_automatic=True)
    try:
        _local(ctx, tmp_path, aid, "MORE")
        d._prewarm_live_portraits()
        assert not calls and q.get(aid)["state"] == "error"
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE actors SET avatar_path=? WHERE id=?", ("/api/user/photo/new.webp", aid))
        d._prewarm_live_portraits()
        assert not calls and q.get(aid)["state"] == "error"
        photos = ctx.settings.assets_dir / "photos"
        photos.mkdir(exist_ok=True)
        (photos / "new.webp").write_bytes(b"synthetic photo: identity must still be checked")
        q.set_paused("portraits", True)
        d._prewarm_live_portraits()
        assert not calls and q.get(aid)["state"] == "error"
        q.set_paused("portraits", False)
        q.is_playing = lambda: True
        d._prewarm_live_portraits()
        assert not calls and q.get(aid)["state"] == "error"
        q.is_playing = lambda: False
        d._prewarm_live_portraits()
        _wait(q, aid, "error")
        assert calls == [aid]
        d._prewarm_live_portraits()
        assert q.get(aid)["state"] == "error" and calls == [aid]
        with ctx.db.user_db() as db:
            for row in db.execute("SELECT value_json FROM app_settings WHERE key IN (?,?)",
                                  (_KEY, "actor_live_portrait_rotation")):
                assert "new.webp" not in row[0] and "synthetic.mp4" not in row[0]
    finally:
        q.close()


def test_exhaustion_is_revisited_only_for_a_new_local_film(api, tmp_path, monkeypatch):
    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=False)
    d = ctx.discovery
    _local(ctx, tmp_path, aid, "CLOUD-ONLY", remote=True)
    d._prewarm_live_portraits()
    assert not calls and d.warmup.get(aid)["state"] == "miss"
    _local(ctx, tmp_path, aid, "NEW-LOCALLY")
    d._prewarm_live_portraits()
    _wait(d.warmup, aid, "miss")
    assert calls
    assert d.warmup.get(aid)["checked"] == 1
    calls.clear()
    d._prewarm_live_portraits()
    assert not calls and d.warmup.get(aid)["state"] == "miss"
    _local(ctx, tmp_path, aid, "NEW-ONCE-MORE")
    d._prewarm_live_portraits()
    _wait(d.warmup, aid, "miss")
    assert calls and d.warmup.get(aid)["checked"] == 1


def test_automatic_reconsideration_cannot_overwrite_a_newer_decision(api, tmp_path, monkeypatch):
    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=False)
    d = ctx.discovery
    new = _local(ctx, tmp_path, aid, "NEW-LOCAL")
    queue = d.warmup
    known = frozenset(queue._jobs[aid]["visited"]) | {new}
    prior = queue.reconsider(aid, "", known)
    assert prior
    queue.is_playing = lambda: True
    queue.enqueue(aid)
    queue.control(aid, "stop")
    queue.is_playing = lambda: False
    result = queue.enqueue(aid, automatic=True, works=known, avatar_revision="", reconsider=prior)
    assert result["state"] == "stopped"
    d._prewarm_live_portraits()
    assert queue.get(aid)["state"] == "stopped" and not calls


def test_same_revision_has_one_consumer_and_skips_previous_works(api, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=False)
    q = ctx.discovery.warmup
    seen = frozenset(q._jobs[aid]["visited"])
    works = seen | {_local(ctx, tmp_path, aid, "NEXT-FILM")}
    retry = q.reconsider(aid, "", works)
    assert retry
    monkeypatch.setattr(q, "start", lambda: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(q.enqueue, aid, automatic=True, works=works, avatar_revision="", reconsider=retry)
                for _ in range(2)]
        rows = [job.result(timeout=3) for job in jobs]
    assert rows[0] == rows[1] and rows[0]["state"] == "pending"
    assert len(q.overview()["jobs"]) == 1 and not calls
    assert set(q._jobs[aid]["previous_works"]) == seen
    assert "previous_works" not in rows[0]


def test_changed_private_gallery_or_bio_does_not_wake_a_job(api, tmp_path, monkeypatch):
    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=True)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO actor_gallery(user_id, actor_key, url, created_at) "
                   "VALUES(1, 'Test', '/api/user/photo/personal.jpg', '2026')")
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE actors SET updated_at='2027',bio_json='{}' WHERE id=?", (aid,))
    ctx.discovery._prewarm_live_portraits()
    assert not calls and ctx.discovery.warmup.get(aid)["state"] == "error"


@pytest.mark.parametrize("reason", ["held", "protected", "overlap", "old"])
def test_capacity_choice_cloud_and_unknown_state_stay_blocked(api, tmp_path, monkeypatch, reason):
    _, ctx = api
    aid, calls = _setup(ctx, tmp_path, monkeypatch, missing=False)
    d = ctx.discovery
    mid = _local(ctx, tmp_path, aid, "OTHER-LOCAL")
    if reason == "held":
        from server.media import portrait_storage
        monkeypatch.setattr(portrait_storage, "deferred", lambda *a: {aid})
    elif reason == "protected":
        d._save_live_rotation_entry(aid, 10, made=False, protect=True)
    elif reason == "overlap":
        from server.media import portrait_evidence
        forbidden = tmp_path / "other"
        forbidden.mkdir()
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET file_path=? WHERE item_id=?",
                       (str(forbidden / "missing.mp4"), mid))
            db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
                       "VALUES('cloud','external','local',?,?,'2026','2026')",
                       (str(forbidden), '{"is_cloud_mount":true}'))
        monkeypatch.setattr(portrait_evidence, "unambiguous_file", lambda *a: pytest.fail("no source IO"))
    else:
        d.warmup._jobs[aid].pop("avatar_revision")
    d._prewarm_live_portraits()
    assert d.warmup.get(aid)["state"] == "miss" and not calls
