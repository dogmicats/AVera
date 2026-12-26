"""Static lists use ordinary full selection or explicit edits from two open devices."""
from test_subscription_inventory import api, _catalog, _source


def prepare(api):
    client, ctx = api
    iid = _catalog(ctx, "DEMO-101")
    _source(ctx, iid, "one")
    ids = [client.post("/api/user/collections", json={"name": name}).json()["id"]
           for name in ("甲", "乙", "丙", "丁")]
    return client, f"/api/user/collections/of/{iid}", "/api/v1/collections/of/DEMO-101", ids


def test_moving_to_a_deleted_list_keeps_old_placement(api):
    client, web, v1, (a, b, c, _) = prepare(api)
    assert client.put(web, json={"ids": [a]}).json()["ids"] == [a]
    assert client.delete(f"/api/v1/collections/{b}").json()["removed"] == 1
    for url, payload in ((web, {"ids": [b], "previous_ids": [a]}),
                         (web, {"ids": [b, c]}), (v1, {"ids": [b]})):
        assert client.put(url, json=payload).status_code == 409
        assert client.get(web).json()["ids"] == [a]
        assert client.get(v1).json()["ids"] == [a]
    assert client.put(v1, json={"ids": []}).json() == {"ok": True, "ids": [], "favorite": True}


def test_deleted_unchanged_list_does_not_block_another_edit(api):
    client, web, v1, (a, b, c, d) = prepare(api)
    previous = client.put(web, json={"ids": [a, b]}).json()["ids"]
    assert client.delete(f"/api/user/collections/{b}").json()["removed"] == 1
    assert client.put(v1, json={"ids": [a, d]}).json()["ids"] == [a, d]
    # Keep a stale, unchanged choice for b, remove a, add c and preserve d.
    res = client.put(web, json={"ids": [b, c], "previous_ids": previous})
    assert res.json()["ids"] == [c, d]
    assert client.get(v1).json()["ids"] == [c, d]
    assert client.put(web, json={"ids": [], "previous_ids": [c]}).json()["ids"] == [d]
    assert client.put(web, json={"ids": []}).json()["ids"] == []


def test_v1_accepts_explicit_clear_but_not_a_missing_or_broken_selection(api):
    client, web, v1, (a, b, c, _) = prepare(api)
    previous = client.put(web, json={"ids": [a]}).json()["ids"]
    client.put(web, json={"ids": [a, b], "previous_ids": previous}).raise_for_status()
    assert client.put(v1, json={"ids": [a, c], "previous_ids": previous}).json()["ids"] == [a, b, c]
    assert client.put(v1).is_client_error
    for body in ({}, {"ids": None}, {"ids": "1"}, {"ids": [True]}, {"ids": [1.5]},
                 {"ids": [], "previous_ids": {}}, {"ids": [], "previous_ids": ["bad"]}):
        assert client.put(v1, json=body).status_code == 400
    assert client.get(web).json()["ids"] == [a, b, c]
    assert client.put(v1, json={"ids": [str(a), a]}).json()["ids"] == [a]
    assert client.put(v1, json={"ids": []}).json()["ids"] == []
    assert client.get(web).json()["ids"] == []
