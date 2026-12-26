"""Local-only portrait sampling, durable progress and opt-out for each warmup lane."""

import json
import secrets
import threading
import time
import pytest

from server.domains.actor_warmup import ActorWarmup, MAX_JOBS, RECENT, _KEY
from server.media import live_portrait as live
from test_actor_portrait_copy import clip
from test_scene_art import seed
from test_subscription_inventory import _catalog, _login, _source, api


def wait_job(queue, aid, states, *, timeout=4):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        row = queue.get(aid)
        if row["state"] in states:
            return row
        time.sleep(.01)
    raise AssertionError(queue.get(aid))


def test_manual_sampling_goes_beyond_two_works_and_keeps_only_progress(api, tmp_path):
    client, ctx = api
    _, aid = seed(ctx, tmp_path)
    q = ctx.discovery.warmup
    q.interval = .01
    seen = []

    def sample(actor, *, exclude, sampled, **kwargs):
        assert actor == aid
        seen.append(sorted(exclude))
        if len(exclude) == 4:
            clip(ctx, aid)
            return {"ok": True, "path": "private"}
        for iid in range(1+len(exclude), 3+len(exclude)):
            sampled(iid, True)
            sampled(iid, True)
        return {"ok": False, "reason": "no_match"}

    q.generate = sample
    root = f"/api/user/actors/{aid}/live-portrait"
    assert client.get(root+"/task").json()["state"] == "idle"
    result = client.post(root, json={"background": True})
    assert result.is_success and result.json()["state"] == "pending"
    job = wait_job(q, aid, ["ready"])
    assert seen == [[], [1, 2], [1, 2, 3, 4]]
    assert job["checked"] == 4 and job["frames"] == 8
    assert client.get(root+"/task").json() == {"ok": True, **job}
    admin = client.get("/api/user/warmup").json()
    assert admin["jobs"][0]["actor_id"] == aid and admin["jobs"][0]["name"]
    assert "private" not in json.dumps(admin)
    with ctx.db.user_db() as conn:
        raw = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (_KEY,)).fetchone()[0]
    assert "private" not in raw and str(tmp_path) not in raw
    assert client.delete(root).json()["deleted"]
    assert client.get(root+"/task").json()["state"] == "idle"
    assert ctx.discovery._load_live_rotation_state()[str(aid)]["protected"]


def test_paused_and_interrupted_work_recovers_with_real_ids(api, tmp_path):
    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    event = threading.Event()
    history = []

    def sample(actor, *, exclude, sampled, stop, **kw):
        history.append(sorted(exclude))
        sampled(100+len(history), True)
        event.set()
        stop.wait(4)
        return {"reason": "stopped"}

    def restart(generate=sample):
        q = ActorWarmup(ctx.db, ctx.settings.assets_dir, generate, interval=.01)
        q.resume(allow_automatic=False)
        return q

    q = restart()
    try:
        q.set_paused("photos", True)
        q.enqueue(aid)
        assert event.wait(3)
        assert q.enqueue(aid)["state"] == "running"
        assert q.control(aid, "pause")["state"] == "paused"
    finally:
        q.close()
    event.clear()
    q = restart()
    try:
        assert q.get(aid)["state"] == "paused" and q.paused("photos")
        assert not event.is_set()
        q.control(aid, "resume")
        assert event.wait(3)
    finally:
        q.close()
    event.clear()
    q = restart()
    try:
        assert event.wait(3)
        assert q.control(aid, "stop")["state"] == "stopped"
    finally:
        q.close()
    q = restart()
    try:
        assert q.get(aid)["state"] == "stopped"
        assert history == [[], [101], [101, 102]]
    finally:
        q.close()


def test_manual_choice_and_late_worker_cannot_overwrite_each_other(api, tmp_path):
    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    q = ctx.discovery.warmup
    q.interval = .01
    old = clip(ctx, aid)
    q.generate = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not start"))
    q.resume(allow_automatic=True)
    q.is_playing = lambda: True
    q.enqueue(aid, automatic=True, regenerate=True)
    q.set_paused("portraits", True)
    assert q.get(aid)["state"] == "paused"
    old.unlink()
    q.is_playing = lambda: False
    q.control(aid, "resume")
    assert wait_job(q, aid, ["changed"])["state"] == "changed"
    assert not old.exists()


def test_two_different_rounds_stop_without_destroying_existing_art(api, tmp_path):
    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    old = clip(ctx, aid)
    saved = old.read_bytes()
    q = ctx.discovery.warmup
    q.interval = .01
    seen = []

    def sample(actor, *, exclude, sampled, **kwargs):
        seen.append(sorted(exclude))
        if exclude:
            return {"reason": "exhausted"}
        sampled(101, True)
        sampled(102, False)
        return {"reason": "no_match"}

    q.generate = sample
    q.enqueue(aid, regenerate=True)
    miss = wait_job(q, aid, ["miss"])
    assert seen == [[], [101, 102], [], [101, 102]]
    assert miss["checked"] == 1 and miss["frames"] == 2
    assert "保留" in miss["message"] and old.read_bytes() == saved
    q.generate = lambda *a, **kw: {"reason": "no_frames"}
    q.enqueue(aid, regenerate=True)
    assert wait_job(q, aid, ["miss"])["checked"] == 0

