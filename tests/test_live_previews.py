"""Preview regressions. Only generated test patterns, never user media."""
import io
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

from PIL import Image
import pytest

from server.media import live_portrait as live, portrait_verify as portraits
from test_subscription_inventory import api


def test_letterbox_belongs_to_a_movie_not_a_gallery_upload(monkeypatch):
    import numpy as np
    image = np.random.default_rng(11).integers(0, 256, (360, 640, 3), dtype=np.uint8)
    image[:46] = image[-46:] = 0
    box = np.array([250, 80, 150, 146, 290, 145, 340, 145, 310, 160, 290, 194, 340, 194, .99])
    monkeypatch.setattr(portraits, "_detect", lambda _: [box])
    frame = io.BytesIO()
    Image.fromarray(image).save(frame, "JPEG")
    jpg = frame.getvalue()
    assert portraits.inspect_portrait_bytes(jpg)["reject_reason"] == "ui_screenshot"
    assert portraits.inspect_portrait_bytes(jpg, video_frame=True)["ok"]
    assert live._evaluate(jpg, [], Path(".")) is not None
    monkeypatch.setattr(portraits, "_detect", lambda _: [box, box])
    assert live._evaluate(jpg, [], Path(".")) is None


def test_retry_reaches_later_scenes_in_short_and_full_length_works():
    for duration in (2, 18, 27, 28, 120, 7200):
        probes = live._timestamps(duration, 0)
        assert 0 <= min(probes) <= max(probes) <= max(duration - 3, 0)
        if duration > 3:
            assert max(probes) > duration * .5
            assert probes[0] != live._timestamps(duration, 1)[0]


@pytest.mark.parametrize("result,reason", [
    ("", "no_frames"), ("busy", "busy"), ("model", "detector_unavailable"), ("miss", "no_match")
])
def test_portrait_failure_does_not_blame_the_library(monkeypatch, tmp_path, result, reason):
    monkeypatch.setattr(live, "local_actor_films",
                        lambda *_: [(i, Path(str(i)), 7200) for i in range(1, 7)])
    times = []
    def snap(cmd, **_):
        if result == "busy":
            raise live.FFmpegBusyError("busy")
        times.append((cmd[cmd.index("-i") + 1], float(cmd[cmd.index("-ss") + 1])))
        return SimpleNamespace(stdout=result.encode())
    monkeypatch.setattr(live, "run_ffmpeg_guarded", snap)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *_, **kw: {
        "ok": False, "reject_reason": "detector_unavailable" if result == "model" else "no_face",
    })
    res = live.generate_actor_live_portrait(None, tmp_path, 3)
    assert not res["ok"] and res["reason"] == reason
    assert "单人正脸" not in res["error"]
    if result == "miss":
        assert res["sampled_films"] == 6 and res["sampled_frames"] == 24
        assert len(set(i for i, t in times if t > 3600)) == 6


def test_previous_hand_picked_wide_remains_readable(tmp_path):
    legacy = live.live_cover_dir(tmp_path) / "item_9_wide_v1.webp"
    legacy.parent.mkdir()
    legacy.write_bytes(b"x" * 5000)
    assert live.generate_item_live_cover(None, tmp_path, 9, wide=True)["cached"]
    assert live.get_live_cover_path(tmp_path, 9, wide=True) == legacy
    assert live.delete_item_live_cover(tmp_path, 9)
    assert not legacy.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="real local encoder required")
def test_real_wide_cover_plays_once_at_full_length_and_poster_stays_compact(tmp_path, monkeypatch):
    video = tmp_path / "pattern.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=480x270:rate=12:duration=12", "-c:v", "mpeg4", "-threads", "1",
                    str(video)], check=True, timeout=15)
    monkeypatch.setattr(live, "resolve_local_item_video", lambda *_, **__: (1, video, 12))
    result = live.generate_item_live_cover(None, tmp_path, 9, both=True)
    assert result["ok"], result.get("error")
    with Image.open(result["wide_path"]) as wide, Image.open(result["path"]) as poster:
        assert wide.info["loop"] == 1 and 93 <= wide.n_frames <= 97
        assert wide.width / wide.height == pytest.approx(16/9, abs=.03)
        assert poster.info["loop"] == 0 and 30 <= poster.n_frames <= 36
        assert poster.size == (300, 420)
    old = Path(result["path"])
    original = old.read_bytes()
    with Image.open(io.BytesIO(live.single_play_bytes(old))) as one, Image.open(old) as old_img:
        assert one.info["loop"] == 1 and old_img.info["loop"] == 0
        assert one.n_frames == old_img.n_frames
        for idx in (0, one.n_frames - 1):
            one.seek(idx)
            old_img.seek(idx)
            assert one.tobytes() == old_img.tobytes()
    assert original == old.read_bytes()
    assert live.single_play_bytes(Path(result["wide_path"])) is None

