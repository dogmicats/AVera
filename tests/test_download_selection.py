"""Only an interactive, exact, post-grant confirmation can use the scoped lane."""
import hashlib

import pytest

from server.downloads import action_scope, assistant_scope, queue as q
from test_download_center import BASE, ED, LEFT, RIGHT, attach, put, txn
from test_source_clues import HINT, KEY, keep, viewer
from test_subscription_inventory import api, _catalog, _item, _source


@pytest.fixture
def scoped(api):
    client, ctx = api
    center = ctx.downloads
    center.dispatch.upgrades_only = True
    receiver = attach(ctx)
    attach(ctx, RIGHT)
    for i in (LEFT, RIGHT):
        ctx.plugins._download_providers[i]["revision"] = hashlib.sha256(i.encode()).hexdigest()
    keep(client)
    item = _item(client, KEY)
    return client, ctx, receiver, item["id"]


def grant(ctx, enabled=True):
    return ctx.downloads.set_selection_permission(user_id=1, enabled=enabled, routes={
        "magnet": dict(provider=LEFT, plugin_id="example-" + LEFT, destination_key="manual", label="手动下载"),
        "ed2k": dict(provider=RIGHT, plugin_id="example-" + RIGHT, destination_key="manual", label="手动下载"),
    })


def bind(client, provider=LEFT):
    root = BASE + "/providers/" + provider
    assert client.post(root + "/status", json={}).is_success
    assert client.post(root + "/folders", json={"parent_id": "0"}).is_success
    body = {"key": "manual", "folder_id": "6"}
    assert client.post(root + "/destination", json=body).is_success


def selection(client, item_id):
    choices = client.get(BASE + "/choices").json()
    assert choices["restricted"] and not choices["dispatch_enabled"] and not choices["services"]
    routes = choices["selection"]["routes"]
    assert routes["magnet"]["provider"] == LEFT and routes["ed2k"]["provider"] == RIGHT
    return dict(item_id=item_id, selected_uri=HINT, provider=LEFT,
                selection_revision=choices["selection"]["revision"])


def submit(client, body):
    return client.post(BASE + "/selections", json=body)


def wake(ctx):
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0")
    return ctx.downloads.dispatch.tick()


def sent(receiver):
    return [body for op, body in receiver.calls if op == "submit"]


def test_explicit_only_no_old_approvals_or_implicit_switch(scoped):
    client, ctx, receiver, iid = scoped
    regular = put(ctx, ck="OTHER-612", link=ED)
    assert client.get(BASE + "/choices").json()["selection"] is None
    with assistant_scope(), pytest.raises(PermissionError):
        grant(ctx)
    with action_scope("test", 1), pytest.raises(PermissionError):
        grant(ctx)
    assert grant(ctx) == {"enabled": True, "changed": True}
    assert not grant(ctx)["changed"]
    body = selection(client, iid)
    assert not submit(client, dict(body, selection_revision="")).is_success
    assert not submit(client, dict(body, provider=RIGHT)).is_success
    assert not submit(client, dict(body, use_route=True)).is_success
    assert not submit(client, dict(body, selected_uri=ED)).is_success
    assert not client.post(BASE + "/selections", headers=viewer(client), json=body).is_success
    assert ctx.downloads.listing(1)["total"] == 1
    with txn(ctx) as c:
        old = q.get_task(c, 1, regular["task_id"])
    data = submit(client, body).json()
    assert data["created"] and data["task"]["state"] == "waiting_login"
    listing = client.get(BASE).json()["items"]
    selected = next(t for t in listing if t["task_id"] == data["task"]["task_id"])
    assert "原来" not in selected["reason"] and "目录" in selected["reason"]
    assert submit(client, body).json()["created"] is False
    assert ctx.downloads.dispatch.tick() == 0  # grace period
    assert not sent(receiver)
    bind(client)
    with txn(ctx) as c:
        assert q.get_task(c, 1, regular["task_id"]) == old
        assert c.execute("SELECT count(*) FROM download_confirmations").fetchone()[0] == 1
    assert wake(ctx) == 1
    assert len(sent(receiver)) == 1 and sent(receiver)[0]["destination"] == "6"
    assert sent(receiver)[0]["uri"] == HINT
    assert not ctx.downloads.dispatch.step(1, regular["task_id"])["request_id"]
    wake(ctx)
    assert len(sent(receiver)) == 1


