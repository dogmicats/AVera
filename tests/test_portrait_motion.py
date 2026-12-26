"""Synthetic tests for progressive portrait search, tracking and clip review.

Only generated arrays and Pillow WebP images are used; no real people or user videos.
"""
from __future__ import annotations

from collections import Counter
from contextlib import nullcontext
import json
import math
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

np = pytest.importorskip("numpy")

from server.domains.actor_warmup import ActorWarmup
from server.media import cover_focus, live_portrait as live, portrait_evidence
from server.media import portrait_motion, portrait_storage, portrait_verify
from server.media.portrait_motion import Pose


class _FakeSource:
    file_id = 1
    item_id = 1
    library = "local"
    path = Path("synthetic.mp4")
    revision = "synthetic-rev-1"

    def verify(self, db, actor_id):
        return None

    def token(self, model, ms, kind):
        return portrait_evidence.digest(["fake-source", self.revision, model, ms, kind])


def _fake_films(duration=120, iid=1):
    films = live._LocalFilms()
    films.append((iid, Path(f"synthetic-{iid}.mp4"), duration))
    films.sources[iid] = _FakeSource()
    return films


def _patch_source_store(monkeypatch):
    class FakeStore:
        def __init__(self, *args, **kwargs):
            self.path = None
            self.counter = Counter()
            self.roots = ()
            self.model = "synthetic-model"

    monkeypatch.setattr(portrait_evidence, "Store", FakeStore)


def _pose(*, center=330.0, eyes=140.0, detail=100.0, score=.9, others=(),
          size=(640, 360), height=120.0, width=100.0):
    face = (center - width / 2, eyes - height / 2, width, height)
    return Pose(tuple(size), face, float(eyes), tuple(others), float(score), float(detail))


# ---------------------------------------------------------------------------
# Nearby refinement
# ---------------------------------------------------------------------------

def test_lead_flags_blurry_and_near_threshold_anchors():
    blurry = {"face_count": 1, "max_face_score": .9, "max_face_ratio": .022,
              "skip": "unclear"}
    identity = {"face_count": 1, "max_face_score": .9, "skip": "identity",
                "similarity": .20}
    too_low = {"face_count": 1, "max_face_score": .9, "skip": "identity",
               "similarity": .19}
    matched = {"face_count": 1, "max_face_score": .9, "skip": "identity",
               "similarity": .28}
    assert live._lead(blurry)
    assert live._lead(identity)
    assert not live._lead(too_low)
    assert not live._lead(matched)
    assert not live._lead({**blurry, "max_face_ratio": .021})


@pytest.mark.parametrize("kind", ["unclear", "identity"])
def test_nearby_refinement_is_bounded_and_shares_observations(monkeypatch, tmp_path, kind):
    assets = tmp_path.resolve()
    films = _fake_films(duration=120)
    monkeypatch.setattr(live, "local_actor_films", lambda *a, **k: films)
    monkeypatch.setattr(live.portrait_hints, "priorities",
                        lambda store, assets, source, duration, points, **kw: points)
    monkeypatch.setattr(portrait_evidence.cloud_guard, "get_cloud_mount_scope",
                        lambda _db: (set(), []))
    monkeypatch.setattr(portrait_evidence, "DISK_RESERVE", 0)
    monkeypatch.setattr(portrait_evidence, "summarize",
                        lambda info, assets, rectangle, detail: {
                            "format": portrait_evidence.VERSION, "info": info})
    monkeypatch.setattr(portrait_evidence, "restore", lambda record: record["info"])

    snaps = []

    def snap(cmd, **kwargs):
        ts = float(cmd[cmd.index("-ss") + 1])
        snaps.append(ts)
        return SimpleNamespace(stdout=json.dumps({"ts": ts}).encode())

    monkeypatch.setattr(live, "run_ffmpeg_guarded", snap)

    def inspect(blob, *, video_frame=False):
        json.loads(blob.decode())
        info = {"ok": False, "reject_reason": "", "face_count": 1,
                "max_face_score": .9, "max_face_ratio": .08,
                "best_face": [100., 100., 100., 120.], "all_faces": [[100., 100., 100., 120.]],
                "best_bgr": None, "shape": [640, 360], "skip": kind}
        if kind == "identity":
            info["similarity"] = .24
        return info

    monkeypatch.setattr(live, "inspect_portrait_bytes", inspect)
    monkeypatch.setattr(live, "_evaluate",
                        lambda jpg, refs, assets, *, info=None, solo_credit=False: None)

    analysis = Counter()
    result = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"], analysis=analysis)
    assert not result["ok"] and result["reason"] == "no_match"
    assert analysis["nearby"] == 6
    assert len(snaps) == 18  # 12 anchors + the bounded six nearby reads
    assert len(set(snaps)) == 18

    # A second run reuses the same Store observations instead of probing again.
    analysis2 = Counter()
    snaps.clear()
    result2 = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"], analysis=analysis2)
    assert not result2["ok"] and result2["reason"] == "no_match"
    assert analysis2["nearby"] == 6
    assert analysis2["frame_reused"] == 18
    assert snaps == []