def test_cap_old_results_and_reserve_slots_for_manual_work(api):
    _, ctx = api
    q = ctx.discovery.warmup
    q.resume(allow_automatic=True)
    q.is_playing = lambda: True
    for aid in range(1, MAX_JOBS//2+1):
        assert q.enqueue(aid, automatic=True)["auto"]
    assert q.enqueue(1000, automatic=True)["state"] == "full"
    assert not q.enqueue(1)["auto"]
    for aid in range(1001, 1001+MAX_JOBS//2):
        assert q.enqueue(aid)["state"] == "pending"
    assert q.enqueue(2000)["state"] == "full"
    for row in q.overview()["jobs"]:
        q.control(row["actor_id"], "stop")
    assert len(q.overview()["jobs"]) == RECENT


def test_prewarm_all_lanes_shared_state_and_scoped_actor_access(api, tmp_path):
    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    _source(ctx, iid, "one", library="local")
    _source(ctx, iid, "two", library="other")
    root = "/api/user/warmup"
    task = f"/api/user/actors/{aid}/live-portrait"
    creds = {"username": "limited", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**creds, "allowed_library_ids": ["local"]}).is_success
    limited = _login(client, creds)
    assert client.get(root, headers=limited).status_code == 403
    assert client.post(root, headers=limited, json={"lane": "photos", "paused": True}).status_code == 403
    assert client.post(task, headers=limited, json={"background": True}).status_code == 403
    assert client.get(task+"/task", headers=limited).status_code == 403
    assert client.post(task+"/task", headers=limited, json={"action": "pause"}).status_code == 403
    assert client.post(task+"/task", json={"action": "delete"}).status_code == 400
    assert client.post(root, json={"lane": "vision", "paused": "true"}).status_code == 400
    assert client.post(root, json={"lane": "unknown", "paused": False}).status_code == 400
    assert client.post("/api/user/actors/999999/live-portrait", json={"background": True}).status_code == 404
    before = client.get(root).json()
    assert not before["jobs"]
    assert set(before["chapters"]) == {"warm_mode", "offpeak_only"}
    for lane in ("photos", "covers", "portraits", "vision", "creators"):
        for paused in (True, False):
            posted = client.post(root, json={"lane": lane, "paused": paused})
            assert posted.is_success and posted.json()["lanes"][lane]["paused"] is paused
            assert client.get(root).json()["lanes"][lane]["paused"] is paused
            if lane == "vision":
                assert ctx.vision.get_vision_engine_settings()["idle_warmup"] is not paused
    assert not ctx.vision.warmup_status()["running"]


def test_priority_manual_replaces_idle_wait_even_when_automatic_paused(api, tmp_path):
    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    q = ctx.discovery.warmup
    q.resume(allow_automatic=True)
    q.interval = .01
    started = threading.Event()
    q.generate = lambda *args, **kw: started.set() or {"reason": "no_files"}
    q.is_playing = lambda: True
    q.enqueue(aid, automatic=True)
    for _ in range(100):
        if "让路" in q.get(aid)["message"]:
            break
        time.sleep(.01)
    assert "让路" in q.get(aid)["message"]
    q.set_paused("portraits", True)
    q.is_playing = lambda: False
    assert not started.is_set()
    assert not q.enqueue(aid)["auto"]
    assert started.wait(1)
    error = wait_job(q, aid, ["error"])
    assert "本地作品" in error["message"]
    assert q.paused("portraits")

def test_automatic_selection_reaches_eligible_work_beyond_the_old_top24(api, tmp_path):
    _, ctx = api
    iid, aid = seed(ctx, tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET gender='female' WHERE id=?", (aid,))
    from server.providers.base import upsert_catalog_source
    actors = []
    for i in range(27):
        mid = _catalog(ctx, f"SHOW-{111+i}")
        path = tmp_path / f"test-{i}.mp4"
        path.write_bytes(b"video")
        with ctx.db.catalog_db() as conn:
            aid = conn.execute("INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,'female','2026')",
                               (f"Actor {i}",)).lastrowid
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (mid, aid))
            upsert_catalog_source(conn, item_id=mid, library_key="local", provider="local", file_path=str(path))
        actors.append(aid)
        if i < 24:
            ctx.discovery._save_live_rotation_entry(aid, i, made=False)
    q = ctx.discovery.warmup
    q.resume(allow_automatic=True)
    q.generate = lambda *a, **kw: {"reason": "ffmpeg_missing"}
    q.interval = .01
    ctx.discovery.protect_portrait(actors[-1])
    ctx.discovery._prewarm_live_portraits()
    assert {row["actor_id"] for row in q.overview()["jobs"]} == set(actors[24:26])
    assert all(row["auto"] for row in q.overview()["jobs"])


def test_prefer_solo_and_skip_shared_title_without_a_reference(api, tmp_path):
    _, ctx = api
    iid, aid = seed(ctx, tmp_path)
    from server.providers.base import upsert_catalog_source
    path = tmp_path / "solo.mp4"
    path.write_bytes(b"video")
    with ctx.db.catalog_db() as conn:
        upsert_catalog_source(conn, item_id=iid, library_key="local", provider="local", file_path=str(path))
    assert live.local_actor_films(ctx.db, aid, solo_only=True)[0][0] == iid
    assert not live.local_actor_films(ctx.db, aid, exclude={iid})
    with ctx.db.catalog_db() as conn:
        other = conn.execute("INSERT INTO actors(canonical_name,updated_at) VALUES('Test2','2026')").lastrowid
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, other))
    assert not live.local_actor_films(ctx.db, aid, solo_only=True)
    assert live.local_actor_films(ctx.db, aid)[0][0] == iid
    res = live.generate_actor_live_portrait(ctx.db, ctx.settings.assets_dir, aid, exclude=set(), sampled=lambda *a: None)
    assert res["reason"] == "no_reference"


