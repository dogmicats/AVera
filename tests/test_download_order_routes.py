"""Owner scope, routing safety and explicit nonacceptance with in-process services only."""
import hashlib
import json

import pytest

from server.downloads import action_scope, assistant_scope, queue as q
from test_download_center import BASE, ED, LEFT, RIGHT, attach, txn
from test_download_intents import planned, confirm, resource
from test_download_selection import grant, bind, scoped, sent, wake
from test_download_upgrade import SCOPE, PLUGIN, run
from test_source_clues import keep, viewer
from test_subscription_inventory import _source, _catalog, _item, api


def lane(pid, key="manual"):
    return dict(provider=pid, destination_key=key, plugin_id="example-" + pid, label="保存")


def after(key="manual"):
    return dict(magnet=lane(LEFT, key), ed2k=dict(lane(LEFT, key), backup=lane(RIGHT, key)))


def refuse(p):
    return dict(state="not_accepted", accepted=False, request_id=p["request_id"],
                account_ref=p["account_ref"], reason="unsupported_protocol")


def incoming(client, name, pid, char):
    link = ED.replace("8100", "810000000").replace("sample", name).replace("c" * 32, char * 32)
    keep(client, uri=link, title=name)
    return dict(item_id=_item(client, name)["id"], provider=pid, selected_uri=link,
                selection_revision=client.get(BASE + "/choices").json()["selection"]["revision"])


def prepare(client, ctx):
    grant(ctx)
    for pid in (LEFT, RIGHT):
        bind(client, pid)
    return ctx.plugins._download_providers[RIGHT]["handler"]


def change(ctx, **more):
    return ctx.downloads.change_future_routes(
        user_id=1, expected=ctx.downloads.future_route_revision(user_id=1), selections=after(), **more)


def test_approved_before_a_default_change_stays_with_original_recipient(scoped):
    client, ctx, primary, _ = scoped
    secondary = prepare(client, ctx)
    old = incoming(client, "DOC-221", RIGHT, "a")
    task = confirm(client, old, planned(client, old)).json()["task"]
    tid = task["task_id"]
    with txn(ctx) as c:
        before = q.get_task(c, 1, tid)
    assert change(ctx, editions={})["preserved"] == 1
    with txn(ctx) as c:
        assert q.get_task(c, 1, tid) == before
    assert not client.post(BASE + "/selections", json=old).is_success
    wake(ctx)
    assert len(sent(secondary)) == 1 and not sent(primary)


@pytest.mark.parametrize("fault", ["none", "server", "timeout", "wrong_id", "remote_id", "identity",
                                    "accepted", "waiting_quota", "different_folder", "changed_receiver"])
def test_only_proven_unsent_request_gets_a_backup(scoped, fault):
    client, ctx, primary, _ = scoped
    secondary = prepare(client, ctx)
    change(ctx, editions={})
    draft = incoming(client, "DOC-333", LEFT, "b")
    view = planned(client, draft)
    assert RIGHT in view["fallback"]
    item = confirm(client, draft, view).json()["task"]
    if fault in ("different_folder", "changed_receiver"):
        with txn(ctx) as c:
            if fault == "different_folder":
                c.execute("UPDATE download_destinations SET folder_id='8' WHERE provider=?", (RIGHT,))
            else:
                ctx.plugins._download_providers[RIGHT]["revision"] = "changed"

    def outcome(p):
        if fault == "timeout":
            raise TimeoutError
        if fault in ("server", "waiting_quota"):
            return dict(state="error" if fault == "server" else fault, accepted=False)
        return {**refuse(p), **{
            "remote_id": {"remote_id": "present"}, "wrong_id": {"request_id": "other"},
            "identity": {"account_ref": "another"}, "accepted": {"accepted": True},
        }.get(fault, {})}

    primary.result = outcome
    for _ in range(3):
        wake(ctx)
    listed = client.get(BASE + "?tab=all").json()
    assert listed["total"] == 1 and listed["items"][0]["task_id"] == item["task_id"]
    if fault == "none":
        assert len(sent(primary)) == len(sent(secondary)) == 1
        assert listed["items"][0]["provider"] == RIGHT
    else:
        assert listed["items"][0]["provider"] == LEFT
        assert not sent(secondary)