# ---------------------------------------------------------------------------
# Warmup queue: single-film progressive rounds
# ---------------------------------------------------------------------------

def test_single_film_warmup_advances_finite_rounds_then_misses(tmp_path):
    aid = 5
    warm = object.__new__(ActorWarmup)
    warm.assets = tmp_path
    warm._gate = threading.Condition()
    warm.is_playing = lambda: False
    warm.interval = 0
    warm._closed = False
    warm._disabled = False
    warm._cancel = threading.Event()
    warm._save = lambda: None
    job = dict(actor_id=aid, state="running", auto=False, updated=0., ready_at=0.,
               regenerate=False, before=0, frames=0, visited=[], tried=[], round=0,
               busy=False, errors=0)
    warm._jobs = {aid: job}
    rounds = []

    def generate(actor_id, **kwargs):
        rounds.append(job["round"])
        kwargs["sampled"](1, True)
        return {"ok": False, "reason": "exhausted"}

    warm.generate = generate
    for _ in range(10):
        if job["state"] == "miss":
            break
        warm._step(aid, job, warm._cancel)
    assert job["state"] == "miss"
    assert rounds == [0, 1, 2]


# ---------------------------------------------------------------------------
# Motion composition and choice
# ---------------------------------------------------------------------------

def test_compose_holds_steady_camera_on_small_jitter():
    centers = [330, 331, 329, 330.5, 329.5, 330, 331, 329]
    poses = [_pose(center=c, eyes=140 + (.5 if i % 2 else -.5))
             for i, c in enumerate(centers)]
    assert portrait_motion._compose(poses) == "crop=264:352:198:8"


def test_compose_pans_smoothly_via_cover_focus(monkeypatch):
    calls = []
    original = cover_focus._pan

    def pan(values, interval):
        calls.append(list(values))
        return original(values, interval)

    monkeypatch.setattr(cover_focus, "_pan", pan)
    poses = [_pose(center=300 + i * 10) for i in range(8)]
    crop = portrait_motion._compose(poses)
    assert crop is not None
    assert crop.startswith("crop=264:352:")
    assert "264*(" in crop
    assert calls and calls[-1] == pytest.approx([v / 264 for v in [170, 178, 188, 198, 208, 218, 228, 236]])


def test_compose_rejects_shot_cuts():
    poses = [_pose(center=300)] * 4 + [_pose(center=500)] * 4
    assert portrait_motion._compose(poses) is None


def test_compose_rejects_third_person_in_crop():
    poses = [_pose() for _ in range(8)]
    poses[3] = _pose(others=((280., 100., 100., 100.),))
    assert portrait_motion._compose(poses) is None


def test_compose_rejects_loop_discontinuity():
    centers = [250 + i * (310 / 7) for i in range(8)]
    assert portrait_motion._compose([_pose(center=c) for c in centers]) is None


def test_choose_rejects_blurry_first_frames():
    anchor = 10.0

    def observe(at):
        i = round((at - anchor) / portrait_motion.INTERVAL)
        return _pose(detail=10. if i in (-1, 0, 1) else 100.)

    assert portrait_motion.choose(anchor, 60, observe, remaining=lambda: 100) is None


