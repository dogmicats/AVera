"""The title-free header and the visible tray share owner and progress rules."""
from __future__ import annotations

import json

from test_download_center import BASE, LEFT, attach, put, txn
from test_local_copies import BASE as LOCAL, finish, prepare, sample, select
from test_source_clues import viewer
from test_subscription_inventory import api

URL = BASE + "/activity"


def overview(client, **kw):
    response = client.get(URL, params={"details": True}, **kw)
    assert response.status_code == 200, response.status_code
    assert "no-store" in response.headers["Cache-Control"]
    assert all(s not in response.text for s in ("magnet:", "ed2k:", "account_ref", "folder_id", "uri", "manifest_json"))
    return response.json()


def test_overview_counts_only_no_provider_calls_and_isolated(api):
    client, ctx = api
    recv = attach(ctx)
    other = viewer(client)
    task = put(ctx, title="Owner only")
    header = client.get(URL)
    assert header.json() == dict(user_id=1, active=0, attention=1, items=[], setup=False, can_local=True)
    assert task["task_id"] not in header.text and "Owner only" not in header.text
    foreign = overview(client, headers=other)
    assert foreign["items"] == [] and not foreign["can_local"]
    mine = overview(client)
    it, = mine["items"]
    assert mine["setup"] and it["needs_setup"] and it["kind"] == "cloud"
    assert it["title"] == "Owner only" and it["progress"] is None
    assert "pause" in it["actions"] and "cancel" not in it["actions"]
    assert "mark_arrived" not in it["actions"]
    assert recv.calls == []
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='downloaded',progress=100,title='https://example.invalid'")
    complete, = overview(client)["items"]
    assert "待入库" in complete["status"] and complete["bucket"] == "active"
    assert "example.invalid" not in complete["title"] and complete["actions"] == ["check", "mark_arrived"]
    assert recv.calls == []


def test_mixed_lists_and_old_attempt_cannot_control_resumed_copy(api, tmp_path, sample, monkeypatch):
    client, ctx = api
    origin, target, iid, sid = prepare(api, tmp_path, sample)
    start = ctx.local_copies._wake
    monkeypatch.setattr(ctx.local_copies, "_wake", lambda: None)
    assert client.post(LOCAL, json=select(client, iid, sid)).is_success
    for i in range(12):
        put(ctx, ck=f"LAB-{100+i}", link="magnet:?xt=urn:btih:" + ("%040x" % (i + 10)))
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='running',progress=32 WHERE id>1")
    data = overview(client)
    assert data["active"] == 12 and data["attention"] == 1 and len(data["items"]) == 6
    assert any(i["progress"] == 32 for i in data["items"])
    assert any(i["bucket"] == "attention" for i in data["items"])
    item, = [i for i in data["items"] if i["kind"] == "local"]
    assert "pause" in item["actions"] and item["needs_setup"] is False
    route = LOCAL + "/" + item["id"]
    def control(op, n):
        return client.post(f"{route}/{op}?generation={n}", json={})
    old = item["revision"]
    assert control("pause", old).json()["state"] == "paused"
    assert control("retry", old).status_code == 409
    paused, = [i for i in overview(client)["items"] if i["kind"] == "local"]
    assert paused["actions"] == ["resume"] and paused["revision"] != old
    assert control("retry", paused["revision"]).is_success
    assert control("pause", old).status_code == 409
    assert not list(target.iterdir()) and origin.read_bytes() == sample
    start()
    assert finish(ctx, iid)["state"] == "ready"
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='cancelled'")
    saved, = overview(client)["items"]
    assert saved["bucket"] == "done" and not saved["actions"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0 WHERE library_key='to'")
    missing, = overview(client)["items"]
    assert missing["bucket"] == "attention" and "不可用" in missing["detail"]
    other = viewer(client)
    assert not overview(client, headers=other)["items"]
    assert client.post(route + "/retry", json={}, headers=other).status_code == 403


def test_frozen_unknown_and_revoked_controls(api):
    client, ctx = api
    other = viewer(client)
    tid = put(ctx, uid=2)["task_id"]
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET migration_hold=1,paused=1 WHERE task_id=?", (tid,))
    response = overview(client, headers=other)
    frozen, = response["items"]
    assert frozen["actions"] == [] and frozen["bucket"] == "attention"
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='needs_review',migration_hold=0,paused=0")
        c.execute("UPDATE users SET can_download=0 WHERE id=2")
    assert overview(client, headers=other)["items"][0]["actions"] == []
    with txn(ctx) as c:
        c.execute("UPDATE users SET is_disabled=1 WHERE id=2")
    assert client.get(URL, headers=other).status_code in (401, 403)
