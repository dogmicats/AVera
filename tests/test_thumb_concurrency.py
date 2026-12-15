"""Cold posters are requested concurrently by cards, detail and the player."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pytest
from PIL import Image

from server.media.thumbs import ThumbnailPipeline
from test_subscription_inventory import api, _catalog


def test_parallel_first_paint_yields_one_complete_image(api, monkeypatch):
    client, ctx = api
    item_id = _catalog(ctx, "SPRING-393")
    path = ctx.settings.assets_dir / "poster-393.jpg"
    path.parent.mkdir(exist_ok=True, parents=True)
    Image.new("RGB", (1410, 940), "navy").save(path)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(path), item_id))
    start = Barrier(8)
    saves = []
    original = Image.Image.save

    def count_save(img, *args, **kwargs):
        saves.append(img.size)
        return original(img, *args, **kwargs)

    def read(_):
        start.wait(timeout=10)
        response = client.get(f"/api/v1/media/thumb/{item_id}?tier=thumb_md")
        assert response.status_code == 200
        with Image.open(BytesIO(response.content)) as thumb:
            thumb.load()
            assert thumb.width == 560
        return response.headers["etag"], response.content

    monkeypatch.setattr(Image.Image, "save", count_save)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(read, range(8)))
    assert len(set(results)) == 1
    assert len(saves) == 1
    assert client.get(f"/api/v1/media/thumb/{item_id}", headers={"If-None-Match": results[0][0]}).status_code == 304


def test_failed_publish_removes_only_its_own_tempfile(tmp_path, monkeypatch):
    img = tmp_path / "poster.jpg"
    Image.new("RGB", (900, 600), "teal").save(img)
    thumbs = ThumbnailPipeline(tmp_path / "cache")
    previous = thumbs.get_or_create(img, "thumb_sm")
    protected = previous.path.read_bytes()

    def fail(*args):
        raise OSError("destination unavailable")

    monkeypatch.setattr("server.media.thumbs.os.replace", fail)
    with pytest.raises(OSError, match="destination unavailable"):
        thumbs.get_or_create(img, "thumb_md")
    assert list((thumbs.thumbs_dir / "thumb_md").iterdir()) == []
    assert previous.path.read_bytes() == protected
    assert img.is_file()


def test_only_stale_thumbnail_staging_is_reaped(tmp_path):
    import os

    thumbs = ThumbnailPipeline(tmp_path)
    folder = tmp_path / "thumb_md"
    stem = "v1_" + "9a" * 12
    for name in (stem + ".tmp.webp", stem + ".xy_32ddc.part", "user.part", stem + ".webp"):
        f = folder / name
        f.write_bytes(b"data")
        os.utime(f, (10, 10))
    fresh = folder / (stem + ".abcabc09.part")
    fresh.write_bytes(b"current")
    assert thumbs.purge_stale_versions() == 2
    assert {f.name for f in folder.iterdir()} == {fresh.name, "user.part", stem + ".webp"}
