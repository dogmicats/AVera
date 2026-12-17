"""Paged profile results must be counted after library permissions, including narrow searches."""
from test_subscription_inventory import api, upsert_catalog_item, upsert_catalog_source


def fill(ctx):
    with ctx.db.catalog_db() as c, ctx.db.user_db() as u:
        for n in range(122):
            key = f"LIST-{n:03}"
            iid = upsert_catalog_item(c, canonical_key=key, number=key, title=f"旅行手记 {n}")
            upsert_catalog_source(c, item_id=iid, provider="local", library_key="other" if n == 0 else "sample",
                                  file_path=f"/sample/{n}.mp4", is_online=True)
            u.execute("INSERT INTO history(user_id,canonical_key,played_at,position,duration,finished,plays) "
                      "VALUES (1,?, '2025-01-01', ?,1000,?,?)", (key, 950 if n == 4 else 946, n == 4, n))
            u.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES (1,?, '2025-01-01')", (key,))
        c.execute("UPDATE catalog_items SET actors_json=? WHERE canonical_key=?", ('["测试演员"]', "LIST-121"))


def test_profile_visibility_and_paging(api, monkeypatch):
    client, ctx = api
    fill(ctx)
    import server.compat.router as router
    monkeypatch.setattr(router, "resolve_allowed_library_keys", lambda *a: {"sample"})
    for url in ("/api/user/favorites?visible=1", "/api/user/history?order=recent", "/api/user/history?order=plays"):
        first = client.get(url + "&limit=120").json()
        last = client.get(url + "&limit=120&offset=120").json()
        assert first["total"] == last["total"] == 121
        assert len(first["items"]) == 120 and len(last["items"]) == 1
        assert {i["number"] for i in first["items"] + last["items"]} == {f"LIST-{n:03}" for n in range(1, 122)}
    for word in ["旅行手记 121", "测试演员", "list-121"]:
        item, = client.get("/api/user/history", params={"q": word}).json()["items"]
        assert item["number"] == "LIST-121" and item["position"] == 946 and item["finished"] is False
    assert client.get("/api/user/history?unfinished=1").json()["total"] == 120
    assert client.get("/api/user/history?q=list-000").json()["total"] == 0
    assert client.get("/api/user/history?q=%25").json()["total"] == 0
