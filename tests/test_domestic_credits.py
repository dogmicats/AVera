"""Regression coverage for imports where an old actor named Com poisoned new credits."""
import json

import pytest

from server.domains.creators import CreatorMatchIndex, match_creators_for_path
from server.domains.credit_repair import address_credits, correct_address_credits
from server.domains.local_metadata import register_local_creators
from server.media.cn_parser import parse_cn_metadata, strip_ad_domains
from server.media.western_parser import parse_western_metadata
from test_cn_western_metadata_engine import _library, engine
from test_subscription_inventory import _catalog, _source, api


def actor(c, name, source="local_parser"):
    return c.execute(
        "INSERT INTO actors(canonical_name,creator_kind,profile_source,auto_match_enabled,updated_at) "
        "VALUES(?,'western_star',?,1,'')", (name, source),
    ).lastrowid


@pytest.mark.parametrize("address", ["Example.com", "www.MyHome.COM.CN", "Example．com", "Example。CC", "Example.info"])
def test_domain_inline_and_indexed(engine, address):
    db, _, _ = engine
    with db.catalog_db() as conn:
        for name in ("Com", "Example", "MyHome", "ExampleKit", "清和"):
            actor(conn, name)
        index = CreatorMatchIndex(conn)
        for cache in (None, index):
            assert not match_creators_for_path(conn, f"【{address}】/02.mp4", title=address, creator_index=cache)
            names = match_creators_for_path(
                conn, f"{address}/清和 @ExampleKit 02.mp4", title="Com", creator_index=cache,
            )
            assert set(names) == {"清和", "ExampleKit"}
        assert not register_local_creators(conn, {"actors": ["com", "www", "MP4"]}, "western", index)
    assert "等雨停。" in strip_ad_domains(f"{address} 等雨停。")
    assert not parse_cn_metadata(f"【{address}】/01.mp4")["actors"]
    assert not parse_western_metadata("Com - Dawn.mp4")["actors"]
    assert parse_western_metadata("Maya Combs - Dawn.mp4")["actors"] == ["Maya Combs"]


def test_domain_in_creator_folder_never_becomes_a_second_name(engine, tmp_path):
    db, provider, service = engine
    root = tmp_path / "ExampleKit"
    _library(db, root, "cn_selfie")
    with db.catalog_db() as c:
        actor(c, "Com")
        actor(c, "ExampleKit")
    p = root / "BlueCrew.com" / "@SeaWalker_8 晴天.mp4"
    p.parent.mkdir()
    p.write_bytes(b"synthetic video")
    provider.scan_library("library", root)
    service.reparse_non_jav_catalog("library")
    with db.catalog_db() as c:
        assert json.loads(c.execute("SELECT actors_json FROM catalog_items").fetchone()[0]) == ["SeaWalker_8"]
        assert [r[0] for r in c.execute("SELECT canonical_name FROM actors JOIN item_actors ia ON actors.id=ia.actor_id")] == ["SeaWalker_8"]
    assert not parse_cn_metadata("广告123.cc@这是一个相当长的收集推广文件夹~说明/1.mp4")["actors"]


