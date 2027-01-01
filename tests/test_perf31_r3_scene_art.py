"""Scene cache publication, quota and concurrent readers with isolated media."""
from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace
import threading

from PIL import Image, ImageDraw

from server.domains.local_samples import local_revision
from server.media import scene_art, live_portrait


def test_scene_limits_match_old_eviction_without_rescanning_each_write(tmp_path, monkeypatch):
    folder = tmp_path / "scenes"
    original = tmp_path / "reference"
    for target in (folder, original):
        target.mkdir()
        (target / ".reserved.jpg").write_bytes(b"keep")
        (target / "other.png").write_bytes(b"keep")
    monkeypatch.setattr(scene_art, "_MAX_BYTES", 83)
    monkeypatch.setattr(scene_art, "_MAX_FRAMES", 7)
    budget = scene_art._frame_budget(folder)
    scan = budget._scan
    calls = []

    def counted(root):
        calls.append(root)
        return scan(root)

    monkeypatch.setattr(budget, "_scan", counted)
    for i in range(150):
        name = f"v4-1-{i % 5 if i < 20 else i:020x}.jpg"
        data = bytes(1 + (i * 7) % 23)
        tmp = tmp_path / ".scene.tmp"
        for file in (tmp, original / name):
            file.write_bytes(data)
            # Include exact timestamp ties and out-of-order completions.
            stamp = 1700000000 + (i // 4 if i % 9 else 0)
            os.utime(file, (stamp, stamp))
        live_portrait._enforce_dir_budget(original, max_files=7, max_bytes=83, pattern="*.jpg")
        budget.publish(tmp, folder / name)
        def snapshot(root):
            return {p.name: p.stat().st_size for p in root.iterdir()}
        assert snapshot(folder) == snapshot(original)
    assert calls == [folder, folder]
    assert (folder / ".reserved.jpg").read_bytes() == b"keep"
    # A separate cleanup or new folder must not inherit the previous totals.
    for p in folder.glob("v4-*.jpg"):
        p.unlink()
    (folder / "v3-other.jpg").write_bytes(bytes(80))
    os.utime(folder / "v3-other.jpg", (1700000000, 1700000000))
    os.utime(folder, (1700000100, 1700000100))
    tmp.write_bytes(b"abcdef")
    budget.publish(tmp, folder / "new.jpg")
    assert calls == [folder] * 3
    assert budget.total == 6 and not (folder / "v3-other.jpg").exists()


def test_one_extraction_rechecks_source_and_failure_can_retry(tmp_path, monkeypatch):
    ctx = SimpleNamespace(media_exp=SimpleNamespace(frames_dir=tmp_path))
    video = tmp_path / "movie.mp4"
    video.write_bytes(b"edition")
    edition = SimpleNamespace(sid=1, path=video, duration=10, revision=local_revision(1, video))
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def render(cmd, **kwargs):
        calls.append(kwargs)
        entered.set()
        assert release.wait(5)
        if len(calls) == 2:
            raise OSError("temporary failure")
        image = Image.new("RGB", (640, 360), "black")
        ImageDraw.Draw(image).rectangle((320, 0, 639, 359), fill="white")
        image.save(cmd[-1], format="JPEG")

    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", render)

    def request():
        return scene_art.snap_local_frame(ctx, 17, 1234, edition=edition)

    dest = scene_art._frame_path(ctx, 17, 1234, edition.revision)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(request)
        try:
            assert entered.wait(5)
            flight = scene_art._RENDERING[dest]
            wait = flight.wait
            def wait_for_first(timeout):
                waiting.set()
                return wait(timeout)
            monkeypatch.setattr(flight, "wait", wait_for_first)
            second = workers.submit(request)
            assert waiting.wait(5)
        finally:
            release.set()
        assert first.result() == second.result() == dest
    assert request() == dest and len(calls) == 1
    assert calls[0]["timeout"] == calls[0]["wait_timeout"] == 8.0
    video.write_bytes(b"other edition")
    assert request() is None
    edition.revision = local_revision(1, video)
    assert request() is None
    result = request()
    assert result and result != dest and result.is_file()
    assert len(calls) == 3 and not scene_art._RENDERING
    assert not list(tmp_path.rglob(".scene-*.tmp"))