def test_choose_bounds_unique_observation_timestamps():
    anchor = 10.0
    seen = []

    def observe(at):
        seen.append(at)
        i = round((at - anchor) / portrait_motion.INTERVAL)
        return _pose(center=330 + (i % 2) * .5)

    result = portrait_motion.choose(anchor, 60, observe, remaining=lambda: 100)
    assert result is not None
    assert len(seen) == len(set(seen)) == 10


# ---------------------------------------------------------------------------
# Clip review gate
# ---------------------------------------------------------------------------

def _texture_base():
    yy, xx = np.mgrid[0:400, 0:300].astype(np.float32)
    base = np.stack([
        128 + 55 * np.sin(xx / 9.0 + yy / 13.0),
        128 + 45 * np.sin((xx + 2 * yy) / 7.0),
        128 + 40 * np.cos(xx / 11.0 - yy / 8.0),
    ], axis=-1)
    return np.clip(base, 0, 255).astype(np.uint8)


def _shifted_frames(shifts, n=29):
    import cv2

    base = _texture_base()
    out = []
    for i in range(n):
        shift = shifts(i)
        dx, dy = shift if isinstance(shift, tuple) else (shift, 0.0)
        matrix = np.float32([[1, 0, dx], [0, 1, dy]])
        moved = cv2.warpAffine(base, matrix, (300, 400), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_REFLECT)
        out.append(Image.fromarray(moved))
    return out


def _save_clip(path, frames, duration=83, loop=0):
    frames[0].save(path, "WEBP", save_all=True, append_images=frames[1:],
                   duration=duration, loop=loop, quality=80, method=0)
    return path


def _natural_frames(n=29):
    return _shifted_frames(
        lambda i: (10.0 * math.sin(2 * math.pi * i / n),
                   4.0 * math.cos(2 * math.pi * i / n)), n)


def _review_face(score=.95, dx=0.0):
    x, y, w, h = 100.0 + dx, 80.0, 90.0, 120.0
    return np.array([
        x, y, w, h,
        x + w * .32, y + h * .28, x + w * .68, y + h * .28,
        x + w * .5, y + h * .45, x + w * .35, y + h * .66, x + w * .65, y + h * .66,
        score,
    ], dtype=np.float32)


def _run_review(path, assets, monkeypatch, *, detect=None, match=None):
    monkeypatch.setattr(portrait_verify, "_detect",
                        detect or (lambda _frame: [_review_face()]))
    match = match or (lambda refs, frame, found, assets_dir, min_cos=.28: (True, .8))
    return portrait_motion.review(
        path, ["ref"], assets, match=match, cancelled=lambda: False,
        measure=lambda frame, rect, face: 120.0)


def test_review_accepts_valid_synthetic_loop(monkeypatch, tmp_path):
    path = _save_clip(tmp_path / "valid.webp", _natural_frames())
    assert _run_review(path, tmp_path, monkeypatch) is True


def test_review_rejects_frozen_frames(monkeypatch, tmp_path):
    still = _shifted_frames(lambda i: 0.0)
    path = _save_clip(tmp_path / "frozen.webp", [still[0]] * 29)
    assert _run_review(path, tmp_path, monkeypatch) is False


def test_review_rejects_abrupt_flash_cut(monkeypatch, tmp_path):
    frames = _natural_frames()
    import cv2

    flipped = 255 - cv2.cvtColor(np.asarray(frames[10].convert("RGB")), cv2.COLOR_RGB2BGR)
    frames[10] = Image.fromarray(cv2.cvtColor(flipped, cv2.COLOR_BGR2RGB))
    path = _save_clip(tmp_path / "cut.webp", frames)
    assert _run_review(path, tmp_path, monkeypatch) is False


def test_review_rejects_bad_loop_wrap(monkeypatch, tmp_path):
    frames = _shifted_frames(lambda i: float(i))
    path = _save_clip(tmp_path / "wrap.webp", frames)
    assert _run_review(path, tmp_path, monkeypatch) is False