def test_only_own_interrupted_encode_artifacts_are_permanently_removed(tmp_path):
    import os

    for folder in ("live_portraits", "live_highlights", "live_covers", "other"):
        loc = tmp_path / folder
        loc.mkdir()
        for file in (".encode-u_4567tt.webp", ".encode-fresh123.webp", ".encode-work.webp", "actor_1_v1.webp"):
            p = loc / file
            p.write_bytes(b"picture")
            if "fresh" not in file:
                os.utime(p, (10, 10))
    assert live.cleanup_interrupted_encodes(tmp_path) == 3
    assert not live.cleanup_interrupted_encodes(tmp_path)
    assert len(list(tmp_path.rglob("*.webp"))) == 13
    assert (tmp_path / "other/.encode-u_4567tt.webp").is_file()

def test_encoder_respects_choice_changed_during_render_and_cleans_output(api, tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    _, ctx = api
    iid, aid = seed(ctx, tmp_path)
    base = ctx.settings.assets_dir
    old = clip(ctx, aid)
    replacement = clip(ctx, 97).read_bytes()
    action = "change"
    stop = threading.Event()

    def ffmpeg(args, **kw):
        if kw["mode"] == "snap":
            return SimpleNamespace(stdout=b"frame")
        temp = Path(args[-1])
        temp.write_bytes(replacement)
        if action == "change":
            old.write_bytes(b"user-selection"*1000)
            import os
            os.utime(old, (1530000037, 1530000037))
        elif action == "pause":
            stop.set()

    monkeypatch.setattr(live, "local_actor_films", lambda *a, **kw: [(iid, old, 222)])
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *a, **kw: {"reject_reason": ""})
    monkeypatch.setattr(live, "run_ffmpeg_guarded", ffmpeg)
    monkeypatch.setattr(live, "_evaluate", lambda *a, **kw: (1., "crop=300:400:0:0"))

    def encode():
        return live.generate_actor_live_portrait(
            ctx.db, base, aid, expected=old.stat().st_mtime_ns, stop=stop, exclude=set(), sampled=lambda *a: None
        )

    assert encode()["reason"] == "changed"
    assert old.read_bytes() == b"user-selection"*1000
    action = "pause"
    assert encode()["reason"] == "stopped"
    assert old.read_bytes() == b"user-selection"*1000
    assert not list(old.parent.glob(".encode-*"))
    action = "save"
    stop.clear()
    ctx.discovery.protect_portrait(97)
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", len(replacement))
    assert encode()["reason"] == "storage"
    assert old.read_bytes() == b"user-selection"*1000
    assert not list(old.parent.glob(".encode-*"))
    monkeypatch.setattr(live, "LIVE_PORTRAIT_MAX_BYTES", 2 * len(replacement))
    extra = clip(ctx, 99)
    ctx.discovery._save_live_rotation_entry(99, seed=0, made=True)
    assert encode()["ok"] and old.read_bytes() == replacement
    assert not extra.exists() and live.get_live_portrait_path(base, 97).read_bytes() == replacement
    assert not list(old.parent.glob(".encode-*"))


