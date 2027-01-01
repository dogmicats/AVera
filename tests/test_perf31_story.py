"""Work bounds on the story shelf, including nested filters."""
from collections import Counter
import json

from server.ai import plot_read, subtitles
from test_subscription_inventory import api


def _seed(ctx):
    with ctx.db.catalog_db() as conn:
        conn.executemany(
            "INSERT INTO actors(canonical_name,aliases_json,updated_at) VALUES(?,?,'now')",
            [(f"Name{i:02}", json.dumps([f"Alternate {i:02}"])) for i in range(25)])
        conn.executemany(
            "INSERT INTO catalog_items(canonical_key,title,actors_json,fanart_path,created_at,updated_at) "
            "VALUES(?,?,?,'still.png','now',?)",
            [(f"FILM-{i:03}", "Sample", json.dumps([f"Name{i%25:02}"]), f"{i:03}") for i in range(80)])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO plot_tags(name,status,created_at) VALUES('Bridge','custom','now')")
        conn.executemany("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,'Bridge','now')",
                         [(f"FILM-{i:03}",) for i in range(80)])
        conn.executemany("INSERT INTO media_chapters(canonical_key,chapters_json,status,updated_at) "
                         "VALUES(?,?,'ok','now')",
                         [(f"FILM-{i:03}", json.dumps([{"title": "synthetic_perf_chapter", "idx": 1,
                                                         "tags": ["Bridge"], "start_ms": 1000}]))
                          for i in range(80)])


def test_nested_actor_filter_keeps_one_plan_and_only_loads_visible_chapters(api, monkeypatch):
    _, ctx = api
    _seed(ctx)
    service = ctx.subtitles
    counts = Counter()

    def track(module, name):
        original = getattr(module, name)

        def run(*args, **kwargs):
            if name != "loads" or "synthetic_perf_chapter" in str(args[0]):
                counts[name] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, run)

    track(subtitles, "chapter_ids")
    track(plot_read, "film_index")
    track(json, "loads")

    def sign(iid):
        counts["sign"] += 1
        return {"thumb_md": f"thumb-{iid}"}

    def read(**kwargs):
        return service.list_plot_tag_scenes("Bridge", user_id=1, sign_fn=sign, limit=3, **kwargs)

    data = read()
    assert len(data["top_actors"]) == 16 and data["total"] == 80
    assert counts == {"sign": 19, "loads": 3, "chapter_ids": 1, "film_index": 1}
    assert [v["canonical_key"] for v in data["items"]] == ["FILM-000", "FILM-001", "FILM-002"]
    first_id = data["items"][0]["id"]
    alias = read(actor=" alternate00 ")
    assert alias["top_actors"] == data["top_actors"] and alias["total"] == 4
    assert [v["canonical_key"] for v in alias["items"]] == ["FILM-000", "FILM-025", "FILM-050"]
    more = read(actor="Name00", offset=3)
    assert [v["canonical_key"] for v in more["items"]] == ["FILM-075"]
    assert counts == {"sign": 55, "loads": 7, "chapter_ids": 1, "film_index": 1}
    pinned = read(pin_mid=first_id + 4)
    assert pinned["items"][0]["id"] == first_id + 4
    assert read(group_canonical_keys={"FILM-070"})["total"] == 1
    assert read(allowed_library_keys=set())["total"] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE actors SET aliases_json='[]' WHERE canonical_name='Name00'")
    assert read(actor="alternate00")["total"] == 0
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE media_chapters SET chapters_json='[]' WHERE canonical_key='FILM-000'")
    assert all(v["metadata_id"] != first_id for v in read()["scenes"])
    assert counts["chapter_ids"] == 3


def test_shelf_chooses_editions_once_and_lookup_indexes_match_predicates(api, monkeypatch):
    _, ctx = api
    _seed(ctx)
    original = subtitles.chapter_ids
    calls = []

    def track(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(subtitles, "chapter_ids", track)
    for _ in range(2):
        body = ctx.subtitles.list_plot_tags_summary(user_id=1, sign_fn=ctx.sign_media_urls)
        assert body["items"][0]["name"] == "Bridge"
        assert body["items"][0]["film_count"] == 80
    assert len(calls) == 1
    with ctx.db.user_db() as conn:
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT DISTINCT canonical_key FROM media_plot_tags "
                            "WHERE lower(tag_name)=? ORDER BY created_at DESC", ("bridge",))
        assert any("SEARCH" in row[3] and "idx_plot_tag_lookup" in row[3] for row in plan)
    with ctx.db.catalog_db() as conn:
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT actor_id FROM actor_name_keys "
                            "WHERE replace(name_key,' ','')=?", ("alternate00",))
        assert any("SEARCH" in row[3] and "idx_plot_actor_lookup" in row[3] for row in plan)
