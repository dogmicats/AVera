"""Loaded owner extension and test providers. No clocks, accounts or actual remote transfers."""
from __future__ import annotations

import json
import pytest

from server.downloads import action_scope, assistant_scope, queue as q
from test_download_center import LEFT, RIGHT, ED, attach, connect, now, put, txn, pair_library, indexed_file
from test_source_clues import KEY, HINT
from test_subscription_inventory import api, _catalog, _source


PLUGIN = "edition-lab"
SCOPE = dict(user_id=1, plugin_id=PLUGIN, target_mark="LTX")
PLUGIN_CODE = """
def setup(api):
    global sdk, pending, valid, evidence
    sdk, pending, valid, evidence = api, {}, True, []
    def verify(payload):
        evidence.append(dict(payload))
        return valid
    def run():
        with api.db.user_db() as c:
            c.execute("BEGIN IMMEDIATE")
            return api.enqueue_upgrade(c, pending, target_mark="LTX")
    api.register_upgrade_target("LTX", verify, owner=1, refresh=run)
"""


@pytest.fixture
def env(api):
    client, ctx = api
    home = ctx.plugins.plugins_dir / PLUGIN
    home.mkdir(parents=True)
    (home / "plugin.py").write_text(PLUGIN_CODE, encoding="utf8")
    (home / "manifest.json").write_text(json.dumps(dict(
        id=PLUGIN, slot="actions", version="1.0", name="Edition lab", default_enabled=True
    )), encoding="utf8")
    ctx.plugins.reload_all()
    entry = ctx.plugins._loaded_modules[PLUGIN]
    entry.pending = dict(user_id=1, canonical_key=KEY, source="collection", source_ref="check-1",
                         provider=LEFT, destination_key="default", uri=HINT)
    iid = _catalog(ctx, KEY)
    _source(ctx, iid, KEY + "-UC", ["破解", "中字", "4K"])
    provider = attach(ctx)
    connect(client)
    pair_library(client, ctx)
    ctx.downloads.dispatch.enabled = True
    return ctx, entry, provider, iid


def grant(ctx, enabled=True):
    return ctx.downloads.set_upgrade_permission(enabled=enabled, **SCOPE)


def run(ctx):
    return ctx.downloads.run_upgrade_refresh(**SCOPE)


def sent(handler):
    return [x for x in handler.calls if x[0] == "submit"]


def test_upgrade_requires_owner_grant_and_observed_target(env):
    ctx, plugin, provider, iid = env
    with pytest.raises(PermissionError):
        run(ctx)
    with assistant_scope(), pytest.raises(PermissionError):
        grant(ctx)
    with action_scope(PLUGIN, 1), pytest.raises(PermissionError):
        grant(ctx)
    assert grant(ctx)["changed"]
    assert not grant(ctx)["changed"]
    with txn(ctx) as c:
        for actor in (2, None):
            with action_scope(PLUGIN, actor), pytest.raises(PermissionError):
                plugin.sdk.enqueue_upgrade(c, plugin.pending, target_mark="LTX")
        with assistant_scope(), action_scope(PLUGIN, 1), pytest.raises(PermissionError):
            plugin.sdk.enqueue_upgrade(c, plugin.pending, target_mark="LTX")
        with action_scope(PLUGIN, 1), pytest.raises(ValueError):
            plugin.sdk.enqueue_download(c, {**plugin.pending, "target_mark": "LTX"})
    ctx.downloads.dispatch.enabled = False
    with pytest.raises(PermissionError):
        run(ctx)
    ctx.downloads.dispatch.enabled = True
    task = run(ctx)
    assert task["created"] and task["target_mark"] == "LTX"
    assert task["resource_id"] == q.resource_key(HINT) and task["source_ref"] == "check-1"
    assert task["destination_key"] == "default" and not run(ctx)["created"]
    assert set(plugin.evidence[-1]) == {
        "user_id", "canonical_key", "source_ref", "resource_id", "target_mark", "provider", "destination_key"
    }
    with pytest.raises(ValueError):
        put(ctx, provider=RIGHT)
    assert now(ctx, task)["state"] == "submitted"
    assert now(ctx, task)["state"] == "running"
    provider.query = dict(state="downloaded", progress=100)
    assert now(ctx, task)["state"] == "downloaded"
    indexed_file(ctx, iid, KEY + "_restored_wm", online=False)
    assert now(ctx, task)["state"] == "downloaded"
    indexed_file(ctx, iid, KEY + "_restored_wm")
    done = now(ctx, task)
    assert done["state"] == "completed" and done["item_id"] == iid
    assert len(sent(provider)) == 1