def test_pause_vision_only_affects_automatic_and_manual_works_while_off(api):
    _, ctx = api
    v = ctx.vision
    v._vision_bf_stop = threading.Event()
    v._vision_bf_running = True
    v._vision_bf_state = {"automatic": False, "running": True}
    v.set_vision_engine_settings(idle_warmup=False)
    assert not v._vision_bf_stop.is_set()
    v._vision_bf_state["automatic"] = True
    v.set_vision_engine_settings(idle_warmup=False)
    assert v._vision_bf_stop.is_set()
    v._vision_bf_running = False
    assert v.start_vision_backfill(automatic=True).get("paused")
    assert not v.start_vision_backfill().get("paused")


def test_automatic_preheat_does_not_crowd_out_a_manual_actor(api):
    _, ctx = api
    q = ctx.discovery.warmup
    q.interval = .01
    started, allow = threading.Event(), threading.Event()
    checked = []

    def sample(actor, **kw):
        checked.append(actor)
        if len(checked) == 1:
            started.set()
            allow.wait(3)
        return {"reason": "no_files"}

    q.generate = sample
    q.resume(allow_automatic=True)
    q.enqueue(1, automatic=True)
    try:
        assert started.wait(2)
        q.enqueue(2, automatic=True)
        q.enqueue(3)
    finally:
        allow.set()
    wait_job(q, 2, ["error"])
    assert checked == [1, 3, 1, 2]


def test_manual_live_portrait_preempts_running_auto_and_preserves_checkpoint(api, monkeypatch):
    _, ctx = api
    service = ctx.discovery
    q = service.warmup
    q.interval = 2
    started = threading.Event()
    window = {"ids": [42], "offset": 2, "turns": 0, "encoded": 0}
    monkeypatch.setattr("server.media.live_portrait.requester_allowed", lambda *a: True)
    monkeypatch.setattr(service, "_actor_row", lambda aid: {})
    monkeypatch.setattr("server.domains.discovery.get_live_portrait_path", lambda assets, aid: aid == 2)
    monkeypatch.setattr("server.domains.discovery.local_actor_films", lambda *a: [1])
    monkeypatch.setattr(service, "_get_actor_ref_features", lambda *a: None)
    monkeypatch.setattr(service, "_live_portrait", lambda *a: ("/portrait", "local_video"))

    def sample(*args, **kwargs):
        kwargs["checkpoint"](window)
        started.set()
        assert kwargs["stop"].wait(4)
        return {"reason": "stopped"}

    monkeypatch.setattr("server.domains.discovery.generate_actor_live_portrait", sample)
    q.generate = service.generate_live_portrait
    q.resume(allow_automatic=True)
    q.enqueue(1, automatic=True)
    try:
        assert started.wait(3)
        assert service.generate_live_portrait(2, automatic=True)["busy"]
        assert not q._cancel.is_set()
        result = service.generate_live_portrait(2)
        assert result["ok"] and result["cached"]
        wait_job(q, 1, ["pending"])
        with q._gate:
            assert q._jobs[1]["window"] == window
            assert q._jobs[1]["auto"]
    finally:
        q.close()


@pytest.mark.parametrize("promote", [False, True])
def test_manual_enqueue_cancels_other_active_auto(api, monkeypatch, promote):
    _, ctx = api
    q = ctx.discovery.warmup
    monkeypatch.setattr(q, "start", lambda: None)
    q.resume(allow_automatic=True)
    q.enqueue(1, automatic=True)
    if promote:
        q.enqueue(2, automatic=True)
    q._active = 1
    assert not q._cancel.is_set()
    assert not q.enqueue(2)["auto"]
    assert q._cancel.is_set()


def test_pausing_photos_blocks_detail_autofill_but_not_explicit_refresh(api, monkeypatch):
    _, ctx = api
    service = ctx.discovery
    calls = []
    gate = service._gallery_autofill_sem
    monkeypatch.setattr(service, "gallery_fetch", lambda aid, **kw: calls.append(aid))

    service.warmup.set_paused("photos", True)
    assert not service._kick_gallery_autofill(472, 1)
    assert 472 not in service._gallery_autofill_at
    service.gallery_fetch(472, limit=36, user_id=1)
    assert calls == [472]

    service.warmup.set_paused("photos", False)
    assert gate.acquire(timeout=1) and gate.acquire(timeout=1)
    try:
        assert service._kick_gallery_autofill(473, 1)
        service.warmup.set_paused("photos", True)
    finally:
        gate.release()
        gate.release()
    deadline = time.monotonic() + 2
    while service._gallery_autofill_inflight and time.monotonic() < deadline:
        time.sleep(.01)
    assert not service._gallery_autofill_inflight and calls == [472]
    assert 473 not in service._gallery_autofill_at
    service.warmup.set_paused("photos", False)
    assert service._kick_gallery_autofill(473, 1)
    deadline = time.monotonic() + 2
    while service._gallery_autofill_inflight and time.monotonic() < deadline:
        time.sleep(.01)
    assert not service._gallery_autofill_inflight and calls == [472, 473]