SOURCE = """
def setup(api):
    global sdk, pending, fail
    sdk, pending, fail = api, [], False
    def verify(data):
        assert not sdk.confirm_upgrade_route(dict(data, destination_key="invalid"))
        return sdk.confirm_upgrade_route(data)
    def refresh():
        with api.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            for args in pending:
                target = api.upgrade_route(c, args, target_mark="LTX")
                api.enqueue_upgrade(c, {**args, **target}, target_mark="LTX")
            if fail:
                raise RuntimeError("interrupted")
    api.register_upgrade_target("LTX", verify, owner=1, refresh=refresh, batch_routes=True)
"""


def batch_source(client, ctx):
    place = ctx.plugins.plugins_dir / PLUGIN
    place.mkdir(parents=True)
    (place / "plugin.py").write_text(SOURCE, encoding="utf8")
    (place / "manifest.json").write_text(json.dumps(dict(
        id=PLUGIN, slot="actions", version="1.0", name="版本更新", default_enabled=True
    )), encoding="utf8")
    ctx.plugins.reload_all()
    ctx.downloads.dispatch.upgrades_only = True
    for pid in (LEFT, RIGHT):
        attach(ctx, pid)
        ctx.plugins._download_providers[pid]["revision"] = hashlib.sha256(pid.encode()).hexdigest()
    prepare(client, ctx)
    center = ctx.downloads
    center.set_upgrade_permission(**SCOPE, enabled=True, routes=dict(
        magnet=lane(LEFT, "versions"), ed2k=lane(RIGHT, "versions")))
    for pid in (LEFT, RIGHT):
        root = BASE + "/providers/" + pid
        assert client.post(root + "/folders", json={"parent_id": "0"}).is_success
        assert client.post(root + "/destination", json={"folder_id": "6", "key": "versions"}).is_success
    assert not client.get(BASE).json()["batch_choices"]
    change(ctx, editions={(PLUGIN, "LTX"): after("versions")},
           batch_providers={(PLUGIN, "LTX"): [LEFT, RIGHT]})
    return ctx.plugins._loaded_modules[PLUGIN]


def add(ctx, entry, n):
    key = f"DOC-{900 + n}"
    _source(ctx, _catalog(ctx, key), key)
    entry.pending.append(dict(user_id=1, canonical_key=key, uri=resource(key, "-LTX", str(n)),
                              source="collection", source_ref="check-" + str(n),
                              provider=LEFT, destination_key="versions"))


def option(client, **extra):
    view, = client.get(BASE).json()["batch_choices"]
    return dict(id=view["id"], revision=view["revision"], provider=RIGHT,
                confirm=True, duration="next", **extra)


@pytest.mark.parametrize("revoked", [False, True])
def test_backup_of_stale_upgrade_waits_for_refresh_and_respects_revocation(api, revoked, monkeypatch):
    client, ctx = api
    entry = batch_source(client, ctx)
    add(ctx, entry, 1)
    entry.pending[0]["uri"] = ED.replace("sample", "DOC-901-LTX")
    run(ctx)
    task, = client.get(BASE).json()["items"]
    wake(ctx)
    backup = ctx.plugins._download_providers[RIGHT]["handler"]
    with txn(ctx) as c:
        row = q.get_task(c, 1, task["task_id"])
        assert row["state"] == "submitted"
        failed = q.update(c, row, "refresh", state="failed", issue="remote_failed")
    with monkeypatch.context() as patch:
        patch.setattr(ctx.downloads.upgrades, "_proof", lambda *_: False)
        assert client.get(BASE + "?tab=review").json()["backup_candidates"] == 0
        assert client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()["moved"] == 0
    with txn(ctx) as c:
        c.execute("UPDATE download_upgrade_permissions SET last_success=0")
        assert ctx.downloads.upgrades.check(c, failed) == "upgrade_wait"
    if revoked:
        ctx.downloads.set_upgrade_permission(**SCOPE, enabled=False)
        with txn(ctx) as c:
            assert ctx.downloads.upgrades.check(c, failed) == "upgrade_permission"
    listing = client.get(BASE + "?tab=review").json()
    assert listing["items"][0]["can_move_to_backup"] is (not revoked)
    assert listing["backup_candidates"] == int(not revoked)
    result = client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()
    assert result["moved"] == int(not revoked)
    wake(ctx)
    with txn(ctx) as c:
        current = q.get_task(c, 1, task["task_id"])
        assert current["provider"] == (LEFT if revoked else RIGHT)
        assert current["issue"] == ("remote_failed" if revoked else "upgrade_wait")
    assert not sent(backup)
    if not revoked:
        entry.pending.clear()
        run(ctx)
        wake(ctx)
        assert len(sent(backup)) == 1
        assert client.post(BASE + "/review/batch", json={"action": "move_to_backup"}).json()["moved"] == 0


