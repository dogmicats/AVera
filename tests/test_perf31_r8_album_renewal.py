"""R8. Reuse only unchanged, watched and currently authorized gallery inputs."""
from contextlib import closing
import json
import os
import sqlite3

import pytest

from server.ai.gallery import generations, library, manifest
from test_gallery_explorer import _review_batch, get, has
from test_perf31_fifth_gallery_delta import _track
from test_perf31_gallery_library_inputs import register
from test_perf31_r3_gallery import prebuild
from test_source_clues import viewer
from test_subscription_inventory import api


class _Watch:
    """No inotify calls or finalizers. The sentinel cannot name an OS descriptor."""
    def __init__(self):
        self.fd = 1 << 40
        self.bound = {}
        self.album = None
        self.album_revision = 0

    def add(self, parent):
        if self.fd < 0:
            return False
        self.bound.setdefault(parent, len(self.bound) + 1)
        return True

    def drain(self, entries):
        return False


def _start(api, monkeypatch, *, who=None):
    client, ctx = api
    monkeypatch.setattr(manifest, "_Changes", _Watch)
    paths = _review_batch(ctx, monkeypatch, 5)
    assert prebuild(ctx) == len(paths)
    page = get(client, q=has("office"), who=who)
    assert page["total"] == len(paths)
    changes = ctx.db._gallery_locations.changes
    assert paths[0].parent in changes.bound
    assert all(manifest._key(path) in changes.album for path in paths)
    return paths, page, _track(monkeypatch)


def _expire(ctx):
    key, _, photos = ctx.vision._picture_observations
    ctx.vision._picture_observations = key, 0, photos
    return photos


def test_renew_rereads_catalog_and_checks_all_stamps_without_attribute_decoding(api, monkeypatch):
    client, ctx = api
    paths, before, decoded = _start(api, monkeypatch)
    checked, credits, digests = [], [], []
    matches, solo, sha = manifest.Batch.matches, library._solo_actor, library._sha

    def match(batch, photo, generation):
        checked.append(photo.id)
        return matches(batch, photo, generation)

    def credit(*args):
        credits.append(1)
        return solo(*args)

    def digest(*args):
        digests.append(args[0])
        return sha(*args)

    monkeypatch.setattr(manifest.Batch, "matches", match)
    monkeypatch.setattr(library, "_solo_actor", credit)
    monkeypatch.setattr(library, "_sha", digest)
    old = _expire(ctx)
    assert get(client, q=has("office")) == before
    assert ctx.vision._picture_observations[2] is old
    assert len(credits) == len(paths)
    assert set(checked) == set(old)
    assert set(digests) == set(paths)
    assert not decoded
    assert client.get(before["photos"][0]["url"]).status_code == 200


@pytest.mark.parametrize("missing_trigger", [False, True])
def test_out_of_process_equal_length_edit_preserves_timestamp_but_not_old_evidence(
        api, monkeypatch, missing_trigger):
    client, ctx = api
    paths, _, decoded = _start(api, monkeypatch)
    before = _expire(ctx)
    with closing(sqlite3.connect(ctx.db.user_path)) as external, external:
        if missing_trigger:
            external.execute("DROP TRIGGER album_input_update")
        sql = "SELECT updated_at,length(attrs_json) FROM still_attrs WHERE canonical_key='REVIEW-3'"
        shape = external.execute(sql).fetchone()
        external.execute("UPDATE still_attrs SET attrs_json=replace(attrs_json, 'office', 'street') "
                         "WHERE canonical_key='REVIEW-3'")
        assert external.execute(sql).fetchone() == shape
    assert get(client, q=has("office"))["total"] == len(paths) - 1
    changed = get(client, q=has("street"))
    assert [p["number"] for p in changed["photos"]] == ["REVIEW-3"]
    assert len(decoded) == (len(paths) if missing_trigger else 1)
    current = ctx.vision._picture_observations[2]
    assert [p.key for p in current.values() if p is not before[p.id]] == ["REVIEW-3"]
    library.invalidate_cache(ctx)
    assert get(client, q=has("street")) == changed


@pytest.mark.parametrize("reason", ["directory", "lost_watch", "unbound", "missing_stamp"])
def test_missing_filesystem_proof_forces_live_attribute_read(api, monkeypatch, reason):
    client, ctx = api
    paths, before, decoded = _start(api, monkeypatch)
    cache = ctx.db._gallery_locations
    parent = paths[0].parent
    if reason == "directory":
        # No simulated event; the directory generation alone must catch this.
        previous = manifest._generation(parent)
        info = parent.stat()
        os.utime(parent, ns=(info.st_atime_ns, info.st_mtime_ns + 10_000_000_000))
        assert manifest._generation(parent) != previous
    elif reason == "lost_watch":
        cache.changes.fd = -1
    elif reason == "unbound":
        cache.changes.bound.clear()
    else:
        cache.entries.pop(manifest._key(paths[0]))
    _expire(ctx)
    assert get(client, q=has("office")) == before
    assert len(decoded) == (1 if reason == "missing_stamp" else len(paths))


def test_expired_viewer_loses_access_to_old_images_after_external_revocation(api, monkeypatch):
    client, ctx = api
    lid = register(ctx)
    reader = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json=? WHERE username='viewer'",
                   (json.dumps([str(lid)]),))
    _, before, _ = _start(api, monkeypatch, who=reader)
    url = before["photos"][0]["url"]
    assert client.get(url, headers=reader).status_code == 200
    _expire(ctx)
    with closing(sqlite3.connect(ctx.db.user_path)) as db, db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert not get(client, q=has("office"), who=reader)["total"]
    assert client.get(url, headers=reader).status_code == 404


def test_generation_tokens_follow_real_rows_across_rename_rollback_and_repair(api):
    _, ctx = api
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO still_attrs VALUES(?,?,'{}','t')", [('A', '1'), ('A', '2'), ('B', '3')])
        db.commit()

        def tokens():
            return dict(db.execute("SELECT canonical_key,token FROM album_input_versions"))

        before = tokens()
        assert set(before) == {'A', 'B'}
        db.execute("UPDATE still_attrs SET canonical_key='B' WHERE still_ref='2'")
        assert all(tokens()[key] != token for key, token in before.items())
        db.execute("DELETE FROM still_attrs WHERE canonical_key='A'")
        assert set(tokens()) == {'B'}
        db.rollback()
        assert tokens() == before
        db.execute("DROP TRIGGER album_input_delete")
        db.execute("DELETE FROM still_attrs WHERE canonical_key='B'")
        assert not generations.ready(db)
        generations.ensure(db)
        assert generations.ready(db)
        assert set(tokens()) == {'A'} and tokens()['A'] != before['A']
