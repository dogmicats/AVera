"""Fresh installation policy and retained registrations have different lifetimes."""
import json
from concurrent.futures import ThreadPoolExecutor

from server.plugins.manager import PluginManager, _COMPAT_EXAMPLES, _OPTIONAL_EXAMPLES
from tools import release_files
from test_wave123_backend import client, login


def test_new_install_explicit_activation_and_restart(client):
    admin = login(client, "admin")
    ctx = client.app.state.ctx
    manager = ctx.plugins
    assert set(release_files.COMPAT_EXAMPLES) == _COMPAT_EXAMPLES
    assert set(release_files.EXAMPLES) == _OPTIONAL_EXAMPLES
    assert not set(release_files.DATA).intersection(release_files.COMPAT_FILES)

    def rows():
        r = client.get("/api/v1/plugins", headers=admin)
        assert r.status_code == 200
        return {p["plugin_id"]: p for p in r.json()["items"]}

    initial = rows()
    assert set(initial) == {"caretaker_notify", "creator_trends_feed", "local_delete", "local_cloud_archive",
                            "download_bridge", "openlist_cloud", "owned_http_export"}
    assert all(p["status"] == "disabled" and not p["enabled"]
               and not p["manifest"]["default_enabled"] for p in initial.values())
    assert initial["local_cloud_archive"]["config"]["archive_library_keywords"] == ""
    assert not manager.download_providers()
    assert not manager.reload_all()["registered_actions"]
    url = "/api/v1/plugins/local_cloud_archive"
    selected = {"archive_library_keywords": "冷备", "protect_cross_storage_backups": False}
    assert client.put(url, headers=admin, json={"enabled": True, "config": selected}).status_code == 200
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: manager.reload_all(), range(2)))
    assert all(r["failed"] == 0 and r["loaded"] == 1 for r in results)
    assert rows()["local_cloud_archive"]["config"] == selected
    assert client.put(url, headers=admin, json={"enabled": False}).status_code == 200
    other = PluginManager(ctx.db, manager.plugins_dir, examples_dir=manager.examples_dir)
    assert other.reload_all()["loaded"] == 0
    assert rows()["local_cloud_archive"]["config"] == selected


def test_upgrade_keeps_legacy_registrations_but_not_missing_local_namesakes(client):
    manager = client.app.state.ctx.plugins
    original = manager.examples_dir
    with manager.db.user_db() as c:
        c.execute("UPDATE plugin_registry SET enabled=1,config_json='{}' WHERE plugin_id='local_cloud_archive'")
        for name, kind, status, enabled in [
            ("ok_rating", "builtin_example", "loaded", 1),
            ("favorite_ingest", "builtin_example", "disabled", 0),
            ("custom_category_asmr", "builtin_example", "removed", 0),
        ]:
            folder = original / name
            doc = (folder / "manifest.json").read_text("utf-8")
            c.execute("INSERT INTO plugin_registry(plugin_id,name,version,slot,enabled,source_type,source_path,"
                      "manifest_json,config_json,status,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (name, name, "1.0", "actions", enabled, kind, str(folder), doc,
                       json.dumps({"default_stars": 2}) if enabled else "{}", status, "", "2026-01-01"))
    assert manager.reload_all()["failed"] == 0
    by_id = {p["plugin_id"]: p for p in manager.list_plugins(for_admin=True)}
    assert by_id["ok_rating"]["status"] == "loaded" and by_id["ok_rating"]["config"]["default_stars"] == 2
    assert by_id["favorite_ingest"]["status"] == "disabled"
    assert by_id["local_cloud_archive"]["enabled"] and by_id["local_cloud_archive"]["config"] == {}
    assert "custom_category_asmr" not in by_id
    with manager.db.user_db() as c:
        c.execute("UPDATE plugin_registry SET source_type='local',source_path=? WHERE plugin_id='ok_rating'",
                  (str(manager.plugins_dir / "ok_rating"),))
    assert "ok_rating:mark_ok" not in manager.reload_all()["registered_actions"]
    assert "ok_rating" not in manager._loaded_modules
