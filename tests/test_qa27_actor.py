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
