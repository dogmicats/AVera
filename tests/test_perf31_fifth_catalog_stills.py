"""Tests for the non-personalized random still wall and its filtered fallback."""
from collections import Counter
from contextlib import contextmanager
from itertools import permutations
import json
import sqlite3

from server.domains import media_experience
from test_subscription_inventory import api


def test_two_stage_draw_is_symmetric_even_with_gaps_and_discarded_rows():
    # Exhaust both random rankings of a miniature wall. Sparse IDs must not
    # give a title after a gap extra tickets. Two rows cannot win at all.
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE catalog_items(id INTEGER PRIMARY KEY, content_type TEXT, eligible INTEGER);
        CREATE INDEX idx_content_type ON catalog_items(content_type);
        INSERT INTO catalog_items VALUES
            (2,'',1), (52,'',1), (53,'',0), (100,'',1), (150,'',0), (181,'clip',1);
    """)
    try:
        draws = Counter()
        where = ["ci.content_type!='clip'", "ci.eligible=1"]
        sample = media_experience.MediaExperienceDomainService._sample_still_ids
        for first in permutations(range(5)):
            for second in permutations(range(3)):
                ranking = iter(first + second)
                conn.create_function("random", 0, lambda: next(ranking))
                draws.update(sample(conn, "", where, (), 1, broad=True))
        assert draws == {2: 240, 52: 240, 100: 240}
        # Force the probe to miss every eligible work. The full redraw
        # still reaches the only legal candidate and applies the exclusion.
        conn.create_function("random", 0, lambda: 1)
        assert sample(conn, "", ["ci.id=150"], (), 1, broad=True) == [150]
        assert sample(conn, "", ["ci.id=150", "ci.id!=?"], (150,), 1, broad=True) == []
    finally:
        conn.close()


def test_wall_matches_exact_draw_and_looks_up_only_renderable_dimensions(api, monkeypatch):
    client, ctx = api
    refs = [f"https://fixture.invalid/{i}.jpg" for i in range(15)]
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO catalog_items(id,canonical_key,number,title,extrafanart_json,created_at,updated_at)"
            " VALUES(?,?,?,'test',?,'now','now')",
            [(i, f'W-{i}', f'W-{i}', json.dumps(refs)) for i in range(1, 501)])
        conn.execute("UPDATE catalog_items SET content_type='clip' WHERE id=1")
        conn.execute("INSERT INTO smart_groups(id,group_key,name,visibility_mode,created_at,updated_at)"
                     " VALUES(1,'hidden','hidden','private','now','now')")
        conn.execute("INSERT INTO group_members(group_id,item_id) VALUES(1,2)")
    with ctx.db.user_db() as conn:
        conn.executemany(
            "INSERT INTO still_attrs(canonical_key,still_ref,attrs_json,updated_at) VALUES(?,?,?,'now')",
            [(f'W-{i}', ref, '{"w":1280,"h":720}') for i in range(1, 501) for ref in refs])
    # Deterministic draws: constant SQL rank, fixed row order in the final
    # lookup. Test the real route (including private group exclusion).
    original = ctx.db.catalog_db
    original_user = ctx.db.user_db
    sql, attrs = [], []

    @contextmanager
    def catalog():
        with original() as conn:
            conn.create_function("random", 0, lambda: 1)
            conn.set_trace_callback(sql.append)
            yield conn

    @contextmanager
    def user():
        with original_user() as conn:
            conn.set_trace_callback(attrs.append)
            yield conn

    monkeypatch.setattr(ctx.db, "catalog_db", catalog)
    monkeypatch.setattr(ctx.db, "user_db", user)
    monkeypatch.setattr(media_experience.random, "shuffle", lambda seq: None)
    monkeypatch.setattr(ctx.media_exp, "image_url_fn", lambda raw: "/test-first/" + raw)
    wall = "/api/user/stills?limit=36"
    result = client.get(wall).raise_for_status().json()
    assert len(result["items"]) == 36 and result["candidates"] == 72
    assert not {1, 2}.intersection(r["id"] for r in result["items"])
    assert all(r["ratio"] == 1.778 for r in result["items"])
    draws = [s for s in sql if "SELECT DISTINCT ci.id FROM catalog_items" in s]
    assert len(draws) == 1 and "LIMIT 288" in draws[0]
    sizes, = [s for s in attrs if "FROM still_attrs" in s]
    assert sizes.count("fixture.invalid/") == 72 * 4 and refs[4] not in sizes

    select = ctx.media_exp._sample_still_ids
    with monkeypatch.context() as patch:
        patch.setattr(ctx.media_exp, "_sample_still_ids", lambda *args, **kwargs: select(*args, broad=False))
        assert client.get(wall).raise_for_status().json() == result

    with original() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]'")
        conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id IN (2,499,500)",
                     (json.dumps([refs[-1]]),))
        conn.executemany("INSERT INTO catalog_sources(item_id,library_key,provider,file_path,created_at,updated_at)"
                         " VALUES(?,?,'local',?,'now','now')",
                         [(499, "one", "one.mp4"), (500, "two", "two.mp4")])
    monkeypatch.setattr(ctx.media_exp, "image_url_fn", lambda raw: "/test-next/" + raw)
    changed = client.get(wall).raise_for_status().json()
    assert {r["id"] for r in changed["items"]} == {499, 500}
    assert all(r["url"] == "/test-next/" + refs[-1] for r in changed["items"])
    with original_user() as conn:
        conn.execute("""UPDATE users SET role='viewer',allowed_library_ids_json='["two"]' WHERE id=1""")
        conn.execute("""UPDATE still_attrs SET attrs_json='{"w":720,"h":1280}' WHERE canonical_key='W-500'""")
    item, = client.get(wall).raise_for_status().json()["items"]
    assert item["id"] == 500 and item["ratio"] == 0.562
    with original_user() as conn:
        conn.execute("""UPDATE users SET allowed_library_ids_json='["other"]' WHERE id=1""")
    assert not client.get(wall).raise_for_status().json()["items"]