def test_batch_empty_failure_then_multi_order_then_original(api):
    client, ctx = api
    entry = batch_source(client, ctx)
    path = BASE + "/batch-choice"
    pref = option(client)
    assert not entry.sdk.confirm_upgrade_route({})
    with txn(ctx) as c, pytest.raises(PermissionError):
        entry.sdk.upgrade_route(c, dict(user_id=1), target_mark="LTX")
    with action_scope(PLUGIN, 1):
        assert not client.post(path, json=pref).is_success
    with assistant_scope():
        assert not client.post(path, json=pref).is_success
    assert not client.post(path, headers=viewer(client), json=pref).is_success
    assert client.post(path, json={**pref, "provider": "not-allowed"}).status_code == 409
    assert client.post(path, json=pref).is_success
    assert client.post(path, json=pref).status_code == 409
    run(ctx)
    assert {r["provider"] for r in client.get(BASE).json()["edition_routes"]} == {RIGHT}
    add(ctx, entry, 1)
    entry.fail = True
    with pytest.raises(RuntimeError):
        run(ctx)
    assert client.get(BASE).json()["total"] == 0
    entry.fail = False
    add(ctx, entry, 2)
    run(ctx)
    view = client.get(BASE).json()
    assert view["batch_choices"][0]["selected"] == ""
    assert view["batch_choices"][0]["last"]["count"] == 2
    assert {row["provider"] for row in view["edition_routes"]} == {LEFT}
    entry.pending.clear()
    add(ctx, entry, 3)
    run(ctx)
    assert sorted(r["provider"] for r in client.get(BASE).json()["items"]) == [LEFT, RIGHT, RIGHT]


def test_bound_folder_cannot_change_or_leak_from_hidden_account(api):
    client, ctx = api
    entry = batch_source(client, ctx)
    path = BASE + "/batch-choice"
    pref = {**option(client), "duration": "always"}
    assert client.post(path, json=pref).is_success
    with txn(ctx) as c:
        c.execute("UPDATE download_destinations SET folder_id='alt' WHERE provider=? AND destination_key='versions'",
                  (RIGHT,))
    add(ctx, entry, 1)
    with pytest.raises(PermissionError):
        run(ctx)
    view = client.get(BASE).json()
    assert view["batch_choices"][0]["blocked"] and not view["edition_routes"] and view["total"] == 0
    assert not client.get(BASE, headers=viewer(client)).json()["batch_choices"]
    assert client.post(path, json={**option(client), "provider": ""}).is_success
    run(ctx)
    assert client.get(BASE).json()["items"][0]["provider"] == LEFT


@pytest.mark.parametrize("state,reason", [("not_accepted", "rejected"), ("failed", "add_failed")])
def test_explicit_submit_rejection_switches_to_backup_and_waits_for_quota(scoped, state, reason):
    client, ctx, primary, _ = scoped
    secondary = prepare(client, ctx)
    secondary.state, secondary.free = "waiting_quota", 0
    assert client.post(BASE + "/providers/" + RIGHT + "/status", json={}).is_success
    change(ctx, editions={})
    draft = incoming(client, "DOC-344", LEFT, "d")
    view = planned(client, draft)
    assert RIGHT in view["fallback"]
    item = confirm(client, draft, view).json()["task"]
    primary.result = lambda p: dict(
        state=state, accepted=False, reason=reason,
        request_id=p["request_id"], account_ref=p["account_ref"],
    )
    wake(ctx)
    listed = client.get(BASE + "?tab=all").json()["items"]
    assert len(listed) == 1 and listed[0]["task_id"] == item["task_id"]
    assert listed[0]["provider"] == RIGHT and listed[0]["state"] == "waiting_quota"
    assert not sent(secondary)
    secondary.state, secondary.free = "ready", 5
    assert client.post(BASE + "/providers/" + RIGHT + "/status", json={}).is_success
    wake(ctx)
    assert len(sent(primary)) == len(sent(secondary)) == 1
