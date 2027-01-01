"""Version cleanup owns poster tiers only. Storage limits still cover every tier."""
import datetime as dt
import os
from pathlib import Path
import stat
from types import SimpleNamespace

from PIL import Image

from server.media import thumbs
from server.media.image_proxy import b64url_encode
from test_gallery_explorer import get, has, sample
from test_subscription_inventory import api


def test_periodic_maintenance_keeps_gallery_and_asset_renders(api, monkeypatch):
    client, ctx = api
    iid, path = sample(ctx, "CACHE-081", ["office"])
    photo, = get(client, q=has("office"))["photos"]
    urls = [photo["url"] + "&w=480",
            "/api/v1/media/asset?p=" + b64url_encode(str(path)) + "&w=480",
            f"/api/v1/media/thumb/{iid}?tier=thumb_md"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(path), iid))
    first = [client.get(url) for url in urls]
    assert all(r.status_code == 200 and r.headers["content-type"] == "image/webp" for r in first)
    root = ctx.settings.thumbs_dir
    assert {p.relative_to(root).parts[0] for p in root.rglob("*.webp")} == {
        "gallery_w480", "asset_w480", "thumb_md"}

    old = root / "thumb_sm" / ("v0_" + "ab" * 12 + ".webp")
    old.write_bytes(b"retired")
    now = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
    summary = ctx.run_periodic_maintenance(now=now)
    assert not summary["skipped"] and not old.exists()
    assert summary["housekeeping"]["thumbs"]["stale_versions_purged"] == 1
    assert ctx.run_periodic_maintenance(now=now + dt.timedelta(hours=23))["skipped"]
    tomorrow = ctx.run_periodic_maintenance(now=now + dt.timedelta(days=1))
    assert not tomorrow["skipped"] and tomorrow["housekeeping"]["thumbs"]["stale_versions_purged"] == 0

    def unexpected_render(*args, **kwargs):
        raise AssertionError("maintenance forced a second image encode")

    monkeypatch.setattr(Image.Image, "save", unexpected_render)
    for url, before in zip(urls, first):
        after = client.get(url)
        assert after.status_code == 200 and after.content == before.content
        assert after.headers["etag"] == before.headers["etag"]
        assert client.get(url, headers={"If-None-Match": before.headers["etag"]}).status_code == 304


def test_only_recognized_direct_tier_files_and_expired_staging_are_removed(tmp_path, monkeypatch):
    pipeline = thumbs.ThumbnailPipeline(tmp_path)
    monkeypatch.setattr(thumbs, "time", SimpleNamespace(time=lambda: 10000))
    cutoff = 10000 - 3600
    current = f"v{thumbs.THUMB_ASSET_VERSION}_" + "ca" * 12
    old = "v0_" + "bd" * 12
    preserved = [
        "thumb_md/" + current + ".webp", "thumb_sm/" + current + ".abcd1234.part",
        "thumb_sm/" + old + ".tmp.webp", "thumb_sm/unrecognized.webp",
        "thumb_md/nested/" + old + ".webp", "asset_w480/ab/" + old + ".webp",
        "gallery_w480/ab/" + old + ".aa.part", old + ".webp", "thumb_md/user.part",
    ]
    removed = ["thumb_md/" + old + ".webp", "thumb_sm/" + old + ".webp",
               "thumb_md/" + old + ".abc_1.part", "thumb_sm/" + current + ".tmp.webp"]
    for name in preserved + removed:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sample")
        stamp = cutoff if name in preserved[:3] else cutoff - 1
        os.utime(path, (stamp, stamp))
    assert pipeline.purge_stale_versions() == len(removed)
    assert pipeline.purge_stale_versions() == 0
    assert {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()} == set(preserved)


def test_replaced_tier_or_file_is_not_followed(tmp_path, monkeypatch):
    pipeline = thumbs.ThumbnailPipeline(tmp_path)
    stem = "v0_" + "ab" * 12 + ".webp"
    linked_dir = tmp_path / "thumb_sm"
    linked_file = tmp_path / "thumb_md" / stem
    (linked_dir / stem).write_bytes(b"outside")
    linked_file.write_bytes(b"linked")
    original = Path.lstat

    def linked(path, *args, **kwargs):
        # Simulate a junction and a file symlink without requiring Windows developer mode.
        if path == linked_dir:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        if path == linked_file:
            return SimpleNamespace(st_mode=stat.S_IFLNK)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", linked)
    assert pipeline.purge_stale_versions() == 0
    assert (linked_dir / stem).read_bytes() == b"outside" and linked_file.read_bytes() == b"linked"


def test_combined_quota_evicts_oldest_across_poster_gallery_and_asset(tmp_path):
    pipeline = thumbs.ThumbnailPipeline(tmp_path, max_cache_mb=1)
    size = 400 * 1024
    files = [tmp_path / tier / "photo.webp" for tier in ("gallery_w480/ab", "thumb_md", "asset_w480/cd")]
    for stamp, path in enumerate(files, 1000):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"g" * size)
        os.utime(path, (stamp, stamp))
    assert pipeline.enforce_lru_quota() == {
        "total_bytes_after": size * 2, "evicted_files": 1, "freed_bytes": size}
    assert not files[0].exists() and all(p.is_file() for p in files[1:])
