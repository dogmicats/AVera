"""Generated performer fixtures. Network tests are confined to a local mock transport."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import threading

import httpx
import pytest

from server.config import PathMapper, ProxyRouter
from server.db import actor_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains import actor_merge
from server.domains.creator_enrichment import AutoCreatorBootstrapService, MetadataProvidersConfigService
from server.domains.creators import CreatorHubService
from server.providers.base import upsert_catalog_item
from server.providers.emby_jellyfin import EmbyJellyfinProvider
from server.providers.legacy_amane import LegacyAmaneProvider
from server.providers.local_dir import LocalDirProvider
from server.scraper.adapters import ScrapedRawRecord
from server.scraper.engine import ScraperEngine
from server.scraper.rule_packs import RulePackManager


@pytest.fixture
def db(tmp_path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    return db


def actor(c, name, aliases=(), **fields):
    data = dict(canonical_name=name, aliases_json=json.dumps(aliases), updated_at=utc_now_iso(), **fields)
    return c.execute("INSERT INTO actors (" + ",".join(data) + ") VALUES (" +
                     ",".join("?" for _ in data) + ")", tuple(data.values())).lastrowid


def work(c, code, *cast):
    return upsert_catalog_item(c, canonical_key=code, number=code, title=code, actors=list(cast))


def people(db):
    with db.catalog_db() as c:
        return {r["canonical_name"]: dict(r) for r in c.execute("SELECT * FROM actors ORDER BY id")}


def aliases(db, name):
    return set(json.loads(people(db)[name]["aliases_json"]))


def scrape(db, casts, *, persist=True, code="DEMO-311", **mismatch):
    rules = RulePackManager(db)
    order = ["first", "second", "third"]
    rules.active["field_priority"] = {"actors": order}
    engine = ScraperEngine(db, rules, ProxyRouter(), adapters=[])
    with db.catalog_db() as c:
        for n, names in enumerate(casts):
            row = dict(canonical_key=code, source_id=order[n], number=code,
                       actors=names, release_date="2024-01-03", studio="Fixture", runtime_sec=7200)
            if n:
                row.update(mismatch)
            c.execute("INSERT OR REPLACE INTO scrape_raw_cache(source_id,canonical_key,payload_json,fetched_at) "
                      "VALUES(?,?,?,?)", (order[n], code, json.dumps(ScrapedRawRecord(**row).to_dict()), utc_now_iso()))
    return engine.recompute_from_cache(code, persist=persist)


def test_script_aliases_are_indexed_across_all_four_writers(db, tmp_path):
    assert all(actor_identity.key(a) == actor_identity.key(b)
               for a, b in ["瀬濑", "遙遥", "澤泽", "櫻樱", "繪绘", "廣广", "邊边"])
    main, alias = "青瀬繪遙", "青濑绘遥"
    assert scrape(db, [[main]])["ok"]
    root = tmp_path / "features"
    root.mkdir()
    (root / "DEMO-123.mp4").write_bytes(b"test"*1024)
    (root / "DEMO-123.nfo").write_text(
        "<movie><title>Fixture</title><actor><name>"+alias+"</name></actor></movie>", encoding="utf8")
    assert LocalDirProvider(db).scan_library("test", root)["scanned"] == 1
    def emby(req):
        assert req.url.host == "library.invalid"
        if req.url.path == "/Users":
            return httpx.Response(200, json=[dict(Id="1", Name="test")])
        return httpx.Response(200, json=dict(Items=[dict(Id="demo", Name="DEMO-124", Path="/fixture/DEMO-124.mp4",
            People=[dict(Type="Actor", Name="青瀬绘遙"), dict(Type="Director", Name="其他导演")])], TotalRecordCount=1))
    bridge = EmbyJellyfinProvider(db, ProxyRouter(), PathMapper(), transport=httpx.MockTransport(emby))
    bridge.sync_library(library_key="bridge", base_url="https://library.invalid", api_key="", import_user_state=False)
    source = tmp_path / "old.db"
    with closing(sqlite3.connect(source)) as c:
        c.executescript("CREATE TABLE metadata(id INTEGER,number TEXT,title TEXT,actors TEXT);"
                        "CREATE TABLE actors(id INTEGER,name TEXT,birthday TEXT);")
        c.execute("INSERT INTO metadata VALUES(1,'DEMO-125','Fourth',?)", (json.dumps(["青濑繪遥"]),))
        c.execute("INSERT INTO actors VALUES(1,'青濑繪遥','1990-11-02')")
        c.commit()
    original = source.read_bytes()
    for _ in range(2):
        LegacyAmaneProvider(db).import_catalog(source)
    assert source.read_bytes() == original
    assert set(people(db)) == {main}
    assert aliases(db, main) == {alias, "青瀬绘遙", "青濑繪遥"}
    assert people(db)[main]["birthday"] == "1990-11-02"
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*),COUNT(DISTINCT actor_id) FROM item_actors").fetchone()[:] == (4, 1)
        assert all(json.loads(r[0]) == [main] for r in c.execute("SELECT actors_json FROM catalog_items"))


def test_shared_alias_or_cocredits_never_pick_the_larger_profile(db):
    with db.catalog_db() as c:
        actor(c, "测试甲一", ["共用译名"])
        actor(c, "测试乙二", ["共用译名"])
        for i in range(3):
            work(c, f"DEMO-{i}", "测试甲一")
        work(c, "DEMO-004", "共用译名")
        work(c, "DEMO-005", "青瀬遥", "青濑遥")
    assert set(people(db)) == {"测试甲一", "测试乙二", "共用译名", "青瀬遥", "青濑遥"}
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM item_actors i JOIN catalog_items w ON w.id=i.item_id "
                         "WHERE w.canonical_key='DEMO-005'").fetchone()[0] == 2


def test_learn_one_remaining_pair_and_respect_other_credits(db):
    main, alias = "青岬かな", "青岬佳奈"
    with db.catalog_db() as c:
        actor(c, "星河澤子", ["星河旧名"])
    casts = [[main, "星河澤子"], ["星河旧名", alias]]
    scrape(db, casts, persist=False)
    assert main not in people(db)
    for _ in range(2):
        scrape(db, casts)
    assert aliases(db, main) == {alias}
    with db.catalog_db() as c:
        work(c, "DEMO-333", alias)
    assert alias not in people(db)
    assert set(people(db)) == {main, "星河澤子"}


@pytest.mark.parametrize("other,edits", [
    ([["青岬佳奈", "另一人"]], {}), ([["无关人物"]], {}), ([["青岬另一"]], {"studio": "Different"}),
    ([["青岬佳奈"]], {"number": "DEMO-987"}), ([["青岬佳奈"]], {"release_date": "2022-01-01"}),
    ([["青岬佳奈"]], {"runtime_sec": 450}), ([["青岬佳奈"], ["青岬佳奈", "青岬かな"]], {}),
    ([["青岬佳奈"], ["青岬小诗"]], {}), ([["青岬佳奈"]], {"source_id": "first"}),
])
def test_do_not_learn_conflicting_or_incomplete_cast(db, other, edits):
    scrape(db, [["青岬かな"], *other], **edits)
    assert not aliases(db, "青岬かな")


def test_same_count_does_not_mean_the_saved_cast_is_the_reference(db):
    from server.scraper.actor_aliases import learn
    from server.scraper.normalizer import NormalizedMetadata
    with db.catalog_db() as c:
        iid = work(c, "DEMO-410", "晴海ゆき")
        primary = ScrapedRawRecord(source_id="first", canonical_key="DEMO-410", actors=["第三位主演"])
        second = ScrapedRawRecord(source_id="second", canonical_key="DEMO-410", actors=["晴海由纪"])
        merged = NormalizedMetadata(canonical_key="DEMO-410", number="DEMO-410", actors=["晴海ゆき"],
                                    field_sources={"actors": "first"})
        assert not learn(c, iid, merged, {"first": primary, "second": second}, utc_now_iso())
    assert not aliases(db, "晴海ゆき")


def test_stage_name_requires_a_different_work_or_a_bound_identity(db):
    casts = [["晴海ゆき"], ["旧剧团艺名"]]
    for _ in range(2):
        scrape(db, casts, code="DEMO-411")
    assert not aliases(db, "晴海ゆき")
    scrape(db, casts, code="DEMO-412")
    assert aliases(db, "晴海ゆき") == {"旧剧团艺名"}
    with db.catalog_db() as c:
        actor(c, "雨森ひな", external_ids_json='{"wikidata":"Q999"}')
        actor(c, "旧团体成员", bio_json='{"provider_ids":{"WikidataID":"Q999"}}')
    scrape(db, [["雨森ひな"], ["旧团体成员"]], code="DEMO-413")
    assert "旧团体成员" not in people(db) and "旧团体成员" in aliases(db, "雨森ひな")


def test_replaced_or_disputed_credits_cannot_confirm_a_name(db):
    casts = [["晴海ゆき"], ["旧剧团艺名"]]
    scrape(db, casts, code="DEMO-414")
    scrape(db, [["别的演员"], ["第三位演员"]], code="DEMO-414")
    scrape(db, casts, code="DEMO-415")
    assert not aliases(db, "晴海ゆき")
    scrape(db, [["另一位演员"], ["旧剧团艺名"]], code="DEMO-416")
    scrape(db, casts, code="DEMO-417")
    assert not aliases(db, "晴海ゆき") and not aliases(db, "另一位演员")


def test_cross_language_spelling_cannot_override_a_disputed_credit(db):
    scrape(db, [["另一位演员"], ["晴海由纪"]], code="DEMO-421")
    scrape(db, [["晴海ゆき"], ["晴海由纪"]], code="DEMO-422")
    assert not aliases(db, "晴海ゆき") and not aliases(db, "另一位演员")
    scrape(db, [["另一位演员"], ["第三位演员"]], code="DEMO-421")
    scrape(db, [["晴海ゆき"], ["晴海由纪"]], code="DEMO-422")
    assert aliases(db, "晴海ゆき") == {"晴海由纪"}


def test_manual_alias_must_not_reassign_other_persons_titles(db):
    hub = CreatorHubService(db)
    with db.catalog_db() as c:
        aid = actor(c, "晴海ゆき", birthday="2000-04-05")
        sid = actor(c, "晴海由纪", birthday="1994-06-08")
        iid = work(c, "DEMO-419", "晴海由纪")
        c.execute("UPDATE catalog_items SET title='晴海由纪 短片' WHERE id=?", (iid,))
    assert not hub.update_creator_with_lock(aid, aliases=["晴海由纪"])["claimed_count"]
    with db.catalog_db() as c:
        assert [r[0] for r in c.execute("SELECT actor_id FROM item_actors WHERE item_id=?", (iid,))] == [sid]
        assert c.execute("SELECT reason FROM actor_identity_review WHERE actor_id=?", (aid,)).fetchone()[0] == "different_birthday"
    assert set(people(db)) == {"晴海ゆき", "晴海由纪"}


def test_creator_write_uses_the_same_variant_gate(db):
    hub = CreatorHubService(db)
    with db.catalog_db() as c:
        aid = actor(c, "北澤千遙")
    result = hub.create_or_update_creator(name="北泽千遥", creator_kind="jav_actor")
    assert result["creator_id"] == aid and not result["created"]
    assert aliases(db, "北澤千遙") == {"北泽千遥"}


def test_late_repeat_of_identical_profile_save_is_reversible(db, monkeypatch):
    from server.domains import creators
    hub = CreatorHubService(db)
    name, alias = "星岬かな", "星岬佳奈"
    with db.catalog_db() as c:
        aid = actor(c, name)
        sid = actor(c, alias)
        work(c, "DEMO-481", name)
        work(c, "DEMO-482", alias)
    hub.update_creator_with_lock(aid, aliases=[alias])
    before = people(db)
    assert alias not in before
    monkeypatch.setattr(creators, "utc_now_iso", lambda: "2040-12-05T08:00:00Z")
    hub.update_creator_with_lock(aid, aliases=[alias])
    assert people(db) == before
    with db.catalog_db() as c:
        c.execute("BEGIN IMMEDIATE")
        actor_merge.undo(c, sid)
    assert people(db)[alias]["id"] == sid


def test_new_alias_merges_only_the_orphan_and_undo_preserves_newer_edits(db):
    main, alias = "青岬かな", "青岬佳奈"
    with db.catalog_db() as c:
        aid = actor(c, main, avatar_path="front.webp")
        sid = actor(c, alias, avatar_path="old.webp")
        work(c, "DEMO-401", main)
        iid = work(c, "DEMO-402", alias, "其他主演")
    prior = people(db)
    with db.catalog_db() as c:
        c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps([alias]), aid))
    assert set(people(db)) == {main, "其他主演"}
    assert people(db)[main]["avatar_path"] == "front.webp"
    assert json.loads(people(db)[main]["bio_json"])["image_urls"] == ["old.webp"]
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM item_actors WHERE actor_id=?", (aid,)).fetchone()[0] == 2
        assert json.loads(c.execute("SELECT actors_json FROM catalog_items WHERE id=?", (iid,)).fetchone()[0]) == [main, "其他主演"]
        assert main in c.execute("SELECT actors_text FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0]
    with pytest.raises(ValueError):
        with db.catalog_db() as c:
            c.execute("UPDATE actors SET birthday='1991-03-04' WHERE id=?", (aid,))
            actor_merge.undo(c, sid)
    with db.catalog_db() as c:
        c.execute("BEGIN IMMEDIATE")
        actor_merge.undo(c, sid)
    assert people(db)[alias] == prior[alias]
    assert people(db)[main]["bio_json"] == prior[main]["bio_json"]
    with db.catalog_db() as c:
        assert c.execute("SELECT actor_id FROM item_actors WHERE item_id=? AND actor_id=?", (iid, sid)).fetchone()
        assert alias in c.execute("SELECT actors_text FROM catalog_fts WHERE rowid=?", (iid,)).fetchone()[0]


@pytest.mark.parametrize("risk", ["co_cast", "different_birthday", "disabled", "locked", "different_id", "user", "type"])
def test_conflicts_and_personal_data_block_automatic_changes(db, risk):
    main, alias = "北浜かな", "北浜佳奈"
    with db.catalog_db() as c:
        aid = actor(c, main, birthday="1991-02-02", external_ids_json='{"wikidata":"Q11"}')
        sid = actor(c, alias, **{
            "different_birthday": dict(birthday="1992-02-02"),
            "disabled": dict(auto_match_enabled=0),
            "locked": dict(locked_fields_json='["canonical_name"]'),
            "different_id": dict(external_ids_json='{"wikidata":"Q12"}'),
            "type": dict(creator_kind="cn_selfie")}.get(risk, {}))
        work(c, "DEMO-410", main)
        work(c, "DEMO-420", alias, *( [main] if risk=="co_cast" else [] ))
    if risk == "user":
        with db.user_db() as u:
            u.execute("INSERT INTO actor_favorites(user_id,actor_key,created_at) VALUES(1,?,'date')", (str(sid),))
    with db.catalog_db() as c:
        actor_identity.remember(c, aid, [alias], utc_now_iso())
    assert set(people(db)) == {main, alias}
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM actor_identity_review").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM actor_identity_merges").fetchone()[0] == 0
    if risk == "user":
        with db.user_db() as u:
            assert u.execute("SELECT actor_key FROM actor_favorites").fetchone()[0] == str(sid)


def test_pending_favorite_blocks_retirement_without_waiting_on_user_writer(db):
    with db.catalog_db() as c:
        aid = actor(c, "青海かな")
        sid = actor(c, "青海佳奈")
    with db.user_db() as u:
        u.execute("INSERT INTO actor_favorites(user_id,actor_key,created_at) VALUES(1,?,'date')", (str(sid),))
        with db.catalog_db() as c:
            actor_identity.remember(c, aid, ["青海佳奈"], utc_now_iso())
        assert u.in_transaction
    assert set(people(db)) == {"青海かな", "青海佳奈"}
    with db.catalog_db() as c:
        assert c.execute("SELECT reason FROM actor_identity_review WHERE actor_id=?", (aid,)).fetchone()[0] == "personal_links"


def test_automatic_merge_is_once_only_when_writers_race(db):
    main, alias = "北浜かな", "北浜佳奈"
    with db.catalog_db() as c:
        aid = actor(c, main)
        actor(c, alias)
        work(c, "DEMO-511", alias)
    start = threading.Barrier(2)
    def write():
        with db.catalog_db() as c:
            start.wait(timeout=4)
            c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps([alias]), aid))
    with ThreadPoolExecutor(2) as pool:
        for f in [pool.submit(write), pool.submit(write)]:
            f.result(timeout=15)
    with db.catalog_db() as c:
        assert c.execute("SELECT COUNT(*) FROM actor_identity_merges").fetchone()[0] == 1
        assert c.execute("SELECT actor_id FROM item_actors").fetchone()[0] == aid
    assert set(people(db)) == {main}


def test_bound_public_entity_only_uses_its_own_chinese_labels(db, tmp_path):
    main = "北浜かな"
    with db.catalog_db() as c:
        aid = actor(c, main, bio_json='{"provider_ids":{"wikidata":"Q123"}}')
        actor(c, "北浜佳奈")
        disabled = actor(c, "另一位主演", locked_fields_json='["aliases"]', external_ids_json='{"wikidata":"Q456"}')
    calls = []
    def wiki(req):
        calls.append(req)
        assert req.url.host == "www.wikidata.org" and req.url.params["ids"] == "Q123"
        assert not any(key in req.url.params for key in ("search", "titles"))
        assert not req.headers.get("Authorization") and not req.headers.get("Cookie")
        labels = {k: dict(language=k, value=v) for k, v in {
            "ja": main, "zh-hans": "北浜佳奈", "zh-tw": "北濱佳奈", "zh-hk": "北濱嘉奈",
            "en": "Foreign spelling"}.items()}
        return httpx.Response(200, json={"entities":{"Q123":{
            "id":"Q123", "labels":labels, "claims":{"P31":[{"mainsnak":{"datavalue":{"value":{"id":"Q5"}}}}]}}}})
    service = AutoCreatorBootstrapService(db, CreatorHubService(db), MetadataProvidersConfigService(db),
                                          tmp_path / "assets", transport=httpx.MockTransport(wiki))
    assert service.enrich_creator(aid)["matched"]
    assert aliases(db, main) == {"北浜佳奈", "北濱佳奈", "北濱嘉奈"}
    assert "北浜佳奈" not in people(db)
    assert service.enrich_creator(aid)["added"] == 0
    assert not service.enrich_creator(disabled)["matched"]
    assert len(calls) == 2


def test_profile_birth_date_disagrees_with_chinese_label_source(db):
    from server.scraper.actor_aliases import wikidata_aliases
    with db.catalog_db() as c:
        aid = actor(c, "北浜かな", birthday="2000-03-04", external_ids_json='{"wikidata":"Q123"}')
    def wiki(req):
        return httpx.Response(200, json={"entities":{"Q123":{
            "id":"Q123", "labels":{"ja":{"language":"ja","value":"北浜かな"},
                                    "zh":{"language":"zh","value":"北滨佳奈"}},
            "claims":{"P31":[{"mainsnak":{"datavalue":{"value":{"id":"Q5"}}}}],
                      "P569":[{"mainsnak":{"datavalue":{"value":{"precision":11,"time":"+1995-02-01T00:00:00Z"}}}}]}}}})
    assert wikidata_aliases(people(db)["北浜かな"], None, httpx.MockTransport(wiki)) == ([], "unconfirmed")


def test_manual_edit_keeps_external_ids_images_and_disabled_automatic_binding(db):
    original = {"provider_ids": {"wikidata": "Q123"}, "image_urls": ["old.webp"], "bio": "before"}
    with db.catalog_db() as c:
        aid = actor(c, "风岬千晶", bio_json=json.dumps(original), auto_match_enabled=0)
        actor(c, "风岬旧名")
    hub = CreatorHubService(db)
    r = hub.update_creator_with_lock(aid, aliases=["风岬旧名"], bio="after")
    assert r["ok"] and not r["claimed_count"]
    entries = people(db)
    assert len(entries) == 2 and not entries["风岬千晶"]["auto_match_enabled"]
    assert json.loads(entries["风岬千晶"]["bio_json"]) == dict(original, bio="after")


def test_enriched_performer_unifies_variants_but_never_replaces_a_bound_id(db, tmp_path):
    svc = AutoCreatorBootstrapService(db, CreatorHubService(db), MetadataProvidersConfigService(db),
                                      tmp_path / "assets")
    with db.catalog_db() as c:
        aid = actor(c, "风瀬千遙", bio_json='{"provider_ids":{"wikidata":"Q123"}}')
        info = dict(name="风濑千遥", source="example", external_id="42", bio="profile")
        assert svc._upsert_enriched_performer(c, info, utc_now_iso()) == (aid, "风瀬千遙")
        assert svc._upsert_enriched_performer(c, dict(info, external_id="43"), utc_now_iso()) == (0, "")
        actor(c, "同名待核对", external_ids_json='{"example":"42"}')
        assert svc._upsert_enriched_performer(c, info, utc_now_iso()) == (0, "")
    row = people(db)["风瀬千遙"]
    assert json.loads(row["bio_json"]) == {"provider_ids": {"wikidata": "Q123"}, "bio": "profile"}
    assert json.loads(row["external_ids_json"]) == {"example": "42"}
    assert aliases(db, "风瀬千遙") == {"风濑千遥"}


def test_repair_rejects_transitive_or_conflicting_or_personal_rows(db):
    from server.caretaker.service import CaretakerService
    from types import SimpleNamespace
    service = SimpleNamespace(db=db)
    with db.catalog_db() as c:
        actor(c, "北浜甲子", ["北浜乙子"], birthday="2000-02-02")
        actor(c, "北浜乙子", ["北浜丙子"], birthday="2001-02-02")
        actor(c, "北浜丙子", ["北浜乙子"], birthday="2002-02-02")
        actor(c, "青空遥香", ["朝雾明子"])
        actor(c, "朝雾明子", ["青空遥香"])
        actor(c, "岸边阳子", ["山田小秋"])
        actor(c, "山田小秋", ["岸边阳子"])
    with db.user_db() as u:
        u.execute("INSERT INTO actor_favorites(user_id,actor_key,created_at) VALUES(1,?,?)", ("山田小秋", utc_now_iso()))
    original = people(db)
    check = CaretakerService.repair_concatenated_and_alias_actors(service, dry_run=True)
    assert check["merged_count"] == 1 and people(db) == original
    applied = CaretakerService.repair_concatenated_and_alias_actors(service)
    assert applied["merged_count"] == 1 and set(people(db)) == set(original) - {"朝雾明子"}
    assert not CaretakerService.repair_concatenated_and_alias_actors(service)["merged_count"]


def test_previous_schema_simulation_sweep_backup_and_undo(tmp_path):
    from server.db.schema import CATALOG_MIGRATIONS
    from pathlib import Path
    import runpy
    check = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools" / "actor_identity.py"))["check"]
    mgr = DatabaseManager(tmp_path / "old", tmp_path / "prior")
    mgr.init_and_migrate(catalog_migrations=[m for m in CATALOG_MIGRATIONS if m[0] < 14])
    with mgr.catalog_db() as c:
        aid = actor(c, "青海かな", ["青海佳奈"])
        sid = actor(c, "青海佳奈", avatar_path="portrait.png")
        iid = c.execute("INSERT INTO catalog_items(canonical_key,number,title,actors_json,created_at,updated_at) "
                        "VALUES('TEST-701','TEST-701','film',?,?,?)",
                        (json.dumps(["青海佳奈"]), utc_now_iso(), utc_now_iso())).lastrowid
        c.execute("INSERT INTO item_actors VALUES(?,?)", (iid,sid))
    prior = people(mgr)
    result = check(mgr.db_dir)
    assert result["merged"] == 1 and not result["applied"] and people(mgr) == prior
    with mgr.catalog_db() as c:
        assert not actor_identity.available(c)
    mgr.init_and_migrate()
    assert people(mgr) == prior
    backup_dir = tmp_path / "before"
    with pytest.raises(ValueError):
        check(mgr.db_dir, apply=True)
    assert check(mgr.db_dir, apply=True, backup_dir=backup_dir)["merged"] == 1
    assert people(mgr)["青海かな"]["avatar_path"] == "portrait.png"
    assert len(people(mgr)) == 1
    backup, = backup_dir.glob("*.db")
    with closing(sqlite3.connect(backup)) as c:
        assert c.execute("SELECT COUNT(*) FROM actors").fetchone()[0] == 2
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not check(mgr.db_dir).get("merged")
    assert check(mgr.db_dir, apply=True, backup_dir=backup_dir, undo_id=sid)["restored"] == 1
    assert people(mgr) == prior and not check(mgr.db_dir).get("merged")
    with mgr.catalog_db() as c:
        assert c.execute("SELECT actor_id FROM item_actors WHERE item_id=?", (iid,)).fetchone()[0] == sid
        assert c.execute("SELECT COUNT(*) FROM actor_identity_review WHERE actor_id=? AND reason='undone'", (aid,)).fetchone()[0] == 1
    for i in range(4):
        (backup_dir / f"actor-before-reserved-{i}.db").touch()
    with pytest.raises(ValueError, match="额度"):
        check(mgr.db_dir, apply=True, backup_dir=backup_dir)
    assert people(mgr) == prior


@pytest.mark.parametrize("choice", ["prewarm", "portrait", "removed", "archive"])
def test_cooldown_is_not_a_photo_or_a_manual_preference(db, choice):
    with db.catalog_db() as c:
        aid = actor(c, "北岛あや")
        sid = actor(c, "北岛彩香")
    with db.user_db() as u:
        u.execute("CREATE TABLE IF NOT EXISTS actor_photo_prewarm("
                  "actor_id INTEGER PRIMARY KEY,photo_count INTEGER NOT NULL,last_attempt_at TEXT)")
        u.execute("INSERT INTO actor_photo_prewarm VALUES(?,0,?)", (sid,utc_now_iso()))
        if choice != "prewarm":
            if choice == "archive":
                k, obj = "actor_portrait_storage_v1", {"entries":{str(sid):{"reason":"kept"}}}
            else:
                k, obj = "actor_live_portrait_rotation", {str(sid):{"protected": True, "choice":choice}}
            u.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?)", (k,json.dumps(obj),utc_now_iso()))
    with db.catalog_db() as c:
        c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps(["北岛彩香"]),aid))
    assert ("北岛彩香" in people(db)) == (choice != "prewarm")
    with db.user_db() as u:
        assert u.execute("SELECT photo_count FROM actor_photo_prewarm WHERE actor_id=?", (sid,)).fetchone()[0] == 0


@pytest.mark.parametrize("side,phase,blocked", [
    ("old", "pending", True), ("old", "paused", True), ("old", "running", True),
    ("old", "ready", True), ("main", "running", True), ("old", "miss", False),
    ("main", "ready", False), ("unrelated", "pending", False), ("old", "invalid", True),
])
def test_guard_preserves_concurrent_preview_jobs(db, side, phase, blocked):
    with db.catalog_db() as c:
        aid, sid = actor(c, "北岛あや"), actor(c, "北岛彩香")
    job_id = {"old": sid, "main": aid, "unrelated": sid+100}[side]
    raw = json.dumps({"jobs": [{"actor_id": job_id, "state": phase, "auto": True}]})
    with db.user_db() as u:
        u.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('actor_preview_queue_v1',?,?)",
                  (raw, utc_now_iso()))
    with db.catalog_db() as c:
        c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps(["北岛彩香"]), aid))
    assert ("北岛彩香" in people(db)) is blocked
    with db.user_db() as u:
        assert u.execute("SELECT value_json FROM app_settings WHERE key='actor_preview_queue_v1'").fetchone()[0] == raw


def test_retirement_preserves_a_portrait_after_job_history_expires(db):
    with db.catalog_db() as c:
        aid, sid = actor(c, "北岛あや"), actor(c, "北岛彩香")
    photo = db.backups_dir.parent / "live_portraits" / f"actor_{sid}_v3.webp"
    photo.parent.mkdir()
    photo.write_bytes(b"private portrait")
    with db.catalog_db() as c:
        c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps(["北岛彩香"]), aid))
    assert "北岛彩香" in people(db)
    assert photo.read_bytes() == b"private portrait"
