"""LTX denotes a particular source, not an entire work or a folder."""
import json
from pathlib import Path

import pytest

from server.db.canonical import extract_version_tags, parse_media_identity
from server.db.connection import DatabaseManager, SchemaUpgradeError, utc_now_iso
from server.db.ltx import has_ltx_filename, repair_ltx_tags
from server.db.schema import CATALOG_MIGRATIONS
from server.ingest.sniffer import parse_resource_links
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.scraper.organizer import build_version_suffix
from test_subscription_inventory import api


@pytest.mark.parametrize("filename", [
    "ARC-170_LTX.mp4", "[LTX]ARC-170.HD_restored（有水印）.mp4",
    "ARC-170【LTX无码破解】.mkv", "ARC-170-LtX高清破解.mp4", "ARC-170-Ultx.mp4",
    "ARC-170_restored_wmLTX.mp4", "ARC-170_restoredLTX.mp4", "ARC-170_LTX(1).mp4",
    "ARC-170LTX.mp4", "ARC-170-LTX2.3.mp4", "ARC-170-LTXV.mp4", "ARC-170_ＬＴＸ.mp4",
    "ARC-170_restored.mp4", "ARC-170_RESTORED_WM(2).mp4",
    "ARC-170.HD_restored.mkv", "ARC-170.HD_restored水印.mp4", "ARC-170.restored_wm.mp4",
    "ARC-170_restored_2025-03-17_09-20-41_wm.mp4", "ARC-170字幕LTX_restored.mp4",
    "ARC-1700.11.2LtX.mp4", "ARC-1700.11.2LtX_4K.mp4",
])
def test_filename_versions_keep_identity(filename):
    result = parse_media_identity(filename)
    assert result.canonical_key == "ARC-170"
    assert result.version_tags.count("LTX") == 1
    assert "LTX" in extract_version_tags(filename)
    assert "LTX" in build_version_suffix(result.version_tags)


@pytest.mark.parametrize("name", [
    "ARC-170-UC.mp4", "ARC-170-U.mp4", "ARC-170-无码破解.mp4", "ARC-170无水印.mp4",
    "ARC-170_破解.mp4", "ARC-170-4K.mp4", "ARC-170_LEAKED.mkv",
    "ARC-170_restoredness.mkv", "ARC-170_restored_artwork.mp4", "ARC-170-XLTXPro.mp4",
    "ARC-170_LTXpress.mp4", "/LTX/ARC-170.mp4", r"Z:\ARC-170_restored\ARC-170.mp4",
    "The restored city.mp4", "Movie.1995.restored.mp4",
    "https://example.invalid/x.mp4?x=ARC-170_LTX.mp4",
])
def test_other_editions_are_not_ltx(name):
    assert not has_ltx_filename(name)
    if "://" not in name:
        assert "LTX" not in parse_media_identity(name).version_tags


def test_resource_and_organizer_keep_the_same_edition():
    uri = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=ARC-170-UC.HD_restored.mp4"
    result, = parse_resource_links(uri, "ARC-170")
    assert set(result["badges"]) >= {"LTX", "中字"}
    source = parse_media_identity("ARC-170-UC-LTX-CD2.mp4")
    final = "ARC-170" + build_version_suffix(source.version_tags) + "-CD2.mp4"
    reread = parse_media_identity(final)
    assert reread.disc_part == source.disc_part == "CD2"
    assert set(reread.version_tags) >= {"LTX", "中字"}
    assert build_version_suffix(["破解", "中字"]) == "-UC"


