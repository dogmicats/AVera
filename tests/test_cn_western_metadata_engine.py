"""Real NAS filenames through offline parsing, scans and lossless catalog repairs."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creator_enrichment import AutoCreatorBootstrapService, MetadataProvidersConfigService
from server.domains.creators import CreatorHubService, clean_selfie_filename
from server.media.cn_parser import parse_cn_metadata
from server.media.metadata_common import ascii_tag_matches
from server.media.western_parser import parse_western_metadata
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source
from server.providers.local_dir import LocalDirProvider


WESTERN = [
    ("Deeper.23.03.09.Nicole.Doshi.The.View.Episode.2.XXX.1080p.HEVC.x265.PRT.mp4", {"studio": "Deeper", "release_date": "2023-03-09", "actors": ["Nicole Doshi"], "title": "The View Episode 2", "series": "The View"}),
    ("Blacked.23.03.25.braylin.bailey.mp4", {"studio": "Blacked", "actors": ["Braylin Bailey"], "release_date": "2023-03-25"}),
    ("Deeper.Lena.Paul.sire.new.blonde.MILF.mp4", {"studio": "Deeper", "actors": ["Lena Paul"], "tags": ["MILF", "Blonde"]}),
    ("[PrimalFetish]Power Girl - Endless Shame.mp4", {"studio": "PrimalFetish"}),
    ("[MissaX] Save Me Daddy/Save Me Daddy.mp4", {"studio": "MissaX", "title": "Save Me Daddy"}),
    ("Lana Rhoades & Leah Gotti - [Blacked] [1080p.10bit.x265.HEVC].mkv", {"actors": ["Lana Rhoades", "Leah Gotti"], "studio": "Blacked"}),
    ("Rebecca Volpetti -- @PornWorld -- GP2562 -- 2023-01-23 [1080p, x265].mp4", {"actors": ["Rebecca Volpetti"], "studio": "PornWorld", "release_date": "2023-01-23"}),
    ("BackRoomCastingCouch - Veronica - Stunninig Athlete's Anal Audition Nov 7 2022 1080p.mp4", {"actors": ["Veronica"], "studio": "BackRoomCastingCouch", "release_date": "2022-11-07", "title": "Stunninig Athlete's Anal Audition", "tags": ["Anal", "Casting"]}),
    ("Avery Cristy - The View Ep 4.mp4", {"actors": ["Avery Cristy"], "title": "The View Ep 4", "series": "The View"}),
    ("Jessica Marie - DickDrainers (Oct 11 2022).mp4", {"actors": ["Jessica Marie"], "studio": "DickDrainers", "release_date": "2022-10-11"}),
    ("Mandy Flores - Wonder Woman Whore.mp4", {"actors": ["Mandy Flores"], "title": "Wonder Woman Whore"}),
    ("Belle Delphine OnlyFans.mp4", {"actors": ["Belle Delphine"], "studio": "OnlyFans"}),
    ("InvadingUranus1080/Rebel Rhyder/rebel1080.mp4", {"actors": ["Rebel Rhyder"], "series": "InvadingUranus"}),
    ("InvadingUranus1080/Emma Hix/emma1080.mp4", {"actors": ["Emma Hix"], "series": "InvadingUranus"}),
    ("Rainbowslut - Harley Quinn Anal Badass Cosplay(1080p)[TheRatBastards]/1080P_8000K_266540422.mp4", {"actors": ["Rainbowslut"], "title": "Harley Quinn Anal Badass Cosplay", "tags": ["Anal", "Cosplay"]}),
    ("BackroomCastingCouch - Cheri - Best Interview I've Ever Had 10.10.2022 720p.mp4", {"actors": ["Cheri"], "studio": "BackRoomCastingCouch", "title": "Best Interview I've Ever Had", "release_date": "2022-10-10"}),
    ("Blacked.23.03.25.braylin.bailey_hls_1080p.mp4", {"studio": "Blacked", "actors": ["Braylin Bailey"]}),
    ("Avery Cristy - Very Small 18Yo AI Upscale 2160p.mp4", {"actors": ["Avery Cristy"], "title": "Very Small 18Yo", "tags": ["AI Upscale"]}),
    ("Suicide Squad 1080p/Blacked.23.03.25.braylin.bailey.mp4", {"studio": "Blacked", "actors": ["Braylin Bailey"]}),
    ("Deeper.09.03.2023.Nicole.Doshi.The.View.Ep.2.mp4", {"release_date": "2023-03-09", "actors": ["Nicole Doshi"]}),
]
CN = [
    ("[ThZu.Cc]天美传媒TMY0032寸止挑战7瑜伽性解放.mp4", {"cn_code": "TMY-0032", "studio": "天美传媒", "upgraded_content_type": "cn_studio", "title": "寸止挑战7 瑜伽性解放"}),
    ("【HongKongDoll】玩偶姐姐/香港网红极品美少女【HongKongDoll】玩偶姐姐 - 一日女友的漂亮姐姐（中篇）...mp4", {"creator_name": "HongKongDoll", "creator_aliases": ["玩偶姐姐"], "platform": "onlyfans", "actors": ["HongKongDoll"], "title": "一日女友的漂亮姐姐（中篇）..."}),
    ("Onlyfans-nana_taipei-Collection/28-未亡人上门追债 以身肉偿.mp4", {"creator_name": "nana_taipei", "creator_aliases": ["娜娜"], "platform": "onlyfans", "actors": ["nana_taipei"], "title": "未亡人上门追债 以身肉偿"}),
    ("娜娜nana_taipei8.11-油亮肥臀过膝肉丝OF版.mp4", {"creator_name": "nana_taipei", "creator_aliases": ["娜娜"], "platform": "onlyfans", "title": "油亮肥臀过膝肉丝OF版", "tags": ["肉丝", "OnlyFans"]}),
    ("-极品反差婊美女~Mr.rich~酒店调教/kcf9.com-1.mp4", {"creator_name": "Mr.rich", "actors": ["Mr.rich"], "tags": ["反差", "酒店", "调教"]}),
    ("-极品反差婊美女~Mr.rich~酒店调教/1.mp4", {"creator_name": "Mr.rich", "actors": ["Mr.rich"]}),
    ("-极品反差婊美女~Mr.rich~酒店调教/video1.mp4", {"creator_name": "Mr.rich", "actors": ["Mr.rich"]}),
    ("[ThZu.Cc]探花郎李寻欢02-26甜甜女孩似初恋.mp4", {"creator_name": "探花郎李寻欢", "tags": ["探花"], "title": "甜甜女孩似初恋"}),
    ("TMY-0032/01.mp4", {"cn_code": "TMY-0032", "studio": "天美传媒", "upgraded_content_type": "cn_studio"}),
    ("MD-0234_厂牌.mp4", {"cn_code": "MD-0234", "studio": "麻豆传媒"}),
    ("91CM-100_厂牌.mp4", {"cn_code": "91CM-100", "studio": "91制片厂"}),
    ("MSD-120_厂牌.mp4", {"cn_code": "MSD-120", "studio": "麻豆传媒"}),
]


def _assert_metadata(actual, expected):
    for key, value in expected.items():
        if key == "tags":
            assert set(value) <= set(actual[key]), actual
        else:
            assert actual[key] == value, (key, actual)


@pytest.fixture
def engine(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    creators = CreatorHubService(db)
    cfg = MetadataProvidersConfigService(db)
    service = AutoCreatorBootstrapService(db, creators, cfg, tmp_path / "assets")
    return db, LocalDirProvider(db), service


def _library(db, root, ct, key="library"):
    root.mkdir(parents=True, exist_ok=True)
    now = utc_now_iso()
    with db.catalog_db() as conn:
        conn.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) VALUES(?,?,'local',?,?,?,?)", (key, ct, str(root), json.dumps({"default_content_type": ct}), now, now))


@pytest.mark.parametrize("filename,expected", WESTERN)
def test_western_parser_scan_and_reparse(engine, tmp_path, monkeypatch, filename, expected):
    db, provider, service = engine
    root = tmp_path / "western"
    _library(db, root, "western")
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(filename.encode("utf-8") * 3)
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: pytest.fail("offline parsing made a network request"))
    _assert_metadata(parse_western_metadata(path, root), expected)
    assert provider.scan_library("library", root)["scanned"] == 1
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items").fetchone()
        iid, good_key = row["id"], row["canonical_key"]
        assert good_key.startswith("FP-")
        assert row["has_metadata"] == 1
        actual = {**dict(row), "actors": json.loads(row["actors_json"]), "tags": json.loads(row["tags_json"])}
        _assert_metadata(actual, expected)
        assert conn.execute("SELECT COUNT(*) FROM item_actors WHERE item_id=?", (iid,)).fetchone()[0] == len(expected.get("actors", json.loads(row["actors_json"])))
        conn.execute("UPDATE catalog_items SET canonical_key='EMMA-1080', title='broken', studio='', actors_json='[]', tags_json='[\"OL\"]', release_date='', series='', has_metadata=0 WHERE id=?", (iid,))
        conn.execute("DELETE FROM item_actors WHERE item_id=?", (iid,))
    with db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'EMMA-1080',?)", (utc_now_iso(),))
        conn.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES(1,'EMMA-1080',123,900,?)", (utc_now_iso(),))
        conn.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,'EMMA-1080',5,?)", (utc_now_iso(),))
    for _ in range(2):
        assert service.reparse_non_jav_catalog()["reparsed_items"] == 1
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert row["canonical_key"] == good_key
        assert row["has_metadata"] == 1
        assert "OL" not in json.loads(row["tags_json"])
        _assert_metadata({**dict(row), "actors": json.loads(row["actors_json"]), "tags": json.loads(row["tags_json"])}, expected)
        for name in expected.get("actors", []):
            assert conn.execute("SELECT creator_kind FROM actors WHERE canonical_name=?", (name,)).fetchone()[0] == "western_star"
        fts = conn.execute("SELECT * FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()
        assert fts["canonical_key"] == good_key
        assert fts["title"] == row["title"]
    with db.user_db() as conn:
        assert conn.execute("SELECT canonical_key FROM favorites").fetchone()[0] == good_key
        assert conn.execute("SELECT position FROM history WHERE canonical_key=?", (good_key,)).fetchone()[0] == 123
        assert conn.execute("SELECT score FROM user_ratings WHERE canonical_key=?", (good_key,)).fetchone()[0] == 5


@pytest.mark.parametrize("filename,expected", CN)
def test_cn_parser_scan_and_reparse(engine, tmp_path, monkeypatch, filename, expected):
    db, provider, service = engine
    root = tmp_path / "国产"
    _library(db, root, "cn_selfie")
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(filename.encode("utf-8"))
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: pytest.fail("network request"))
    _assert_metadata(parse_cn_metadata(path, root), expected)
    assert provider.scan_library("library", root)["scanned"] == 1
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items").fetchone()
        iid, key = row["id"], row["canonical_key"]
        assert row["has_metadata"] == 1
        assert "OL" not in json.loads(row["tags_json"])
        if expected.get("cn_code"):
            assert key == expected["cn_code"]
            assert row["content_type"] == "cn_studio"
            assert row["studio"] == expected["studio"]
        if expected.get("creator_name"):
            actor = conn.execute("SELECT * FROM actors WHERE canonical_name=?", (expected["creator_name"],)).fetchone()
            assert set(expected.get("creator_aliases", [])) <= set(json.loads(actor["aliases_json"]))
            assert actor["platform"] == expected.get("platform", "")
            assert conn.execute("SELECT 1 FROM item_actors WHERE item_id=? AND actor_id=?", (iid, actor["id"])).fetchone()
        conn.execute("UPDATE catalog_items SET canonical_key='HLS-1080', title='', studio='', actors_json='[]', tags_json='[\"OL\"]',has_metadata=0 WHERE id=?", (iid,))
        conn.execute("DELETE FROM item_actors WHERE item_id=?", (iid,))
    assert service.reparse_non_jav_catalog()["reparsed_items"] == 1
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert row["canonical_key"] == key
        assert "OL" not in json.loads(row["tags_json"])
        _assert_metadata({**dict(row), "actors": json.loads(row["actors_json"]), "tags": json.loads(row["tags_json"])}, {k: v for k, v in expected.items() if k in ("title", "studio", "actors", "tags")})


@pytest.mark.parametrize("tag", ["OL", "JK", "VR", "ASMR", "NTR", "POV", "MILF", "BDSM", "COS", "OF", "DP", "BJ", "AI"])
def test_ascii_tag_boundaries(tag):
    assert ascii_tag_matches(tag, f"中文{tag}_12")
    assert not ascii_tag_matches(tag, f"a{tag}b")
    assert "OL" not in clean_selfie_filename("HongKongDoll OnlyFans", "Onlyfans-nana_taipei-Collection")["tags"]


def test_library_root_never_inherited():
    assert not parse_western_metadata("/media/Emma Hix/rebel1080.mp4", "/media/Emma Hix")["actors"]
    assert not parse_cn_metadata("/国产/【HongKongDoll】玩偶姐姐/1.mp4", "/国产/【HongKongDoll】玩偶姐姐")["actors"]
    assert not parse_western_metadata("/outside/Emma Hix/1.mp4", "/media")["actors"]


def test_enrich_offline_baseline_locks_and_tls_guidance(engine, tmp_path):
    db, _, service = engine
    root = tmp_path / "offline"
    _library(db, root, "western")
    path = root / WESTERN[0][0]
    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key="HAD-010", title="手动标题", actors=["Locked Actor"], tags=["手动标签"], content_type="western")
        conn.execute("UPDATE catalog_items SET locked_fields_json=? WHERE id=?", (json.dumps(["title", "actors", "tags"]), iid))
        upsert_catalog_source(conn, item_id=iid, provider="local", external_id=canonical_source_path(path), file_path=canonical_source_path(path), library_key="library")
    calls = []
    def offline(request):
        calls.append(request)
        raise httpx.ConnectError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred", request=request)
    service._transport = httpx.MockTransport(offline)
    service.providers_cfg.update_config({"stashdb_api_key": "test-only", "fansdb_api_key": "test-only", "tpdb_api_key": "test-only"})
    assert service.enrich_item_non_jav(iid)["ok"]
    assert calls, "online registries must still be attempted"
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert row["studio"] == "Deeper"
        assert row["release_date"] == "2023-03-09"
        assert row["title"] == "手动标题"
        assert json.loads(row["actors_json"]) == ["Locked Actor"]
        assert json.loads(row["tags_json"]) == ["手动标签"]
        assert not conn.execute("SELECT id FROM actors WHERE canonical_name='Nicole Doshi'").fetchone()
    for name in ("stashdb", "fansdb", "tpdb", "bangumi", "dlsite"):
        response = service.test_provider(name)
        assert "直连被重置（TLS EOF）" in response["results"][0]["message"]
        assert "刮削代理" in response["results"][0]["message"]


def test_creator_aliases_link_every_work_and_bootstrap(engine, tmp_path):
    db, provider, service = engine
    root = tmp_path / "国产"
    _library(db, root, "cn_selfie")
    for i, (folder, name) in enumerate([("【HongKongDoll】玩偶姐姐", "1.mp4"), ("【HongKongDoll】玩偶姐姐", "2.mp4"), ("Onlyfans-nana_taipei-Collection", "1.mp4"), ("Onlyfans-nana_taipei-Collection", "2.mp4")]):
        path = root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([i + 1]) * 30)
    provider.scan_library("library", root)
    result = service.auto_bootstrap_creators(run_external_enrich=False, run_llm_normalize=False, run_yunet_avatars=False)
    assert result["reparsed_items"] == 4
    with db.catalog_db() as conn:
        for name, alias in (("HongKongDoll", "玩偶姐姐"), ("nana_taipei", "娜娜")):
            row = conn.execute("SELECT * FROM actors WHERE canonical_name=?", (name,)).fetchone()
            assert alias in json.loads(row["aliases_json"])
            assert conn.execute("SELECT COUNT(*) FROM item_actors WHERE actor_id=?", (row["id"],)).fetchone()[0] == 2


@pytest.mark.parametrize("content_type", ["western", "cn_selfie", "anime", "comic_3d", "clip"])
def test_cloud_and_empty_keys_are_full_path_fingerprints(engine, tmp_path, monkeypatch, content_type):
    db, provider, _ = engine
    root = tmp_path / "library"
    _library(db, root, content_type)
    for folder in ("a/scene", "b/scene"):
        path = root / folder / "Emma1080.mp4"
        path.parent.mkdir(parents=True)
        path.touch()
    monkeypatch.setattr("server.providers.local_dir.compute_oshash", lambda *a: pytest.fail("cloud media read"))
    monkeypatch.setattr("server.providers.local_dir.probe_video_meta", lambda *a, **k: pytest.fail("cloud probe"))
    provider.scan_library("library", root, is_cloud_mount=True)
    with db.catalog_db() as conn:
        keys = [r[0] for r in conn.execute("SELECT canonical_key FROM catalog_items")]
        assert len(keys) == len(set(keys)) == 2
        assert all(key.startswith("FP-") for key in keys)


@pytest.mark.parametrize("bad_key", ["HAD-010", "OCT-011", "HLS-1080", "SMALL-018", "EMMA-1080", "REBEL-1080", "KENZIE-1080", "ADIRA-1080", "SQUAD-1080"])
def test_legacy_jav_classification_and_group_memory_repaired_without_mount_reads(engine, tmp_path, monkeypatch, bad_key):
    db, _, service = engine
    root = tmp_path / "missing_media"
    _library(db, root, "western")
    path = root / "InvadingUranus1080/Emma Hix/emma1080.mp4"
    now = utc_now_iso()
    with db.catalog_db() as conn:
        iid = upsert_catalog_item(conn, canonical_key=bad_key, content_type="jav")
        upsert_catalog_source(conn, item_id=iid, provider="local", external_id=str(path), file_path=str(path), library_key="library")
        conn.execute("INSERT INTO smart_groups(group_key,name,include_keys_json,exclude_keys_json,created_at,updated_at) VALUES('pinned','pinned',?,?,?,?)", (json.dumps([bad_key]), json.dumps([bad_key]), now, now))
    monkeypatch.setattr(Path, "stat", lambda *a, **k: pytest.fail("reparse must not touch unavailable media"))
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: pytest.fail("network request"))
    assert service.reparse_non_jav_catalog("another-library")["reparsed_items"] == 0
    assert service.reparse_non_jav_catalog("library")["reparsed_items"] == 1
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM catalog_items WHERE id=?", (iid,)).fetchone()
        assert row["content_type"] == "western"
        assert row["canonical_key"].startswith("FP-")
        assert json.loads(row["actors_json"]) == ["Emma Hix"]
        group = conn.execute("SELECT include_keys_json,exclude_keys_json FROM smart_groups").fetchone()
        assert json.loads(group[0]) == json.loads(group[1]) == [row["canonical_key"]]


def test_rescan_preserves_registry_metadata_and_studio_codes_do_not_hash_merge(engine, tmp_path):
    db, provider, _ = engine
    root = tmp_path / "cn"
    _library(db, root, "cn_selfie")
    for filename in ("TMY-0032.mp4", "MD-0234.mp4"):
        (root / filename).write_bytes(b"identical-test-media")
    assert provider.scan_library("library", root)["items_upserted"] == 2
    with db.catalog_db() as conn:
        assert {r[0] for r in conn.execute("SELECT canonical_key FROM catalog_items")} == {"TMY-0032", "MD-0234"}
        conn.execute("UPDATE catalog_items SET title='Official title',studio='Official studio',external_ids_json='{\"tpdb\":\"scene-1\"}' WHERE canonical_key='TMY-0032'")
    provider.scan_library("library", root)
    with db.catalog_db() as conn:
        row = conn.execute("SELECT title,studio FROM catalog_items WHERE canonical_key='TMY-0032'").fetchone()
        assert tuple(row) == ("Official title", "Official studio")


def test_open_registry_upgrade_preserves_offline_creator_and_search_index(engine, tmp_path):
    db, provider, service = engine
    root = tmp_path / "western"
    _library(db, root, "western")
    (root / WESTERN[0][0]).write_bytes(b"metadata-online-test")
    provider.scan_library("library", root)
    with db.catalog_db() as conn:
        iid = conn.execute("SELECT id FROM catalog_items").fetchone()[0]
        actor_id = conn.execute("SELECT id FROM actors WHERE canonical_name='Nicole Doshi'").fetchone()[0]
    def registry(request):
        return httpx.Response(200, json={"data": {"findScenesByFingerprints": [{"id": "scene-1", "title": "Official scene title", "studio": {"name": "Deeper"}, "release_date": "2023-03-09", "performers": [{"performer": {"id": "performer-1", "name": "Nicole Doshi", "aliases": ["Nicole D"]}}]}]}})
    service.providers_cfg.update_config({"stashdb_api_key": "test-only"})
    service._transport = httpx.MockTransport(registry)
    result = service.enrich_item_non_jav(iid)
    assert result["matched"] and result["provider"] == "stashdb"
    with db.catalog_db() as conn:
        row = conn.execute("SELECT * FROM actors WHERE id=?", (actor_id,)).fetchone()
        assert row["profile_source"] == "stashdb"
        assert "Nicole D" in json.loads(row["aliases_json"])
        assert conn.execute("SELECT title FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0] == "Official scene title"
    # Offline reparsing cannot downgrade a successful open-registry upgrade.
    service.reparse_non_jav_catalog()
    provider.scan_library("library", root)
    with db.catalog_db() as conn:
        assert conn.execute("SELECT title FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == "Official scene title"
