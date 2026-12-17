"""Choose a folder for one order without configuring a receiver default."""
from test_download_center import BASE, LEFT, attach, txn, now
from test_download_intents import SERVICE, confirm, planned, resource, store
from test_download_selection import grant, scoped, sent, selection, wake
from test_subscription_inventory import api
from test_source_clues import viewer
from server.downloads import queue as q


def open_folders(client):
    result = client.post(SERVICE + "/folders", json={"parent_id": "0"})
    assert result.is_success and result.json()["items"][0]["id"] == "6"


def order(client, key, char):
    return dict(provider=LEFT, link_id=store(client, resource(key, "-LTX", char)))


def change(client, job, **extras):
    return client.post(BASE + "/tasks/" + job["task_id"] + "/folder",
                       json={"revision": job["revision"], "confirm": True, "folder_id": "6", **extras})


def test_manual_once_in_scoped_mode_does_not_bind_account_default(scoped):
    client, ctx, handler, iid = scoped
    grant(ctx)
    assert client.post(SERVICE + "/status", json={}).is_success
    draft = selection(client, iid)
    view = planned(client, draft)
    assert view["can_choose_folder"] and view["auto_submit"] and not view["folder"]
    assert "首次" in view["explanation"]
    single = dict(draft, once_folder_id="6")
    assert client.post(BASE+"/preview", json=dict(picks=[single])).status_code == 409
    open_folders(client)
    agreed = planned(client, single)
    assert agreed["folder"] == "已选目录" and agreed["rule"] == "仅本次指定"
    assert not agreed["folder_key"] and agreed["revision"] != view["revision"]
    assert not sent(handler)
    assert confirm(client, single, view).status_code == 409
    assert confirm(client, draft, agreed).status_code == 409
    assert confirm(client, dict(single, folder_key="manual"), agreed).status_code == 409
    assert client.post(BASE + "/selections", json=single).status_code == 409
    task = confirm(client, single, agreed).json()["task"]
    assert task["state"] == "queued" and task["intent"]["folder"] == agreed["folder"]
    assert not change(client, task).is_success
    assert not client.get(BASE + "/choices").json()["selection"]["routes"]["magnet"]["folder"]
    with txn(ctx) as c:
        assert not c.execute("SELECT 1 FROM download_destinations").fetchone()
        assert q.get_task(c, 1, task["task_id"])["folder_id"] == "6"
    assert not sent(handler)
    assert client.post(SERVICE + "/status", json={}).is_success
    assert wake(ctx) == 1 and [r["destination"] for r in sent(handler)] == ["6"]
    assert client.get(SERVICE + "/inboxes").json()["destinations"][0]["name"] == agreed["folder"]
    wake(ctx)
    assert len(sent(handler)) == 1


def test_unsubmitted_order_set_only_one_recheck_same_session_and_impact(api):
    client, ctx = api
    handler = attach(ctx)
    ctx.downloads.dispatch.enabled = True
    checked = client.post(SERVICE+"/status", json={}).json()["destinations"][0]
    assert checked["waiting_count"] == 0
    open_folders(client)
    a, b = order(client, "ARC-118", "a"), order(client, "ARC-119", "b")
    first = confirm(client, a, planned(client, a)).json()["task"]
    second = confirm(client, b, planned(client, b)).json()["task"]
    assert first["state"] == second["state"] == "waiting_destination"
    assert first["can_choose_folder"] and first["intent"]["marks"] == ["LTX"]
    with txn(ctx) as c:
        other = q.get_task(c, 1, second["task_id"])
    default = dict(key="default", folder_id="6")
    assert client.post(SERVICE+"/destination", json=dict(default, waiting_revision=checked["waiting_revision"])).status_code == 409
    assert not change(client, first, confirm=False).is_success
    assert not change(client, first, folder_id="0").is_success
    assert not change(client, first, revision=800).is_success
    assert not change(client, first, folder_id="7").is_success
    assert not sent(handler)
    saved = change(client, first)
    assert saved.is_success
    assert "no-store" in saved.headers["Cache-Control"]
    assert saved.json()["state"] == "queued" and saved.json()["intent"]["folder"] == "已选目录"
    assert not change(client, first).is_success
    with txn(ctx) as c:
        assert q.get_task(c, 1, second["task_id"]) == other
        assert not c.execute("SELECT 1 FROM download_destinations").fetchone()
    assert client.get(BASE).json()["providers"][0]["destinations"][0]["waiting_count"] == 1
    assert not ctx.downloads.dispatch.tick()
    now(ctx, first)
    assert len(sent(handler)) == 1
    assert not change(client, first, revision=saved.json()["revision"]).is_success
    assert not client.post(BASE+"/tasks/"+second["task_id"]+"/folder", headers=viewer(client), json={
        "revision": second["revision"], "folder_id":"6", "confirm":True}).is_success


def test_selection_and_location_bind_exact_resource_owner_and_receiver(scoped):
    client, ctx, handler, iid = scoped
    grant(ctx)
    handler.state = "waiting_quota"
    assert client.post(SERVICE + "/status", json={}).is_success
    open_folders(client)
    draft = dict(selection(client, iid), once_folder_id="6")
    old = planned(client, draft)
    assert "额度" in old["note"]
    ctx.downloads.access._sessions.clear()
    assert not confirm(client, draft, old).is_success
    open_folders(client)
    task = confirm(client, draft, planned(client, draft)).json()["task"]
    assert task["state"] == "waiting_quota"
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET folder_id='9' WHERE task_id=?", (task["task_id"],))
    handler.state = "ready"
    assert client.post(SERVICE + "/status", json={}).is_success
    wake(ctx)
    assert not sent(handler)
    with txn(ctx) as c:
        assert q.get_task(c, 1, task["task_id"])["state"] == "waiting_destination"
