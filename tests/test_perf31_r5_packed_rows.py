"""SQLite batching must match positional scalar reads, including merged legacy text."""
from contextlib import closing
import sqlite3

import pytest

from server.db.packed_rows import packed_rows
from server.db import packed_rows as batch
from test_perf31_catalog import api, seed


def test_packed_scalar_order_types_escaping_and_legacy_fallback():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE data(sort_key, field, measure)")
        conn.executemany("INSERT INTO data VALUES(?,?,?)", [
            (1, '第一行\r\n第二行\t"反斜线\\😀"\x00尾', 1.5),
            (1, '["true",false,{}]', 2.0),
            (3, None, 1 << 46),
            (2, "null", -(1 << 63)),
            (2, "\\u0000", (1 << 63) - 1),
        ])
        columns = ("sort_key", "field", "measure")
        sql = "SELECT sort_key,field,measure FROM data WHERE sort_key>=? ORDER BY sort_key,rowid DESC"

        def compare(minimum):
            expected = list(map(tuple, conn.execute(sql, (minimum,))))
            actual = list(packed_rows(conn, sql, (minimum,), columns=columns))
            assert actual == expected
            assert [tuple(map(type, r)) for r in actual] == [tuple(map(type, r)) for r in expected]

        queries = []
        conn.set_trace_callback(queries.append)
        compare(0)
        assert len(queries) == 2 and queries[-1].startswith("WITH packed_input")
        compare(50)
        conn.execute("INSERT INTO data VALUES(1,?,?)", ("precision", 1.2345678901234567))
        compare(0)
        conn.execute("INSERT INTO data VALUES(0,?,?)", (b"legacy", None))
        compare(0)
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            list(packed_rows(conn, "SELECT a FROM nonexistent", columns=("a",)))


def test_combined_size_limit_restored_before_legacy_read(monkeypatch):
    with closing(sqlite3.connect(":memory:")) as conn:
        limit = conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        monkeypatch.setattr(batch, "_MAX_BATCH_BYTES", 8192)
        traces = []
        conn.set_trace_callback(traces.append)
        text = "大" * 2000
        sql = "SELECT ? UNION ALL SELECT ?"
        assert list(packed_rows(conn, sql, (text, text), columns=("title",))) == [(text,), (text,)]
        assert len(traces) == 2 and traces[-1].startswith("SELECT")
        assert conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) == limit


def test_folded_and_id_only_browse_match_row_reader_with_ties_and_hidden_sources(api):
    client, ctx = api
    ids = seed(ctx)
    with ctx.db.catalog_db() as db:
        db.executemany("UPDATE catalog_items SET content_type='anime',episode_group_key='series',"
                       "episode_sort_num=?,episode_no=?,series_title=? WHERE id=?",
                       [(n, str(n), '第一行\n"\\第二行"', ids[i]) for i, n in enumerate((1.5, 1, 2.5, 3))])
    qb = ctx.query_builder
    scope = {"a"}
    full = qb._catalog_snapshot(allowed=scope, owner=1)
    for folded in ("0", "1"):
        for order in ("asc", "desc"):
            params = dict(sort="recent", order=order, stock="owned", series_collapse=folded, limit=5, offset=0)
            opts = dict(user_id=1, allowed_library_keys=scope, card_style="v1")
            expected = qb._query_items_uncached(params, snapshot=full, **opts)
            assert qb.query_items(params, **opts) == expected
    page = client.get("/api/user/browse?series_collapse=1&stock=owned").raise_for_status().json()
    assert any(row.get("series_title") == '第一行\n"\\第二行"' for row in page["items"])