@pytest.mark.parametrize("timing", ["before", "after", "hidden", "absent", "ambiguous"])
def test_only_uniquely_visible_older_work_can_be_upgraded(env, timing):
    ctx, _, handler, iid = env
    grant(ctx)
    if timing in ("before", "after"):
        if timing == "after":
            task = run(ctx)
        _source(ctx, iid, KEY + ".HD_restored", online=False)
        if timing == "after":
            assert now(ctx, task)["issue"] == "upgrade_offline"
            assert not sent(handler)
            return
    elif timing == "hidden":
        ctx.smart_groups.get_hidden_item_ids = lambda: {iid}
    elif timing == "absent":
        with ctx.db.catalog_db() as c:
            c.execute("DELETE FROM catalog_sources")
    else:
        other = _catalog(ctx, "LAB-510")
        _source(ctx, other, "LAB-510")
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET number=? WHERE id=?", (KEY, other))
    with pytest.raises(ValueError):
        run(ctx)
    assert not sent(handler)


@pytest.mark.parametrize("change", ["revoke", "evidence", "disabled", "reload", "bad_type", "target"])
def test_not_one_submit_if_conditions_changed(env, change):
    ctx, plugin, handler, iid = env
    grant(ctx)
    job = run(ctx)
    if change == "revoke":
        grant(ctx, False)
        grant(ctx)
    elif change in ("evidence", "bad_type"):
        plugin.valid = 1 if change == "bad_type" else False
    elif change == "disabled":
        ctx.plugins._detach(PLUGIN)
    elif change == "reload":
        (ctx.plugins.plugins_dir / PLUGIN / "plugin.py").write_text(PLUGIN_CODE + "\n# new", encoding="utf8")
        ctx.plugins.reload_all()
        handler = attach(ctx)
    else:
        _source(ctx, iid, "unlabelled", ["LTX"])
    current = now(ctx, job)
    assert current["state"] == ("completed" if change == "target" else "failed")
    assert current["issue"].startswith("upgrade_")
    assert not sent(handler)


def test_lost_receipt_never_retries_and_old_version_cannot_confirm(env):
    ctx, _, handler, iid = env
    grant(ctx)
    job = run(ctx)
    handler.result = {"state": "uncertain"}
    task = now(ctx, job)
    assert task["state"] == "needs_review"
    grant(ctx, False)
    task = ctx.downloads.dispatch.step(1, task["task_id"], check_revision=task["revision"])
    assert task["state"] == "needs_review" and len(sent(handler)) == 1
    indexed_file(ctx, iid, KEY + "_restored")
    task = ctx.downloads.dispatch.step(1, task["task_id"], check_revision=task["revision"])
    assert task["state"] == "completed" and len(sent(handler)) == 1


def test_only_finished_different_resource_may_precede_an_upgrade(env):
    ctx, _, handler, iid = env
    grant(ctx)
    first = put(ctx, link=ED)
    with pytest.raises(ValueError):
        run(ctx)
    with txn(ctx) as c:
        q.update(c, q.get_task(c, 1, first["task_id"]), "check", item_id=iid, state="completed")
    second = run(ctx)
    assert second["task_id"] != first["task_id"] and second["canonical_key"] == KEY
    with pytest.raises(ValueError):
        put(ctx, ck="TEST-607", link=HINT)
    assert not sent(handler)


