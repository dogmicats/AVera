"""Plugin organization is independent of invocation, secrets and the enabled state."""

import json

from server.plugins.manager import validate_plugin_manifest
from server.plugins.purposes import infer
from test_wave123_backend import client, login, viewer


def test_labels_are_derived_from_capabilities_not_keywords():
    doc = validate_plugin_manifest({
        "id": "cloud_download", "name": "下载 自动 AI", "slot": "actions",
        "description": "下载", "purposes": ["not-a-capability", 3, {}], "_registered_purposes": ["transfer"],
    })
    assert infer(doc, "local") == ["other"]
    assert infer({**doc, "id": "local_delete"}, "local") == ["other"]
    assert infer({**doc, "id": "local_delete"}, "builtin_example") == ["organize"]
    doc["actions"] = [{"id": "send", "delivery": True}, {"id": "extra", "mount": "actor_batch"}]
    doc["hooks"] = ["on_scrape_done"]
    assert infer(doc, "local") == ["transfer", "media", "automation"]
    for slot, purpose in (("sources", "discover"), ("scrapers", "metadata"), ("enrichers", "metadata"),
                          ("themes_widgets", "appearance"), ("automations", "automation")):
        assert infer({"slot": slot}, "local") == [purpose]


def test_plugin_purposes_reload_and_restore_without_reconfiguration(client, tmp_path, monkeypatch):
    admin = login(client, "admin")
    guest = viewer(client, admin)
    plugins = client.app.state.ctx.plugins
    path = tmp_path / "plugins" / "catalog_extra"
    path.mkdir(exist_ok=True, parents=True)
    manifest = dict(id=path.name, name="示例插件", version="1.0", slot="actions", purposes=["metadata"])
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (path / "plugin.py").write_text(
        "def setup(api):\n    api.register_wash_filter(lambda groups: set())\n", encoding="utf-8")
    plugins.reload_all()
    url = "/api/v1/plugins"

    def details():
        res = client.get(url, headers=admin)
        assert res.status_code == 200
        items = res.json()["items"]
        assert len({v["id"] for v in items}) == len(items)
        assert {o["id"] for o in res.json()["purpose_options"]} >= {"metadata", "organize", "other"}
        return next(v for v in items if v["id"] == path.name)

    item = details()
    assert item["status"] == "loaded"
    assert item["purposes"] == item["auto_purposes"] == ["metadata", "organize"]
    assert item["purpose_override"] == []
    override = f"{url}/{path.name}/purposes"
    assert client.put(override, json={"purposes": []}, headers=guest).status_code == 403
    assert client.put(override, json={"purposes": ["made_up"]}, headers=admin).status_code == 422
    assert client.put(url + "/missing/purposes", json={"purposes": []}, headers=admin).status_code == 404
    assert client.put(override, json={}, headers=admin).status_code == 422

    with monkeypatch.context() as guard:
        def unexpected():
            raise AssertionError("sorting must not reload a plugin")
        guard.setattr(plugins, "reload_all", unexpected)
        result = client.put(override, json={"purposes": ["media", "media"]}, headers=admin)
        assert result.status_code == 200
        updated = details()
        assert updated["purposes"] == updated["purpose_override"] == ["media"]
        assert updated["auto_purposes"] == item["auto_purposes"]
        for k in ("config", "enabled", "status", "manifest", "updated_at"):
            assert updated[k] == item[k]
    plugins.update_plugin(path.name, enabled=False)
    (path / "plugin.py").write_text("raise RuntimeError('disabled')", encoding="utf-8")
    plugins.reload_all()
    assert details()["status"] == "disabled" and details()["purposes"] == ["media"]
    assert client.put(override, json={"purposes": []}, headers=admin).status_code == 200
    assert details()["purposes"] == ["metadata", "organize"]
    manifest["version"] = "2.0"
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    plugins.reload_all()
    assert details()["purposes"] == ["metadata"]
    assert details()["status"] == "disabled"
