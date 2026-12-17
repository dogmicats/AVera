"""A small advertising video cannot inherit the identity of its enclosing work."""
from pathlib import Path
import pytest
from server.db.canonical import is_domain_companion
from test_subscription_inventory import api


@pytest.mark.parametrize("leaf,size,exclude", [
    ("demo.com.mp4", 11 * 1024**2, True),
    ("www.demo.net (2).MP4", 24000, True),
    ("DEMO-282.com.mp4", 14000, False),
    ("demo.com.mp4", 72 * 1024**2, False),
    ("demo.com-EXAM-117.mp4", 12000, False),
    ("demo.com@EXAM-117.mkv", 12000, False),
    ("EXAM-117-C.mp4", 9000, False),
    ("video.mp4", 1024, False),
    ("film.com.strm", 100, False),
])
def test_pure_host_and_numeric_package_only(leaf, size, exclude):
    assert is_domain_companion("/video/EXAM-117/" + leaf, size) == exclude
    assert is_domain_companion("X:\\video\\EXAM-117\\" + leaf, size) == exclude
    assert not is_domain_companion("/home/camera/" + leaf, size)


def test_mounted_bundle_ignores_auxiliary_file_without_opening(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / "mounted"
    folder = root / "EXAM-117"
    folder.mkdir(parents=True)
    companion = folder / "demo.com.mp4"
    companion.write_bytes(b"sidecar")
    real = folder / "demo.com@EXAM-117_restored.mp4"
    real.write_bytes(b"feature")
    original = root / "EXAM-117-C.mp4"
    original.write_bytes(b"first")
    reply = client.post("/api/v1/libraries", json=dict(
        name="Mounted",library_key="test-cloud",provider="local",root_path=str(root),
        is_cloud_mount=True,read_only=True,
    ))
    assert reply.is_success
    old_open = Path.open
    def guard(path, *args, **kwargs):
        assert path not in (real, companion, original), "a media file was opened while listing"
        return old_open(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path,"open",guard)
        for extra in ({}, {"subpath":folder.name,"watch_files":[companion.name, real.name]},
                      {"subpath":folder.name+"/"+companion.name}):
            result = ctx.local_provider.scan_library("test-cloud", root, is_cloud_mount=True, **extra)
            assert result["ok"]
            with ctx.db.catalog_db() as c:
                rows = c.execute("SELECT item_id,file_path,version_tags_json FROM catalog_sources "
                                 "WHERE library_key='test-cloud'").fetchall()
            assert len(rows) == 2 and len({r[0] for r in rows}) == 1
            assert {Path(r[1]).name for r in rows} == {real.name,original.name}
            assert sum("LTX" in r[2] for r in rows) == 1
    assert [p.read_bytes() for p in (original, real, companion)] == [b"first", b"feature", b"sidecar"]


def test_existing_false_source_is_repaired_only_with_exact_independent_backup(api, tmp_path):
    import sqlite3
    from tools import repair_video_companion as repair
    from test_download_center import indexed_file
    from test_subscription_inventory import _catalog

    _, ctx = api
    iid = _catalog(ctx, "EXAM-117")
    indexed_file(ctx, iid, "EXAM-117-C", library="local")
    main = indexed_file(ctx, iid, "EXAM-117/EXAM-117_restored", size=70_000_000)
    sid = indexed_file(ctx, iid, "EXAM-117/demo.com", size=2048)
    proof = repair.preview(ctx.db,sid)
    assert proof["siblings"] == 2
    with pytest.raises(ValueError):
        repair.preview(ctx.db,main)
    backup = tmp_path/"backup.sqlite"
    b = sqlite3.connect(backup)
    try:
        with ctx.db.catalog_db() as c:
            c.backup(b)
    finally:
        b.close()
    with pytest.raises(ValueError):
        repair.apply(ctx.db,sid,expected_digest="wrong",backup_path=backup)
    repair.apply(ctx.db,sid,expected_digest=proof["digest"],backup_path=backup)
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT count(*) FROM catalog_sources WHERE item_id=?", (iid,)).fetchone()[0] == 2
        assert c.execute("SELECT item_id FROM catalog_sources WHERE id=?", (main,)).fetchone()[0] == iid
    with sqlite3.connect(backup) as restored:
        assert restored.execute("SELECT count(*) FROM catalog_sources WHERE item_id=?", (iid,)).fetchone()[0] == 3
