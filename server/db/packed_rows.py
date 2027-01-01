"""Batch short SQLite scalar projections across the Python thread boundary."""
from __future__ import annotations

import json
import sqlite3

_MAX_BATCH_BYTES = 12 * 1024 * 1024


def packed_rows(conn, sql, args=(), *, columns):
    """Return positional tuples from a deterministic, bounded, read-only SELECT.

    Use for many small fields, never arbitrary payloads or unbounded blobs. A
    sorted subquery feeds one aggregate in order. The CTE names are generated
    by position, so even duplicate result names and joined columns are safe.
    """
    names = [f"v{i}" for i in range(len(columns))]
    # SQLite can shorten REAL values in JSON. Preserve the input type and
    # reject a lossy round trip rather than changing a tie between episodes.
    cells = ",".join(
        f"CASE WHEN typeof({v})='real' AND json_extract(json_array({v}),'$[0]') IS NOT {v} "
        f"THEN zeroblob(0) ELSE {v} END" for v in names
    )
    query = (f"WITH packed_input({','.join(names)}) AS ({sql}) "
             f"SELECT json_group_array(json_array({cells})) FROM packed_input")
    try:
        # Cap the combined scalar before materializing it in Python. Restore
        # the request connection's original limit before any legacy read.
        limit = conn.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        try:
            if limit > _MAX_BATCH_BYTES:
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_BATCH_BYTES)
            raw = conn.execute(query, args).fetchone()[0]
        finally:
            if limit > _MAX_BATCH_BYTES:
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, limit)
        rows = json.loads(raw)
        if all(isinstance(row, list) and len(row) == len(names) and
               all(type(v) in (str, int, float, type(None)) for v in row) for row in rows):
            return map(tuple, rows)
    except (json.JSONDecodeError, sqlite3.DataError, sqlite3.OperationalError) as error:
        # Don't retry arbitrary SQL failures, locks, interrupted queries or I/O.
        if isinstance(error, sqlite3.OperationalError) and not any(reason in str(error).lower() for reason in (
            "json cannot hold blob", "no such function: json_", "malformed json",
            "too many arguments on function json_array",
        )):
            raise
    return map(tuple, conn.execute(sql, args))
