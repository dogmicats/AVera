"""A repeated placeholder must never override an independent performer's profile."""
import json

from server.domains import actor_merge
from test_actor_identity import actor, db
from test_subscription_inventory import api


def test_automatic_credit_and_undo(db):
    for i, (left, right, merge) in enumerate([
        ("N/A", "N/A", False), ("未提供", "未提供", False), ("???", "???", False),
        ("", "", False), ("Q000", "Q000", False), ("Q12345", "Q54321", False), ("Q12345", "Q12345", True),
    ]):
        name, alias = f"林照川{i}", f"沈云帆{i}"
        with db.catalog_db() as c:
            main = actor(c, name, external_ids_json=json.dumps({"wikidata": left}))
            other = actor(c, alias, aliases=[f"陆清舟{i}"], external_ids_json=json.dumps({"wikidata": right}))
            iid = c.execute("INSERT INTO catalog_items(canonical_key,actors_json,created_at,updated_at) "
                            "VALUES(?,?,'then','then')", (f"QA-{i}", json.dumps([alias]))).lastrowid
            c.execute("INSERT INTO item_actors VALUES(?,?)", (iid, other))
        with db.catalog_db() as c:
            c.execute("UPDATE actors SET aliases_json=? WHERE id=?", (json.dumps([alias]), main))
        with db.catalog_db() as c:
            def credit():
                return (c.execute("SELECT actor_id FROM item_actors WHERE item_id=?", (iid,)).fetchone()[0],
                        json.loads(c.execute("SELECT actors_json FROM catalog_items WHERE id=?", (iid,)).fetchone()[0]))
            if merge:
                assert credit() == (main, [name])
                c.execute("BEGIN IMMEDIATE")
                actor_merge.undo(c, other)
            assert credit() == (other, [alias])
            assert c.execute("SELECT count(*) FROM actors WHERE id IN (?,?)", (main, other)).fetchone()[0] == 2
            assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_uuid_proof_is_provider_specific():
    for source in ("stashdb", "fansdb", "tpdb", "theporndb"):
        assert actor_merge._identity_number(source, "25ea7218-4529-45a0-8628-eb4a0f370a1e")
        for dirty in ("N/A", "Q12345", "00000000-0000-0000-0000-000000000000", "—"):
            assert not actor_merge._identity_number(source, dirty)


def test_same_source_conflict_overrides_wikidata(db):
    a, b = "21b3ada6-8a42-4a61-bb2d-c1814f93be10", "449b7de8-69bc-48b1-a356-83fe2525dba0"
    with db.catalog_db() as c:
        first = actor(c, "夏万泉", external_ids_json=json.dumps({"tpdb": a, "wikidata": "Q4521"}))
        second = actor(c, "秋晴川", external_ids_json='{"wikidata":"Q4521"}',
                       bio_json=json.dumps({"provider_ids": {"ThePornDB": b}}))
        left, right = [c.execute("SELECT * FROM actors WHERE id=?", (i,)).fetchone() for i in (first, second)]
        assert actor_merge.conflict(left, right) == "different_source_id"
        assert not actor_merge.same_provider_identity(left, right)
        assert actor_merge.profile_mismatch(left, "", "", {"theporndb": b})
        assert not actor_merge.profile_mismatch(left, "", "", {"theporndb": a.upper()})
        same = dict(right, bio_json=json.dumps({"provider_ids": {"theporndb": a.upper()}}))
        assert actor_merge.same_provider_identity(left, same)
        assert actor_merge._facts(same)[0]["provider_ids"]["theporndb"] == a.upper()
        assert actor_merge._comparison_id("tpdb", "SlugX") == "SlugX"
        assert actor_merge._comparison_id("unknown", a.upper()) == a.upper()
        assert actor_merge.same_provider_identity(left, dict(right, bio_json=json.dumps(
            {"provider_ids": {"ThePornDB": a}}), external_ids_json="{}"))
        for missing in ("47261", "N/A"):
            assert not actor_merge.same_provider_identity(
                dict(left, external_ids_json=json.dumps({"tpdb": missing})),
                dict(right, external_ids_json="{}", bio_json=json.dumps({"provider_ids": {"theporndb": missing}})))