def test_review_rejects_second_face_mid_clip(monkeypatch, tmp_path):
    path = _save_clip(tmp_path / "second.webp", _natural_frames())
    calls = {"n": 0}

    def detect(_frame):
        calls["n"] += 1
        if calls["n"] >= 15:
            return [_review_face(), _review_face(dx=90.0)]
        return [_review_face()]

    assert _run_review(path, tmp_path, monkeypatch, detect=detect) is False


def test_review_rejects_identity_swap_mid_clip(monkeypatch, tmp_path):
    path = _save_clip(tmp_path / "swap.webp", _natural_frames())
    calls = {"n": 0}

    def match(refs, frame, found, assets_dir, min_cos=.28):
        calls["n"] += 1
        return (True, .8) if calls["n"] < 15 else (False, .1)

    assert _run_review(path, tmp_path, monkeypatch, match=match) is False


def test_review_rejects_wrong_frame_count(monkeypatch, tmp_path):
    frames = _natural_frames(20)
    path = _save_clip(tmp_path / "short.webp", frames)
    assert _run_review(path, tmp_path, monkeypatch) is False


def test_review_rejects_missing_references(monkeypatch, tmp_path):
    path = _save_clip(tmp_path / "refs.webp", _natural_frames())
    monkeypatch.setattr(portrait_verify, "_detect", lambda _frame: [_review_face()])
    assert portrait_motion.review(
        path, [], tmp_path, match=lambda *a, **k: (True, .8),
        cancelled=lambda: False, measure=lambda *a: 120.0) is False


# ---------------------------------------------------------------------------
# End-to-end generation with verified sources
# ---------------------------------------------------------------------------

def _patch_generate_env(monkeypatch, tmp_path, moment, *, duration=120):
    assets = tmp_path.resolve()
    _patch_source_store(monkeypatch)
    films = _fake_films(duration=duration)
    monkeypatch.setattr(live, "local_actor_films", lambda *a, **k: films)
    monkeypatch.setattr(live.portrait_hints, "priorities",
                        lambda store, assets, source, duration, points, **kw: points)
    monkeypatch.setattr(live, "_moment", moment)

    def evaluate(jpg, refs, assets_dir, *, info=None, solo_credit=False):
        if not info or info.get("fail"):
            return None
        return .9, "crop=300:400:0:0"

    monkeypatch.setattr(live, "_evaluate", evaluate)
    monkeypatch.setattr(live, "_playable_portrait", lambda path: True)
    monkeypatch.setattr(portrait_storage, "encoding", lambda folder: nullcontext())
    events = []
    published = []

    def publish(db, tmp, dest, **kwargs):
        events.append("publish")
        published.append((Path(tmp), Path(dest), kwargs))
        Path(dest).write_bytes(Path(tmp).read_bytes())

    monkeypatch.setattr(portrait_storage, "publish", publish)
    encode_cmds = []

    def ffmpeg(cmd, **kwargs):
        mode = kwargs.get("mode")
        if mode == "heavy":
            encode_cmds.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"x" * 5000)
            return SimpleNamespace(stdout=b"", stderr=b"")
        raise AssertionError(f"unexpected ffmpeg mode: {mode}")

    monkeypatch.setattr(live, "run_ffmpeg_guarded", ffmpeg)
    return assets, events, published, encode_cmds


def _source_pose(i, detail=100.0):
    return _pose(center=330.0 + i * 6.0, detail=detail)