def scope(ctx, handler, **overrides):
    ctx.downloads.dispatch.enabled = False
    ctx.downloads.dispatch.upgrades_only = True
    service = ctx.plugins._download_providers[LEFT]
    service["revision"] = "test-entry-digest"
    rule = dict(provider=LEFT, plugin_id=service["plugin_id"], destination_key="project", label="收藏")
    rule.update(overrides)
    return ctx.downloads.set_upgrade_permission(**SCOPE, enabled=True, routes={"magnet": rule})


def test_scoped_refresh_and_isolated_waiting_login_then_folder(api):
    client, ctx = api
    home = ctx.plugins.plugins_dir / PLUGIN
    home.mkdir(parents=True)
    (home / "plugin.py").write_text(PLUGIN_CODE, encoding="utf8")
    (home / "manifest.json").write_text(json.dumps(dict(
        id=PLUGIN, slot="actions", version="1.0", name="Edition lab", default_enabled=True
    )), encoding="utf8")
    ctx.plugins.reload_all()
    plugin = ctx.plugins._loaded_modules[PLUGIN]
    plugin.pending = dict(user_id=1, canonical_key=KEY, source="collection", source_ref="test-production",
                          provider=LEFT, destination_key="project", uri=HINT)
    _source(ctx, _catalog(ctx, KEY), KEY)
    handler = attach(ctx)
    attach(ctx, RIGHT)
    regular = put(ctx, ck="ANOTHER-612", link=ED)
    api_path = "/api/v1/downloads"
    path = api_path + "/providers/" + LEFT
    ctx.downloads.dispatch.upgrades_only = True
    with pytest.raises(ValueError):
        grant(ctx)
    assert client.get(api_path).json()["providers"] == []
    assert client.post(path + "/status", json={}).status_code == 503
    assert scope(ctx, handler)["changed"]
    with action_scope(PLUGIN, 1), txn(ctx) as c, pytest.raises(PermissionError):
        plugin.sdk.enqueue_upgrade(c, plugin.pending, target_mark="LTX")
    config = client.get(api_path).json()
    assert not config["dispatch_enabled"] and config["edition_dispatch"] == [{"target_mark":"LTX","delayed":False}]
    service, = config["providers"]
    assert service["id"] == LEFT and service["destinations"] == [{"name":"","key":"project","label":"收藏"}]
    assert client.get(api_path + "/choices").json()["services"] == []
    assert ctx.downloads.listing(1)["total"] == 1
    ctx.downloads.dispatch.tick()
    assert len(plugin.evidence) == 1
    ctx.downloads.dispatch.tick()
    assert len(plugin.evidence) == 1
    item, = [i for i in ctx.downloads.listing(1)["items"] if i.get("target_mark")]
    assert item["state"] == "waiting_login"
    assert client.post(path + "/status", json={}).is_success
    assert client.post(path + "/folders", json={"parent_id": "0"}).is_success
    assert not client.post(path + "/destination", json={"key": "default", "folder_id": "6"}).is_success
    assert client.post(path + "/destination", json={"key": "project", "folder_id": "6"}).is_success
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0")
    assert ctx.downloads.dispatch.tick() == 1
    assert len(sent(handler)) == 1 and sent(handler)[0][1]["destination"] == "6"
    with txn(ctx) as c:
        old = q.get_task(c, 1, regular["task_id"])
        assert old["request_id"] == "" and old["state"] == "waiting_destination"
    assert not ctx.downloads.dispatch.step(1, regular["task_id"])["request_id"]


@pytest.mark.parametrize("fault", ["protocol", "destination", "service", "stale", "revoked", "other_user"])
def test_restrict_upgrade_grant_to_one_protocol_and_receiver(env, fault):
    ctx, plugin, handler, iid = env
    scope(ctx, handler, destination_key="default")
    if fault in {"protocol", "destination", "other_user"}:
        if fault == "protocol":
            plugin.pending.update(uri=ED)
        if fault == "destination":
            plugin.pending.update(destination_key="other")
        if fault == "other_user":
            plugin.pending.update(user_id=2)
        with pytest.raises(PermissionError):
            run(ctx)
    else:
        job = run(ctx)
        if fault == "service":
            ctx.plugins._download_providers[LEFT]["revision"] = "changed"
        if fault == "revoked":
            grant(ctx, False)
        with txn(ctx) as c:
            c.execute("UPDATE download_tasks SET not_before=0")
            if fault == "stale":
                c.execute("UPDATE download_upgrade_permissions SET last_success=1")
        observed = ctx.downloads.dispatch.step(1,job["task_id"])
        assert observed["issue"] == ("upgrade_wait" if fault == "stale" else "upgrade_permission")
    assert not sent(handler)


