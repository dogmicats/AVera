"""Artwork must match the chapter, belong to the current library, and load without extra headers."""
from io import BytesIO
import json
import shutil
import subprocess

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

from server.media.scene_art import inspect_file, still_refs
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api


def seed(ctx, tmp_path, *, video=False):
    folder = ctx.settings.assets_dir / "stills"
    folder.mkdir(parents=True, exist_ok=True)
    poster, good, missing = folder / "poster.png", folder / "good.png", folder / "coming.png"
    Image.new("RGB", (300, 430), "red").save(poster)
    image = Image.new("RGB", (640, 360), "blue")
    ImageDraw.Draw(image).rectangle((320, 0, 639, 359), fill="white")
    image.save(good)
    printing = Image.new("RGB", (512, 340), "white")
    ImageDraw.Draw(printing).text((150, 150), "NOW PRINTING", fill="black")
    printing.save(missing)
    ck = "SAMPLE-200"
    with ctx.db.catalog_db() as conn:
        iid = upsert_catalog_item(
            conn, canonical_key=ck, number=ck, title=ck, poster_path=str(poster),
            extrafanart=[str(missing), str(folder / "broken.jpg"), str(good), str(good)],
        )
        conn.execute("INSERT INTO actors(canonical_name,updated_at) VALUES('Test','2026-01-01')")
        aid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, aid))
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                     "VALUES('local','film','local',?,'2026-01-01','2026-01-01')", (str(tmp_path),))
        if video:
            path = tmp_path / "local.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=640x360:rate=8:duration=6", "-c:v", "mpeg4", "-threads", "1",
                            str(path)], check=True, timeout=12)
            upsert_catalog_source(conn, item_id=iid, library_key="local", provider="local", file_path=str(path))
    with ctx.db.user_db() as conn:
        chs = [{"idx": 1, "start_ms": 1000, "tags": ["其他"]},
               {"idx": 2, "start_ms": 2300, "quote_ms": 2600, "thumb_ms": 2800, "tags": ["秘密要挟"]}]
        conn.execute("INSERT INTO media_chapters(canonical_key,chapters_json,summary,status,updated_at) "
                     "VALUES(?,?,'','ok','2026-01-01')", (ck, json.dumps(chs)))
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) "
                     "VALUES(?,'秘密要挟','2026-01-01')", (ck,))
    return iid, aid


def test_still_suppresses_printing_and_bad_images_before_display(api, tmp_path):
    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    res = client.get(f"/api/user/actors/{aid}/stills").json()
    assert len(res["items"]) == 1 and res["items"][0]["id"] == iid
    assert ctx.discovery.get_actor_stills(aid, allowed_library_keys=set(), ctx=ctx)["items"] == []
    img = res["items"][0]
    assert img["ratio"] == 1.778 and "good.png" not in img["url"]
    bare = TestClient(client.app)
    try:
        shot = bare.get(img["url"])
        assert shot.is_success and Image.open(BytesIO(shot.content)).getpixel((0, 0)) == (0, 0, 255)
    finally:
        bare.close()
    assert not still_refs('["https://example.invalid/now%5Fprinting/sample.jpg"]')
    dmm = tmp_path / "90.jpg"
    Image.new("RGB", (90, 122), "red").save(dmm)
    assert not inspect_file(dmm)


@pytest.mark.parametrize("video", [True, False])
def test_tag_summary_and_detail_show_scene_or_matching_still_never_poster(api, tmp_path, video):
    if video and not shutil.which("ffmpeg"):
        pytest.skip("real local encoder required")
    client, ctx = api
    iid, _ = seed(ctx, tmp_path, video=video)
    tag = client.get("/api/user/plot-tags").json()["items"][0]
    assert f"/chapters/{iid}/thumb/2?t=2800" in tag["cover"]
    scene = client.get(f"/api/user/plot-tags/{tag['id']}/media").json()["scenes"][0]
    assert scene["thumb"] == tag["cover"]
    bare = TestClient(client.app)
    try:
        shot = bare.get(tag["cover"])
        assert shot.is_success and Image.open(BytesIO(shot.content)).size == ((960, 540) if video else (640, 360))
        assert shot.headers["content-type"] == ("image/jpeg" if video else "image/png")
        if video:
            assert len(list((ctx.media_exp.frames_dir / "scenes").glob("*.jpg"))) == 1
        else:
            assert Image.open(BytesIO(shot.content)).getpixel((0, 0)) == (0, 0, 255)
    finally:
        bare.close()
    assert ctx.subtitles.list_plot_tags_summary(allowed_library_keys=set())["items"] == []
    assert ctx.subtitles.list_plot_tag_scenes("秘密要挟", allowed_library_keys=set())["items"] == []
    assert client.get("/api/user/plot-tags").json()["items"]


