import base64
import io
import json
import re
from pathlib import Path

import pytest
from PIL import Image, ImageOps

from server.media import scene_art, story_art
from test_multi_user_rbac import _seed_two_libraries
from test_story_editions import seed
from test_wave123_backend import client, login


def _book(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    ids = _seed_two_libraries(tmp_path, client, admin)
    mid = ids["alpha_item_id"]
    ctx = client.app.state.ctx
    seed(ctx, "ALPHA-001")
    monkeypatch.setattr(ctx.llm, "chat_complete", lambda **_: pytest.fail("export called a model"))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET poster_path='', fanart_path='', extrafanart_json='[]' WHERE id=?", (mid,))
    root = ctx.media_exp.frames_dir / "chapters" / str(mid)
    root.mkdir(parents=True, exist_ok=True)
    return ctx, admin, mid, root, f"/api/user/story/{mid}/export?format=html&illustrated=1"


def _photo(file, color):
    # Keep the dominant color used to distinguish editions, but supply real luminance variation.
    img = ImageOps.colorize(Image.linear_gradient("L").resize((1200, 675)), color, "white")
    exif = Image.Exif()
    exif[270] = "private description"
    img.save(file, "JPEG", exif=exif)


def _embedded(doc):
    uris = re.findall('src="data:image/jpeg;base64,([^"]+)"', doc)
    colors = []
    for uri in uris:
        with Image.open(io.BytesIO(base64.b64decode(uri, validate=True))) as im:
            assert im.format == "JPEG" and im.width <= 720 and not im.getexif()
            pixel = im.getpixel((4, 4))
            colors.append(pixel.index(max(pixel)))
    return colors


def test_own_slots_only_two_per_chapter_and_offline_safe(client, tmp_path, monkeypatch):
    ctx, hdrs, mid, root, url = _book(client, tmp_path, monkeypatch)
    _photo(root / "c1_s0_12000.jpg", "red")
    _photo(root / "c1_s1_32000.jpg", "green")
    _photo(root / "c1_s2_52000.jpg", "blue")
    _photo(root / "c3_s0_12000.jpg", "red")  # stale chapter time
    _photo(root / "c3_s2_74833.jpg", "blue")
    (root / "c3_s0_66166.jpg").write_bytes(b"corrupt")
    monkeypatch.setattr(scene_art, "snap_local_frame", lambda *a: pytest.fail("cold read with cached images"))
    result = client.get(url + "&previous=1", headers=hdrs)
    assert result.status_code == 200 and "原稿的第一章" in result.text and "新稿" not in result.text
    assert 'name="avera-images" content="embedded"' in result.text[:250]
    assert "private, no-store" in result.headers["cache-control"]
    assert _embedded(result.text) == [0, 1, 2]
    assert "/api/" not in result.text and "http://" not in result.text and str(root) not in result.text
    assert client.get(url + "&revision=wrong", headers=hdrs).status_code == 404
    client.cookies.clear()
    assert client.get(url).status_code in (401, 403)


def test_plot_filter_keeps_reader_slots_rejects_foreign_inputs(client, tmp_path, monkeypatch):
    ctx, hdrs, mid, root, url = _book(client, tmp_path, monkeypatch)
    pages = [
        dict(kind="scene", title="omit", narration="cut", frame_times=[50, 60, 70], _novelized=True),
        dict(kind="plot", title="<script>", narration="keep", frames=["/api/private?token=no"],
             thumb="file:///etc/passwd", frame_times=[50, 60, 70]),
    ]
    with ctx.db.user_db() as db:
        db.execute("UPDATE story_scripts SET pages_json=? WHERE style='ultimate' AND canonical_key='ALPHA-001'",
                   (json.dumps(pages),))
    _photo(root / "c1_s1_60.jpg", "red")
    _photo(root / "c2_s1_60.jpg", "blue")
    monkeypatch.setattr(scene_art, "snap_local_frame", lambda *a: pytest.fail("wrong slot"))
    result = client.get(url + "&plot_only=1", headers=hdrs)
    assert result.status_code == 200
    assert _embedded(result.text) == [2] and "keep" in result.text and "cut" not in result.text
    assert "&lt;script&gt;" in result.text and "token=no" not in result.text and "/etc/" not in result.text


def test_no_cloud_access_misleading_fallback_or_text_bloat(client, tmp_path, monkeypatch):
    ctx, hdrs, mid, root, url = _book(client, tmp_path, monkeypatch)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET config_json=?", (json.dumps({"is_cloud_mount": True}),))
        cloud_root = db.execute("SELECT root_path FROM libraries LIMIT 1").fetchone()[0]
        db.execute("UPDATE catalog_items SET poster_path=?, fanart_path=? WHERE id=?",
                   (str(Path(cloud_root) / "forbidden.jpg"), "https://untrusted.invalid/path", mid))
    monkeypatch.setattr(scene_art, "snap_local_frame", lambda *a: pytest.fail("cloud read"))
    monkeypatch.setattr(scene_art, "local_still", lambda *a: pytest.fail("remote sidecar opened"))
    assert client.get(url, headers=hdrs).status_code == 422
    legacy = client.get(url.split("&")[0], headers=hdrs)
    assert legacy.status_code == 200 and "仅包含文字" in legacy.text
    assert "avera-images" not in legacy.text
    _photo(root / "c1_s1_32000.jpg", "blue")
    monkeypatch.setattr(story_art, "_MAX_EMBEDDED", 1024)
    assert client.get(url, headers=hdrs).status_code == 422
    monkeypatch.setattr(story_art, "_MAX_EMBEDDED", 100_000)
    assert _embedded(client.get(url, headers=hdrs).text) == [2]
    monkeypatch.setattr(story_art, "collect", lambda *a: pytest.fail("text should never load images"))
    for fmt in ("md", "txt"):
        doc = client.get(url.replace("html", fmt), headers=hdrs)
        assert doc.status_code == 200 and "新稿的第一章" in doc.text and "base64" not in doc.text


def test_album_art_not_assigned_to_arbitrary_chapters(client, tmp_path, monkeypatch):
    ctx, hdrs, mid, root, url = _book(client, tmp_path, monkeypatch)
    cover = ctx.settings.assets_dir / "poster.jpg"
    Image.new("RGB", (1200, 675), "green").save(cover)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(cover), mid))
    monkeypatch.setattr(scene_art, "snap_local_frame", lambda *a: None)
    assert client.get(url, headers=hdrs).status_code == 422
    _photo(cover, "green")
    doc = client.get(url, headers=hdrs)
    assert doc.status_code == 200 and "影片配图" in doc.text and _embedded(doc.text) == [1]
    assert "<img" not in doc.text.split("<main>")[1]


def test_cold_budget_respects_real_timestamps_and_spans_a_long_book(client, tmp_path, monkeypatch):
    ctx, _, mid, _, _ = _book(client, tmp_path, monkeypatch)
    attempted = []
    monkeypatch.setattr(scene_art, "snap_local_frame", lambda c, i, t: attempted.append((i, t)))
    pages = [{"title": "没有时间的题记"}] + [
        {"start_ms": k * 10_000, "end_ms": k * 10_000 + 8_000} for k in range(24)
    ]
    assert not story_art.collect(ctx, mid, pages).chapters
    assert len(attempted) == 12 and attempted[0] == (mid, 4_000) and attempted[-1] == (mid, 234_000)
    assert (mid, 30_000) not in attempted
    attempted.clear()
    story_art.collect(ctx, mid, pages, set())
    assert not attempted
