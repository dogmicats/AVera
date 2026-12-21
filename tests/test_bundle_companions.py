"""A small advertising video cannot inherit the identity of its enclosing work."""
from pathlib import Path
import pytest
from server.db.canonical import is_domain_companion
from server.providers.promotions import promotion_names
from test_subscription_inventory import api


def test_admission_uses_video_evidence_not_short_titles_or_their_neighbours():
    sites = {"甲乙abc.me.mp4", "丙丁xyz.cc.mp4", "ttt.me戊己.mp4"}
    films = {"视频1.mp4", "视频2.mp4", "直播日记.mp4", "猫咪游戏.mp4", "x.net@旅行.mp4",
             "EXAM-117 直播大秀 demo.cc.mp4", "直播大秀 demo.cc CD1.mp4",
             "扫码下载 第3集.mp4", "直播大秀 demo.cc 花絮.mp4", "扫码下载.strm"}
    assert promotion_names(films | sites) == sites
    assert not promotion_names(["旅行abc.me.mp4", "假日abc.me.mp4", "出游abc.me.mp4"])
    assert not promotion_names(["AI女友.mp4", "视频1.mp4"])
    assert "视频1.mp4" not in promotion_names(["AI女友.mp4", "成人色游.mp4", "男人必备.mp4", "视频1.mp4"])


@pytest.mark.parametrize("cloud", [False, True])
def test_scan_admission_before_hash_nfo_learning_and_publication(api, tmp_path, monkeypatch, cloud):
    from server.providers import local_dir
    from test_file_facts import library

    _, ctx = api
    root = tmp_path / "fixture"
    root.mkdir()
    ads = {"Ｄ ｅ ｍ ｏ 。ｃ ｏ ｍ.mp4", "線 上 美 女 聊 天 demo.cc.mp4",
           "立即下載遊戲.mp4", "产品无效可退.mp4", "app.cc 成人手游.mp4"}
    films = {"视频1.mp4", "视频2.mp4", "街角.mp4", "直播日常.mp4", "旅行.mp4", "扫码下载.mp4"}
    for name in ads | films:
        (root / name).write_bytes(b"same tiny clip")
    (root / "扫码下载.nfo").write_text("<movie><title>保留短片</title></movie>", encoding="utf8")
    with ctx.db.catalog_db() as c:
        library(c, "fixture", root, cloud)

    learned, published = [], []
    monkeypatch.setattr(ctx.local_provider.affix, "auto_discover_affixes", learned.extend)
    def fingerprint(path):
        assert path.name in films and not cloud
        return ""
    monkeypatch.setattr(local_dir, "compute_oshash", fingerprint)
    monkeypatch.setattr(local_dir, "probe_video_meta", lambda *a, **k: {})
    def scan(**kwargs):
        return ctx.local_provider.scan_library("fixture", root, is_cloud_mount=cloud,
                                                publish=published.extend, **kwargs)
    first = scan()
    assert first["scanned"] == len(films) and first["skipped_sidecar_files"] == len(ads)
    assert set(learned) == films
    assert len(published) == len(films)
    scan(prev_dir_mtimes=first["dir_mtimes"])
    scan(watch_files=[p.name for p in root.iterdir()])
    for name in ads:
        assert scan(subpath=name)["scanned"] == 0
    with ctx.db.catalog_db() as c:
        rows = c.execute("SELECT file_path FROM catalog_sources WHERE library_key='fixture'").fetchall()
        assert {Path(row[0]).name for row in rows} == films
    assert all((root / name).read_bytes() == b"same tiny clip" for name in ads | films)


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
