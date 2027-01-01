"""Cold gallery recovery is an optimization under the actual owner query."""
from types import SimpleNamespace

import pytest
from server.ai.gallery import frames, library, manifest
from test_gallery_explorer import _review_batch, get, has
from test_perf31_fifth_gallery_delta import _track
from test_perf31_r3_gallery import prebuild
from test_perf31_r8_album_renewal import _Watch
from test_subscription_inventory import api


@pytest.mark.parametrize("prebuilt", [False, True])
def test_restart_checks_source_and_stamp_before_reusing_raw_evidence(api, monkeypatch, prebuilt):
    client, ctx = api
    monkeypatch.setattr(library, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(manifest, "_Changes", _Watch)
    paths = _review_batch(ctx, monkeypatch, 128)
    if prebuilt:
        assert prebuild(ctx) == len(paths)
    page = get(client, q=has("office"))
    snap = ctx.vision._picture_observations[2]
    assert frames.save(ctx, snap, lambda: True) is False
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM album_frames").fetchone()
    frames.save(ctx, snap)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM album_frames").fetchone()[0] == 128

    decoded = _track(monkeypatch)

    def restart():
        library.invalidate_cache(ctx)
        ctx.db._gallery_locations = None
        decoded.clear()
        return get(client, q=has("office"))

    assert restart() == page
    assert not decoded
    actual = ctx.vision._picture_observations[2]
    assert list(actual.items()) == list(snap.items())
    with ctx.db.user_db() as db:
        db.execute("UPDATE album_frames SET payload=x'01' WHERE canonical_key='REVIEW-1'")
        db.execute("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.labels[0]',"
                   "'bridge') WHERE canonical_key='REVIEW-0'")
        assert db.execute("SELECT count(*) FROM album_frames").fetchone()[0] == 127
    # A late background writer cannot re-publish REVIEW-0.
    frames.save(ctx, actual)
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM album_frames WHERE canonical_key='REVIEW-0'").fetchone()
        db.execute("UPDATE album_frames SET payload=x'01' WHERE canonical_key='REVIEW-1'")
    assert restart()["total"] == 127 and len(decoded) == 2
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='REVIEW-2'")
    assert restart()["total"] == 126
    with ctx.db.user_db() as db:
        db.execute("DROP TRIGGER album_input_insert")
    assert restart()["total"] == 126 and len(decoded) == 127


def test_quota_counts_net_bytes_and_ignores_stale_tokens(api, monkeypatch):
    _, ctx = api
    monkeypatch.setattr(frames, "_LIMIT", 512)
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO album_input_versions VALUES(?,?)", [('a', b'a'), ('b', b'b')])
    frames._publish(ctx.db, [('a', b'one', bytes(300), b'a')])
    frames._publish(ctx.db, [('b', b'bad', bytes(400), b'b'), ('a', b'two', bytes(250), b'a'),
                             ('a', b'stale', bytes(100), b'old'), ('b', b'ok', bytes(260), b'b')])
    with ctx.db.user_db() as db:
        assert [tuple(r) for r in db.execute("SELECT marker,length(payload) FROM album_frames "
                                            "ORDER BY canonical_key")] == [(b'two', 250), (b'ok', 260)]
