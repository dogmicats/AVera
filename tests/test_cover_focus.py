"""Vertical artwork uses cast evidence. Real encoding tests use only geometric marks."""
from contextlib import nullcontext
import shutil
import sqlite3
import subprocess

from PIL import Image
import pytest
from test_subscription_inventory import api

from server.media import cover_focus as cf, live_portrait as lp, scene_art


def test_references_scoped_and_offline(tmp_path, monkeypatch):
    with sqlite3.connect(":memory:") as c:
        c.executescript("""
            CREATE TABLE actors(id,gender,avatar_path,updated_at);
            CREATE TABLE item_actors(item_id,actor_id);
            INSERT INTO actors VALUES(1,'male','a',''), (2,'female','b',''), (3,'female','c',''),
               (4,'unknown','d',''),(5,'female','','');
            INSERT INTO item_actors VALUES(99,1),(99,2),(100,3),(99,4),(99,5);
        """)
        db = type("Database", (), {"catalog_db": lambda self: nullcontext(c)})()
        assert not cf.cast_references(db, tmp_path, 99)
        monkeypatch.setattr(cf.portrait_verify, "ensure_sface_model",
                            lambda p, allow_download: True if not allow_download else pytest.fail())
        monkeypatch.setattr(cf.wardrobe_portrait, "read_features", lambda r, p: [r.actor_id])
        assert cf.cast_references(db, tmp_path, 99) == {2: 2}


def test_match_ignores_largest_face_and_rejects_ties(monkeypatch):
    np = pytest.importorskip("numpy")
    bgr = np.zeros((360, 640, 3), dtype=np.uint8)
    large = [20, 60, 180, 160, 55, 115, 130, 114, .97]
    small = [480, 100, 60, 70, 490, 120, 530, 121, .9]
    info = dict(best_bgr=bgr, all_faces=[large, small], best_face=large)
    vectors = [[1., 0.], [0., 1.]]
    monkeypatch.setattr(cf.portrait_verify, "extract_face_features",
                        lambda *a, allow_download: vectors if not allow_download else pytest.fail())
    refs = {5: [0., 1.]}
    assert cf.locate(info, refs, None)[5].x == pytest.approx(510/640)
    vectors[0] = [.04, .98]
    assert not cf.locate(info, refs, None)
    vectors.clear()
    assert not cf.locate(info, refs, None)


def test_consistent_track_and_safe_misses():
    left = cf.Location(.16, .4, .2)
    right = cf.Location(.83, .45, .28)
    series = [{8: left}, {8: left, 9: right}, {}, {8: left}, {8: left, 9: right}, {8: left}]
    vf = cf.framing(series, .5, 16/9)
    assert vf == cf.framing([{8: left}]*len(series), .5, 16/9)
    assert not cf.framing([{}, *series], .5, 16/9)
    assert not cf.framing([{8: left}]*3 + [{9: right}]*3, .5, 16/9)
    assert not cf.framing([{8: left}]*3 + [{}] + [{8: right}]*3, .5, 16/9)
    assert not cf.framing([{}]*6, .5, 16/9)


def test_poster_cache_and_independent_wide(tmp_path):
    root = lp.live_cover_dir(tmp_path)
    root.mkdir()
    old = root / "item_9_v1.webp"
    old.write_bytes(b"a"*5000)
    assert lp.generate_item_live_cover(None, tmp_path, 9)["path"] == str(old)
    new = root / "item_9_v2.webp"
    new.write_bytes(b"b"*5000)
    assert lp.get_live_cover_path(tmp_path, 9) == new
    assert scene_art.motion_works(tmp_path) == [9]
    assert lp.delete_item_live_cover(tmp_path, 9)
    assert not old.exists() and not new.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local encoder required")
