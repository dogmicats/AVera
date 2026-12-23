"""Exercise the packaged, opt-in receiver with local synthetic HTTP responses only."""
from __future__ import annotations

import http.client
import json
import secrets
from urllib.parse import urlsplit

import pytest

from server.downloads.service import DownloadCenter
from server.plugins.available.openlist_cloud import plugin as openlist
from test_download_center import BASE, HINT, now, viewer
from test_download_intents import resource, planned, confirm, store
from test_subscription_inventory import api

PID = "openlist_cloud"
PREFIX = BASE + "/providers/" + PID
ENABLE = BASE + "/receivers/" + PID + "/enable"


class ExampleCloud:
    def __init__(self):
        self.calls = []
        self.session = secrets.token_urlsafe(42)
        self.who = dict(id=4, username="example", role=0, permission=12, base_path="/Cloud/Library")
        self.driver = "PikPak"
        self.ack = dict(id="current", creator="example", creator_role=0, state=0, progress=0)
        self.accepted = dict(tasks=[self.ack])
        self.auth = True
        self.undone = []
        self.cancel_state = 4

    def connection(self, host, port, **options):
        assert host == "storage.invalid" and port == 443 and options["context"].check_hostname
        return self

    def close(self):
        pass

    def request(self, method, path, *, body, headers):
        self.path = path
        self.call_body = json.loads(body) if body else {}
        self.calls.append((method, path))
        if path not in ("/api/auth/login", "/api/public/offline_download_tools", "/api/public/settings"):
            assert headers["Authorization"] == self.session
        else:
            assert "Authorization" not in headers

    def getresponse(self):
        self.status = 200
        return self

    def read(self, limit):
        route = urlsplit(self.path).path
        body = self.call_body
        if route == "/api/public/settings":
            result = {"version": "v4.2.10"}
        elif route == "/api/auth/login":
            assert body["username"] == "example" and body["password"]
            result = {"token": self.session}
        elif route == "/api/public/offline_download_tools":
            result = [self.driver]
        elif route == "/api/me":
            if not self.auth:
                return json.dumps(dict(code=401, message=self.session)).encode()
            result = self.who
        elif route == "/api/fs/list":
            result = {"provider": self.driver, "content": [
                {"name": "Movies", "is_dir": True}, {"name": "../escape", "is_dir": True},
                {"name": "notes", "is_dir": False},
            ]}
        elif route == "/api/fs/add_offline_download":
            assert body["tool"] == self.driver and body["path"] == "/Movies" and len(body["urls"]) == 1
            if self.accepted == "drop":
                raise OSError("no reply")
            result = self.accepted
        elif route == "/api/task/offline_download/info":
            assert self.path.endswith("?tid=current")
            result = self.ack
        elif route == "/api/task/offline_download/undone":
            result = self.undone
        elif route == "/api/task/offline_download/cancel":
            self.ack["state"] = self.cancel_state
            result = None
        else:
            raise AssertionError(route)
        return json.dumps(dict(code=200, data=result)).encode()

    @property
    def submits(self):
        return sum(path == "/api/fs/add_offline_download" for _, path in self.calls)


@pytest.fixture
def receiver(api, monkeypatch):
    c, ctx = api
    stub = ExampleCloud()
    monkeypatch.setattr(http.client, "HTTPSConnection", stub.connection)
    ctx.plugins.reload_all()
    first = c.get(BASE).json()
    assert not first["providers"] and PID in [x["id"] for x in first["installable"]]
    assert c.post(ENABLE, json={}).is_success
    provider = next(x for x in c.get(BASE).json()["providers"] if x["id"] == PID)
    assert provider["authorization"] == "account" and provider["state"] == "waiting_login"
    assert not stub.calls
    args = dict(endpoint="https://storage.invalid", driver=stub.driver, confirm=True,
                revision=provider["account_setup"]["revision"], username=stub.who["username"],
                password=secrets.token_urlsafe(23), otp="")
    c.base_url = "https://testserver"
    return c, ctx, stub, args


def pair(c, args):
    response = c.post(PREFIX + "/connect", json=args)
    assert response.is_success and response.json()["connected"] is True, response.text
    directory = c.post(PREFIX + "/folders", json={"parent_id": "0"}).json()["items"]
    assert [r["name"] for r in directory] == ["Movies"]
    assert c.post(PREFIX + "/destination", json={"key": "default", "folder_id": directory[0]["id"]}).is_success


@pytest.mark.parametrize("state,expected", [(4, "cancelled"), (3, "cancelling"), (2, "downloaded"), (1, "unavailable")])
def test_openlist_cancel_requires_verified_terminal_state(receiver, state, expected):
    c, ctx, stub, args = receiver
    pair(c, args)
    adapter = openlist.Adapter(ctx.db.db_dir)
    profile = adapter.sessions.read(1)
    stub.ack.update(state=1, progress=0)
    stub.cancel_state = state
    payload = dict(user_id=1, account_ref=profile["ref"], request_id="request-1", remote_id="current",
                   scope="intermediate", delete_files=False)
    result = adapter("cancel", payload)
    assert result["state"] == expected
    assert (result.get("confirmed") is True) == (state == 4)
    assert result["remote_id"] == "current" and result["request_id"] == "request-1"