@pytest.mark.parametrize("change", ["grant", "proof", "target", "account"])
def test_upgrade_rechecked_between_reservation_and_transfer(env, monkeypatch, change):
    ctx, plugin, provider, iid = env
    scope(ctx, provider, destination_key="default")
    job = run(ctx)
    original = ctx.downloads.access._unchanged

    def during_reservation(name, entry):
        original(name, entry)
        with ctx.db.user_db() as c:
            assert q.get_task(c, 1, job["task_id"])["state"] == "sending"
        if change == "grant":
            grant(ctx, False)
        elif change == "proof":
            plugin.valid = False
        elif change == "target":
            _source(ctx, iid, KEY + ".HD_restored")
        else:
            with txn(ctx) as c:
                c.execute("UPDATE users SET is_disabled=1 WHERE id=1")

    monkeypatch.setattr(ctx.downloads.access, "_unchanged", during_reservation)
    state = now(ctx, job)
    assert state["state"] == ("completed" if change == "target" else "failed")
    assert not sent(provider)


def test_scoped_center_reports_delayed_and_detached_sources_without_spilling_rules(env):
    ctx, plugin, provider, iid = env
    scope(ctx, provider, destination_key="default")
    center = ctx.downloads
    assert center.listing(1)["edition_check_in"] == 0
    center.dispatch.tick()
    assert 0 < center.listing(1)["edition_check_in"] <= 300
    assert not center.listing(1)["edition_dispatch"][0]["delayed"]
    with txn(ctx) as c:
        c.execute("UPDATE download_upgrade_permissions SET last_success=1")
    assert center.listing(1)["edition_dispatch"][0]["delayed"]
    ctx.plugins._detach(PLUGIN)
    view = center.listing(1)
    assert view["edition_dispatch"][0]["delayed"]
    assert view["edition_routes"] == [] and view["providers"] == [] and view["edition_check_in"] is None
    assert not sent(provider)


@pytest.mark.parametrize("outcome", ["healthy", "lost", "revoked", "cancelled", "pause", "still_full"])
def test_capacity_wait_rechecks_only_after_a_new_successful_source_cycle(env, outcome):
    ctx, source, service, _ = env
    scope(ctx, service, destination_key="default")
    job = run(ctx)
    job_id = job["task_id"]

    def due():
        with txn(ctx) as c:
            c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (job_id,))
        return ctx.downloads.dispatch.step(1, job_id)

    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET state='waiting_quota' WHERE task_id=?", (job_id,))
    source.valid = False
    stale = due()
    assert (stale["issue"], stale["request_id"], stale["remote_id"]) == ("upgrade_recheck", "", "")
    assert stale["state"] == "waiting_quota" and not sent(service)
    from server.downloads.activity import snapshot
    header, = snapshot(ctx, 1, details=True)["items"]
    assert "等待版本核对" in header["status"] and "尚未提交" in header["detail"]
    assert ctx.downloads.listing(1, tab="active")["items"][0]["awaiting_version_check"]
    seen = len(source.evidence)
    with txn(ctx) as c:
        c.execute("UPDATE download_upgrade_permissions SET refresh_error=1")
        # A change in account availability is not proof that the source is back.
        q.ready_after_change(c, 1, LEFT, restricted=True)
    source.valid = True
    assert due()["issue"] == "upgrade_recheck" and not sent(service)
    with txn(ctx) as c:
        c.execute("UPDATE download_upgrade_permissions SET refresh_error=0,last_success=?",
                  (stale["checked_at"],))
    assert due()["issue"] == "upgrade_recheck" and len(source.evidence) == seen and not sent(service)
    with txn(ctx) as c:
        old = q.get_task(c, 1, job_id)
        assert old["checked_at"] == stale["checked_at"] and not old["request_id"]
        c.execute("UPDATE download_tasks SET checked_at=checked_at-1 WHERE task_id=?", (job_id,))
        if outcome == "still_full":
            c.execute("UPDATE download_accounts SET state='waiting_quota' WHERE user_id=1")
            service.state = "waiting_quota"
        if outcome in ("cancelled", "pause"):
            q.mutate(c, user_id=1, task_id=job_id, action="pause" if outcome == "pause" else "cancel")
    if outcome == "revoked":
        grant(ctx, False)
    source.valid = outcome != "lost"
    end = due()
    assert end["task_id"] == job_id and end["resource_id"] == stale["resource_id"]
    if outcome == "healthy":
        assert end["state"] == "submitted" and len(sent(service)) == 1
        due()
        assert len(sent(service)) == 1
    else:
        assert not sent(service)
        if outcome == "lost":
            assert end["state"] == "failed" and end["issue"] == "upgrade_unverified"
        if outcome == "revoked":
            assert end["issue"] == "upgrade_permission"
        if outcome == "still_full":
            assert end["state"] == "waiting_quota"


