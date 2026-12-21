"""Real session and local installer transport, with a simulated installation backend."""
import json
import secrets
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from deploy.upgrade.control import Controls, Edition, administrator, listen
from deploy.upgrade.windows import NightWindow
from server.upgrade_wire import Pair
from test_subscription_inventory import api
from test_upgrade_supervisor import update

URL = "/api/v1/update/server"


@contextmanager
def installation(api, update, tmp_path, monkeypatch):
    _, ctx = api
    reopen, runtime, target = update
    engine = reopen()
    folder = tmp_path / "broker"
    folder.mkdir()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data = {"instance": "local", "port": port, "key": secrets.token_hex(32)}
    (folder / "pair.json").write_text(json.dumps(data), encoding="utf8")
    (folder / "pair.json").chmod(0o600)
    current = runtime.current()
    control = Controls(engine, "Test", NightWindow("UTC", 60, 180),
                       [Edition(current, "A"), Edition(target, "B")],
                       lambda owner, proof: administrator(Path(ctx.db.user_path), owner, proof),
                       lambda version: (target, None))
    monkeypatch.setenv("AVERA_UPGRADE_CONNECTION", str(folder))
    pair = Pair.load(folder)
    with listen(pair, control):
        yield engine, target, pair


def command(target, action="upgrade", **kwargs):
    return dict(instance="local", action=action, job_id="", target=target, revision=0) | kwargs


def test_old_server_manual_update_unchanged_and_no_remote_inputs(api, monkeypatch):
    client, ctx = api
    monkeypatch.delenv("AVERA_UPGRADE_CONNECTION", raising=False)
    before = client.get("/api/v1/update/manifest").json()
    reply = client.get(URL)
    assert reply.is_success and not reply.json()["paired"]
    assert reply.json()["current"] == before["server"]["version"]
    assert client.post(URL, json=command("b" * 64)).status_code == 409
    bad = client.post(URL, json=command("b" * 64, path="arbitrary-input-for-test"))
    assert bad.status_code == 422 and "arbitrary-input" not in bad.text
    assert "no-store" in bad.headers["cache-control"]
    client.headers.clear()
    client.cookies.clear()
    assert client.get(URL).status_code == 401


def test_authenticated_shared_control_and_rollback_protection(api, update, tmp_path, monkeypatch):
    client, ctx = api
    with installation(api, update, tmp_path, monkeypatch) as (engine, target, pair):
        first = client.get(URL).json()
        assert first["paired"] and first["available"]["target"] == target and not first["job"]
        assert "key" not in first and "session" not in first
        assert pair.call(1, "no-session", None) == {"error": "denied"}
        for cmd in (command("a" * 64), command(target, "rollback"), command(target, instance="foreign")):
            assert client.post(URL, json=cmd).status_code == 409
        assert not engine.status()
        with ThreadPoolExecutor(3) as pool:
            replies = list(pool.map(lambda _: client.post(URL, json=command(target, "schedule")), range(3)))
        assert all(reply.is_success for reply in replies)
        assert len({reply.json()["job"]["id"] for reply in replies}) == 1
        row = client.get(URL).json()["job"]
        assert row["scheduled"] and row["can_reschedule"]
        control = dict(job_id=row["id"], revision=row["revision"])
        assert client.post(URL, json=command(target, "now", **control)).is_success
        assert client.post(URL, json=command(target, "cancel", **control)).status_code == 409
        engine.runtime.busy["transfer"] = 1
        engine.tick()
        row = client.get(URL).json()["job"]
        assert row["busy"] == {"transfer": 1} and not row["scheduled"]
        assert not engine.runtime.events and "传输" in row["message"]
        cancel = command(target, "cancel", job_id=row["id"], revision=row["revision"])
        assert client.post(URL, json=cancel).json()["job"]["state"] == "cancelled"
        assert client.post(URL, json=command(target)).status_code == 409
        assert client.post(URL, json=cancel).status_code == 409
        engine.tick()
        assert not engine.runtime.events
        with ctx.db.user_db() as db:
            db.execute("UPDATE users SET role='viewer' WHERE id=1")
        assert client.get(URL).status_code == 403
        assert client.post(URL, json=command(target)).status_code == 403


def test_lost_reply_not_replayed_and_unpaired_key_fails(api, update, tmp_path, monkeypatch):
    client, ctx = api
    with installation(api, update, tmp_path, monkeypatch) as (engine, target, pair):
        call = Pair.call
        def dropped(self, *args):
            call(self, *args)
            raise TimeoutError()
        with monkeypatch.context() as edit:
            edit.setattr(Pair, "call", dropped)
            assert client.post(URL, json=command(target)).status_code == 503
        job = client.get(URL).json()["job"]
        assert job["id"] == engine.status()["id"]
        engine.tick()
        assert client.get(URL).json()["job"]["state"] == "complete"
        assert client.post(URL, json=command(target)).status_code == 409
        assert engine.runtime.events.count("serve") == 1
        assert engine.runtime.events.count("backup") == 1
        alien = Pair(pair.directory, pair.instance, pair.port, secrets.token_bytes(32))
        with pytest.raises(ConnectionError):
            alien.call(1, "unknown", None)
        assert client.get(URL).is_success
    assert client.get(URL).status_code == 503


