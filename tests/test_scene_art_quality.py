from types import SimpleNamespace

from PIL import Image, ImageDraw

from server.media import scene_art


def test_inspect_rejects_dark_and_flat_images(tmp_path):
    for name, color in (("black", "black"), ("flat", (80, 120, 160))):
        path = tmp_path / f"{name}.png"
        Image.new("RGB", (640, 360), color).save(path)
        assert scene_art.inspect_file(path) is None
    path = tmp_path / "varied.png"
    image = Image.new("RGB", (640, 360), "navy")
    ImageDraw.Draw(image).rectangle((320, 0, 639, 359), fill="orange")
    image.save(path)
    assert scene_art.inspect_file(path) == (640, 360)


def test_snap_retries_dark_frame_only_within_duration(tmp_path, monkeypatch):
    from server.domains import local_samples

    monkeypatch.setattr(local_samples, "local_revision", lambda *args: "revision")
    calls = []
    def render(args, **kwargs):
        calls.append(args)
        image = Image.new("RGB", (640, 360), "black")
        if len(calls) % 2 == 0:
            ImageDraw.Draw(image).rectangle((320, 0, 639, 359), fill="white")
        image.save(args[-1], format="JPEG")
    monkeypatch.setattr(scene_art, "run_ffmpeg_guarded", render)
    ctx = SimpleNamespace(media_exp=SimpleNamespace(frames_dir=tmp_path))
    edition = SimpleNamespace(sid=1, path=tmp_path / "video.mp4", duration=10, revision="revision")
    result = scene_art.snap_local_frame(ctx, 1, 1000, edition=edition)
    assert result and result.name.startswith("v4-")
    assert [args[args.index("-ss") + 1] for args in calls] == ["1.000", "5.000"]
    assert "scale=960:540:force_original_aspect_ratio=decrease" in calls[0]
    assert calls[0][calls[0].index("-q:v") + 1] == "3"
    calls.clear()
    assert scene_art.snap_local_frame(ctx, 2, 7000, edition=edition) is None
    assert len(calls) == 1
