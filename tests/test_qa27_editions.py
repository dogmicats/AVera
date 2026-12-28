"""Compare real catalog, browse and smart search with a per-file oracle."""
import secrets

from test_subscription_inventory import api, _login, _catalog, _source


def test_filter_edition_across_visible_libraries(api):
    c, ctx = api
    combos = [
        [(True, ["4K", "中字"])],
        [(True, ["4K"]), (True, ["中字"])],
        [(False, ["4K", "中字"]), (True, [])],
        [(True, []), (True, ["4K", "中字"])],
        [(True, ["4K"]), (False, ["中字"])],
    ]
    for n, sources in enumerate(combos, 1):
        key = f"KITE-{n+800}"
        iid = _catalog(ctx, key)
        for j, (online, tags) in enumerate(sources):
            _source(ctx, iid, f"{key}-{j}", tags=tags, online=online, library=["east", "west"][j])
    creds = dict(username="reviewer", password=secrets.token_urlsafe(18))
    uid = ctx.auth.create_user(**creds, allowed_library_ids=["east"])
    reader = _login(c, creds)
    for allowed in (["east"], ["east", "west"], ["west"]):
        ctx.auth.update_user(uid["id"], {"allowed_library_ids": allowed})
        for online in (True, False):
            expected = {f"KITE-{n+800}" for n, sources in enumerate(combos, 1) if any(
                (available or not online) and {"4K", "中字"}.issubset(tags) and ["east", "west"][j] in allowed
                for j, (available, tags) in enumerate(sources))}
            for path in ("/api/v1/catalog/items", "/api/user/browse"):
                for params in [dict(marks="4K,中字"), dict(marks="4K", sub="zh")]:
                    data = c.get(path, params=dict(params, online_only=int(online)), headers=reader).json()
                    assert {r["canonical_key"] for r in data["items"]} == expected
            query = "4K 中字" + (" 能直接播放" if online else "")
            data = c.post("/api/v1/search/smart", json=dict(q=query, interpret=False), headers=reader).json()
            assert {r["canonical_key"] for r in data["films"]} == expected


def test_library_online_before_count_and_pagination(api):
    c, ctx = api
    sources = {}
    for i, pair in enumerate([(True, False), (False, True), (True, True), (True, None)], 1):
        key = f"SAIL-{i+700}"
        iid = _catalog(ctx, key)
        for lib, online in zip(("east", "west"), pair):
            if online is not None:
                sources[key, lib] = _source(ctx, iid, f"{key}-{lib}", online=online, library=lib)
    creds = dict(username="patron", password=secrets.token_urlsafe(18))
    uid = ctx.auth.create_user(**creds, allowed_library_ids=["east", "west"])["id"]
    reader = _login(c, creds)
    for path in ("/api/v1/catalog/items", "/api/user/browse"):
        for scope, expected in [("east", {701, 703, 704}), ("west", {702, 703}), ("east,west", {703})]:
            query = {"libs" if "," in scope else "library_key": scope}
            for online in (dict(online_only=1), dict(stock="online")):
                pages = [c.get(path, params=dict(query, **online, limit=1, offset=i), headers=reader).json()
                         for i in range(len(expected) + 1)]
                assert all(page["total"] == len(expected) for page in pages)
                assert not pages[-1]["items"]
                cards = [page["items"][0] for page in pages[:-1]]
                assert {row["canonical_key"] for row in cards} == {f"SAIL-{n}" for n in expected}
                for row in cards:
                    fact = row["file_fact"]
                    assert fact["online"]
                    assert fact["source_id"] in {sources[row["canonical_key"], lib] for lib in scope.split(",")}
        assert c.get(path, params={"library_key": "west"}, headers=reader).json()["total"] == 3
    ctx.auth.update_user(uid, {"allowed_library_ids": ["east"]})
    for path in ("/api/v1/catalog/items", "/api/user/browse"):
        params = dict(library_key="west", online_only=1)
        assert not c.get(path, params=params, headers=reader).json()["items"]
        params["library_key"] = "east"
        assert c.get(path, params=params, headers=reader).json()["total"] == 3


def test_online_filter_uses_the_requested_kind_before_pagination(api):
    from server.providers.base import upsert_catalog_source
    c, ctx = api
    for i, (local, remote) in enumerate([(True, False), (False, True), (True, True)], 1):
        key = f"LAND-{800+i}"
        iid = _catalog(ctx, key)
        _source(ctx, iid, key, online=local, library="east")
        with ctx.db.catalog_db() as db:
            upsert_catalog_source(db, item_id=iid, library_key="west", provider="strm",
                                  file_path=f"/west/{key}.strm", stream_ref=f"https://offline.invalid/{key}",
                                  is_strm=True, is_online=remote)
    for path in ("/api/v1/catalog/items", "/api/user/browse"):
        for stock, ids in (("local", [801, 803]), ("remote", [802, 803]), ("strm", [802, 803])):
            params = dict(stock=stock, sort="number", order="asc")
            assert c.get(path, params=params).json()["total"] == 3
            for i, n in enumerate(ids):
                page = c.get(path, params=dict(params, online_only=1, limit=1, offset=i)).json()
                assert page["total"] == 2
                assert page["items"][0]["canonical_key"] == f"LAND-{n}"
                assert page["items"][0]["file_fact"]["online"]
