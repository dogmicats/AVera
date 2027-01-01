"""Filtering keeps live authorizations and validates sufficient visual witnesses."""
from server.ai.gallery import library, observations
from server.db.personal_catalog import FIRST_PERSONAL_ID
from test_gallery_explorer import sample
from test_subscription_inventory import api, _catalog, _source


def test_counts_check_multi_label_witness_and_retry_alternatives(api, monkeypatch):
    client, ctx = api
    _, narrow = sample(ctx, "A", ["office"], key="shared")
    _, broad = sample(ctx, "B", ["office"], [["glasses"]], key="shared", i=1)
    version = ctx.db.version("still_attrs")
    opened = []
    real = library.StillChecks.valid

    def checked(self, proof):
        opened.append(proof[0])
        return real(self, proof)

    monkeypatch.setattr(library.StillChecks, "valid", checked)
    # Homepage already parsed the same facts. A facet read may reuse facts
    # but must still notice a replacement without a DB write.
    observations.parsed(ctx.db)

    def no_reread(db):
        raise AssertionError("reparsed the current still facts")

    monkeypatch.setattr(observations, "_read", no_reread)

    def counts():
        opened.clear()
        result = client.get("/api/v1/filter/facets?section=visual")
        assert result.is_success
        return {r["id"]: r["count"] for group in result.json()["visual"].values() for r in group}

    raw = broad.read_bytes()
    assert counts() == {"glasses": 1, "office": 1}
    assert opened == [str(broad)]
    broad.write_bytes(b"changed")
    assert counts() == {"office": 1}
    assert opened == [str(broad), str(narrow)]
    broad.write_bytes(raw)
    assert counts() == {"glasses": 1, "office": 1}
    assert opened == [str(broad)]
    assert ctx.db.version("still_attrs") == version


def test_batched_scope_preserves_owner_overlay_ids_grants_and_live_hidden(api, monkeypatch):
    _, ctx = api
    builder = ctx.query_builder
    shared = _catalog(ctx, "shared")
    _source(ctx, shared, "shared", library="lib")
    second = _catalog(ctx, "second")
    _source(ctx, second, "second", library="other")
    private_key = "private\n\"字😀"
    with ctx.db.user_db() as db:
        db.executemany(
            "INSERT INTO personal_works(id,user_id,canonical_key,fields_json,first_origin,created_at,updated_at) "
            "VALUES(?,1,?,'{}','fixture','1','1')",
            [(FIRST_PERSONAL_ID + 1, "shared"), (FIRST_PERSONAL_ID + 2, private_key)],
        )
    hidden = set()
    monkeypatch.setattr(builder.smart_groups, "get_hidden_item_ids", lambda **kw: hidden)

    def scope(grants=None, user=1):
        return builder._facet_scope(user, grants, stock=False)[0]

    assert scope() == {"shared", "second", private_key}
    assert scope(user=0) == {"shared", "second"}
    assert scope({"lib"}) == {"shared"}
    assert scope(set()) == set()
    hidden.add(shared)
    assert scope() == {"second", private_key}
    assert scope({"lib"}) == set()
    hidden.add(FIRST_PERSONAL_ID + 2)
    assert scope() == {"second"}
    hidden.clear()
    assert scope() == {"shared", "second", private_key}
    with ctx.db.user_db() as db:
        db.execute("DELETE FROM personal_works WHERE user_id=1")
    assert scope() == {"shared", "second"}
