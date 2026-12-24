"""Cloud receipts can be reconciled locally, never by guessing or resubmitting."""
import pytest

from test_download_center import (BASE, LEFT, ED, KEY, _catalog, api, attach, connect,
                                  indexed_file, now, pair_library, put, txn, viewer)


def received(client, ctx, *, mapped=True):
    remote = attach(ctx)
    connect(client)
    if mapped:
        pair_library(client, ctx, library="before", root="/before")
    item = put(ctx, link=ED.replace("sample.mkv", "sample_restored.mkv"))
    assert now(ctx, item)["state"] == "submitted"
    remote.query = {"state": "downloaded"}
    item = now(ctx, item)
    assert item["state"] == "downloaded"
    return remote, item, _catalog(ctx, KEY)


def test_mark_arrived_requires_revision_and_records_receipt(api):
    client, ctx = api
    remote, task, _ = received(client, ctx)
    calls = list(remote.calls)
    assert "mark_arrived" in client.get(BASE).json()["items"][0]["actions"]
    with pytest.raises(ValueError):
        ctx.downloads.change(1, task["task_id"], "mark_arrived", task["revision"] - 1)
    response = client.post(BASE + "/tasks/" + task["task_id"], json={"action": "mark_arrived", "revision": task["revision"]})
    assert response.is_success, response.text
    result = response.json()
    assert result["state"] == "completed" and result["progress"] == 100
    with txn(ctx) as c:
        assert c.execute("SELECT event FROM download_receipts WHERE task_id=? ORDER BY revision DESC LIMIT 1", (task["task_id"],)).fetchone()[0] == "marked_arrived"
    assert remote.calls == calls


def test_reconcile_existing_receipt_once_without_receiver(api):
    client, ctx = api
    service, old, iid = received(client, ctx)
    calls = list(service.calls)
    lid = pair_library(client, ctx)
    card = client.get(BASE).json()["items"][0]
    assert card["match_state"] == "indexed" and "自动核对" in card["reason"]
    assert not card["can_pair_arrival"]
    indexed_file(ctx, iid, "plain")
    indexed_file(ctx, iid, "old_restored", library="before")
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    sid = indexed_file(ctx, iid, "film_restored")
    assert ctx.downloads.dispatch.reconcile_indexed() == 1
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    with txn(ctx) as c:
        new = dict(c.execute("SELECT * FROM download_tasks").fetchone())
        assert tuple(c.execute("SELECT library_id,source_id FROM download_matches").fetchone()) == (lid, sid)
        assert new["state"] == "completed" and new["revision"] == old["revision"] + 1
        for k in ("task_id", "request_id", "remote_id", "provider", "account_ref", "folder_id", "resource_id"):
            assert new[k] == old[k]
    assert service.calls == calls
    assert client.get(BASE+"?tab=completed").json()["items"][0]["matched_source_id"] == sid


@pytest.mark.parametrize("fault", ["duplicate", "offline", "folder", "account", "ambiguous", "paused",
                                   "receiver", "receipt", "root", "held", "confirmed"])
def test_unproven_arrival_preserves_the_original_evidence(api, fault):
    client, ctx = api
    service, task, iid = received(client, ctx)
    pair_library(client, ctx)
    indexed_file(ctx, iid, "film_restored", online=fault != "offline")
    if fault == "duplicate":
        indexed_file(ctx, iid, "second_restored")
    if fault == "receiver":
        ctx.plugins._download_providers.pop(LEFT)
    if fault == "root":
        with ctx.db.catalog_db() as cat:
            cat.execute("UPDATE libraries SET root_path='/changed' WHERE library_key='sample'")
    with txn(ctx) as c:
        change = {
            "folder": "UPDATE download_inboxes SET folder_id='other'",
            "account": "UPDATE download_accounts SET account_ref='other'",
            "ambiguous": "UPDATE download_tasks SET state='needs_review'",
            "paused": "UPDATE download_tasks SET paused=1",
            "held": "UPDATE download_tasks SET migration_hold=1",
            "receipt": "DELETE FROM download_receipts WHERE state='downloaded'",
            "confirmed": "UPDATE download_matches SET source_id=99",
        }.get(fault)
        if change:
            c.execute(change)
        original = tuple(c.execute("SELECT * FROM download_matches").fetchone())
    calls = list(service.calls)
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    with txn(ctx) as c:
        assert tuple(c.execute("SELECT * FROM download_matches").fetchone()) == original
        assert c.execute("SELECT revision FROM download_tasks").fetchone()[0] == task["revision"]
    assert service.calls == calls


def test_pair_in_place_explicit_admin_once(api):
    client, ctx = api
    service, task, iid = received(client, ctx, mapped=False)
    url = BASE+"/tasks/"+task["task_id"]+"/arrival"
    calls = list(service.calls)
    assert client.get(url, headers=viewer(client)).status_code == 403
    assert client.get(url).json()["libraries"] == []
    from server.db.connection import utc_now_iso
    with ctx.db.catalog_db() as cat:
        lid = cat.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) "
            "VALUES(?,?,?, ?,?,?,?)", ("sample", "示例片库", "local", "/sample", '{"is_cloud_mount":true}',
                                     utc_now_iso(), utc_now_iso())).lastrowid
    indexed_file(ctx, iid, "film_restored")
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    choice = client.get(url).json()
    assert choice["count"] == 1 and choice["libraries"] == [{"name":"示例片库","id":lid,"suggested":False}]
    body = dict(confirm=True, library_id=lid, revision=choice["revision"])
    assert client.post(url, json=dict(body, confirm=False)).status_code in (403, 422)
    assert client.post(url, json=dict(body, revision="a"*32)).status_code == 409
    assert client.post(url, json=body).is_success
    assert client.post(url, json=body).status_code == 409
    assert client.get(BASE+"?tab=completed").json()["items"][0]["matched_item_id"] == iid
    assert service.calls == calls