def test_creator_wall_uses_only_visible_local_works_and_refreshes_signed_images(api, tmp_path):
    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET creator_kind='cn_selfie' WHERE id=?", (aid,))
        upsert_catalog_source(conn, item_id=iid, library_key="local", provider="local",
                              file_path=str(tmp_path / "movie.mp4"))
    for _ in range(2):
        result = client.get("/api/v1/creators?creator_kind=cn_selfie").json()["items"][0]
        assert result["id"] == aid and "_works" not in result
        assert result["avatar_url"] and len(result["preview_images"]) >= 2
        assert all(url.startswith("/api/v1/media/") for url in result["preview_images"])
        assert all(client.get(url).is_success for url in result["preview_images"])
    assert not ctx.creators.list_creators(creator_kind="cn_selfie", allowed_library_keys={"elsewhere"})["items"]


def test_actor_flip_shares_still_filter_and_keeps_gallery_per_viewer(api, tmp_path):
    import secrets

    from server.media.live_portrait import _live_cover_dest
    from test_subscription_inventory import _login, _source

    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    folder = ctx.settings.assets_dir / "stills"
    front = folder / "other.png"
    image = Image.new("RGB", (640, 360), "green")
    ImageDraw.Draw(image).rectangle((320, 0, 639, 359), fill="white")
    image.save(front)
    # The invalid still has no telltale file name. It would have been ranked first.
    bad = [str(folder / "coming.png"), str(folder / "no-such.png"),
           "https://invalid.example/now%20printing.jpg"]
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
            (json.dumps([bad[0], str(front), str(folder / "good.png"), *bad]), iid),
        )
    _source(ctx, iid, "private", library="local")
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["sample"]}).is_success
    limited = _login(client, credentials)
    urls = [f"/api/user/actors/{aid}/contrast-box", "/api/user/ai/contrast-blindbox",
            "/api/v1/ai/contrast-blindbox?actor=Test"]
    assert client.get(urls[0], headers=limited).status_code == 404
    for url in urls[1:]:
        assert not client.get(url, headers=limited).json()["items"]
    assert not ctx.vision.build_contrast_blindbox(allowed_library_keys=set())["items"]
    _source(ctx, iid, "also_visible")
    with ctx.db.user_db() as conn:
        conn.execute(
            "INSERT INTO actor_gallery(user_id,actor_key,url,created_at) VALUES(1,'Test',?,'2026-01-01')",
            ("https://example.invalid/private.jpg",),
        )

    live = _live_cover_dest(ctx.settings.assets_dir, iid, wide=True)
    live.parent.mkdir(exist_ok=True, parents=True)
    # Use a real, large-enough locally generated WebP, never a real portrait.
    Image.effect_noise((640, 360), 56).convert("RGB").save(live)
    stills = client.get(f"/api/v1/actors/{aid}/stills", headers=limited).json()["items"]
    assert len(stills) == 2 and stills[0]["canonical_key"] == "SAMPLE-200"
    assert sum(bool(s.get("live_cover_wide")) for s in stills) == 1

    bare = TestClient(client.app)
    try:
        # The stills wall still offers its single-play preview. A flip card
        # must keep the exact photo pair, even when that work has a live cover.
        motion = next(s["live_cover_wide"] for s in stills if s.get("live_cover_wide"))
        assert "once=1" in motion
        assert bare.get(motion).content == live.read_bytes()
        for url in urls:
            pair, = client.get(url, headers=limited).json()["items"]
            if url == urls[0]:
                assert pair["ratio"] == pair["back_ratio"] == 1.778
            for key, color in (("front", (0, 128, 0)), ("back", (0, 0, 255))):
                ref = pair[key] if isinstance(pair[key], str) else pair[key]["url"]
                assert f"/items/{iid}/still/" in ref and str(folder) not in ref
                pic = bare.get(ref)
                assert pic.is_success and Image.open(BytesIO(pic.content)).getpixel((0, 0)) == color
            assert "live_cover_wide" not in pair and "live_cover" not in pair
        # Only the owner may see the extra, otherwise valid front photo.
        with ctx.db.catalog_db() as conn:
            conn.execute(
                "UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
                (json.dumps([str(folder / "good.png"), *bad]), iid),
            )
        assert not client.get(urls[0], headers=limited).json()["items"]
        assert client.get(urls[0]).json()["pairs"][0]["front_kind"] == "sfw_photo"
    finally:
        bare.close()


