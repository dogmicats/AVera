"""Synthetic services, real AVera HTTP and SQLite. No external requests."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import io
import threading

import pytest
from PIL import Image

from server.downloads import action_scope, import_api, plugin_methods, queue
from server.downloads.service import DownloadCenter
from test_source_clues import HINT, KEY, keep, viewer
from test_subscription_inventory import api, _catalog, _item, _source

BASE = "/api/v1/downloads"
ED = "ed2k://|file|sample.mkv|8100|" + "c" * 32 + "|/"
LEFT, RIGHT = "sample-east", "sample-west"


class Example:
    def __init__(self):
        self.calls = []
        self.result = dict(state="submitted", remote_id="remote-1")
        self.query = dict(state="running", progress=44)
        self.service = "original"
        self.free = None
        self.state = "ready"

    def __call__(self, op, payload):
        self.calls.append((op, dict(payload)))
        uid = payload["user_id"]
        identity = self.service + "-" + str(uid)
        assert payload["request_id"]
        if op == "login_start":
            pixels = io.BytesIO()
            Image.new("L", (48, 48)).save(pixels, "PNG")
            return dict(state="waiting_login", expires_in=65, login_id="server-challenge",
                        qr_data_url="data:image/png;base64," + base64.b64encode(pixels.getvalue()).decode())
        if op == "login_poll":
            assert payload["login_id"] == "server-challenge"
            return dict(state="ready", account_ref=identity, account_label="已连接", cookie="not-for-browser")
        if op == "status":
            return dict(state=self.state, account_ref=identity, quota_total=25, quota_left=self.free,
                        message="not-for-browser", secret="not-for-browser")
        assert payload["account_ref"] == identity
        if op == "folders":
            return dict(state="ready", items=[dict(id="0", name="不许选根目录"),
                                              dict(id=str(5 + uid), name="已选目录", raw="not-for-browser")])
        if op == "query":
            assert "uri" not in payload
            return self.query
        assert op == "submit"
        if callable(self.result):
            return self.result(payload)
        return self.result


def attach(ctx, provider=LEFT):
    handler = Example()
    ctx.plugins._download_providers[provider] = dict(plugin_id="example-" + provider, name=provider, handler=handler)
    return handler


@contextmanager
def txn(ctx):
    with ctx.db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        yield c


def put(ctx, ck=KEY, link=HINT, provider=LEFT, uid=1, **extra):
    with txn(ctx) as c:
        return queue.enqueue(c, dict(user_id=uid, canonical_key=ck, provider=provider, source="manual",
                                     destination_key="default", uri=link, **extra), origin="example")


def now(ctx, task):
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0 WHERE task_id=?", (task["task_id"],))
    ctx.downloads.dispatch.enabled = True
    return ctx.downloads.dispatch.step(1, task["task_id"])


def connect(client, provider=LEFT):
    base = BASE + "/providers/" + provider
    ok = client.post(base + "/status", json={})
    assert ok.is_success and ok.json()["state"] == "ready"
    assert "original-" not in ok.text and "not-for-browser" not in ok.text
    assert "quota_left" not in ok.json()
    folder = client.post(base + "/folders", json={"parent_id": "0"})
    assert folder.json() == {"items": [{"id": "6", "name": "已选目录"}]}
    assert client.post(base + "/destination", json={"key": "default", "folder_id": "6"}).is_success


def test_external_auth_has_no_qr_entry_and_never_swaps_owner(api):
    client, ctx = api
    h = attach(ctx)
    ctx.plugins._download_providers[LEFT]["authorization"] = "external"
    base = BASE + "/providers/" + LEFT
    h.state = "waiting_login"
    assert client.get(BASE).json()["providers"][0]["authorization"] == "external"
    assert client.post(base + "/login", json={}).status_code == 403
    assert client.post(base + "/login/poll", json={"login_id": "b" * 32}).status_code == 403
    assert h.calls == []
    first = client.post(base + "/status", json={})
    assert first.json()["state"] == "waiting_login" and "no-store" in first.headers["cache-control"]
    assert len(h.calls) == 1
    h.state = "ready"
    connect(client)
    h.service = "other-account"
    assert client.post(base + "/status", json={}).status_code == 503
    with txn(ctx) as c:
        assert c.execute("SELECT account_ref FROM download_accounts").fetchone()[0] == "original-1"
    assert not any(op.startswith("login_") or op == "submit" for op, args in h.calls)


def test_personal_preference_no_global_policy_or_silent_reroute(api):
    client, ctx = api
    a, b = attach(ctx), attach(ctx, RIGHT)
    other = viewer(client)
    assert client.get(BASE).json()["routes"] == {}
    def choose(provider, headers=None, previous=""):
        return client.post(BASE + "/routes", headers=headers, json={
            "protocol": "magnet", "provider": provider, "previous": previous,
        })
    assert choose(LEFT).is_success and choose(RIGHT, other).is_success
    assert choose(RIGHT).status_code == 409
    assert client.get(BASE + "/choices", headers=other).json()["routes"] == {"magnet": RIGHT}
    assert client.get(BASE).json()["routes"] == {"magnet": LEFT}
    keep(client)
    item = _item(client, KEY)
    body = dict(item_id=item["id"], selected_uri=HINT, provider=LEFT, use_route=True)
    select = lambda **kw: client.post(BASE + "/selections", json={**body, **kw})
    assert select(selected_uri=ED).status_code == 409
    assert select(provider=RIGHT).status_code == 409
    assert client.post(BASE + "/selections", json=body, headers=other).status_code == 409
    response = select()
    assert response.is_success, response.text
    assert response.json()["created"] and not select().json()["created"]
    assert choose(RIGHT, previous=LEFT).is_success
    assert select().status_code == 409
    assert select(provider=RIGHT).json()["task"]["provider"] == LEFT
    assert choose("", previous=RIGHT).is_success
    del ctx.plugins._download_providers[LEFT]
    data = client.get(BASE).json()
    assert data["routes"] == {} and data["total"] == 1 and not data["dispatch_enabled"]
    assert not client.get(BASE, headers=other).json()["items"]
    assert "等待原" in data["items"][0]["reason"]
    assert ctx.downloads.dispatch.tick() == 0
    assert now(ctx, data["items"][0])["issue"] == "unavailable"
    assert not a.calls and not b.calls
    # A different plugin claims the old id while authorization is still outstanding.
    replacement = attach(ctx)
    ctx.plugins._download_providers[LEFT]["plugin_id"] = "new-host"
    assert client.post(BASE + "/providers/" + LEFT + "/status", json={}).status_code == 503
    assert LEFT not in {s["id"] for s in client.get(BASE + "/choices").json()["services"]}
    assert choose(LEFT).status_code == 503
    assert now(ctx, data["items"][0])["issue"] == "unavailable"
    assert not replacement.calls


def test_session_bound_login_directory_tokens_no_secrets_and_owner_lock(api):
    client, ctx = api
    handler = attach(ctx)
    other = viewer(client)
    prefix = BASE + "/providers/" + LEFT
    start = client.post(prefix + "/login", json={})
    assert start.is_success and "no-store" in start.headers["Cache-Control"]
    assert start.json()["qr_data_url"].startswith("data:image/png;base64,")
    assert "server-challenge" not in start.text
    nonce = dict(login_id=start.json()["login_id"])
    assert client.post(prefix + "/login/poll", json=nonce, headers=other).json()["code"] == "expired"
    poll = client.post(prefix + "/login/poll", json=nonce)
    assert poll.json() == {"state": "ready"} and "no-store" in poll.headers["Cache-Control"]
    assert client.post(prefix + "/login/poll", json=nonce).json()["code"] == "expired"
    where = dict(key="default", folder_id="6")
    assert client.post(prefix + "/destination", json=where).status_code == 409
    assert client.post(prefix + "/folders", json={"parent_id": "9"}).status_code == 409
    connect(client)
    assert client.post(prefix + "/status", json={}, headers=other).is_success
    assert client.post(prefix + "/destination", json=where, headers=other).status_code == 409
    assert client.post(prefix + "/destination", json={**where, "folder_id": "0"}).status_code == 409
    handler.service = "different"
    twice = client.post(prefix + "/login", json={}).json()
    mismatch = client.post(prefix + "/login/poll", json={"login_id": twice["login_id"]})
    assert mismatch.json()["code"] == "account_mismatch"
    assert client.post(prefix + "/status", json={}).status_code == 503
    bad = client.post(prefix + "/login", json={"user_id": 9, "key": "not-for-browser"})
    assert bad.status_code == 422 and "not-for-browser" not in bad.text
    with ctx.db.user_db() as c:
        assert c.execute("SELECT account_ref FROM download_accounts WHERE user_id=1").fetchone()[0] == "original-1"
    out = client.get(BASE)
    assert "original-" not in out.text and "not-for-browser" not in out.text and "login_id" not in out.text


def pair_library(client, ctx, *, provider=LEFT, key="default", library="sample", root="/sample"):
    from server.db.connection import utc_now_iso
    with ctx.db.catalog_db() as c:
        iid = c.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at)"
            " VALUES(?,?,'local',?,?,?,?)",
            (library, "云端样例", root, '{"is_cloud_mount":true}', utc_now_iso(), utc_now_iso()),
        ).lastrowid
    url = BASE + "/providers/" + provider + "/inboxes"
    initial = client.get(url)
    assert initial.is_success
    data = dict(revision=initial.json()["revision"], key=key, library_id=iid)
    response = client.post(url, json=data)
    assert response.is_success, response.text
    assert client.post(url, json=data).status_code == 409
    return iid


def indexed_file(ctx, iid, name, *, online=True, library="sample", size=620):
    from server.providers.base import upsert_catalog_source
    with ctx.db.catalog_db() as c:
        return upsert_catalog_source(
            c, item_id=iid, provider="local", library_key=library, file_path=f"/{library}/{name}.mp4",
            file_size=size, is_online=online,
        )


def test_dispatch_receipt_owner_restrictions_and_real_source_required(api):
    client, ctx = api
    service = attach(ctx)
    connect(client)
    item = put(ctx)
    assert not ctx.downloads.dispatch.enabled
    ctx.downloads.dispatch.enabled = True
    assert ctx.downloads.dispatch.tick() == 0  # Grace period.
    service.result = dict(state="waiting_quota", quota_left=0)
    assert now(ctx, item)["state"] == "waiting_quota"
    service.result = dict(state="submitted", remote_id="receipt")
    assert now(ctx, item)["state"] == "submitted"
    assert now(ctx, item)["progress"] == 44
    submits = [p for op, p in service.calls if op == "submit"]
    assert len(submits) == 2 and len({p["request_id"] for p in submits}) == 1
    assert all(x["destination"] == "6" and x["account_ref"] == "original-1" for x in submits)
    service.query = dict(state="downloaded")
    assert now(ctx, item)["state"] == "downloaded"
    iid = _catalog(ctx, KEY)
    assert now(ctx, item)["state"] == "downloaded"
    _source(ctx, iid, "missing", online=False)
    assert now(ctx, item)["state"] == "downloaded"
    indexed_file(ctx, iid, "elsewhere", library="other")
    assert now(ctx, item)["state"] == "downloaded"
    item_data = client.get(BASE).json()["items"][0]
    assert item_data["match_state"] == "mapping" and "不触发扫描" in item_data["check_hint"]
    pair_library(client, ctx)
    assert now(ctx, item)["state"] == "downloaded"
    assert client.get(BASE).json()["items"][0]["match_state"] == "indexed"
    indexed_file(ctx, iid, "here")
    assert now(ctx, item)["state"] == "completed"
    reply = client.get(BASE + "?tab=completed")
    assert reply.json()["total"] == 1 and "magnet" not in reply.text and "receipt" not in reply.text
    assert reply.json()["items"][0]["matched_item_id"] == iid
    assert [op for op, _ in service.calls].count("submit") == 2


@pytest.mark.parametrize("reply", [None, {}, {"state": "running"}, {"state": "bogus"},
                                   {"state": "waiting_quota", "remote_id": "present"}])
def test_unknown_receipt_never_resent(api, reply):
    client, ctx = api
    service = attach(ctx)
    connect(client)
    selected = put(ctx)
    def uncertain(_payload):
        if reply is None:
            raise TimeoutError("not-for-browser")
        return reply
    service.result = uncertain
    result = now(ctx, selected)
    assert result["state"] == "needs_review"
    ctx.pool.interrupt_deliveries()
    again = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
    assert again.dispatch.tick() == 0
    assert again.change(1, selected["task_id"], "check", result["revision"])["state"] == "needs_review"
    assert [op for op, p in service.calls].count("submit") == 1
    assert not put(ctx)["created"]
    assert client.get(BASE + "/choices").json()["attention"] == 1
    assert "not-for-browser" not in client.get(BASE + "?tab=review").text


def test_guard_missing_link_account_and_revision(api):
    client, ctx = api
    other = viewer(client)
    act = BASE + "/tasks/"
    empty = put(ctx, link="", provider="pending", source_ref="ref-01")
    assert empty["state"] == "waiting_resource"
    with pytest.raises(ValueError):
        put(ctx, link=HINT, source_ref="ref-02")
    assert client.post(act + empty["task_id"], json={"action": "pause", "revision": 1}, headers=other).status_code == 409
    p = client.post(act + empty["task_id"], json={"action": "pause", "revision": 1})
    assert p.is_success
    filled = put(ctx, link=ED, source_ref="ref-01", provider=RIGHT)
    assert filled["resource_added"] and filled["paused"] and filled["task_id"] == empty["task_id"]
    assert not put(ctx, link=ED, source_ref="ref-01", provider=LEFT)["resource_added"]
    with pytest.raises(ValueError):
        put(ctx, link=HINT, source_ref="ref-01", provider=LEFT)
    assert not client.post(act + empty["task_id"], json={"action": "resume", "revision": 1}).is_success
    for action in ("resume", "prioritize", "normalize", "cancel"):
        out = client.post(act + empty["task_id"], json=dict(action=action, revision=filled["revision"]))
        assert out.is_success, out.text
        filled = out.json()
        assert filled["provider"] == RIGHT
    assert filled["state"] == "cancelled"
    assert put(ctx, uid=2)["created"]
    with txn(ctx) as c:
        c.execute("UPDATE users SET can_download=0 WHERE id=2")
    data = client.get(BASE, headers=other).json()
    assert not data["can_download"] and not data["items"][0]["actions"] and not data["providers"]
    assert client.post(BASE + "/providers/" + LEFT + "/login", json={}, headers=other).status_code == 403
    with pytest.raises(PermissionError):
        put(ctx, uid=2)


def test_two_workers_dedup_work_resource_and_crash(api):
    client, ctx = api
    service = attach(ctx)
    connect(client)
    item = put(ctx)
    equivalent = "magnet:?xt=urn:btih:" + base64.b32encode(bytes(20)).decode()
    assert not put(ctx, ck=KEY.lower().replace("-", "_"), link=equivalent, provider=RIGHT)["created"]
    with pytest.raises(ValueError):
        put(ctx, ck="ELSE-608", link=equivalent)
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET not_before=0")
    d1, d2 = (DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True) for _ in range(2))
    gate, busy = threading.Event(), threading.Event()
    def hold(p):
        busy.set()
        assert gate.wait(4)
        return dict(state="submitted", remote_id="receipt")
    service.result = hold
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(d1.dispatch.tick)
        assert busy.wait(5)
        try:
            assert pool.submit(d2.dispatch.tick).result(timeout=2) == 0
            with txn(ctx) as c:
                assert queue.get_task(c, 1, item["task_id"])["state"] == "sending"
                with pytest.raises(ValueError):
                    queue.mutate(c, user_id=1, task_id=item["task_id"], action="cancel")
            ctx.pool.interrupt_deliveries()
        finally:
            gate.set()
        assert first.result() == 1
    assert client.get(BASE + "?tab=review").json()["total"] == 1
    assert d2.dispatch.tick() == 0
    assert [op for op, p in service.calls].count("submit") == 1


def test_frozen_legacy_replay_and_scope(api):
    client, ctx = api
    legacy = import_api(user_id=1, plugin_id="example")
    data = dict(user_id=1, provider=LEFT, canonical_key=KEY, destination_key="old", source="manual",
                source_ref="old-1", legacy_state="queued", legacy_order=1, uri=HINT)
    # Inject a failure inside the caller-owned write transaction.
    with pytest.raises(ValueError), txn(ctx) as c:
        legacy.enqueue_download(c, data)
        legacy.enqueue_download(c, {**data, "canonical_key": "OTHER", "source_ref": "old-2"})
    assert client.get(BASE).json()["total"] == 0
    with txn(ctx) as c:
        item = legacy.enqueue_download(c, data)
        assert item["paused"] and item["migration_hold"] and item["legacy_order"] == 1
        assert not legacy.enqueue_download(c, data)["created"]
        with pytest.raises(ValueError):
            queue.mutate(c, user_id=1, task_id=item["task_id"], action="resume")
        method = plugin_methods("example")["get_downloads"]
        with pytest.raises(PermissionError):
            method(c, user_id=1)
        with action_scope("example", 1):
            assert method(c, user_id=1)["total"] == 1
            with pytest.raises(PermissionError):
                method(c, user_id=2)
        c.execute("UPDATE download_tasks SET not_before=0")
    ctx.downloads.dispatch.enabled = True
    assert ctx.downloads.dispatch.tick() == 0


@pytest.mark.parametrize("uncertain", [False, True])
def test_legacy_bridge_single_receipt_across_sources_and_inflight_selection(api, uncertain):
    from server.ingest.source_clues import send_to_tool

    client, ctx = api
    keep(client)
    original = _item(client, KEY)["id"]
    with txn(ctx) as c:
        duplicate = c.execute(
            "INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,created_at,updated_at) "
            "SELECT user_id,canonical_key,'repeat','wanted',meta_json,created_at,updated_at "
            "FROM subscription_pool_items WHERE id=?", (original,),
        ).lastrowid
    calls = []
    entered, finish = threading.Event(), threading.Event()

    def recv(action, body):
        calls.append((action, body["item_id"]))
        entered.set()
        if not finish.wait(8):
            raise TimeoutError
        if uncertain:
            raise OSError("lost response")
        return {"ok": True, "result": {"accepted": True}}

    def post(i):
        return send_to_tool(ctx.db, 1, i, recv, action="bridge:handoff", selected_uri=HINT)["state"]

    with ThreadPoolExecutor(max_workers=1) as workers:
        first = workers.submit(post, original)
        try:
            assert entered.wait(4)
            assert post(duplicate) == "sending"
            # Merging a third origin changes the revision while the original
            # handoff owns the request. Its receipt must still apply.
            assert not put(ctx)["created"]
        finally:
            finish.set()
        expected = "unknown" if uncertain else "sent"
        assert first.result() == post(duplicate) == expected
    assert calls == [("bridge:handoff", original)]
    result = client.get(BASE + "?tab=all").json()
    assert result["total"] == 1
    assert result["items"][0]["state"] == ("needs_review" if uncertain else "submitted")
    assert ctx.downloads.dispatch.tick() == 0


def test_previous_bridge_choice_known_only_from_scoped_sniff_result(api):
    from hashlib import sha256
    import json

    c, ctx = api
    keep(c)
    iid = _item(c, KEY)["id"]
    with txn(ctx) as db:
        db.execute("INSERT INTO sniff_scoped(canonical_key,uri,created_at) VALUES (?,?,'now')", (KEY, ED))
        db.execute("UPDATE subscription_pool_items SET meta_json=? WHERE id=?",
                   (json.dumps({"delivery_link_digest": sha256(ED.encode()).hexdigest()}), iid))
        db.execute("INSERT INTO pool_deliveries(user_id,item_id,action,state,attempts,updated_at) "
                   "VALUES(1,?,'bridge:handoff','unknown',1,'now')", (iid,))
    different_label = ED.replace("sample", "renamed")
    assert put(ctx, ck="NEXT-192", link=different_label)["state"] == "needs_review"