def test_retry_does_not_just_reorder_the_same_single_title_samples():
    for duration in (32, 120, 6400):
        first, next_set, third = (set(live._timestamps(duration, i)) for i in range(3))
        assert not first & next_set and not next_set & third
        assert min(next_set) >= 0 and max(next_set) <= duration - 3


def test_portrait_gate_checks_actual_output_pixels_without_accepting_a_blurry_crop(monkeypatch):
    import numpy as np
    frame = np.random.default_rng(2).integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
    face = [100., 220., 120., 156., 124., 258., 185., 262., 158., 302., 152., 333., 173., 333., .92]
    evidence = dict(
        ok=False, reject_reason="face_too_small", face_count=1, max_face_score=.92,
        max_face_ratio=120 * 156 / (1920 * 1080), all_faces=[face], best_face=face, best_bgr=frame,
    )

    def candidate(**overrides):
        return live._evaluate(b"", [], Path("."), info={**evidence, **overrides})

    assert candidate() is not None
    assert candidate(face_count=2) is None
    assert candidate(reject_reason="flat_graphic") is None
    assert candidate(max_face_score=.77) is None
    assert candidate(best_face=[-1., *face[1:]]) is None
    assert candidate(best_face=[*face[:3], 138., *face[4:]]) is None
    # A sharp scene elsewhere in the frame must not help the face pass.
    frame[220:376, 100:220] = 124
    assert candidate() is None
    frame[220:376, 100:220] = frame[0:156, 0:120]
    monkeypatch.setattr(live, "verify_actor_identity", lambda *a, **kw: (False, .04))
    assert candidate() is None


def test_first_pass_can_reach_more_works_without_spending_more_frames(monkeypatch, tmp_path):
    def films(db, aid, limit, batch):
        assert limit == 12
        return [(i, Path(str(i)), 7200) for i in range(1, limit + 1)]

    attempts = []

    def snap(cmd, **_):
        attempts.append((int(cmd[cmd.index("-i") + 1]), float(cmd[cmd.index("-ss") + 1])))
        return SimpleNamespace(stdout=b"probe")

    monkeypatch.setattr(live, "local_actor_films", films)
    monkeypatch.setattr(live, "run_ffmpeg_guarded", snap)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *_, **kw: {"ok": False, "reject_reason": "no_face"})
    result = live.generate_actor_live_portrait(None, tmp_path, 9)
    assert result["sampled_frames"] == len(attempts) == 24
    assert result["sampled_films"] == 12
    assert [iid for iid, _ in attempts] == list(range(1, 13)) * 2
    assert max(t for _, t in attempts[:12]) < 3600 < min(t for _, t in attempts[12:])


def test_single_frame_never_replaces_a_working_portrait(api, monkeypatch, tmp_path):
    _, ctx = api

    def still(path, moving):
        image = Image.effect_noise((300, 400), 64).convert("RGB")
        image.save(path, "WEBP", save_all=True,
                   append_images=[Image.new("RGB", image.size, "blue")] if moving else [])
        assert path.stat().st_size > 4096

    dest = live._destination(tmp_path, 8)
    dest.parent.mkdir()
    still(dest, True)
    original = dest.read_bytes()
    encoded = []

    def encode(cmd, mode, **_):
        if mode == "snap":
            return SimpleNamespace(stdout=b"frame")
        encoded.append(cmd[-1])
        still(Path(cmd[-1]), moving=len(encoded) == 5)

    monkeypatch.setattr(live, "local_actor_films", lambda *_: [(1, Path("sample"), 600)])
    monkeypatch.setattr(live, "run_ffmpeg_guarded", encode)
    monkeypatch.setattr(live, "inspect_portrait_bytes", lambda *_, **kw: {"reject_reason": ""})
    monkeypatch.setattr(live, "_evaluate", lambda *_, **kw: (.9, "crop=300:400:0:0"))
    result = live.generate_actor_live_portrait(ctx.db, tmp_path, 8)
    assert not result["ok"] and result["reason"] == "no_motion"
    assert len(encoded) == 3 and original == dest.read_bytes()
    assert live.generate_actor_live_portrait(ctx.db, tmp_path, 8)["ok"]
    assert len(encoded) == 5 and dest.read_bytes() != original
    assert list(dest.parent.iterdir()) == [dest]
