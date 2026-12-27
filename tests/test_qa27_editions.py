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