def test_generate_selects_neighboring_start_and_smooth_crop(monkeypatch, tmp_path):
    anchor = live._timestamps(120, 0)[0]

    def moment(store, source, ts, assets, cancelled, verify, deadline):
        i = round((ts - anchor) / portrait_motion.INTERVAL)
        if -2 <= i <= 9:
            detail = 1. if i == 0 else 100.
            pose = _source_pose(i, detail)
        else:
            pose = _source_pose(0, 0.)
        return b"", {"ok": True, "reject_reason": "", "face_count": 1,
                     "max_face_score": .95, "pose": pose}

    assets, events, published, encode_cmds = _patch_generate_env(monkeypatch, tmp_path, moment)
    reviewed = []

    def review(path, refs, assets_dir, *, match, cancelled, measure):
        events.append("review")
        reviewed.append((Path(path), list(refs), Path(assets_dir)))
        return True

    monkeypatch.setattr(portrait_motion, "review", review)
    result = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"], reference_revision="rr")
    assert result["ok"], result
    assert result["timestamp_sec"] == pytest.approx(round(anchor + portrait_motion.INTERVAL, 3))
    assert len(encode_cmds) == 1
    cmd = encode_cmds[0]
    assert "264*(" in cmd[cmd.index("-vf") + 1]
    assert reviewed and published
    assert events == ["review", "publish"]


def test_generate_rejects_unstable_motion_plan_without_encoding(monkeypatch, tmp_path):
    def moment(store, source, ts, assets, cancelled, verify, deadline):
        return b"", {"ok": True, "reject_reason": "", "face_count": 1,
                     "max_face_score": .95, "pose": _source_pose(0, 10.)}

    assets, events, published, encode_cmds = _patch_generate_env(monkeypatch, tmp_path, moment)
    result = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"])
    assert not result["ok"] and result["reason"] == "no_motion"
    assert encode_cmds == [] and published == [] and events == []


def test_generate_propagates_motion_unavailable_as_detector_unavailable(monkeypatch, tmp_path):
    anchor = live._timestamps(120, 0)[0]
    probe_points = {round(t * 1000) for t in live._timestamps(120, 0)}

    def moment(store, source, ts, assets, cancelled, verify, deadline):
        if round(ts * 1000) in probe_points:
            info = {"ok": True, "reject_reason": "", "face_count": 1,
                    "max_face_score": .95, "pose": _source_pose(0)}
        else:
            info = {"reject_reason": "detector_unavailable"}
        return b"", info

    assets, events, published, encode_cmds = _patch_generate_env(monkeypatch, tmp_path, moment)
    result = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"])
    assert not result["ok"] and result["reason"] == "detector_unavailable"
    assert "本地人脸检测组件暂不可用" in result["error"]
    assert encode_cmds == [] and published == [] and events == []


def test_generate_review_gates_publication(monkeypatch, tmp_path):
    anchor = live._timestamps(120, 0)[0]

    def moment(store, source, ts, assets, cancelled, verify, deadline):
        i = round((ts - anchor) / portrait_motion.INTERVAL)
        if -2 <= i <= 9:
            detail = 1. if i == 0 else 100.
            pose = _source_pose(i, detail)
        else:
            pose = _source_pose(0, 0.)
        return b"", {"ok": True, "reject_reason": "", "face_count": 1,
                     "max_face_score": .95, "pose": pose}

    assets, events, published, encode_cmds = _patch_generate_env(monkeypatch, tmp_path, moment)
    seen = []

    def review(path, refs, assets_dir, *, match, cancelled, measure):
        events.append("review")
        seen.append(Path(path))
        return False

    monkeypatch.setattr(portrait_motion, "review", review)
    result = live.generate_actor_live_portrait(
        None, assets, 1, ref_features=["ref"], reference_revision="rr")
    assert not result["ok"] and result["reason"] == "no_motion"
    assert len(seen) == 1
    assert encode_cmds and encode_cmds[0][-1] == str(seen[0])
    assert published == []
    assert "publish" not in events


def test_review_allows_brief_missing_detection_but_rejects_four(monkeypatch, tmp_path):
    path = _save_clip(tmp_path / "blink.webp", _natural_frames())
    calls = {"n": 0}
    def detect(_frame):
        calls["n"] += 1
        return [] if 10 <= calls["n"] <= 12 else [_review_face()]
    assert _run_review(path, tmp_path, monkeypatch, detect=detect)
    calls["n"] = 0
    def too_many(_frame):
        calls["n"] += 1
        return [] if 10 <= calls["n"] <= 13 else [_review_face()]
    assert not _run_review(path, tmp_path, monkeypatch, detect=too_many)