@pytest.mark.parametrize("change", ["ignore", "link", "directory", "receiver", "revoke", "inventory", "stale"])
def test_send_rechecks_choice(scoped, change):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    body = selection(client, iid)
    tid = submit(client, body).json()["task"]["task_id"]
    if change == "revoke":
        grant(ctx, False)
        grant(ctx)
        assert not submit(client, body).is_success
    elif change == "receiver":
        ctx.plugins._download_providers[LEFT]["revision"] = "changed"
    elif change == "inventory":
        _source(ctx, _catalog(ctx, KEY), KEY)
    else:
        with txn(ctx) as c:
            if change == "ignore":
                c.execute("UPDATE subscription_pool_items SET decision='ignored' WHERE id=?", (iid,))
            elif change == "link":
                c.execute("UPDATE download_tasks SET uri=uri||'&tr=another' WHERE task_id=?", (tid,))
            elif change == "directory":
                c.execute("UPDATE download_destinations SET folder_id='another'")
            else:
                c.execute("DELETE FROM download_confirmations")
    wake(ctx)
    ctx.downloads.dispatch.step(1, tid)
    assert not sent(receiver)
    with txn(ctx) as c:
        assert not q.get_task(c, 1, tid)["request_id"]


def test_no_retroactive_task_upgrade(scoped):
    client, ctx, receiver, iid = scoped
    old = put(ctx)
    grant(ctx)
    body = selection(client, iid)
    with txn(ctx) as c:
        before = q.get_task(c, 1, old["task_id"])
    assert submit(client, body).json()["created"] is False
    bind(client)
    with txn(ctx) as c:
        assert q.get_task(c, 1, old["task_id"]) == before
        assert not c.execute("SELECT 1 FROM download_confirmations").fetchone()
    assert wake(ctx) == 0
    assert not sent(receiver)


def test_reserved_not_sent_if_withdrawn_and_unknown_receipt_not_retried(scoped, monkeypatch):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    body = selection(client, iid)
    task = submit(client, body).json()["task"]
    before = ctx.downloads.access._unchanged
    def withdraw(pid, entry):
        before(pid, entry)
        grant(ctx, False)
    monkeypatch.setattr(ctx.downloads.access, "_unchanged", withdraw)
    wake(ctx)
    wake(ctx)
    assert not sent(receiver)
    with txn(ctx) as c:
        assert q.get_task(c, 1, task["task_id"])["state"] == "failed"


def test_no_resubmit_after_unknown_receipt(scoped):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    body = selection(client, iid)
    tid = submit(client, body).json()["task"]["task_id"]
    receiver.result = {}
    wake(ctx)
    assert not submit(client, body).json()["created"]
    assert len(sent(receiver)) == 1
    with txn(ctx) as c:
        row = q.get_task(c, 1, tid)
    assert row["state"] == "needs_review"
    ctx.downloads.change(1, tid, "check", row["revision"])
    wake(ctx)
    assert len(sent(receiver)) == 1


def test_stale_screen_cannot_confirm_a_new_account_or_directory(scoped):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    old = selection(client, iid)
    bind(client)
    assert submit(client, old).status_code == 403
    fresh = selection(client, iid)
    assert old["selection_revision"] != fresh["selection_revision"]
    assert client.get(BASE + "/choices").json()["selection"]["routes"]["magnet"]["folder"]
    with txn(ctx) as c:
        c.execute("UPDATE download_destinations SET folder_id='99' WHERE user_id=1")
    assert submit(client, fresh).status_code == 403
    assert ctx.downloads.listing(1)["total"] == 0
    assert not sent(receiver)


def test_confirmed_ed2k_only_uses_its_bound_receiver(scoped):
    client, ctx, other, iid = scoped
    target = ctx.plugins._download_providers[RIGHT]["handler"]
    uri = ED.replace("sample.mkv", "STUDY-709.mkv").replace("|8100|", "|810000000|")
    keep(client, uri=uri, title="STUDY-709")
    ed = _item(client, "STUDY-709")
    grant(ctx)
    bind(client, RIGHT)
    request = dict(selection(client, ed["id"]), selected_uri=uri)
    assert not submit(client, request).is_success
    assert submit(client, dict(request, provider=RIGHT)).json()["created"]
    assert wake(ctx) == 1
    assert [t["uri"] for t in sent(target)] == [uri] and sent(other) == []


def test_switching_to_broad_dispatch_does_not_release_selections(scoped):
    client, ctx, receiver, iid = scoped
    grant(ctx)
    bind(client)
    task = submit(client, selection(client, iid)).json()["task"]
    ctx.downloads.dispatch.upgrades_only = False
    ctx.downloads.dispatch.enabled = True
    assert wake(ctx) == 0
    assert not ctx.downloads.dispatch.step(1, task["task_id"])["request_id"]
    assert not sent(receiver)
