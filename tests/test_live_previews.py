"""Preview regressions. Only generated test patterns, never user media."""
import io
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

from PIL import Image
import pytest

from server.media import live_portrait as live, portrait_verify as portraits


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
