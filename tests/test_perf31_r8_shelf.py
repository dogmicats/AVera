"""R8 bookcase. Compare against the original ordered streams, including legacy databases."""
from contextlib import closing
import json
import sqlite3

import pytest

from server.ai import plot_read as plots
from test_perf31_catalog import api, seed
from test_perf31_fifth_plot import plot_db
from test_subscription_inventory import _source


def _library(db):
    visible = {f'w{i:04}' for i in range(1300)} | {'😀\x00\n"'}
    db.executemany(
        "INSERT INTO media_plot_tags VALUES(?,?,?)",
        ((key, tag, f't{i % 5}') for i, key in enumerate(sorted(visible))
         for tag in ('共用', f'类别{i % 300}', 'n\x00ul' if i % 3 else '')),
    )
    db.executemany("INSERT INTO media_plot_tags VALUES('hidden',?,'z')",
                   [(f'类别{i}',) for i in range(300)] + [('only hidden',)])
    return visible


def test_upgrade_reuses_exact_samples_without_reading_the_binding_table(plot_db, monkeypatch):
    db = plot_db
    visible = _library(db)
    art = dict.fromkeys(visible)
    picked = dict.fromkeys(sorted(art)[::2], 1)
    ambiguous = set(sorted(art)[::10])
    expected = list(plots.shelf_samples(db, art, picked, ambiguous))
    all_keys = visible | {'hidden'}
    all_rows = list(plots._shelf_bindings(db, all_keys))
    plots.ensure_plot_facets(db)
    sql = []
    db.set_trace_callback(sql.append)
    plots.ensure_plot_facets(db)
    assert list(plots._ordered_shelf(db, all_keys)) == all_rows
    db.set_trace_callback(None)
    assert not any("FROM media_plot_tags" in query for query in sql if not query.startswith("UPDATE"))

    # Over a full batch of labels have their newest work hidden.
    monkeypatch.setattr(plots, '_shelf_bindings', lambda *_: pytest.fail("full live rebuild"))
    assert list(plots.shelf_samples(db, art, picked, ambiguous)) == expected
    assert not any(tag == 'only hidden' or latest == 'z' for tag, _, latest, _ in expected)


@pytest.mark.parametrize('recursive', [0, 1])
def test_dirty_ranges_and_rollback_keep_latest_counts_and_order(plot_db, monkeypatch, recursive):
    db = plot_db
    db.execute(f"PRAGMA recursive_triggers={recursive}")
    keys = _library(db)
    plots.ensure_plot_facets(db)
    db.commit()
    clock = plots.shelf_revision(db)
    before = list(plots._ordered_shelf(db, keys))
    db.execute("INSERT OR IGNORE INTO media_plot_tags VALUES('w0000','共用','new')")
    assert plots.shelf_revision(db) == clock
    db.execute("UPDATE media_plot_tags SET created_at='very recent' WHERE canonical_key='hidden'")
    db.execute("DELETE FROM media_plot_tags WHERE canonical_key='w0001' AND tag_name='共用'")
    db.execute("UPDATE media_plot_tags SET tag_name='new',canonical_key='w0000' "
               "WHERE canonical_key='w0002' AND tag_name='共用'")
    db.execute("INSERT OR REPLACE INTO media_plot_tags VALUES('w0000','共用','y')")
    assert plots.shelf_revision(db) != clock
    assert db.execute("SELECT count(*) FROM plot_shelf_order").fetchone()[0] == 1
    expected = list(plots._shelf_bindings(db, keys))
    assert before != expected
    with monkeypatch.context() as patch:
        patch.setattr(plots, '_shelf_bindings', lambda *_: pytest.fail("full live rebuild"))
        assert list(plots._ordered_shelf(db, keys)) == expected
        plots.ensure_plot_facets(db)
        assert list(plots._ordered_shelf(db, keys)) == expected
    db.rollback()
    assert plots.shelf_revision(db) == clock
    assert list(plots._ordered_shelf(db, keys)) == before


def test_corrupt_projection_missing_trigger_interrupted_upgrade_and_size_limit(plot_db, monkeypatch):
    db = plot_db
    keys = _library(db)
    db.execute("CREATE TABLE media_chapters(id INTEGER PRIMARY KEY, canonical_key TEXT)")
    plots.ensure_plot_facets(db)
    db.execute("UPDATE plot_shelf_order SET keys_json=x'FF' WHERE tag_name='共用'")
    assert list(plots._ordered_shelf(db, keys)) == list(plots._shelf_bindings(db, keys))
    db.execute("DROP TRIGGER shelf_changed")
    db.execute("UPDATE media_plot_tags SET created_at='zzz' WHERE canonical_key='w0001'")
    expected = list(plots._shelf_bindings(db, keys))
    db.set_authorizer(lambda action, *args: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_TRIGGER
                      else sqlite3.SQLITE_OK)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plots.ensure_plot_facets(db)
    finally:
        db.set_authorizer(None)
    assert plots.shelf_revision(db) is None
    assert list(plots._ordered_shelf(db, keys)) == expected
    with monkeypatch.context() as patch:
        patch.setattr(plots, '_SHELF_LIMIT', 10)
        plots.ensure_plot_facets(db)
        assert not db.execute("SELECT 1 FROM plot_shelf_order").fetchone()
        assert list(plots._ordered_shelf(db, keys)) == expected
    plots.ensure_plot_facets(db)
    assert plots.shelf_revision(db) is not None
    assert db.execute("SELECT 1 FROM plot_shelf_order").fetchone()
    assert list(plots._ordered_shelf(db, keys)) == expected


