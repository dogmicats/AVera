"""Default Web categories and three concurrent favorites use the same scoped facts."""
from concurrent.futures import ThreadPoolExecutor
import json

from server.domains.discovery import stable_facet_id
from test_perf31_catalog import api, seed
from test_perf31_r3_favorites import _favorite
from test_work_library import feed, full, second


def test_favorites_share_one_scope_and_cannot_publish_partial_metadata(api, monkeypatch):
    client, ctx = api
    ids = seed(ctx)
    second(client)
    feed(client, [full()])
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET director='  Dana　'")
        conn.execute("UPDATE catalog_items SET tags_json='broken' WHERE id=?", (ids[1],))
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO facet_hidden VALUES(1,'tag','odd','today')")
    service = ctx.discovery
    reads = []
    original = service._facet_catalog_rows

    def capture(*args):
        reads.append(args)
        return original(*args)

    monkeypatch.setattr(service, "_facet_catalog_rows", capture)
    _favorite(ctx, "tag", [str(stable_facet_id("tag", "even")), full()["tags"][0]])
    _favorite(ctx, "director", ["Dana"])
    _favorite(ctx, "series", ["S"])

    def favorite(kind):
        return client.get(f"/api/user/facets/{kind}?favorite=true&limit=500").raise_for_status().json()

    with ThreadPoolExecutor(max_workers=3) as pool:
        tag, director, series = pool.map(favorite, ("tag", "director", "series"))
    assert len(reads) == 1
    assert {item["name"]: item["count"] for item in tag["items"]} == {"even": 6, full()["tags"][0]: 1}
    assert tag["hiddenCount"] == 1
    assert director["items"][0]["count"] == 12
    assert series["items"][0]["count"] == 12
    assert service.list_facets("tag", limit=120)["items"][0]["count"] == 11
    _favorite(ctx, "tag", ["general"])
    assert favorite("tag")["items"][0]["count"] == 11
    assert len(reads) == 1
    assert service.list_facets("tag", favorite=True, allowed_library_keys={"b"})["items"][0]["count"] == 2
    assert service.list_facets("tag", favorite=True, group_item_ids=set(ids[:4]))["items"][0]["count"] == 3
    assert service.list_facets("tag", favorite=True, allowed_library_keys=set())["items"] == []
    assert service.list_facets("tag", favorite=True, user_id=2)["items"] == []
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET tags_json='[]' WHERE id=?", (ids[2],))
    assert favorite("tag")["items"][0]["count"] == 10


def test_revisit_retains_tied_summary_order_without_reusing_urls_or_user_fields(api):
    client, ctx = api
    ids = seed(ctx)
    with ctx.db.catalog_db() as conn:
        conn.executemany("UPDATE catalog_items SET number=?,tags_json=? WHERE id=?",
                         [(f"AB{i % 4}-1", json.dumps(["common", f"tag{i % 6}"]), iid)
                          for i, iid in enumerate(ids)])
    service = ctx.discovery
    calls = []

    def sign(iid):
        calls.append(iid)
        return {"thumb_md": "" if iid == ids[-1] else f"image-{iid // 2}"}

    first = service.list_facets("tag", limit=120, sign_fn=sign)["items"][0]
    assert first["count"] == 12
    assert [tag["name"] for tag in first["topTags"]] == ["tag5", "tag4", "tag3", "tag2", "tag1"]
    assert first["prefixes"] == ["AB3", "AB2", "AB1"]
    assert len(set(first["posters"])) == 4
    assert len(calls) == len(set(calls))
    members = service._collect_native_facets("tag")["common"]["members"]
    cached = members.summary
    first["prefixes"].clear()
    first["topTags"].clear()
    _favorite(ctx, "tag", ["common"])
    result = client.get("/api/user/facets/tag?sort_by=count&order=desc&limit=120&offset=0")
    second_page = result.raise_for_status().json()["items"][0]
    assert second_page["favorite"] and second_page["prefixes"] == ["AB3", "AB2", "AB1"]
    assert len(second_page["topTags"]) == 5
    assert [item["id"] for item in second_page["posterItems"]] == ids[::-1][:4]
    assert members.summary is cached