def test_openlist_cancel_missing_after_request_is_confirmed(receiver, monkeypatch):
    c, ctx, stub, args = receiver
    pair(c, args)
    adapter = openlist.Adapter(ctx.db.db_dir)
    profile = adapter.sessions.read(1)
    stub.ack.update(state=1, progress=0)
    def missing(self, tid):
        raise openlist.Stop("not_found")
    monkeypatch.setattr(openlist.Client, "info", missing)
    result = adapter("cancel", dict(user_id=1, account_ref=profile["ref"], request_id="request-1",
                                    remote_id="current", scope="intermediate", delete_files=False))
    assert result["state"] == "cancelled" and result["confirmed"] is True


def test_openlist_queue_snapshot_is_accepted(receiver):
    c, ctx, stub, args = receiver
    pair(c, args)
    stub.ack.update(state=1, progress=0)
    stub.undone = [dict(stub.ack)] + [dict(id=f"external-{i}", creator="other", creator_role=0, state=1)
                                      for i in range(4)]
    draft = dict(link_id=store(c, resource()), provider=PID)
    task = confirm(c, draft, planned(c, draft)).json()["task"]
    now(ctx, task)
    now(ctx, task)
    with ctx.db.user_db() as db:
        row = db.execute("SELECT capacity, occupied FROM download_queue_evidence WHERE user_id=1 AND provider=?", (PID,)).fetchone()
        assert tuple(row) == (5, 5)
        lane = db.execute("SELECT busy, waiting FROM download_lane_samples WHERE user_id=1 AND provider=?", (PID,)).fetchone()
        assert tuple(lane) == (1, 0)


def test_opt_in_no_auto_delivery_and_no_login_data_in_registry(receiver):
    c, ctx, stub, args = receiver
    assert ctx.downloads.links.save(1, selected_uri=HINT)["created"]
    pair(c, args)
    assert stub.submits == 0
    assert c.get(BASE).json()["saved_count"] == 1
    ctx.plugins.reload_all()
    assert c.post(PREFIX + "/status", json={}).json()["state"] == "ready"
    reopened = DownloadCenter(ctx.db, ctx.plugins, ctx.smart_groups, dispatch=True)
    assert reopened.dispatch.tick() == 0
    for path in (BASE, "/api/v1/plugins", BASE + "/choices"):
        response = c.get(path)
        assert response.is_success
        assert all(s not in response.text for s in (stub.session, args["password"], args["endpoint"]))
    for path in ctx.db.db_dir.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert args["password"].encode() not in raw and stub.session.encode() not in raw
    stub.who["id"] = 2
    assert not c.post(PREFIX + "/connect", json=args).json()["connected"]
    assert c.post(PREFIX + "/status", json={}).status_code == 503
    assert stub.submits == 0


def test_receiver_refuses_unauthorized_connection_and_invalid_target(receiver):
    c, ctx, stub, args = receiver
    other = viewer(c)
    assert c.post(PREFIX + "/connect", json=args, headers=other).status_code == 403
    assert c.post(PREFIX + "/login", json={}).status_code == 403
    assert c.post(PREFIX + "/connect", json=dict(args, confirm=False)).status_code == 403
    assert c.post(PREFIX + "/connect", json=dict(args, revision="older")).status_code == 403
    assert c.post(PREFIX + "/connect", json=dict(args, driver="unknown")).status_code == 403
    assert c.post("http://testserver" + PREFIX + "/connect", json=args).status_code == 403
    for url in ("http://storage.invalid", "https://test@example.invalid", "https://storage.invalid/?flag=true"):
        reply = c.post(PREFIX + "/connect", json=dict(args, endpoint=url))
        assert not reply.json()["connected"] and args["password"] not in reply.text
    assert not stub.calls
    for field, value in [("permission", 4), ("role", 2), ("base_path", "/")]:
        save = stub.who[field]
        stub.who[field] = value
        assert not c.post(PREFIX + "/connect", json=args).json()["connected"]
        stub.who[field] = save
    assert stub.submits == 0


@pytest.mark.parametrize("answer", ["normal", "drop", "empty", "wrong_creator", "switch", "expired"])
def test_single_acknowledgement_is_required_even_after_reloading(receiver, answer):
    c, ctx, stub, args = receiver
    pair(c, args)
    draft = dict(link_id=store(c, resource()), provider=PID)
    view = planned(c, draft)
    task = confirm(c, draft, view).json()["task"]
    assert not stub.submits
    if answer == "drop":
        stub.accepted = "drop"
    if answer == "empty":
        stub.accepted = None
    if answer == "wrong_creator":
        stub.ack["creator"] = "other"
    if answer == "switch":
        stub.who["base_path"] = "/Other"
    if answer == "expired":
        stub.auth = False
    first = now(ctx, task)
    ctx.plugins.reload_all()
    if answer == "normal":
        assert first["state"] == "submitted"
        stub.ack.update(state=1, progress=24.5)
        assert now(ctx, task)["progress"] == 24
        # Simulate a later poll: provider timestamps have one-second precision.
        with ctx.db.user_db() as db:
            db.execute("UPDATE download_observations SET sampled=sampled-1 WHERE task_id=?", (task["task_id"],))
        stub.ack.update(state=2, progress=100)
        assert now(ctx, task)["state"] == "downloaded"
        assert now(ctx, task)["state"] == "downloaded"
    elif answer in ("switch", "expired"):
        assert first["state"] == "waiting_login"
        assert stub.submits == 0
        return
    else:
        assert first["state"] == "needs_review"
        assert now(ctx, task)["state"] == "needs_review"
    assert stub.submits == 1
