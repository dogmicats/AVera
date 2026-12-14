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
    Image.new("RGB", (640, 360), "blue").save(good)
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
        assert shot.is_success and Image.open(BytesIO(shot.content)).size == (640, 360)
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