def test_historical_fix_scoped_atomic_and_conservative(api):
    _, ctx = api
    ids = []
    cases = ("affected", "other-library", "manual", "lock", "two-sources", "not-domain", "explicit", "legacy")
    for name in cases:
        iid = _catalog(ctx, "FIX-" + name)
        ids.append(iid)
        _source(ctx, iid, name, library="secondary" if name == "other-library" else "sample")
        if name == "two-sources":
            _source(ctx, iid, "other")
    with ctx.db.catalog_db() as c:
        com = actor(c, "Com")
        net = actor(c, "Net", "manual")
        valid = actor(c, "SeaWalker")
        for name, iid in zip(cases, ids):
            personal = name == "manual"
            c.execute("UPDATE catalog_items SET content_type='cn_selfie',actors_json=? WHERE id=?",
                      (json.dumps(["SeaWalker", "Net" if personal else "Com"]), iid))
            c.executemany("INSERT INTO item_actors VALUES(?,?)", [(iid, valid), (iid, net if personal else com)])
            folder = "host.net" if personal else "host.com"
            rel = "Com/1.mp4" if name == "not-domain" else f"{folder}/{name}.mp4"
            c.execute("UPDATE catalog_sources SET rel_path=? WHERE item_id=?", (rel, iid))
        c.execute("UPDATE catalog_items SET locked_fields_json='[\"actors\"]' WHERE id=?", (ids[3],))
        c.execute("UPDATE catalog_items SET title='Com' WHERE id=?", (ids[6],))
        c.execute("UPDATE catalog_items SET legacy_metadata_id=42 WHERE id=?", (ids[7],))
        assert [p.item_id for p in address_credits(c)] == ids[:2]
        plan = address_credits(c, "sample")
        assert [p.item_id for p in plan] == ids[:1]
    with ctx.db.catalog_db() as c:
        with pytest.raises(ValueError):
            correct_address_credits(c, plan, "sample")
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE catalog_items SET locked_fields_json='[\"actors\"]' WHERE id=?", (ids[0],))
        with pytest.raises(ValueError):
            correct_address_credits(c, plan, "sample")
        c.rollback()
        c.execute("BEGIN IMMEDIATE")
        assert correct_address_credits(c, plan, "sample") == 1
        assert not address_credits(c, "sample")
        assert c.execute("SELECT actors_text FROM catalog_fts WHERE rowid=?", (ids[0],)).fetchone()[0] == "SeaWalker"
        assert c.execute("SELECT count(*) FROM item_actors WHERE actor_id=?", (valid,)).fetchone()[0] == len(ids)
        assert c.execute("SELECT COUNT(*) FROM actors WHERE id IN (?,?)", (com, net)).fetchone()[0] == 2
        assert len(address_credits(c)) == 1
        assert c.execute("SELECT COUNT(*) FROM item_actors").fetchone()[0] == len(ids) * 2 - 1
        c.rollback()
        assert address_credits(c, "sample") == plan


@pytest.mark.parametrize("prefix", [
    "guochan2048.com", "MD-203.CC", "www.MD-203．com", "91cm135。vip", "【XK-123.top】",
])
def test_numbered_host_cannot_supply_a_studio_identity(prefix):
    from server.db.canonical import parse_media_identity
    from server.media.classifier import extract_cn_code

    assert not extract_cn_code(f"{prefix}-旅行记录")
    assert not parse_cn_metadata(f"片库/{prefix}/小路.mp4", "片库")["cn_code"]
    assert parse_media_identity(f"海边 {prefix} 旅行记录.mp4").is_non_standard
    assert extract_cn_code(f"{prefix}-MD-0234 旅行") == "MD-0234"
    assert parse_cn_metadata(f"{prefix}-MD-0234 旅行.mp4")["cn_code"] == "MD-0234"
    assert parse_media_identity(f"{prefix}-旅行.mp4", "ABP-105").canonical_key == "ABP-105"


def test_studio_number_next_to_promotional_address_is_not_lost():
    from server.media.classifier import extract_cn_code

    for stem in ("MD-0234.Example.net", "MD-0234-Example.net", "Example.net@MD-0234", "MD-0234.1080p"):
        assert parse_cn_metadata(stem + ".mp4")["cn_code"] == "MD-0234"
        assert extract_cn_code(stem) == "MD-0234"
    assert extract_cn_code("GUOCHAN-2048_旅行") == "GUOCHAN-2048"


@pytest.mark.parametrize("category", ["", "cn", "cn_selfie"])
def test_scan_does_not_fold_unrelated_files_under_the_ad_site(engine, tmp_path, category):
    db, provider, _ = engine
    root = tmp_path / "collection"
    _library(db, root, category)
    for i in range(9):
        path = root / f"folder-{i % 5}" / f"guochan2048.com-风景记录第{i}段.mp4"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"sample" + bytes([i]) * (i + 1))
    for suffix in ("a", "b"):
        (root / f"guochan2048.com-MD-0234_{suffix}.mp4").write_bytes(suffix.encode())
    for _ in range(2):
        assert provider.scan_library("library", root)["ok"]
        with db.catalog_db() as c:
            groups = dict(c.execute(
                "SELECT i.canonical_key,COUNT(*) FROM catalog_items i "
                "JOIN catalog_sources s ON s.item_id=i.id GROUP BY i.id"
            ))
        assert len(groups) == 10
        assert groups["MD-0234"] == 2
        assert sum(groups.values()) == 11
        assert "GUOCHAN-2048" not in groups
