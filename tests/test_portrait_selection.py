"""Only synthetic measurements/patterns, no real people or user videos."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from server.domains import actor_warmup as warm
from server.media import live_portrait as live
from test_subscription_inventory import api


def _box(x=70, y=125, w=230, h=282):
    return np.array([x, y, w, h, x+w*.29, y+h*.31, x+w*.68, y+h*.32,
                     x+w*.51, y+h*.57, x+w*.35, y+h*.74, x+w*.62, y+h*.74, .95])


def _info(image, *faces):
    largest = max(faces, key=lambda f: f[2]*f[3])
    return dict(ok=len(faces) <= 2, reject_reason="too_many_faces" if len(faces) > 2 else "",
                max_face_score=.95, best_face=largest, face_count=len(faces), all_faces=list(faces),
                max_face_ratio=float(largest[2]*largest[3]) / np.prod(image.shape[:2]), best_bgr=image)


def _contrast():
    return np.random.default_rng(52).integers(0, 256, (800, 1400, 3), dtype=np.uint8)


def _select(tmp_path, info, refs=(1,)):
    return live._evaluate(b"", refs, tmp_path, info=info)


def test_focus_is_measured_in_visible_face_at_output_size(tmp_path, monkeypatch):
    import cv2

    monkeypatch.setattr(live, "verify_actor_identity", lambda *a, **k: (True, .4))
    # A well focused but oversampled patch on a smooth background.
    frame = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    x, y, w, h = 500, 250, 400, 480
    pattern = cv2.resize(_contrast()[:75, :60], (w, h), interpolation=cv2.INTER_LINEAR)
    frame[y:y+h, x:x+w] = pattern
    old = cv2.Laplacian(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
    assert old < 30
    target = _box(x, y, w, h)
    assert _select(tmp_path, _info(frame, target))
    # A sharp background may not compensate for an unreadable face.
    frame[:] = 120
    frame[:200, :1000] = _contrast()[:200, :1000]
    observed = _info(frame, target)
    assert _select(tmp_path, observed) is None and observed["skip"] == "unclear"
    frame[y:y+h, x:x+w] = pattern
    monkeypatch.setattr(live, "verify_actor_identity", lambda *a, **k: (False, .1))
    observed = _info(frame, target)
    assert _select(tmp_path, observed) is None and observed["skip"] == "identity"


def test_two_or_more_faces_only_when_certain_and_no_one_else_in_crop(monkeypatch, tmp_path):
    target, larger, far = _box(), _box(905, 120, 320, 404), _box(660, 130, 140, 198)
    frame = _contrast()
    scores = {id(target): .43, id(larger): .12, id(far): -.08}

    def match(refs, image, faces, base, min_cos):
        assert len(faces) == 1 and refs and min_cos == .30
        score = scores[id(faces[0])]
        return score >= min_cos, score

    monkeypatch.setattr(live, "verify_actor_identity", match)
    info = _info(frame, larger, target, far)
    assert _select(tmp_path, info)[1] == live._crop(target, 1400, 800)
    assert _select(tmp_path, info, []) is None
    scores[id(larger)] = .39
    assert _select(tmp_path, info) is None
    scores[id(larger)] = .01
    scores[id(target)] = .35
    assert _select(tmp_path, info)
    scores[id(target)] = .29
    assert _select(tmp_path, info) is None
    scores[id(target)] = .46
    far[0] = 440
    assert _select(tmp_path, info) is None and info["skip"] == "group"
    monkeypatch.setattr(live, "verify_actor_identity", lambda *a, **k: (True, -1.))
    assert not _select(tmp_path, _info(frame, target, larger))


def test_second_person_entering_clip_is_rejected(tmp_path, monkeypatch):
    from server.media import portrait_verify
    from PIL import Image

    path = tmp_path / "test.webp"
    frames = [Image.new("RGB", (300, 400), (i*40, 35, 100)) for i in range(5)]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100)
    monkeypatch.setattr(live, "verify_actor_identity", lambda *a, **kw: (True, .37))
    for count, ok in (([1, 0, 1], True), ([1, 1, 2], False), ([0, 0, 0], False)):
        monkeypatch.setattr(portrait_verify, "_detect", lambda _: [_box()] * count.pop(0))
        assert live._clip_matches(path, [1], tmp_path) is ok


def test_known_duration_is_cached_only_for_this_file_version(monkeypatch, tmp_path):
    f = tmp_path / "test.mp4"
    f.write_bytes(b"one")
    responses = iter([0, 50, 120])
    monkeypatch.setattr(live, "_local_duration", lambda *a: next(responses))
    assert live._sample_length(f, 0) == 0
    assert live._sample_length(f, 0) == 50
    assert live._sample_length(f, 0) == 50
    f.write_bytes(b"second")
    assert live._sample_length(f, 0) == 120
    assert live._sample_length(f, 123) == 123
    assert live._portrait_length.cache_info().maxsize == 256


def test_slow_queue_resumes_instead_of_marking_every_work_done(api, monkeypatch):
    _, ctx = api
    assets = ctx.settings.assets_dir
    clock = [0.]
    monkeypatch.setattr(live, "time", SimpleNamespace(monotonic=lambda: clock[0], time=warm.time.time))
    films = [(i, Path(str(i)), 6000) for i in range(1, 9)]
    monkeypatch.setattr(live, "local_actor_films",
                        lambda *a, exclude, **kw: [t for t in films if t[0] not in exclude])
    seen = []

    def slow(cmd, mode, **kw):
        assert kw["timeout"] <= 4 and mode == "snap"
        clock[0] += 1.72
        seen.append((cmd[cmd.index("-i")+1], float(cmd[cmd.index("-ss")+1])))
        return SimpleNamespace(stdout=b"probe")

    monkeypatch.setattr(live, "run_ffmpeg_guarded", slow)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *a, **kw: dict(ok=False, reject_reason="no_face"))
    current_seed = [0]

    def discover(aid, regenerate, **options):
        result = live.generate_actor_live_portrait(ctx.db, assets, aid, seed_offset=current_seed[0], **options)
        if result.get("reason") == "no_match":
            current_seed[0] += 1
        return result

    def queue():
        q = warm.ActorWarmup(ctx.db, assets, discover)
        q.start = lambda: None
        return q

    q = queue()
    aid = 5
    q.enqueue(aid, automatic=True)
    for i in range(8):
        job = q._jobs[aid]
        job["state"] = "running"
        q._step(aid, job, q._cancel)
        if job["state"] == "running":
            job["state"] = "pending"
        q._save()
        if i == 0:
            assert len(seen) == 9 and q.get(aid)["checked"] == 8
            assert "接着" in q.get(aid)["message"]
            q.close()
            q = queue()
            assert q.get(aid)["frames"] == 9
    assert len(seen) == len(set(seen)) == 48 and current_seed[0] == 2
    public = q.get(aid)
    assert public["state"] == "miss" and public["frames"] == 48
    assert "48 个画面，都没检测到人脸" in public["message"]
    assert not {"window", "skips", "ids", "visited"} & public.keys()
    with ctx.db.user_db() as conn:
        saved = json.loads(conn.execute("SELECT value_json FROM app_settings WHERE key=?", (warm._KEY,)).fetchone()[0])
    assert len(saved["jobs"]) == 1 and "window" not in saved["jobs"][0]
    q.close()


@pytest.mark.parametrize("raw", [None, True, {}, {"ids": [], "offset": 1, "turns": 2},
                                 {"ids": [1], "offset": -1, "turns": 2},
                                 {"ids": [1], "offset": 2, "turns": 3},
                                 {"ids": ["bad"], "offset": 2, "turns": 1}])
def test_invalid_history_never_drives_a_seek(raw):
    assert warm._window(raw) is None
    old = dict(visited=[1], frames=2, state="miss", skips={"absent": "error", "bad": 2})
    assert "原头像" in warm.message(old) and "bad" not in warm.message(old)


def test_equal_cast_preserves_rotation_and_mixed_credits_prefer_solo():
    from collections import Counter

    ids = list(range(8))
    mixed = live._portrait_order(ids, dict(enumerate([1, 3, 6, 9, 11, 12, 14, 20])))
    assert len(mixed) == len(set(mixed)) == 24
    assert mixed[:8] == [(0, i) for i in ids]
    distribution = Counter(i for n, i in mixed)
    assert distribution[0] == 12 and min(distribution.values()) == 1
    assert all(n < 12 for n, i in mixed)
    assert live._portrait_order(ids, {}) == [divmod(i, 8) for i in range(24)]
    assert len(live._portrait_order([1], {1: 1})) == 12


def test_bad_clip_continues_from_next_slot_and_keeps_one_encode_budget(monkeypatch, tmp_path):
    clock = [0.]
    monkeypatch.setattr(live, "time", SimpleNamespace(monotonic=lambda: clock[0], time=warm.time.time))
    monkeypatch.setattr(live, "local_actor_films", lambda *a, **kw: [(i, Path(str(i)), 6000) for i in range(8)])
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *a, **kw: dict(reject_reason=""))
    moments, renders = [], []

    def encode(cmd, mode, **kw):
        if mode == "snap":
            moments.append((cmd[cmd.index("-i")+1], cmd[cmd.index("-ss")+1]))
            clock[0] += 3.49
            return SimpleNamespace(stdout=b"image")
        renders.append(cmd[cmd.index("-i")+1])
        Path(cmd[-1]).write_bytes(b"x" * 5500)

    monkeypatch.setattr(live, "run_ffmpeg_guarded", encode)
    monkeypatch.setattr(live, "_playable_portrait", lambda p: True)
    monkeypatch.setattr(live, "_clip_matches", lambda *args: False)
    monkeypatch.setattr(live, "_evaluate", lambda *a, **kw: (1., "crop=x") if len(moments) % 4 == 0 else None)
    window = None
    for i in range(3):
        result = live.generate_actor_live_portrait(None, tmp_path, 41, ref_features=[1], exclude=set(),
                                                   sampled=lambda *a: None, sample_window=window)
        if i < 2:
            assert result["reason"] == "more_samples"
            window = result["window"]
            assert window["encoded"] == i+1
    assert result["reason"] == "no_motion" and len(renders) == 3
    assert len(moments) == len(set(moments)) == 12
    assert not list(live.live_portrait_dir(tmp_path).iterdir())


def test_one_mismatch_does_not_hide_a_cut_to_a_different_person(tmp_path, monkeypatch):
    from server.media import portrait_verify
    from PIL import Image

    frames = [Image.new("RGB", (300, 400), (n*35, 106, 12)) for n in range(6)]
    path = tmp_path / "quality.webp"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100)
    monkeypatch.setattr(portrait_verify, "_detect", lambda _: [_box()])
    for scores, expected in (([.35, .24, .39], True), ([.36, .41, .05], False), ([.34, .14, .18], False)):
        def check(*a, **kw):
            v = scores.pop(0)
            return v >= .28, v
        monkeypatch.setattr(live, "verify_actor_identity", check)
        assert live._clip_matches(path, [1], tmp_path) is expected


def test_retry_does_not_replace_a_miss_when_the_queue_is_full(api, tmp_path):
    from test_actor_warmup import wait_job
    from test_scene_art import seed

    client, ctx = api
    _, actor = seed(ctx, tmp_path)
    q = ctx.discovery.warmup
    q.interval = .01

    def sample(_actor, *, exclude, sampled, **_):
        if exclude:
            return {"reason": "exhausted"}
        sampled(1, True)
        return {"reason": "no_match"}

    q.generate = sample
    q.enqueue(actor)
    missed = wait_job(q, actor, {"miss"})
    q.is_playing = lambda: True
    for i in range(warm.MAX_JOBS):
        result = q.enqueue(i+1000)
        assert result["state"] in ("pending", "running")
        q.control(i+1000, 'pause')
    url = f"/api/user/actors/{actor}/live-portrait"
    retry = {"background": True, "regenerate": False}
    r = client.post(url, json=retry)
    assert r.status_code == 200 and r.json()["state"] == "full" and not r.json()["ok"]
    assert "队列已满" in r.json()["message"]
    assert client.get(url+"/task").json() == {"ok": True, **missed}
    assert client.post(url, headers={"Authorization": "Bearer invalid"}, json=retry).status_code == 401


def test_mid_probe_pause_does_not_discard_the_remaining_moments(api, monkeypatch):
    _, ctx = api
    assets = ctx.settings.assets_dir
    batch = [(41, Path("one"), 120), (42, Path("two"), 180)]
    seen = []
    aid = 41

    def sample(actor_id, regenerate, **options):
        return live.generate_actor_live_portrait(ctx.db, assets, actor_id, **options)

    def queue():
        q = warm.ActorWarmup(ctx.db, assets, sample)
        q.start = lambda: None
        return q

    def frame(command, **kwargs):
        seen.append((command[command.index("-i")+1], command[command.index("-ss")+1]))
        if len(seen) == 2:
            q.control(aid, "pause")
        return SimpleNamespace(stdout=b"sample")

    monkeypatch.setattr(live, "local_actor_films",
                        lambda *a, exclude, **kw: [work for work in batch if work[0] not in exclude])
    monkeypatch.setattr(live, "run_ffmpeg_guarded", frame)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *a, **kw: dict(ok=False, reject_reason="no_face"))
    q = queue()
    q.enqueue(aid)
    q._active = aid
    q._jobs[aid]["state"] = "running"
    q._step(aid, q._jobs[aid], q._cancel)
    assert q.get(aid)["state"] == "paused" and q.get(aid)["frames"] == 1
    q.close()

    q = queue()
    assert q._jobs[aid]["window"]["offset"] == 1
    q.control(aid, "resume")
    q._jobs[aid]["state"] = "running"
    q._step(aid, q._jobs[aid], q._cancel)
    assert seen[1] == seen[2] and len(set(seen)) == 24
    assert q.get(aid)["frames"] == 24 and q.get(aid)["checked"] == 2
    q.close()