def test_tag_never_redirects_to_an_unrelated_opening_or_a_poster(api, tmp_path):
    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    label = "秘密要挟"
    tag = client.get("/api/v1/ai/plot-tags").json()["items"][0]
    assert tag["name"] == tag["tag"] == label and tag["count"] == tag["film_count"] == 1
    chapters = [
        {"idx": 1, "title": "无关的片头", "start_ms": 2000},
        {"idx": 2, "tags": [label], "start_ms": 15000, "detail": "另一幕", "quote_text": "周日"},
        {"idx": 3, "tags": [label], "start_ms": 5000, "title": label, "quote_text": "星期四"},
        {"idx": 4, "tags": [label], "start_ms": 5000},
        {"idx": 5, "tags": [label], "start_ms": "unknown"},
    ]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json=?", (json.dumps(chapters),))
        conn.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,'2026-01-01')",
                         [("SAMPLE-200", f"000-{i:04}") for i in range(508)])
    url = f"/api/user/plot-tags/{client.get('/api/user/plot-tags').json()['items'][0]['id']}/media"
    data = client.get(url).json()
    assert data["tag"]["name"] == label
    assert data["items"][0]["poster"]
    assert [s["start_ms"] for s in data["scenes"]] == [5000, 15000]
    for scene in data["scenes"]:
        assert scene["metadata_id"] == iid and scene["match_score"] > 0
        assert scene["thumb"] != data["items"][0]["poster"] and not scene["fanart"]
        assert scene["actors"] == [] and "score" in scene and "studio" in scene
    assert data["scenes"][1]["detail"] == "另一幕"
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json=?", (json.dumps([chapters[0], None]),))
    data = client.get(url).json()
    assert len(data["items"]) == 1 and not data["scenes"]


def test_tag_wall_favorites_survive_refresh_without_bleeding_between_accounts(api, tmp_path):
    import secrets

    from test_subscription_inventory import _login, _source

    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    _source(ctx, iid, "visible", library="local")
    viewer = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**viewer, "allowed_library_ids": ["local"]}).is_success
    second = _login(client, viewer)

    def tag(**kwargs):
        return client.get("/api/user/plot-tags", **kwargs).json()["items"][0]

    card = tag()
    mark = f"/api/user/facets/plot/{card['id']}/favorite"
    assert not card["isFavorite"]
    assert client.post(mark, json={"favorite": True}).is_success
    assert not tag(headers=second)["isFavorite"]
    assert tag()["isFavorite"] and tag()["cover"]
    assert client.post(mark, json={"favorite": False}).is_success
    assert not tag()["isFavorite"]


