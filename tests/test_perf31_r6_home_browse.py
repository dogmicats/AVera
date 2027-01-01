"""Sparse ordering must retain the same visible row set, episode progress and fallback."""
import sqlite3
from contextlib import closing

import pytest

from server.db import packed_rows as batch
from server.domains import query_builder
from test_perf31_r5_catalog_home import _sample
from test_subscription_inventory import api


def test_sparse_projection_preserves_live_selection_and_progress(api, monkeypatch):
    client, ctx = api
    ids = _sample(client, ctx)
    packed = query_builder._fold_rows
    shapes = []

    def track(*args, **kwargs):
        rows = list(packed(*args, **kwargs))
        shapes.append([0 if isinstance(row, int) else len(row) for row in rows])
        return rows

    monkeypatch.setattr(query_builder, "_fold_rows", track)
    endpoint = "/api/user/browse?limit=48&stock=owned&series_collapse=1&sort=recent&order=desc"

    def page():
        data = client.get(endpoint).raise_for_status().json()
        return {r["id"]: r for r in data["items"]}

    first = page()
    assert {0, 4, 11} == set(shapes[0])
    assert first[ids[1]]["watched_episodes"] == 1 and ids[0] not in first
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE history SET finished=0 WHERE canonical_key='PF-001' AND user_id=1")
    assert page()[ids[1]]["watched_episodes"] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,?)", (ids[5],))
    assert ids[5] in first and ids[5] not in page()
    # An external writer doesn't bump the process counters. Respect the
    # existing order expiry instead of reusing any additional stale copy.
    with closing(sqlite3.connect(ctx.db.catalog_path)) as conn:
        conn.execute("DELETE FROM group_members WHERE item_id=?", (ids[5],))
        conn.commit()
    ctx.query_builder._results.clear()
    ctx.query_builder._folded_ids.clear()
    assert ids[5] in page()


def test_sparse_projection_lossless_and_bounded(monkeypatch):
    with closing(sqlite3.connect(":memory:")) as conn:
        columns = ("id", "canonical_key", "content_type", "episode_group_key", "episode_sort_num", "title")
        conn.execute("CREATE TABLE example(" + ",".join(columns) + ")")
        conn.executemany("INSERT INTO example VALUES(?,?,?,?,?,?)", [
            (1, "ONE", "jav", "", 0.0, "one"),
            (2, "TWO", "cn_selfie", "", 0.0, "two"),
            (3, "THREE", "anime", "G", 1.25, "雪\n\"\\"),
        ])
        sql = "SELECT * FROM example ORDER BY id"

        def read():
            return list(query_builder._fold_rows(conn, sql, (), columns, collections=True))

        assert read() == [1, [2, "TWO", "cn_selfie", None], list(conn.execute(sql).fetchall()[-1])]
        conn.execute("UPDATE example SET episode_sort_num=? WHERE id=3", (1.2345678901234567,))
        assert tuple(read()[-1]) == conn.execute(sql).fetchall()[-1]
        conn.execute("UPDATE example SET title=? WHERE id=3", (b"legacy",))
        assert read() == conn.execute(sql).fetchall()
        conn.execute("UPDATE example SET episode_sort_num=2,title=? WHERE id=3", ("字" * 1600,))
        conn.execute("INSERT INTO example SELECT 4,'FOUR',content_type,'G',3,title FROM example WHERE id=3")
        before = conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        monkeypatch.setattr(batch, "_MAX_BATCH_BYTES", 8192)
        assert read() == conn.execute(sql).fetchall()
        assert conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) == before
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            query_builder._fold_rows(conn, "SELECT * FROM absent", (), columns, collections=True)
