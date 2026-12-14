"""Portable copies can show their own generated artwork without reopening the old library."""
import json
from pathlib import Path

from PIL import Image

from server.config import PathMappingRule
from test_subscription_inventory import _catalog, _source, api

FRAME = "frame_posters/v3_frame_01234567abcdef89.webp"


def image(target: Path):
    target.parent.mkdir(exist_ok=True, parents=True)
    Image.new("RGB", (200, 300), "teal").save(target, format="WEBP")
    return target


def test_moved_artwork_uses_local_copy_and_preserves_catalog(api, tmp_path, monkeypatch):
    client, ctx = api
    iid = _catalog(ctx, "RESTORE-725")
    _source(ctx, iid, "a")
    original = tmp_path / "before" / "data" / "assets"
    poster = (original / FRAME).as_posix()
    parts = [
        FRAME, "frame_posters/v4_prev_item_63_3.webp", "posters/v3_poster_ff8ead713d6513bf.webp",
        "posters/loc_fanart_3ca43e95040aa34892e4.webp", "posters/fanart_RESTORE-725.webp",
        "stills/re/RESTORE-725_01.webp",
    ]
    for rel in parts:
        image(ctx.settings.assets_dir / rel)
    with ctx.db.catalog_db() as conn:
        conn.execute(
            "UPDATE catalog_items SET poster_path=?, locked_fields_json=?, extrafanart_json=? WHERE id=?",
            (poster, '["poster"]', json.dumps([(original / parts[1]).as_posix()]), iid),
        )
        before = dict(conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone())
    stat = Path.stat

    def no_old_disk(path, *args, **kwargs):
        assert not path.is_relative_to(original)
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", no_old_disk)
    for rel in parts:
        new = ctx.settings.assets_dir / rel
        for prefix in (original.as_posix(), "D:/old/AVera/data/assets", "/data/assets", ".avera-data/assets"):
            old = prefix + "/" + rel
            assert ctx.resolve_local_media_path(old) == new
            assert ctx.resolve_local_media_path(old.replace("/", "\\")) == new
        url = ctx.public_image_url((original / rel).as_posix())
        assert client.get(url).content == new.read_bytes()
    for key in ("thumb_sm", "thumb_md", "thumb_orig"):
        result = client.get(ctx.sign_media_urls(iid)[key])
        assert result.status_code == 200 and result.headers["content-type"].startswith("image/")
    with ctx.db.catalog_db() as conn:
        assert before == dict(conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone())
    (ctx.settings.assets_dir / FRAME).unlink()
    assert client.get(ctx.sign_media_urls(iid)["thumb_md"]).status_code == 404


def test_artwork_relocation_never_overrides_a_user_root_or_mapping(api, tmp_path):
    client, ctx = api
    images = ctx.settings.assets_dir
    image(images / FRAME)
    root = tmp_path / "family"
    root.mkdir()
    raw = (root / "data" / "assets" / FRAME).as_posix()
    assert ctx.resolve_local_media_path(raw) == images / FRAME
    response = client.post("/api/v1/libraries", json={
        "name": "Family", "library_key": "family", "root_path": str(root), "provider": "local", "read_only": True,
    })
    assert response.is_success
    assert ctx.resolve_local_media_path(raw) == Path(raw)
    ctx.path_mapper.set_rules([PathMappingRule("Custom", "D:/original", "/mapped")])
    assert ctx.resolve_local_media_path("D:/original/data/assets/" + FRAME) == Path("/mapped/data/assets") / FRAME

    for rel in ["foo.jpg", "posters/name.jpg", "posters/loc_poster_invalid.webp", "media/movie.mp4"]:
        image(images / rel)
        assert ctx.managed_artwork.moved_copy("/data/assets/" + rel) is None
    for prefix in ("https://site/data", "//host/data", "/data/../data", "/vault", "./x/data", "/x//data"):
        assert ctx.managed_artwork.moved_copy(prefix + "/assets/" + FRAME) is None
    for name in ("stills/../RESTORE-725_01.webp", "stills/./RESTORE-725_01.webp"):
        assert ctx.managed_artwork.moved_copy("/old/data/assets/" + name) is None
    (images / FRAME).unlink()
    assert ctx.managed_artwork.moved_copy(raw) is None
    assert ctx.managed_artwork.moved_copy("/old/data/assets/" + FRAME) == images / FRAME
    try:
        (images / FRAME).symlink_to(image(tmp_path / "external.webp"))
    except OSError:  # Windows without symlink privilege
        return
    assert ctx.managed_artwork.moved_copy("/old/data/assets/" + FRAME) is None
