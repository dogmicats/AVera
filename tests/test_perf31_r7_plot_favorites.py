"""Legacy and v1 plot favorites resolve only current, visible shelf labels."""
import json

from server.domains import discovery
from test_scene_art import seed
from test_source_clues import viewer
from test_subscription_inventory import api, _source


def _url(label, prefix="user"):
    fid = discovery.stable_facet_id("plot_tag", label)
    return f"/api/{prefix}/facets/plot/{fid}/favorite"


def _favorites(ctx, uid=1):
    with ctx.db.user_db() as db:
        row = db.execute("SELECT value_json FROM app_settings WHERE key=?",
                         (f"facet_favorites:{uid}:plot",)).fetchone()
    return json.loads(row[0]) if row else []


def test_plot_requires_live_grants_and_a_current_work(api, tmp_path, monkeypatch):
    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    _source(ctx, iid, "only", library="local")
    headers = viewer(client)
    label = "秘密要挟"
    url = _url(label, "v1")

    def allow(keys):
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'", (json.dumps(keys),))

    def favorite():
        return client.post(url, headers=headers, json={"name": label, "favorite": True})

    allow(["other"])
    assert favorite().status_code == 404
    allow(["local"])
    original = ctx.discovery.set_facet_favorite

    def revoke(*args, **kwargs):
        allow([])
        return original(*args, **kwargs)

    monkeypatch.setattr(ctx.discovery, "set_facet_favorite", revoke)
    assert favorite().status_code == 404 and not _favorites(ctx, 2)
    monkeypatch.setattr(ctx.discovery, "set_facet_favorite", original)
    allow(["local"])
    assert favorite().json()["changed"] == 1
    assert favorite().json()["unchanged"] == 1
    assert not _favorites(ctx) and _favorites(ctx, 2) == [label]
    assert client.post(_url(label), headers=headers, json={"favorite": False}).is_success
    assert not _favorites(ctx, 2)
    with ctx.db.catalog_db() as db:
        db.execute("DELETE FROM catalog_items WHERE id=?", (iid,))
    assert favorite().status_code == 404 and not _favorites(ctx, 2)


def test_plot_rejects_unproven_cuts_and_hidden_items(api, tmp_path, monkeypatch):
    client, ctx = api
    iid, _ = seed(ctx, tmp_path)
    _source(ctx, iid, "cut1", library="local")
    label = "秘密要挟"
    hidden = {iid}
    monkeypatch.setattr(ctx.query_builder.smart_groups, "get_hidden_item_ids", lambda **kw: hidden)
    assert client.post(_url(label), json={"name": label}).status_code == 404
    hidden.clear()
    _source(ctx, iid, "cut2", library="local")
    assert client.post(_url(label), json={"name": label}).status_code == 404
    assert not _favorites(ctx)


def test_colliding_plot_ids_require_a_visible_exact_name(api, tmp_path, monkeypatch):
    client, ctx = api
    seed(ctx, tmp_path)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) "
                   "VALUES('SAMPLE-200','other','now')")
    monkeypatch.setattr(discovery, "stable_facet_id", lambda kind, name: 42)
    path = _url("other")
    assert client.post(path, json={}).status_code == 404
    assert client.post(path, json={"name": "unknown"}).status_code == 404
    assert client.post(path, json={"name": "other"}).is_success
    assert _favorites(ctx) == ["other"]
