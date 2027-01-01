"""Incremental plot counts remain an exact projection, independent of access."""
from contextlib import closing
import sqlite3

import pytest

from server.ai.plot_read import ensure_plot_facets, filter_tags, tag_names, tagged_keys
from test_perf31_fifth_plot import plot_db, previous_filters


def _fill(db):
    keys = [f"key{i:04}" for i in range(6200)]
    db.executemany("INSERT INTO media_plot_tags VALUES(?,?,'now')",
                   ((key, tag) for i, key in enumerate(keys)
                    for tag in ("common", f"tag{i % 240}", "A" if i % 2 else "a")))
    db.executemany("INSERT INTO media_plot_tags VALUES(?,?,'now')",
                   [("orphan", "secret"), (keys[0], "secret"), (keys[1], "秘密\n😀")])
    return keys


def test_filter_summary_is_bounded_exact_and_never_grants_access(plot_db):
    db = plot_db
    keys = _fill(db)
    ensure_plot_facets(db)
    assert db.in_transaction
    for n in (0, 1, 4095, 4096, 6100, len(keys)):
        visible = frozenset(keys[1:n + 1])
        expected = previous_filters(db, visible)
        history = []
        db.set_trace_callback(history.append)
        actual = filter_tags(db, visible)
        db.set_trace_callback(None)
        assert actual == expected
        assert "secret" not in {r["name"] for r in actual}
        if n >= 4096:
            assert len(history) == 1
            plan = [r[-1] for r in db.execute("EXPLAIN QUERY PLAN " + history[0])]
            assert any("plot_facet_works" in step for step in plan)
            assert not any("SCAN media_plot_tags" in step for step in plan)
    assert filter_tags(db, keys) == previous_filters(db, keys)
    db.execute("DELETE FROM media_plot_tags")
    assert filter_tags(db, keys) == []
    for table in ("plot_facet_works", "plot_facet_tags"):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


@pytest.mark.parametrize("recursive", [0, 1])
def test_summary_after_insert_replace_ignore_rename_delete_and_rollback(plot_db, recursive):
    db = plot_db
    db.execute(f"PRAGMA recursive_triggers={recursive}")
    keys = {"old", "new"} | {f"extra{i}" for i in range(4100)}
    db.execute("INSERT INTO media_plot_tags VALUES('old','tag','t')")
    ensure_plot_facets(db)
    db.commit()
    db.execute("BEGIN")
    for sql in (
        "INSERT OR IGNORE INTO media_plot_tags VALUES('new','tag','t')",
        "INSERT OR IGNORE INTO media_plot_tags VALUES('old','tag','t')",
        "INSERT OR REPLACE INTO media_plot_tags VALUES('old','tag','t2')",
        "UPDATE OR REPLACE media_plot_tags SET canonical_key='new' WHERE canonical_key='old'",
        "INSERT INTO media_plot_tags VALUES('hidden','tag','t')",
        "UPDATE media_plot_tags SET tag_name='renamed' WHERE canonical_key='new'",
        "UPDATE media_plot_tags SET canonical_key='old' WHERE canonical_key='new'",
        "DELETE FROM media_plot_tags WHERE tag_name='tag'",
    ):
        db.execute(sql)
        assert filter_tags(db, keys) == previous_filters(db, keys)
        assert filter_tags(db, keys - {"new"}) == previous_filters(db, keys - {"new"})
        assert set(db.execute("SELECT canonical_key FROM plot_facet_works")) == set(
            db.execute("SELECT canonical_key FROM media_plot_tags"))
        ensure_plot_facets(db)
        assert set(db.execute("SELECT * FROM plot_facet_tags")) == set(
            db.execute("SELECT tag_name,count(*) FROM media_plot_tags GROUP BY tag_name"))
    db.rollback()
    assert filter_tags(db, keys) == [{"name": "tag", "count": 1}]
    assert list(db.execute("SELECT * FROM plot_facet_works")) == [("old",)]


def test_broken_summary_and_interrupted_upgrade_use_live_source(plot_db):
    db = plot_db
    keys = {"a"} | {f"extra{i}" for i in range(4100)}
    db.execute("INSERT INTO media_plot_tags VALUES('a','deleted','t')")
    ensure_plot_facets(db)
    db.execute("DROP TRIGGER plot_facet_removed")
    db.execute("DELETE FROM media_plot_tags")
    assert filter_tags(db, keys) == []
    db.set_authorizer(lambda action, *args: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_TRIGGER
                      else sqlite3.SQLITE_OK)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            ensure_plot_facets(db)
    finally:
        db.set_authorizer(None)
    assert db.in_transaction and filter_tags(db, keys) == []
    db.execute("INSERT INTO media_plot_tags VALUES('a','current','t')")
    ensure_plot_facets(db)
    assert list(db.execute("SELECT * FROM plot_facet_tags")) == [("current", 1)]


def test_external_writer_and_existing_snapshot_agree(tmp_path):
    path = tmp_path / "plot.db"
    with closing(sqlite3.connect(path)) as write, closing(sqlite3.connect(path)) as read:
        write.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE media_plot_tags(canonical_key TEXT NOT NULL,tag_name TEXT NOT NULL,
                created_at TEXT NOT NULL, PRIMARY KEY(canonical_key,tag_name));
            CREATE INDEX tag_keys ON media_plot_tags(tag_name,canonical_key);
            INSERT INTO media_plot_tags VALUES('visible','old','now');
        """)
        ensure_plot_facets(write)
        scope = {"visible"} | {f"unused{i}" for i in range(4096)}
        read.execute("BEGIN")
        assert filter_tags(read, scope) == [{"name": "old", "count": 1}]
        with write:
            write.execute("UPDATE media_plot_tags SET canonical_key='private'")
            write.execute("INSERT INTO media_plot_tags VALUES('visible','new','now')")
            assert filter_tags(write, scope) == [{"name": "new", "count": 1}]
            assert filter_tags(read, scope) == [{"name": "old", "count": 1}]
        assert filter_tags(read, scope) == [{"name": "old", "count": 1}]
        read.rollback()
        assert filter_tags(read, scope) == [{"name": "new", "count": 1}]


def test_numeric_labels_skip_bindings_and_keep_ordered_case_variants(plot_db):
    db = plot_db
    db.execute("CREATE INDEX by_label ON media_plot_tags(lower(tag_name),created_at DESC)")
    db.executemany("INSERT INTO media_plot_tags VALUES(?,?,?)", [
        ("k-B", "glow", "4"), ("k-A", "Glow", "4"), ("k-B", "Glow", "2"),
        ("k-C", "GLOW", "1"), ("k-D", "换行\n\x00🙂", "3"),
    ])
    expected = tuple(r[0] for r in db.execute(
        "SELECT DISTINCT canonical_key FROM media_plot_tags WHERE lower(tag_name)='glow' ORDER BY created_at DESC"))
    labels = list(tag_names(db))
    ensure_plot_facets(db)
    history = []
    db.set_trace_callback(history.append)
    assert list(tag_names(db)) == labels
    db.set_trace_callback(None)
    assert len(history) == 1
    plan = [r[-1] for r in db.execute("EXPLAIN QUERY PLAN " + history[0])]
    assert any("plot_facet_tags" in step for step in plan)
    assert not any("SCAN media_plot_tags" in step for step in plan)
    assert tagged_keys(db, "glow") == expected
    db.execute("DROP TRIGGER plot_facet_removed")
    db.execute("DELETE FROM media_plot_tags WHERE tag_name='glow'")
    assert list(tag_names(db)) == [name for name in labels if name != "glow"]
