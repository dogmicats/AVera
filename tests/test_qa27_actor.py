"""A repeated placeholder must never override an independent performer's profile."""
import json

from server.domains import actor_merge
from test_actor_identity import actor, db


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