def test_two_unidentified_cuts_offer_the_quote_without_broken_image_requests(api, tmp_path):
    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE id=?", (iid,))
        for letter in ("A", "B"):
            upsert_catalog_source(conn, item_id=iid, provider="local", library_key="local",
                                  file_path=str(tmp_path / f"cut-{letter}.mp4"))
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json=json_set(chapters_json,'$[1].quote_text',?)",
                     ("再等一班车。",))
    tag, = client.get("/api/user/plot-tags").json()["items"]
    assert tag["count"] == 1 and tag["hook_quote"] == "再等一班车。"
    assert tag["covers"] == [] and not tag["cover"]
    data = client.get(f"/api/user/plot-tags/{tag['id']}/media").json()
    assert data["items"][0]["poster"]
    scene, = data["scenes"]
    assert scene["metadata_id"] == iid and scene["quote_text"] == tag["hook_quote"]
    assert not scene["thumb"] and not scene["fanart"]
    # Duplicating a poster into the still fields doesn't turn it into a scene.
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET fanart_path=poster_path,extrafanart_json=json_array(poster_path) "
                     "WHERE id=?", (iid,))
    assert not client.get("/api/user/plot-tags").json()["items"][0]["covers"]
    assert not client.get(f"/api/user/plot-tags/{tag['id']}/media").json()["scenes"][0]["thumb"]
    # A verified work-level landscape still is usable even when the edit is ambiguous.
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET fanart_path=? WHERE id=?",
                     (str(ctx.settings.assets_dir / "stills/good.png"), iid))
    tag, = client.get("/api/user/plot-tags").json()["items"]
    assert tag["cover"] and all("scene=1" in url for url in tag["covers"])
    for url in tag["covers"]:
        res = client.get(url)
        assert res.is_success and Image.open(BytesIO(res.content)).size == (640, 360)


def test_untimed_chapter_keeps_the_work_thumbnail_route_without_substituting_its_poster(api, tmp_path):
    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json=json_remove(chapters_json,"
                     "'$[1].thumb_ms','$[1].quote_ms','$[1].start_ms')")
    good = ctx.settings.assets_dir / "stills/good.png"
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]',fanart_path=? WHERE id=?", (str(good), iid))
    tag, = client.get("/api/user/plot-tags").json()["items"]
    assert tag["cover"].startswith(f"/api/v1/media/thumb/{iid}?tier=scene&")
    assert tag["covers"] == [tag["cover"]]
    bare = TestClient(client.app)
    try:
        shot = bare.get(tag["cover"])
        assert shot.status_code == 200 and shot.content == good.read_bytes()
        good.unlink()
        # The regular cover is still valid. A late scene request may not reuse it.
        assert bare.get(tag["cover"]).status_code == 404
        cover = client.get(f"/api/v1/media/thumb/{iid}?tier=fanart")
        assert cover.is_success and Image.open(BytesIO(cover.content)).height > 300
    finally:
        bare.close()


def test_wall_spreads_existing_clips_never_generates_or_exposes_hidden_works(api, tmp_path, monkeypatch):
    from server.media.live_portrait import _live_cover_dest
    from server.media.scene_art import motion_works, spread_motion

    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    lanes = [(n,) for n in range(10)]
    assert [idx for idx, (n,) in enumerate(spread_motion(lanes, {1, 2, 3})) if n in {1, 2, 3}] == [1, 4, 7]
    assert spread_motion(lanes, set()) == lanes
    dest = _live_cover_dest(ctx.settings.assets_dir, iid, wide=True)
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(b'x' * 4300)
    (dest.parent / 'item_343_wide_v1.webp').write_bytes(b'x' * 4500)
    (dest.parent / 'item_888_wide_v99.webp').write_bytes(b'x' * 4800)
    (dest.parent / 'item_912_v1.webp.part').write_bytes(b'x' * 4200)
    assert motion_works(ctx.settings.assets_dir) == sorted([iid, 343])
    photos = [{"raw_url": "/one.jpg", "url": "/one.jpg"}]
    monkeypatch.setattr(type(ctx.discovery), 'list_actor_gallery',
                        lambda *_a, **_kw: {"items": ["/one.jpg"], "photos": photos})
    assert ctx.discovery.get_actor_detail(aid)["photos"] == photos
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET gender='male' WHERE id=?", (aid,))
    detail = client.get(f"/api/user/actors/{aid}").json()
    assert detail["photos"] == [] and detail["avatars"] == [] and detail["avatar"]
    assert ctx.discovery.list_actor_gallery(aid)["photos"] == photos
    assert ctx.vision.build_actor_wardrobe(aid)["outfits"] == []
    items = client.get(f"/api/user/actors/{aid}/stills").json()["items"]
    assert len(items) == 1 and 'once=1' in items[0]["live_cover_wide"]
    assert ctx.discovery.get_actor_stills(aid, allowed_library_keys=set(), ctx=ctx)["items"] == []
    dest.unlink()
    assert "live_cover_wide" not in ctx.discovery.get_actor_stills(aid, ctx=ctx)["items"][0]
