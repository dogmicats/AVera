"""An isolated album edit must not re-read every unchanged work."""
import json

import pytest

from server.ai.gallery import library, manifest
from test_gallery_explorer import _review_batch, get, has, sample
from test_perf31_r3_gallery import prebuild
from test_subscription_inventory import api


def _watch(monkeypatch):
    # Simulate successful Linux directory subscriptions on Windows too.
    monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: True)


def _track(monkeypatch):
    decoded = []
    usable = library.still_index.usable

    def count(attrs):
        decoded.append(1)
        return usable(attrs)

    monkeypatch.setattr(library.still_index, "usable", count)
    return decoded


def test_changed_and_removed_work_only_redecode_changed_album(api, monkeypatch):
    client, ctx = api
    _watch(monkeypatch)
    paths = _review_batch(ctx, monkeypatch, 16)
    assert prebuild(ctx) == 16
    before = get(client, q=has("office"))
    old = ctx.vision._picture_observations[2]
    removed = next(p for p in before["photos"] if p["number"] == "REVIEW-2")
    decoded = _track(monkeypatch)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title='changed' WHERE canonical_key='REVIEW-1'")
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='REVIEW-2'")
        conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE canonical_key='REVIEW-3'",
                     (json.dumps([str(paths[2])]),))
    page = get(client, q=has("office"))
    assert len(decoded) == 1
    changed = ctx.vision._picture_observations[2]
    assert page["total"] == 14 and len(changed) == 15
    assert next(p for p in changed.values() if p.key == "REVIEW-1").title == "changed"
    assert all(p is old[p.id] for p in changed.values() if p.key not in ("REVIEW-1", "REVIEW-3"))
    assert manifest._key(paths[0]) in ctx.db._gallery_locations.changes.album
    assert client.get(removed["url"]).status_code == 404
    library.invalidate_cache(ctx)
    assert get(client, q=has("office")) == page
    assert list(ctx.vision._picture_observations[2].items()) == list(changed.items())


@pytest.mark.parametrize("change", ["unwatched", "directory", "index", "likes"])
def test_no_partial_reuse_with_an_uncertain_dependency(api, monkeypatch, change):
    client, ctx = api
    if change != "unwatched":
        _watch(monkeypatch)
    else:
        monkeypatch.setattr(manifest._Changes, "add", lambda self, parent: False)
    paths = _review_batch(ctx, monkeypatch, 5)
    assert prebuild(ctx) == 5
    assert get(client, q=has("office"))["total"] == 5
    decoded = _track(monkeypatch)
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title='changed' WHERE canonical_key='REVIEW-1'")
    if change == "directory":
        ctx.db._gallery_locations.changes.album_revision += 1
    elif change == "index":
        with ctx.db.user_db() as conn:
            conn.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json, '$.gallery_v1.labels[0]',"
                         "'hotel') WHERE canonical_key='REVIEW-4'")
    elif change == "likes":
        with ctx.db.user_db() as conn:
            conn.execute("INSERT INTO still_likes(user_id,canonical_key,url,created_at) "
                         "VALUES(1,'REVIEW-0',?,'t')", (str(paths[0]),))
    assert get(client, q=has("office"))["total"] == (4 if change == "index" else 5)
    assert len(decoded) == 5


def test_last_index_removed_restores_all_unindexed_pictures(api, monkeypatch):
    client, ctx = api
    _watch(monkeypatch)
    _review_batch(ctx, monkeypatch, 1)
    for i in range(4):
        sample(ctx, f"extra-{i}", key="SAMPLE", indexed=False, i=i)
    prebuild(ctx)
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 2
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='REVIEW-0'")
    assert get(client, q=has(library.ALL_PICTURES))["total"] == 4
