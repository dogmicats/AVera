"""Uninstall removes runtime hooks and survives discovery without deleting a user's plugin folder."""
import json
import secrets

import pytest

from server.plugins.manager import PluginManager
from test_subscription_inventory import _login, api


def _plugin(ctx, pid, *, dirname=None):
    directory = ctx.plugins.plugins_dir / (dirname or pid)
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps({
        "id": pid, "name": "样例", "slot": "automations", "version": "1.0",
        "actions": [{"id": "greet", "label": "问好"}],
        "config_schema": {"type": "object", "properties": {"color": {"type": "string"}}},
    }), encoding="utf8")
    (directory / "plugin.py").write_text(f"""
def setup(api):
    api.register_action('greet', lambda body: {{'ok': True}})
    api.on_event('on_watch_done', lambda body: 'done')
    api.register_schedule('{pid}_job', lambda: dict(ok=True), schedule_mode='immediate')
""", encoding="utf8")
    return directory


def _find(client, name):
    entries = client.get("/api/v1/plugins").json()["items"]
    return next(p for p in entries if p["id"] == name)


def _change(client, pid, revision, restore=False, **kwargs):
    return client.post(f"/api/v1/plugins/{pid}/installation",
                       json={"revision": revision, "restore": restore, "confirm": True}, **kwargs)


def test_uninstall_and_restore_preserves_config_and_does_not_restart_other_plugins(api):
    client, ctx = api
    directory = _plugin(ctx, "quiet_tool", dirname="my-directory")
    _plugin(ctx, "other_tool")
    ctx.plugins.reload_all()
    ctx.plugins.update_plugin("quiet_tool", config={"color": "rose"})
    assert ctx.plugins.invoke_action("quiet_tool", "greet", {})["ok"]
    keeper = ctx.plugins._loaded_modules["other_tool"]
    old = _find(client, "quiet_tool")["removal_revision"]
    assert _change(client, "quiet_tool", old).is_success
    assert ctx.plugins._loaded_modules["other_tool"] is keeper
    assert _change(client, "quiet_tool", old).status_code == 409
    summary = client.get("/api/v1/plugins").json()
    assert "quiet_tool" not in [row["id"] for row in summary["items"]]
    archived = next(row for row in summary["removed"] if row["id"] == "quiet_tool")
    assert "config" not in archived and "source_path" not in archived and "rose" not in str(archived)
    assert directory.exists() and (directory / "plugin.py").is_file()
    assert not ctx.plugins.has_schedule("quiet_tool_job")
    assert "quiet_tool_job" not in [row["job_id"] for row in ctx.caretaker.list_jobs()]
    assert all(r["plugin_id"] != "quiet_tool" for r in ctx.plugins.emit_event("on_watch_done", {}))
    with pytest.raises(FileNotFoundError):
        ctx.plugins.invoke_action("quiet_tool", "greet", {})
    assert client.put("/api/v1/plugins/quiet_tool", json={"enabled": True}).status_code == 404
    other = PluginManager(ctx.db, ctx.plugins.plugins_dir)
    other.reload_all()
    assert "quiet_tool" not in {p["id"] for p in other.list_plugins()}
    assert _change(client, "quiet_tool", archived["revision"], True).is_success
    restored = _find(client, "quiet_tool")
    assert restored["config"]["color"] == "rose" and not restored["enabled"]
    ctx.plugins.reload_all()
    assert not ctx.plugins.has_schedule("quiet_tool_job")
    ctx.plugins.update_plugin("quiet_tool", enabled=True)
    assert ctx.plugins.has_schedule("quiet_tool_job")


def test_builtin_stale_confirmation_and_no_privilege(api):
    client, ctx = api
    ctx.plugins.reload_all()
    credentials = {"username": "guest", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json=credentials).is_success
    restricted = _login(client, credentials)
    pid = "download_bridge"
    current = _find(client, pid)
    old = current["removal_revision"]
    assert _change(client, pid, old, headers=restricted).status_code == 403
    assert client.post(f"/api/v1/plugins/{pid}/installation",
                       json={"revision": old, "restore": False, "confirm": False}).status_code in (400, 422)
    ctx.plugins.update_plugin(pid, enabled=not current["enabled"])
    assert _change(client, pid, old).status_code == 409
    assert _change(client, pid, _find(client, pid)["removal_revision"]).is_success
    ctx.plugins.reload_all()
    assert pid not in [p["plugin_id"] for p in ctx.plugins.list_plugins()]
    view = client.get("/api/v1/plugins", headers=restricted).json()
    assert not view.get("removed") and not any("removal_revision" in row for row in view["items"])


def test_failed_or_missing_plugin_can_be_removed_but_not_restored_to_wrong_source(api):
    client, ctx = api
    directory = _plugin(ctx, "odd_tool")
    (directory / "plugin.py").write_text("raise ValueError('test')", encoding="utf8")
    ctx.plugins.reload_all()
    info = _find(client, "odd_tool")
    assert info["status"] == "error"
    assert _change(client, "odd_tool", info["removal_revision"]).is_success
    revision = client.get("/api/v1/plugins").json()["removed"][0]["revision"]
    (directory / "manifest.json").write_text('{"id":"changed_tool","name":"other","slot":"actions"}', encoding="utf8")
    assert _change(client, "odd_tool", revision, True).status_code == 409
    ctx.plugins.reload_all()
    assert "odd_tool" not in [p["id"] for p in client.get("/api/v1/plugins").json()["items"]]
