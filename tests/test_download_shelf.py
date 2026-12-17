"""Personal saved links never imply work, even when a service later appears."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.downloads.service import DownloadCenter
from test_download_center import BASE, ED, LEFT, attach
from test_source_clues import HINT, KEY, keep, viewer
from test_subscription_inventory import api, _catalog, _item, _source


def shelf(c, op, **values):
    r = c.post(f"{BASE}/links/{op}", json=values)
    assert r.is_success, r.status_code
    assert "no-store" in r.headers["cache-control"]
    if op != "copy":
        assert "magnet:?" not in r.text and "ed2k://" not in r.text
    return r.json()


def test_without_services_or_account_setup_no_queue_on_restore(api):
    client, ctx = api
    assert not client.get(BASE).json()["providers"]
    a = shelf(client, "save", selected_uri=HINT + "&tr=private", title="一封信")
    b = shelf(client, "save", selected_uri=ED)
    duplicate = shelf(client, "save", selected_uri=HINT.replace(KEY, "other"))
    assert duplicate == dict(id=a["id"], created=False)
    assert shelf(client, "save", selected_uri=ED.replace("sample.mkv", "renamed.mp4"))["id"] == b["id"]
    assert shelf(client, "list", q="一封信 608")["total"] == 1
    assert shelf(client, "list", q="private")["total"] == 0
    assert shelf(client, "list", limit=1, offset=1)["items"][0]["id"] == a["id"]
    assert shelf(client, "copy", ids=[b["id"], a["id"]])["uris"] == [ED, HINT + "&tr=private"]
    assert client.get(BASE).json()["saved_count"] == 2
    assert client.get(BASE).json()["total"] == 0
    assert client.get(BASE + "/activity?details=true").json()["items"] == []
    assert client.get("/api/v1/pool/items").json()["items"] == []
    receiver = attach(ctx)
    for path, body in [("status", {}), ("folders", {"parent_id": "0"}), ("destination", {"key": "default", "folder_id": "6"})]:
        assert client.post(BASE + "/providers/" + LEFT + "/" + path, json=body).is_success
    for enabled, limited in [(True, False), (False, True)]:
        reopened = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=enabled, upgrade_dispatch=limited)
        assert reopened.links.listing(1)["total"] == 2
        assert reopened.dispatch.tick() == 0
    assert all(op != "submit" for op, _ in receiver.calls)
    assert shelf(client, "remove", ids=[a["id"]]) == {"removed": 1}
    assert shelf(client, "list")["total"] == 1


def test_multiselect_and_revocation_are_all_or_nothing(api):
    c, ctx = api
    headers = viewer(c)
    a = shelf(c, "save", selected_uri=HINT)
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET can_download=1 WHERE id=2")
    target = BASE + "/links/"
    assert c.post(target + "list", headers=headers, json={}).json()["total"] == 0
    other = c.post(target + "save", headers=headers, json=dict(selected_uri=HINT)).json()
    assert other["id"] != a["id"]
    for op in ("copy", "remove"):
        for ids in ([a["id"], other["id"]], [a["id"], a["id"]], [a["id"]] * 51):
            res = c.post(target + op, json=dict(ids=ids))
            assert res.status_code in (409, 422) and HINT not in res.text
    assert shelf(c, "list")["total"] == 1
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET can_download=0 WHERE id=2")
    for op, body in [("list", {}), ("save", dict(selected_uri=ED)), ("copy", dict(ids=[other["id"]])),
                     ("remove", dict(ids=[other["id"]]))]:
        assert c.post(target + op, headers=headers, json=body).status_code == 403


def test_concurrent_identity_and_private_inputs(api):
    c, ctx = api
    def click(i):
        return ctx.downloads.links.save(1, selected_uri=HINT + "&tr=" + str(i))
    with ThreadPoolExecutor(max_workers=5) as workers:
        results = list(workers.map(click, range(5)))
    assert len(set(x["id"] for x in results)) == 1 and sum(x["created"] for x in results) == 1
    for invalid in ("https://invalid.example/path", HINT + "\n" + ED, HINT + "&xt=urn:btih:" + "e"*40,
                    HINT + "&dn=another.mp4", "forbidden" * 2000):
        resp = c.post(BASE + "/links/save", json={"selected_uri": invalid})
        assert resp.status_code in (409, 422)
        assert invalid not in resp.text and "no-store" in resp.headers["cache-control"]
    assert c.post(BASE + "/links/save", json={"selected_uri": HINT, "user_id": 2}).status_code == 422


def test_pick_is_not_wanted_and_catalog_requires_real_link(api):
    c, ctx = api
    keep(c)
    item = _item(c, KEY)
    with ctx.db.user_db() as db:
        db.execute("UPDATE subscription_pool_items SET decision='new' WHERE id=?", (item["id"],))
    assert c.post(BASE + "/links/save", json={"item_id": item["id"], "selected_uri": ED}).status_code == 409
    a = shelf(c, "save", item_id=item["id"], selected_uri=HINT)
    assert _item(c, KEY)["state"] == "new"
    assert shelf(c, "list")["total"] == 1
    iid = _catalog(ctx, KEY)
    bad = dict(catalog_id=iid, selected_uri=ED)
    assert c.post(BASE+"/links/save", json=bad).status_code == 409
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,created_at) "
                   "VALUES (1,?,'ed2k','电影',?,datetime('now'))", (KEY, ED))
    b = shelf(c, "save", **bad)
    assert shelf(c, "list")["total"] == 2
    assert shelf(c, "remove", ids=[a["id"], b["id"]])["removed"] == 2
    assert _item(c, KEY)["state"] == "new"
    assert c.get(BASE).json()["total"] == 0