def test_disputed_uuid_is_not_authority_to_enrich(db, tmp_path):
    from server.domains.creator_enrichment import AutoCreatorBootstrapService
    value = "72ad9412-a4bf-45ac-b4e7-b750d564fe48"
    profile = dict(source="tpdb", external_id=value.upper(), name="海风", birthday="1990-03-03")
    service = AutoCreatorBootstrapService(db, None, None, tmp_path / "assets")
    with db.catalog_db() as c:
        lead = actor(c, "海风", external_ids_json=json.dumps({"tpdb": value}))
        actor(c, "青木", bio_json=json.dumps({"provider_ids": {"ThePornDB": value.upper()}}))
        assert service._upsert_enriched_performer(c, profile, "now") == (0, "")
        assert not c.execute("SELECT birthday FROM actors WHERE id=?", (lead,)).fetchone()[0]
        c.execute("UPDATE actors SET bio_json='{}' WHERE id<>?", (lead,))
        assert service._upsert_enriched_performer(c, profile, "now")[0] == lead
        assert json.loads(c.execute("SELECT external_ids_json FROM actors WHERE id=?", (lead,)).fetchone()[0]) == {"tpdb": value}
        actor(c, "浮云", external_ids_json=json.dumps({"tpdb": "SlugX"}))
        assert not list(actor_merge.provider_owners(c, "tpdb", "slugx"))


def test_mixed_scene_keeps_prior_credits_in_the_catalog(api, tmp_path):
    from server.domains.creator_enrichment import AutoCreatorBootstrapService
    from server.scraper.tpdb import _normalize_tpdb_performer

    client, ctx = api
    value = "72ad9412-a4bf-45ac-b4e7-b750d564fe48"
    names = ["黎晴然", "白海灯", "华秋熙"]
    last = value[:-1] + "9"
    with ctx.db.catalog_db() as conn:
        for uid, name in zip((value, value, last), names):
            conn.execute("INSERT INTO actors(canonical_name,creator_kind,external_ids_json,updated_at) "
                         "VALUES(?,'western_performer',?,'then')", (name, json.dumps({"tpdb": uid})))
        first = conn.execute("SELECT id FROM actors WHERE canonical_name=?", (names[0],)).fetchone()[0]
        for key, prior, locks in (("CTX-470", True, []), ("CTX-471", False, []), ("CTX-472", True, ["actors_json"])):
            iid = conn.execute(
                "INSERT INTO catalog_items(canonical_key,title,content_type,studio,runtime_sec,actors_json,"
                "locked_fields_json,created_at,updated_at) VALUES(?,'春游','western','Cascade',4200,?,?,'then','then')",
                (key, json.dumps(names[:1] if prior else []), json.dumps(locks))).lastrowid
            if prior:
                conn.execute("INSERT INTO item_actors VALUES(?,?)", (iid, first))

    class Offline:
        def search_scenes(self, query, limit):
            assert query == "春游"
            return [dict(source="tpdb", scene_id="", title=query, studio="Cascade", runtime_sec=4200,
                         performers=[_normalize_tpdb_performer(dict(id=uid.upper(), name=name, birthday="1994-08-23"))
                                     for uid, name in [(value, names[0]), (last, names[2])]])]

    service = AutoCreatorBootstrapService(ctx.db, None, None, tmp_path / "assets")
    service._build_clients = lambda: dict(stash_clients=[], tpdb=Offline(), bgm=None, dlsite=None)
    with ctx.db.catalog_db() as conn:
        rows = list(conn.execute("SELECT id,canonical_key FROM catalog_items WHERE title='春游' ORDER BY id"))

    def display():
        items = client.get("/api/v1/catalog/items?content_types=western").json()["items"]
        return {item["canonical_key"]: item["actors"] for item in items}

    expected = {"CTX-470": names[::2], "CTX-471": names[2:], "CTX-472": names[:1]}
    assert display() == {"CTX-470": names[:1], "CTX-471": [], "CTX-472": names[:1]}
    for _ in range(2):
        for iid, key in rows:
            assert service.enrich_item_non_jav(iid)["matched"]
        shown = display()
        with ctx.db.catalog_db() as conn:
            for iid, key in rows:
                links = [r[0] for r in conn.execute("SELECT canonical_name FROM actors JOIN item_actors "
                                                    "ON actor_id=id WHERE item_id=? ORDER BY actor_id", (iid,))]
                assert shown[key] == links == expected[key]
            assert not conn.execute("SELECT birthday FROM actors WHERE id=?", (first,)).fetchone()[0]
            assert conn.execute("SELECT birthday FROM actors WHERE canonical_name=?", (names[2],)).fetchone()[0] == "1994-08-23"
