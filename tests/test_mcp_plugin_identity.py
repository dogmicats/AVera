"""A plugin action cannot choose its caller or silently reuse an obsolete registration."""
import json
import secrets

from test_subscription_inventory import _login, api


def _rpc(client, name, args, headers=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}}
    response = client.post("/mcp", headers=headers or {}, json=body)
    assert response.is_success
    data = response.json()
    if "error" in data:
        return data
    return data["result"]["structuredContent"]


def _identity_plugin(ctx):
    directory = ctx.plugins.plugins_dir / "review_sample"
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps({
        "id": "review_sample", "version": "1.2.0", "name": "Review",
        "entry": "plugin.py", "slot": "actions",
        "actions": [{"id": "overview", "requires_admin": True}],
    }), encoding="utf8")
    (directory / "plugin.py").write_text("""
def setup(api):
    api.register_action("overview", lambda data: {"owner": data.get("user_id")})
    api.register_schedule("review_sample_step", lambda: {"ok": True})
""", encoding="utf8")
    ctx.plugins.reload_all()


def test_http_and_mcp_bind_the_caller_and_check_plugin_version(api):
    client, ctx = api
    _identity_plugin(ctx)
    admin = {"username": "reader2", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={**admin, "role": "admin"}).is_success
    headers = _login(client, admin)
    path = "/api/v1/plugins/review_sample/actions/overview"
    body = {"payload": {"user_id": 1}, "expected_version": "1.2.0", "expected_user_id": 2}
    assert client.post(path, headers=headers, json=body).json()["result"] == {"owner": 2}
    assert client.post(path, json=body).status_code == 409
    assert client.post(path, headers=headers, json={**body, "expected_version": "0.1"}).status_code == 409
    args = {"plugin_id": "review_sample", "action_id": "overview", "payload": {"user_id": 1}}
    response = _rpc(client, "invoke_plugin_action", args, headers)
    assert response["result"] == {"owner": 2}
    sandbox = {**args, "action_payload": {"user_id": 1}}
    assert "error" in _rpc(client, "test_plugin_sandbox", sandbox, headers)
    ctx.settings.mcp_allow_plugin_write = True
    result = _rpc(client, "test_plugin_sandbox", sandbox, headers)
    assert result["callback_output"] == {"owner": 2}
    credential = ctx.auth.create_scoped_token(2, "review", "admin")
    scoped = {"Authorization": "Bearer " + credential["token"]}
    assert _rpc(client, "invoke_plugin_action", args, scoped)["result"] == {"owner": 2}
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET role='viewer' WHERE id=2")
    assert _rpc(client, "invoke_plugin_action", args, scoped)["error"]["code"] == -32003
    viewer = _login(client, admin)
    assert client.post(path, json=body, headers=viewer).status_code == 403
    assert _rpc(client, "invoke_plugin_action", args, viewer)["error"]["code"] == -32003


def test_capability_report_never_grants_access_or_dispatches_a_job(api, monkeypatch):
    client, ctx = api
    calls = []
    monkeypatch.setattr(ctx.caretaker, "run_job", lambda jid: calls.append(jid) or {"ok": True})
    needs = ["plugin.write", "ui.page", "legacy.queue.read", "nas.schedule.handoff", "private-sample"]
    token = ctx.auth.create_scoped_token(1, "read", "read")
    result = _rpc(client, "get_plugin_sdk_spec", {"needs": needs}, {"Authorization": "Bearer " + token["token"]})
    assert "private-sample" not in str(result)
    assert [it["status"] for it in result["capabilities"]["checks"]] == [
        "requires_admin", "host_integration", "unsupported", "unsupported", "unknown"]
    admin = _rpc(client, "get_plugin_sdk_spec", {"needs": ["plugin.write", "plugin.invoke"]})
    assert [x["status"] for x in admin["capabilities"]["checks"]] == ["disabled", "available"]
    assert _rpc(client, "get_plugin_sdk_spec", {"needs": ["a"] * 33})["error"]
    _identity_plugin(ctx)
    assert _rpc(client, "trigger_caretaker_job", {"job_id": "review_sample_step"})["error"]["code"] == -32003
    assert not calls
    assert _rpc(client, "trigger_caretaker_job", {"job_id": "ai_warmup"})["ok"]
    assert calls == ["ai_warmup"]
