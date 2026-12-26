"""The shelf, group preview and reopened group should agree on a title's state."""
import secrets

from server.providers.base import upsert_catalog_source, upsert_catalog_item
from test_subscription_inventory import api, _login, _source, _catalog


def _browse(c, params, headers=None):
    result = c.get("/api/user/browse", params=params, headers=headers or {})
    assert result.is_success, result.status_code
    return {v["id"]: v for v in result.json()["items"]}


def test_library_group_filters_preserve_missing_offline_remote_and_multi(api):
    c, ctx = api
    a, b, d, e, f = [_catalog(ctx, "FEST-" + str(i)) for i in range(210, 215)]
    _source(ctx, b, "one", online=False, library="west")
    _source(ctx, d, "two", tags=["EN"], sub=True, library="west")
    _source(ctx, e, "three", tags=["CHS"], sub=True, library="east")
    _source(ctx, e, "four", library="west")
    with ctx.db.catalog_db() as db:
        upsert_catalog_source(db, item_id=f, provider="local", library_key="east", file_path="/t/v.strm",
                              is_strm=True, stream_ref="https://media.invalid/watch")
        upsert_catalog_source(db, item_id=a, provider="local", library_key="west", file_path="/t/empty.strm",
                              is_strm=True, stream_ref="")
        db.execute("UPDATE catalog_items SET has_metadata=0,release_date='',plot='',studio=''")
        db.execute("""UPDATE catalog_items SET has_metadata=1,release_date='2018-02-11',plot='A',
                   poster_path='cover.jpg',actors_json='["白昼"]',tags_json='["演示"]',
                   director='星海',extrafanart_json='["still.jpg"]' WHERE id IN (?,?)""", (a, e))
    cases = [
        ({"stock": "missing"}, {a}), ({"stock": "owned"}, {b, d, e, f}),
        ({"stock": "online"}, {d, e, f}), ({"stock": "offline"}, {b}),
        ({"stock": "strm"}, {f}), ({"stock": "remote"}, {f}), ({"stock": "local"}, {b, d, e}),
        ({"stock": "local", "online_only": "1"}, {d, e}), ({"sub": "1"}, {e}), ({"sub": "zh"}, {e}),
        ({"libs": "west,east"}, {e}), ({"multi": "1"}, {e}),
        ({"has_metadata": "0"}, {b, d, f}), ({"has_metadata": "1", "stock": "missing"}, {a}),
        ({"director": "星海", "has_plot": "1", "year_from": "2017", "year_to": "2019", "stock": "owned"}, {e}),
        ({"q": "星海 FEST-213", "qmode": "or", "stock": "owned", "tag_names": "演示"}, {e}),
        ({"has_stills": "1", "has_cover": "1", "has_cast": "1", "has_tags": "1"}, {a, e}),
        ({"has_episode": "0", "has_trailer": "0", "has_cover": "0"}, {b, d, f}),
    ]
    group = ""
    for spec, expected in cases:
        assert set(_browse(c, spec)) == expected, spec
        payload = {"filter": {"library_query": spec}}
        preview = c.post("/api/v1/groups/preview", json=payload)
        assert preview.is_success and preview.json()["total"] == len(expected), (spec, preview.text)
        if not group:
            created = c.post("/api/v1/groups", json={**payload, "name": "筛选条件"})
            group = created.json()["group"]["group_key"]
        else:
            assert c.put("/api/v1/groups/" + group, json=payload).is_success
        for iid in (a, e):
            ctx.smart_groups.recompute_item(iid)
        assert set(_browse(c, {"group_key": group})) == expected, spec
        assert c.post("/api/v1/groups/recompute").is_success
        assert set(_browse(c, {"group_key": group})) == expected, spec
    rows = _browse(c, {})
    assert rows[a]["source_count"] == 0 and not rows[a]["is_online"]
    assert rows[b]["source_count"] == 1 and not rows[b]["is_online"]
    assert rows[e]["source_count"] == 2 and rows[e]["is_online"]
    scoped = {"filter": {"library_query": {"group_key": group}}}
    assert c.post("/api/v1/groups/preview", json=scoped).json()["total"] == len(expected)
    assert c.put("/api/v1/groups/" + group, json=scoped).status_code == 400
    scoped["filter"]["library_query"]["stock"] = "offline"
    child = c.post("/api/v1/groups", json={**scoped, "name": "分组内离线"}).json()["group"]["group_key"]
    assert set(_browse(c, {"group_key": child})) == {b}
    cyclic = {"filter": {"library_query": {"group_key": child}}}
    assert c.put("/api/v1/groups/" + group, json=cyclic).status_code == 400
    assert c.post("/api/v1/groups/recompute").is_success
    assert set(_browse(c, {"group_key": child})) == {b}
    invalid = {"filter": {"library_query": {"stock": "bad"}}}
    assert c.put("/api/v1/groups/" + group, json=invalid).status_code == 400
    assert c.post("/api/v1/groups", json={**invalid, "name": "无效条件"}).status_code == 400
    assert c.post("/api/v1/groups/recompute").is_success
    assert set(_browse(c, {"group_key": group})) == expected
    visitor = dict(username="visitor", password=secrets.token_urlsafe(18), allowed_library_ids=["west"])
    assert c.post("/api/v1/users", json=visitor).is_success
    h = _login(c, visitor)
    assert _browse(c, {"stock": "remote"}, h) == {}
    scoped = _browse(c, {"stock": "owned"}, h)
    assert scoped[e]["source_count"] == 1 and not scoped[e]["marks"]


def test_footprint_sorted_by_rating_time_not_release_and_private(api):
    c, ctx = api
    a, b = _catalog(ctx, "RATE-201"), _catalog(ctx, "RATE-202")
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,?,?,?)", [
            ("RATE-201", 1, "2026-09-10"), ("RATE-202", 5, "2026-04-02"),
        ])
    rated = _browse(c, {"myrating": "1", "sort": "rated_at"})
    assert list(rated) == [a, b] and rated[a]["rated_at"] == "2026-09-10"
    assert list(_browse(c, {"myrating": "1", "sort": "myrating"})) == [b, a]
    visitor = dict(username="visitor", password=secrets.token_urlsafe(18))
    assert c.post("/api/v1/users", json=visitor).is_success
    assert not _browse(c, {"myrating": "1"}, _login(c, visitor))
