"""Exact plot facet/shelf results at small and broad library scopes."""
import json
import sqlite3

import pytest

from server.ai.plot_read import _shelf_bindings, filter_tags


@pytest.fixture
def plot_db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE media_plot_tags (
            canonical_key TEXT NOT NULL, tag_name TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(canonical_key, tag_name)
        );
        CREATE INDEX idx_media_plot_tags_tag_name ON media_plot_tags(tag_name, canonical_key);
    """)
    try:
        yield conn
    finally:
        conn.close()


def previous_filters(conn, visible):
    rows = conn.execute(
        "SELECT tag_name,count(*) FROM media_plot_tags WHERE canonical_key IN "
        "(SELECT value FROM json_each(?)) GROUP BY tag_name",
        (json.dumps(list(visible)),),
    )
    counts = [{"name": tag, "count": n} for tag, n in rows]
    return sorted(counts, key=lambda row: (-row["count"], row["name"]))[:160]


def test_plot_filters_exact_scope_and_ties(plot_db):
    conn = plot_db
    all_keys = {f"work-{i}" for i in range(6800)}
    assert filter_tags(conn, all_keys) == []
    conn.executemany(
        "INSERT INTO media_plot_tags VALUES (?, ?, 't')",
        ((key, tag) for i, key in enumerate(sorted(all_keys))
         for tag in ("common", f"tag{i % 230:03}", "😀" if i % 2 else "A", "a" if i % 3 else "")),
    )
    conn.executemany(
        "INSERT INTO media_plot_tags VALUES (?, ?, 't')",
        ((f"hidden-{i}", tag) for i in range(350) for tag in ("private", "tag187", "common")),
    )
    conn.execute("INSERT INTO media_plot_tags VALUES ('孤\n儿', 'private', 't')")
    for n in (0, 1, 4095, 4096, 5300, 6800):
        visible = set(sorted(all_keys)[:n])
        expected = previous_filters(conn, visible)
        assert filter_tags(conn, visible) == expected
        assert "private" not in {tag["name"] for tag in expected}
        if n >= 4096:
            assert len(expected) == 160
            assert expected[0] == {"name": "common", "count": n}


def test_plot_filter_revoke_and_new_orphans(plot_db):
    conn = plot_db
    conn.executemany("INSERT INTO media_plot_tags VALUES (?, ?, 't')",
                     ((f"work-{i}", "quoted\n'🡡") for i in range(4300)))
    visible = {f"work-{i}" for i in range(5000)}
    assert filter_tags(conn, visible) == [{"name": "quoted\n'🡡", "count": 4300}]
    conn.execute("INSERT INTO media_plot_tags VALUES ('new', 'private', 't')")
    conn.execute("INSERT INTO media_plot_tags VALUES ('work-0', 'private', 't')")
    visible.remove("work-0")
    statements = []
    conn.set_trace_callback(statements.append)
    assert filter_tags(conn, visible) == [{"name": "quoted\n'🡡", "count": 4299}]
    assert len(statements) == 1
    assert conn.in_transaction
    visible.update(("new", "work-0"))
    assert filter_tags(conn, visible) == previous_filters(conn, visible)


def test_broad_shelf_uses_per_work_ranges_with_exact_time_batches(plot_db):
    conn = plot_db
    keys = [f"work-{i:05d}" for i in range(1350)] + ["段落\n一", '"a"']
    tags = ["", "same", "tag\x00tail", "重名\nＡ", "重名\nA", '"tag"', "🎞"]
    stamps = ["", "a\x00tail", "a", "2026-01-01", "2026-01-02", "2026-01-02", "旧"]
    conn.executemany(
        "INSERT INTO media_plot_tags VALUES (?, ?, ?)",
        ((key, tag, stamps[(i + j) % len(stamps)])
         for i, key in enumerate(reversed(keys)) for j, tag in enumerate(tags)),
    )
    visible = set(keys[120:]) | {"new-without-tags"}
    conn.execute("INSERT INTO media_plot_tags VALUES ('hidden', 'private', 'z')")
    history = []
    conn.set_trace_callback(history.append)
    result = list(_shelf_bindings(conn, visible))
    conn.set_trace_callback(None)
    assert len(history) == 1
    plan = [row[-1] for row in conn.execute("EXPLAIN QUERY PLAN " + history[0])]
    assert any("SEARCH media_plot_tags" in step and "canonical_key=?" in step for step in plan)
    assert not any("SCAN media_plot_tags" in step for step in plan)
    expected = {}
    for key, name, stamp in conn.execute(
        "SELECT canonical_key,tag_name,created_at FROM media_plot_tags "
        "WHERE tag_name!='' ORDER BY created_at DESC,canonical_key"
    ):
        if key in visible:
            expected.setdefault(name, (stamp, []))[1].append(key)
    assert result == [(name, *expected[name]) for name in sorted(expected)]