def register(db: DatabaseManager):
    with db.catalog_db() as c:
        c.execute("INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                  "VALUES('ltxTest','Lab','local','/offline',?,?)", (utc_now_iso(), utc_now_iso()))
        ids = []
        for n in range(170, 173):
            key = f"ARC-{n}"
            iid = upsert_catalog_item(c, canonical_key=key, title=key, number=key)
            ids.append(iid)
            upsert_catalog_source(c, item_id=iid, provider="local", library_key="ltxTest",
                                  file_path=f"/offline/{key}-UC.mp4", version_tags=["中字", "4K"])
            if n != 172:
                upsert_catalog_source(c, item_id=iid, provider="local", library_key="ltxTest",
                                      file_path=f"/offline/{key}_restored_wm.mp4",
                                      version_tags=["4K"] if n == 171 else [], has_external_sub=n == 171,
                                      media_info={"zh_subtitle": True} if n == 171 else {})
    return ids


def test_v8_repair_is_additive_idempotent_and_does_not_scan(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backup")
    db.init_and_migrate(catalog_migrations=[m for m in CATALOG_MIGRATIONS if m[0] <= 8])
    register(db)
    with db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET version_tags_json=?,is_online=0 WHERE file_path LIKE '%restored%'", ('["4K","custom"]',))
        before = [tuple(row) for row in c.execute("SELECT id,item_id,file_path,is_online,updated_at FROM catalog_sources")]
    db.init_and_migrate()
    with db.catalog_db() as c:
        assert before == [tuple(row) for row in c.execute("SELECT id,item_id,file_path,is_online,updated_at FROM catalog_sources")]
        for p, tags in c.execute("SELECT file_path,version_tags_json FROM catalog_sources"):
            assert json.loads(tags) == (["4K", "custom", "LTX"] if "restored" in p else ["4K", "中字"])
        assert repair_ltx_tags(c) == 0


def test_repair_rolls_back_after_interruption(tmp_path, monkeypatch):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backup")
    db.init_and_migrate(catalog_migrations=[m for m in CATALOG_MIGRATIONS if m[0] <= 8])
    register(db)
    with db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET version_tags_json='[]'")
    def fail_after_change(c):
        assert repair_ltx_tags(c) == 2
        raise ValueError("power loss")
    monkeypatch.setattr("server.db.connection.repair_ltx_tags", fail_after_change)
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate()
    with db.catalog_db() as c:
        assert c.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 8
        assert not c.execute("SELECT 1 FROM catalog_sources WHERE version_tags_json!='[]'").fetchone()


def test_browse_and_saved_filters_cannot_join_marks_across_files(api):
    client, ctx = api
    work, _, _ = register(ctx.db)
    ctx.query_builder.invalidate_catalog()

    def browse(**kwargs):
        response = client.get("/api/user/browse", params=kwargs)
        assert response.is_success
        return {r.get("number") or r.get("canonical_key") for r in response.json()["items"]}

    assert browse(marks="LTX") == {"ARC-170", "ARC-171"}
    assert browse(mosaic="ltx") == {"ARC-170", "ARC-171"}
    assert browse(mosaic="ltx", sub="0") == {"ARC-170"}
    assert browse(marks="LTX,4K") == {"ARC-171"}
    assert browse(marks="LTX,中字") == {"ARC-171"}
    flt = {"marks": ["LTX", "中字"]}
    assert client.post("/api/v1/groups/preview", json={"filter": flt}).json()["total"] == 1
    info = client.post("/api/v1/groups", json={"name": "高清标记", "filter": flt}).json()["group"]
    assert info["item_count"] == 1
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET has_external_sub=1, media_info_json=? WHERE item_id=? AND file_path LIKE '%restored%'",
                  ('{"zh_subtitle":true}', work))
    ctx.smart_groups.recompute_item(work)
    assert client.post("/api/v1/groups/recompute").is_success
    groups = client.get("/api/v1/groups").json()["items"]
    assert next(g for g in groups if g["group_key"] == info["group_key"])["item_count"] == 2


def test_ltx_online_and_location_are_checked_on_the_edition(api):
    client, ctx = api
    work, _, _ = register(ctx.db)
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0,rel_path='archive/clip.mp4' "
                  "WHERE item_id=? AND file_path LIKE '%restored%'", (work,))
        c.execute("UPDATE catalog_sources SET rel_path='standard/clip.mp4' WHERE file_path LIKE '%-UC.mp4'")
    ctx.query_builder.invalidate_catalog()

    def numbers(**params):
        r = client.get("/api/user/browse", params={"marks": "LTX", **params})
        assert r.is_success
        return {item["number"] for item in r.json()["items"]}

    assert numbers() == {"ARC-170", "ARC-171"}
    assert numbers(online_only=1) == {"ARC-171"}
    assert numbers(stock="online") == {"ARC-171"}
    assert numbers(folder_scopes="ltxTest:standard") == set()
    assert numbers(folder_scopes="ltxTest:archive") == {"ARC-170"}
    for extra, total in (({"online_only": True}, 1), ({"folder_scopes": ["ltxTest:standard"]}, 0)):
        res = client.post("/api/v1/groups/preview", json={"filter": {"marks": ["LTX"], **extra}})
        assert res.json()["total"] == total


@pytest.mark.parametrize("name, extra", [
    ("ARC-170-LTX-4K60fps.mp4", "4K"),
    ("ARC-170_4K60插帧_LTX(1).mp4", "4K"),
    ("ARC-170-LTX-C(1).mkv", "中字"),
    ("ARC-170.HD_restored-C（2）.mkv", "中字"),
    ("ARC-170_LTX4K.mp4", "4K"),
])
def test_edition_keeps_same_file_rate_and_numbered_copy_tags(name, extra):
    result = parse_media_identity(name)
    assert result.canonical_key == "ARC-170"
    assert set(result.version_tags) >= {"LTX", extra}


def test_existing_ltx_with_missing_rate_is_repaired_only_once(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backup")
    db.init_and_migrate()
    with db.catalog_db() as c:
        iid = upsert_catalog_item(c, canonical_key="ARC-170")
        upsert_catalog_source(c, item_id=iid, provider="local", library_key="test",
                              file_path="/test/ARC-170_4K60插帧_LTX.mp4", version_tags=["当前"])
        c.execute("UPDATE catalog_sources SET version_tags_json=?", ('["当前","LTX"]',))
        assert repair_ltx_tags(c) == 1
        assert repair_ltx_tags(c) == 0
        assert json.loads(c.execute("SELECT version_tags_json FROM catalog_sources").fetchone()[0]) == ["当前", "LTX", "4K"]
