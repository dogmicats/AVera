"""Harmony uses the tag selector's numeric IDs on the cast and browse endpoints."""
import json

from test_perf31_catalog import api, seed
from test_work_library import second


def _find(client, headers=None, **params):
    query = {"actor_id": "1", "order": "desc", "sort_by": "release", "limit": 36, **params}
    return client.get("/api/user/cast/find", params=query, headers=headers or {}).raise_for_status().json()


def _ids(result):
    return [row["id"] for row in result["items"]]


def _tag_ids(client):
    page = client.get("/api/user/facets/tag?limit=100&sort_by=count&order=desc").raise_for_status().json()
    return {row["name"]: row["id"] for row in page["items"]}


def test_harmony_keyword_tag_intersection_and_shared_actor_snapshot(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO actors(id,canonical_name,updated_at) VALUES (2,'Bob','now')")
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES (?,2)", (ids[6],))
    tags = _tag_ids(client)
    even = tags["even"]
    both = f"{tags['general']},{even},{even}"
    snapshots = []
    original = ctx.query_builder._load_snapshot

    def capture(*args, **kwargs):
        snapshots.append((kwargs.get("focus"), kwargs.get("lazy")))
        return original(*args, **kwargs)

    monkeypatch.setattr(ctx.query_builder, "_load_snapshot", capture)
    base = _find(client, tag_id=both)
    assert base["total"] == 2 and set(_ids(base)) == {ids[0], ids[6]}
    assert _ids(_find(client, tag_id=even, limit=1, offset=1)) == _ids(base)[1:]
    assert _ids(_find(client, actor_id="1,2", tag_id=both)) == [ids[6]]
    assert _ids(_find(client, search="PF-006", tag_id=even)) == [ids[6]]
    assert _find(client, search="PF-003", tag_id=even)["total"] == 0
    assert _find(client, tag_id=f"{tags['odd']},{even}")["total"] == 0
    assert _find(client, tag_id=even, tag="odd")["total"] == 0
    assert _find(client, tag_id=2147483648)["total"] == 0
    assert client.get("/api/user/cast/find?tag_id=bad").status_code == 400
    assert snapshots == [(ids[::3], True)]
    assert _find(client, tag_id=even, exclude_tag_names="even")["total"] == 0
    assert _find(client, tag_id=even, tag_names="odd")["total"] == 0
    assert _ids(_find(client, search="PF")) == _ids(client.get("/api/user/actors/1/media?q=PF").json())


def test_public_tag_ids_preserve_account_overrides_private_tags_and_visibility(api):
    client, ctx = api
    other = second(client)
    ids = seed(ctx)
    even = _tag_ids(client)["even"]
    assert set(_ids(_find(client, tag_id=even))) == {ids[0], ids[6]}
    client.post(f"/api/v1/memories/{ids[3]}/tags", json={"name": "even", "present": True}).raise_for_status()
    private = client.get("/api/user/facets/user_tag").json()["items"][0]["id"]
    assert private != even and _find(client, tag_id=private)["total"] == 0
    assert set(_ids(_find(client, tag_id=even))) == {ids[0], ids[6]}
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO facet_hidden VALUES(1,'tag','even','now')")
    assert "even" not in _tag_ids(client)
    direct = client.get(f"/api/user/facets/tag/{even}/media", params={"actor_id": "1"}).raise_for_status().json()
    assert _ids(_find(client, tag_id=even)) == _ids(direct)
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,?,?,'now')",
                         [("PF-000", '{"tags":["other"]}'), ("PF-009", '{"tags":["even"]}')])
    assert set(_ids(_find(client, tag_id=even))) == {ids[6], ids[9]}
    assert set(_ids(_find(client, headers=other, tag_id=even))) == {ids[0], ids[6]}
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO smart_groups(id,group_key,name,created_at,updated_at,visibility_mode) "
                     "VALUES(1,'private','private','now','now','private')")
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[6],))
    assert _ids(_find(client, tag_id=even)) == [ids[9]]
    query = dict(actor_id="1", tag_id=str(even))
    for allowed in ({"a"}, {"b"}, set()):
        by_id = ctx.query_builder.query_items(query, user_id=1, allowed_library_keys=allowed)
        by_name = ctx.query_builder.query_items(dict(actor_id="1", tag="even"), user_id=1,
                                                allowed_library_keys=allowed)
        assert _ids(by_id) == _ids(by_name)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO personal_hidden_metadata(user_id,item_id,canonical_key,hidden_at) "
                     "VALUES(1,?,'PF-009','now')", (ids[9],))
    # The account's metadata-only exclusion is dormant while any source is present.
    assert _ids(_find(client, tag_id=even)) == [ids[9]]
    with ctx.db.catalog_db() as conn:
        conn.execute("DELETE FROM catalog_sources WHERE item_id=?", (ids[9],))
    assert _find(client, tag_id=even)["total"] == 0


def test_many_selected_facet_ids_are_never_silently_truncated(api):
    client, ctx = api
    ids = seed(ctx)
    labels = [f"标签 {i}" for i in range(25)] + ["A,B"]
    with ctx.db.catalog_db() as conn:
        conn.executemany("UPDATE catalog_items SET tags_json=? WHERE id=?",
                         [(json.dumps(labels), ids[0]), (json.dumps(labels[:-1]), ids[3])])
    tags = _tag_ids(client)
    wanted = ",".join(str(tags[label]) for label in labels)
    assert _ids(_find(client, tag_id=wanted)) == [ids[0]]
    assert _ids(client.get("/api/user/browse", params={"tag_id": wanted}).json()) == [ids[0]]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET tags_json='[]' WHERE id=?", (ids[0],))
    assert _find(client, tag_id=wanted)["total"] == 0
