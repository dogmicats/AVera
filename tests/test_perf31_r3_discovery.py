"""Discovery tab reuse must respect account, visibility, source changes and current art."""
from contextlib import contextmanager

from server.domains.discovery import stable_facet_id
from test_perf31_catalog import seed
from test_subscription_inventory import api
from test_work_library import feed, full, second


def test_facet_tabs_share_only_current_works(api, monkeypatch):
    client, ctx = api
    second(client)
    ids = seed(ctx)
    feed(client, [full()])
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET director='D', studio='S', publisher='P'")
    service = ctx.discovery
    original = service._facet_catalog_rows
    calls = []

    def track(*args):
        calls.append(args[0])
        return original(*args)

    monkeypatch.setattr(service, "_facet_catalog_rows", track)

    def counts(kind, **kwargs):
        return {v["name"]: v["count"] for v in service.list_facets(kind, **kwargs)["items"]}

    assert counts("tag")["general"] == 12
    assert counts("series")[full()["series"]] == 1
    assert counts("director") == {"D": 12}
    assert counts("studio") == {"S": 12, full()["studio"]: 1}
    assert counts("publisher") == {"P": 12}
    assert calls == ["tag"]
    assert counts("studio", user_id=2) == {"S": 12}
    assert counts("studio", allowed_library_keys={"b"}) == {"S": 2}
    assert counts("director", allowed_library_keys={"b"}) == {"D": 2}
    assert counts("series", group_item_ids={ids[0], ids[3]}) == {"S": 2}
    assert calls == ["tag", "studio", "studio", "series"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET studio='New' WHERE id=?", (ids[0],))
    assert counts("studio")["New"] == 1 and len(calls) == 5


def test_studio_page_only_stats_candidate_logos_and_keeps_changes(api, monkeypatch):
    _, ctx = api
    with ctx.db.catalog_db() as conn:
        conn.executemany("INSERT INTO catalog_items(canonical_key,studio,created_at,updated_at) VALUES(?,?,'t','t')",
                         [(f"CODE-{i}", f"S{i}") for i in range(120)])
    root = ctx.discovery.photos_dir
    logo = root / f"studio-{stable_facet_id('studio', 'S3')}.jpg"
    logo.write_bytes(b"test")
    (root / "studio-unrelated.jpg").write_bytes(b"other")
    checked = []
    original = type(root).is_file

    def track(path):
        if path.parent == root:
            checked.append(path)
        return original(path)

    monkeypatch.setattr(type(root), "is_file", track)

    def logos():
        return [v["name"] for v in ctx.discovery.list_facets("studio", limit=120)["items"] if v["logo"]]

    assert logos() == ["S3"] and checked == [logo]
    logo.unlink()
    assert logos() == [] and checked == [logo]


def test_actor_group_and_access_count_only_once(api, monkeypatch):
    _, ctx = api
    ids = seed(ctx)
    original = ctx.db.catalog_for_user
    queries = []

    @contextmanager
    def observed(*args, **kwargs):
        with original(*args, **kwargs) as conn:
            conn.set_trace_callback(lambda sql: queries.append(sql) if "FROM item_actors ia" in sql else None)
            yield conn

    monkeypatch.setattr(ctx.db, "catalog_for_user", observed)
    scoped = ctx.discovery.list_actors(group_item_ids=set(ids[3:8]), allowed_library_keys={"a"})
    assert scoped["items"][0]["count"] == 2
    assert len(queries) == 1
    assert ctx.discovery.list_actors()["items"][0]["count"] == 4
    assert ctx.discovery.list_actors(content_type="western")["items"] == []
    assert len(queries) == 2