@pytest.mark.parametrize("case", ["lost_pin", "changed_pair", "foreign", "original", "offline", "two", "history", "valid"])
def test_manual_target_check_is_not_a_remote_receipt_or_automatic_recovery(env, case):
    ctx, _, provider, iid = env
    grant(ctx)
    task = run(ctx)
    provider.result = {"state": "uncertain"}
    task = now(ctx, task)
    assert task["state"] == "needs_review" and task["request_id"] and not task["remote_id"]
    indexed_file(ctx, iid, KEY + ("-UC" if case == "original" else "_restored"),
                 online=case != "offline", library="other" if case == "foreign" else "sample")
    if case == "two":
        indexed_file(ctx, iid, KEY + ".HD_restored")
    with txn(ctx) as c:
        if case == "lost_pin":
            c.execute("DELETE FROM download_matches")
        if case == "changed_pair":
            c.execute("UPDATE download_matches SET root_digest='changed'")
        if case == "history":
            c.execute("DELETE FROM download_receipts WHERE event='reserve'")
    calls = list(provider.calls)
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    verified = ctx.downloads.dispatch.step(1, task["task_id"], check_revision=task["revision"])
    assert not verified["remote_id"] and verified["request_id"] == task["request_id"]
    assert provider.calls == calls and len(sent(provider)) == 1
    with txn(ctx) as c:
        assert c.execute("SELECT count(*) FROM download_receipts WHERE state='downloaded'").fetchone()[0] == 0
        assigned = c.execute("SELECT count(source_id) FROM download_matches").fetchone()[0]
    if case == "valid":
        assert verified["state"] == "completed" and verified["issue"] == "owned_unconfirmed"
        assert verified["item_id"] == iid and assigned == 0
        assert "回执仍未知" in q.reason(verified) and "其他渠道" in q.reason(verified)
        assert not ctx.downloads.listing(1, tab="active")["items"]
        item, = ctx.downloads.listing(1, tab="completed")["items"]
        assert "matched_source_id" not in item and "回执仍未知" in item["reason"]
        assert item["receipt_uncertain"] is True
        from server.downloads.completed import listing
        group, = listing(ctx, 1)["items"]
        card, = group["cloud"]
        assert card["receipt_uncertain"] and card["already_present"]
        assert card["reason"] == item["reason"] and "matched_source_id" not in card
        from server.downloads.activity import snapshot
        header, = snapshot(ctx, 1, details=True)["items"]
        assert "网盘回执未知" in header["status"] and header["progress"] is None and not header["actions"]
        with txn(ctx) as c:
            assert c.execute("SELECT count(confirmed_at) FROM download_matches").fetchone()[0] == 0
    else:
        assert verified["state"] == "needs_review" and assigned == 0