@pytest.mark.parametrize("mode", ["move", "cut", "ambiguous"])
def test_real_animated_poster_samples_motion_and_keeps_picked_time(tmp_path, monkeypatch, mode):
    import io
    from PIL import ImageDraw
    frames = []
    for i in range(36):
        image = Image.new("RGB", (640, 360), (30, 31, 32))
        draw = ImageDraw.Draw(image)
        # The large left mark is a distractor. Smaller blue target moves or cuts.
        if mode == "cut" and i >= 18:
            x, other = 110, 540
        else:
            x, other = (385 + 5*i if mode == "move" else 530), 110
        draw.rectangle((other-65, 70, other+65, 210), fill=(235, 8, 12))
        draw.rectangle((x-25, 95, x+25, 155), fill=(8, 45, 237))
        draw.text((x-17, 115), str(i)*3, fill="white")
        frames.append(image.tobytes())
    video = tmp_path / "shapes.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "640x360", "-framerate", "12", "-i", "-", "-c:v", "mpeg4", "-threads", "1",
                    str(video)], input=b"".join(frames), check=True)
    monkeypatch.setattr(lp, "resolve_local_item_video", lambda *a, **kw: (1, video, 3))
    monkeypatch.setattr(cf, "cast_references", lambda *a: {2: [1]})
    seen = []
    def match(info, refs, assets):
        with Image.open(io.BytesIO(info["jpeg"])) as im:
            mini = im.resize((64, 36)).convert("RGB")
            blue = [x for x in range(64) if mini.getpixel((x, 10))[2] > 140]
            x = (min(blue)+max(blue)+1)/128
            seen.append(x)
            return {2: cf.Location(x, .32, .17)} if mode != "ambiguous" else {}
    class Shape:
        shape = (432, 768, 3)
    monkeypatch.setattr(lp, "inspect_portrait_bytes", lambda jpg, **kw: {"jpeg": jpg, "best_bgr": Shape()})
    monkeypatch.setattr(cf, "locate", match)
    res = lp.generate_item_live_cover(None, tmp_path, 7, start_sec=.1, duration_sec=2.8)
    assert res["ok"] and res["timestamp_sec"] == .1 and len(seen) >= 6, (res, seen)
    with Image.open(res["path"]) as out:
        assert out.size == (300, 420) and out.n_frames >= 30
        for i in (0, 7, 25, out.n_frames - 1):
            out.seek(i)
            mini = out.resize((30, 42)).convert("RGB")
            colors = [mini.getpixel((x, y)) for x in range(30) for y in range(9, 31)]
            assert any(b > 155 and r < 80 for r, g, b in colors)
            assert any(r > 155 and b < 80 for r, g, b in colors) == (mode == "ambiguous")

def test_auto_moment_rejects_large_unrelated_face_but_preserves_wide(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import cv2
    import numpy as np
    frame = np.random.default_rng(3).integers(60, 200, (360, 640, 3), dtype=np.uint8)
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    seq = []
    def read_frame(cmd, **kw):
        seq.append(float(cmd[cmd.index("-ss")+1]))
        return SimpleNamespace(stdout=jpeg)
    monkeypatch.setattr(lp, "resolve_local_item_video", lambda *a, **kw: (1, tmp_path/"x", 1000))
    monkeypatch.setattr(lp, "run_ffmpeg_guarded", read_frame)
    monkeypatch.setattr(cf, "cast_references", lambda *a: {2: [1]})
    monkeypatch.setattr(lp, "inspect_portrait_bytes", lambda *a, **kw: {
        "ok": True, "max_face_score": .99, "max_face_ratio": .19,
        "best_face": [0, 0, 170, 190, 0, 75, 0, 75, .99], "time": seq[-1],
    })
    monkeypatch.setattr(cf, "locate", lambda info, *_: {2: True} if info["time"] >= 240 else {})
    monkeypatch.setattr(lp, "_follow_cover", lambda _, t, *a: "track" if t == 380 else None)
    output = []
    def record(*a, **k):
        output.append((k["start_sec"], k["vf"]))
        return True, 4900, ""
    monkeypatch.setattr(lp, "_encode_webp_atomic", record)
    res = lp.generate_item_live_cover(None, tmp_path, 7, both=True)
    assert seq == [120, 240, 380]
    assert res["timestamp_sec"] == 380
    assert output[0] == (380, "track")
    assert output[1][0] == 120 and "track" not in output[1][1]

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local encoder required")
def test_player_apply_and_hover_read_same_poster(api, tmp_path):
    import io
    client, ctx = api
    root = tmp_path / "movie"
    root.mkdir()
    video = root / "LAB-199.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=12:duration=9", "-c:v", "mpeg4", "-threads", "1",
                    str(video)], check=True, timeout=15)
    assert client.post("/api/v1/libraries", json={"library_key": "localtest", "name": "Sample",
        "provider": "local", "root_path": str(root), "read_only": True, "initial_scan": False}).is_success
    ctx.local_provider.scan_library("localtest", root)
    with ctx.db.catalog_db() as db:
        iid, sid = db.execute("SELECT item_id,id FROM catalog_sources WHERE library_key='localtest'").fetchone()
    url = f"/api/user/items/{iid}/live-cover"
    result = client.post(f"/api/user/clips/{iid}/apply", json={"target": "item_cover",
        "start_sec": 1.2, "duration_sec": 2.8, "source_id": sid})
    assert result.is_success, result.text
    assert "v=2-" in result.json()["url"]
    cached = client.post(url + "/ensure", json={"variant": "poster"})
    assert cached.json()["cached"] and "v=2-" in cached.json()["url"]
    for variant in ("poster", "wide"):
        reply = client.get(url, params={"variant": variant})
        assert reply.is_success
        with Image.open(io.BytesIO(reply.content)) as im:
            assert im.is_animated and (im.size == (300, 420) if variant == "poster" else im.width > im.height)