def test_publish_discards_a_build_if_a_writer_changes_its_input(plot_db, monkeypatch):
    db = plot_db
    db.execute("INSERT INTO media_plot_tags VALUES('shared','label','old')")
    read = plots._tag_ranges

    def interleaved(*args):
        yield from read(*args)
        db.execute("UPDATE media_plot_tags SET created_at='new'")

    with monkeypatch.context() as patch:
        patch.setattr(plots, '_tag_ranges', interleaved)
        plots.ensure_plot_facets(db)
    assert not db.execute("SELECT 1 FROM plot_shelf_order").fetchone()
    plots.ensure_plot_facets(db)
    assert list(db.execute("SELECT tag_name,latest FROM plot_shelf_order")) == [('label', 'new')]


def test_indexed_scope_and_legacy_catalog_are_equivalent(api):
    _, ctx = api
    ids = seed(ctx)
    with ctx.db.user_db() as db, ctx.db.catalog_db() as catalog:
        db.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,'label','t')",
                       [('PF-000',), ('PF-011',)])
        revision = plots.shelf_revision(db)
        assert revision is not None
        expected = {'PF-000': (ids[0], True, False, 'PF-000')}
        catalog.execute("UPDATE catalog_items SET fanart_path='still.jpg' WHERE id=?", (ids[0],))
        sql = []
        catalog.set_trace_callback(sql.append)
        assert plots.shelf_works(db, catalog, revision, ('a',), None) == expected
        catalog.set_trace_callback(None)
        query = next(q for q in sql if 'FROM catalog_items' in q)
        plan = [row[3] for row in catalog.execute("EXPLAIN QUERY PLAN " + query)]
        assert any('SEARCH' in line and 'idx_plot_catalog_art' in line for line in plan), plan
        catalog.execute("DROP INDEX idx_plot_catalog_art")
        assert plots.shelf_works(db, catalog, revision, ('a',), None) == expected
        assert plots.shelf_works(db, catalog, revision, None, {'PF-000', 'PF-001'}) == expected
        assert not plots.shelf_works(db, catalog, revision, ('a',), {'PF-011'})
        assert not plots.shelf_works(db, catalog, revision, (), None)
        plan = [row[3] for row in db.execute(
            "EXPLAIN QUERY PLAN SELECT canonical_key,id,subtitle_sha256 FROM media_chapters "
            "WHERE canonical_key IN (SELECT value FROM json_each(?)) AND status='ok' "
            "ORDER BY updated_at DESC,id DESC", ('[]',))]
        assert any('SEARCH' in line and 'idx_shelf_chapter_choice' in line for line in plan), plan


def test_expiry_renews_quote_and_signatures_and_checks_editions_and_writes(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    service = ctx.subtitles

    def chapters(text):
        return json.dumps([{"idx": 1, "tags": ["Bridge"], "quote_text": text, "start_ms": 1000}])

    with ctx.db.catalog_db() as catalog:
        catalog.execute("UPDATE catalog_items SET fanart_path='still.jpg' WHERE id=?", (ids[0],))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO plot_tags(name,status,created_at) VALUES('Bridge','custom','t')")
        db.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,'t')",
                       [('PF-000', 'Bridge'), ('PF-011', 'Rare')])
        db.execute("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES('PF-000',?,'t')",
                   (chapters('first line'),))
    calls = []
    sample = plots.shelf_samples

    def track(*args):
        calls.append(1)
        return sample(*args)

    def browse(stamp):
        service.image_url_fn = lambda url: f'{url}&sig={stamp}'
        page = client.get("/api/user/plot-tags?sort=discover&limit=120&seed=1").raise_for_status().json()
        return page["items"]

    def expire():
        for scope, (_, rows, version) in service._plot_tags_summary_caches.items():
            service._plot_tags_summary_caches[scope] = (0, rows, version)
        service._shelf_choices.clear()

    monkeypatch.setattr(plots, "shelf_samples", track)
    first, = browse('first')
    assert first["hook_quote"] == "first line" and first["cover"].endswith("sig=first")
    # An independent SQLite connection does not advance the in-process generation.
    with closing(sqlite3.connect(ctx.db.user_path)) as external:
        external.execute("UPDATE media_chapters SET chapters_json=?", (chapters('second line'),))
        external.commit()
        expire()
        second, = browse('second')
        assert len(calls) == 1
        assert second["hook_quote"] == "second line" and second["cover"].endswith("sig=second")
        external.execute("UPDATE media_plot_tags SET created_at='new' WHERE tag_name='Bridge'")
        external.commit()
        expire()
        assert browse('third')[0]["latest_at"] == 'new'
        assert len(calls) == 2

    assert service.list_plot_tags_summary(user_id=1, include_candidates=True, q="Rare")["total"] == 1
    assert service.list_plot_tags_summary(user_id=1, include_candidates=True, q="Rare",
                                           allowed_library_keys={"a"})["total"] == 0
    _source(ctx, ids[0], "different-cut", library="b")
    assert browse('fourth') == []
