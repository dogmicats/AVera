"""Live grants on both versions of personal library endpoints."""
import secrets
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from test_subscription_inventory import api, _catalog, _source, _login, _item


def test_personal_grants_and_wishes(api):
    admin, ctx = api
    with ctx.db.catalog_db() as db:
        for lib in ("red", "blue"):
            db.execute("INSERT INTO libraries(library_key,name,provider,created_at,updated_at) "
                       "VALUES(?,?,'local','now','now')", (lib, lib))
    details = dict(username="reader", password=secrets.token_urlsafe(22))
    uid = ctx.auth.create_user(**details, allowed_library_ids=["red", "blue"])["id"]
    key, shared = "GATE-999", "GATE-998"
    iid, both = _catalog(ctx, key), _catalog(ctx, shared)
    _source(ctx, iid, key, library="red")
    _source(ctx, both, "one", library="red")
    _source(ctx, both, "two", library="blue")
    watch, rate, fav = "/api/v1/watch-later/", "/api/v1/user/ratings/", "/api/v1/user/favorites/"
    old = TestClient(admin.app)
    old.headers.update(_login(old, details))
    folders = "/api/v1/collections"
    cid = old.post(folders, json={"name": "recent"}).json()["id"]
    route = folders + "/of/"
    assert old.post(watch + key).is_success
    assert old.put(rate + key, json={"score": 4}).is_success
    ctx.auth.update_user(uid, {"allowed_library_ids": ["blue"]})
    new = TestClient(admin.app)
    new.headers.update(_login(new, details))

    def check(c):
        assert c.get("/api/v1/catalog/items/" + key).status_code == 403
        for path in (watch[:-1], "/api/user/watch_later", "/api/v1/ratings", "/api/user/ratings"):
            res = c.get(path)
            assert res.is_success and key not in res.text
        for k in (key, "UNKNOWN-999"):
            assert c.put(route + k, json={"ids": [cid]}).status_code == 403
            assert c.get(route + k).status_code == 403
            assert c.put(fav + k).status_code == 403
            assert c.post(watch + k).status_code == 403
            assert c.put(rate + k, json={"score": 2}).status_code == 403
        assert c.put(f"/api/user/favorites/{iid}").status_code == 403
        assert c.delete(f"/api/user/watch_later/{iid}").status_code == 403
        assert c.put(fav + shared).json()["total"] == 1
        assert c.post(watch + shared).json()["total"] == 1

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(check, [old, new]))
    with ctx.db.user_db() as db:
        assert [r[0] for r in db.execute("SELECT canonical_key FROM favorites WHERE user_id=?", (uid,))] == [shared]
    outside = "OTHER-751"
    assert old.post("/api/v1/pool/import-batch", json={"items": [{"number": outside}]}).is_success
    pid = _item(old, outside)["id"]
    assert old.post(f"/api/v1/pool/items/{pid}/decide", json={"decision": "want"}).is_success
    assert _item(old, outside)["state"] == "wanted"
    ctx.auth.update_user(uid, {"allowed_library_ids": ["red", "blue"]})
    assert key in old.get(watch[:-1]).json()["canonical_keys"]
    assert new.get("/api/v1/ratings/" + key).json()["score"] == 4
    assert old.put(fav + key).json()["total"] == 2
    def counts(c):
        data = c.get(folders).json()
        return data["favorites"], data["placed"], data["items"][0]["n"]

    assert counts(old) == (2, 0, 0)
    assert old.put(route + key, json={"ids": [cid]}).is_success
    assert counts(new) == (2, 1, 1)
    ctx.auth.update_user(uid, {"allowed_library_ids": ["blue"]})
    assert counts(old) == (1, 0, 0)
    assert new.put(route + key, json={"ids": []}).status_code == 403
    assert new.put(route + shared, json={"ids": [cid]}).is_success
    assert counts(old) == (1, 1, 1)
    ctx.auth.update_user(uid, {"allowed_library_ids": ["red", "blue"]})
    assert new.get(route + key).json()["ids"] == [cid]
    assert counts(old) == (2, 2, 2)
    old.close()
    new.close()