def test_installer_can_rebind_after_its_reply_but_not_while_a_writer_listens(tmp_path):
    with socket.socket() as route:
        route.bind(("127.0.0.1", 0))
        port = route.getsockname()[1]
    pair = Pair(tmp_path, "lab", port, secrets.token_bytes(32))

    class Local:
        instance = "lab"

        def handle(self, actor, session, change):
            return {"current": "lab"}

    for _ in range(4):
        with listen(pair, Local()):
            with pytest.raises(OSError):
                with listen(pair, Local()):
                    pytest.fail("two processes own the same update port")
            assert pair.call(1, "local", None) == {"current": "lab"}
            # Force the listener to close first, leaving the server side in TIME_WAIT.
            with socket.create_connection(pair.address, timeout=2) as peer:
                peer.sendall(bytes(32))
                with peer.makefile("rb") as reader:
                    assert len(reader.read(32)) == 32
                peer.sendall(bytes(4))
                assert peer.recv(1) == b""

@pytest.mark.parametrize("bad", ["", "A" * 64, "e" * 63, "e" * 64 + "\n", "sha256:" + "e" * 64, None, 4])
def test_bad_offer_cannot_be_presented_as_an_update(bad):
    from server.api.v1.server_update import _describe_offer

    for previous, target in [(bad, "b"*64), ("b"*64, bad)]:
        row = dict(job=dict(state="failed", target=previous, version="B"),
                   available=dict(target=target, version="B"))
        assert _describe_offer(row)["available"] == dict(kind="invalid", target="", version="", notes="")


def test_same_name_is_not_a_retry():
    from server.api.v1.server_update import _describe_offer

    offer = dict(target="b" * 64, version="B")
    for state in ("restored", "failed"):
        job = dict(state=state, version="B", target="a"*64)
        assert _describe_offer(dict(job=job, available=offer))["available"]["kind"] == "replacement"
        assert _describe_offer(dict(job=job, available=dict(offer, version="C")))["available"]["kind"] == "new"
        assert _describe_offer(dict(job=job, available=dict(offer, target="a"*64)))["available"]["kind"] == "retry"
        assert "kind" not in offer
    assert _describe_offer(dict(job=None, available=None))["available"] is None


@pytest.mark.parametrize("checking,message", [(False, "新版启动超时"), (True, "页面和登录检查")])
def test_trial_timeout_reports_the_stage_without_retrying(api, update, tmp_path, monkeypatch, checking, message):
    from deploy.upgrade.supervisor import TrialTimeout

    def timeout(*_):
        raise TrialTimeout(checking=checking)

    client, _ = api
    with installation(api, update, tmp_path, monkeypatch) as (engine, target, _):
        monkeypatch.setattr(engine.runtime, "trial", timeout)
        assert client.post(URL, json=command(target)).is_success
        engine.tick()
        first = client.get(URL).json()
        job = first["job"]
        assert job["state"] == "restored" and message in job["message"]
        assert "已恢复原版" in job["message"] and first["available"]["kind"] == "retry"
        events = list(engine.runtime.events)
        engine.tick()
        assert client.get(URL).json()["job"] == job and engine.runtime.events == events


@pytest.mark.parametrize("step,expected", [("rehearse", "failed"), ("trial", "restored")])
def test_failed_offer_is_read_only_until_an_explicit_fresh_retry(api, update, tmp_path, monkeypatch, step, expected):
    client, _ = api
    with installation(api, update, tmp_path, monkeypatch) as (engine, target, _):
        engine.runtime.failure = step
        assert client.get(URL).json()["available"]["kind"] == "new"
        assert client.post(URL, json=command(target)).is_success
        engine.tick()
        result = client.get(URL).json()
        assert result["job"]["state"] == expected
        assert result["available"]["kind"] == "retry"
        before = engine.runtime.events[:]
        engine.tick()
        assert client.get(URL).json()["job"] == result["job"] and engine.runtime.events == before
        assert client.post(URL, json=command(target)).status_code == 409
        job = result["job"]
        approved = dict(job_id=job["id"], revision=job["revision"])
        assert client.post(URL, json=command(target, "schedule", **approved, kind="new")).status_code == 422
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: client.post(URL, json=command(target, "schedule", **approved)), range(2)))
        assert all(response.is_success for response in responses)
        assert len({response.json()["job"]["id"] for response in responses}) == 1
        current = client.get(URL).json()["job"]
        assert current["id"] != job["id"] and current["scheduled"]
        for action in ("cancel", "tonight", "now"):
            assert client.post(URL, json=command(target, action, **approved)).status_code == 409
        assert client.get(URL).json()["job"] == current
        assert client.post(URL, json=command(target, "cancel", job_id=current["id"],
                                           revision=current["revision"])).is_success
        assert engine.runtime.events == before
