"""The filesystem belongs to the selected service, not to the client running the UI."""
import os

import pytest

from server.providers.install_paths import folder_path, installation_mode
from test_subscription_inventory import api

PATH = "/api/v1/libraries"


@pytest.mark.parametrize("mode", ["docker", "windows", "native"])
def test_server_announces_its_mode_to_other_platforms(api, monkeypatch, mode):
    c, ctx = api
    monkeypatch.setenv("AVERA_DEPLOYMENT", mode)
    if mode != "native":
        assert installation_mode() == mode
    ctx.settings.server_environment = mode
    response = c.get("/api/v1/capabilities", headers={"User-Agent": "Mobile browser"})
    assert response.json()["features"]["server_environment"] == mode


def test_windows_choices_do_not_read_drive_contents(api, monkeypatch):
    c, ctx = api
    ctx.settings.server_environment = "windows"
    monkeypatch.setattr(os, "listdrives", lambda: ["Q:\\", "X:\\", "Q:\\"], raising=False)
    original = os.scandir

    def guard(folder):
        if str(folder).replace("\\", "/") in ("Q:/", "X:/", "/media"):
            pytest.fail("A drive was opened just by listing choices")
        return original(folder)

    monkeypatch.setattr(os, "scandir", guard)
    choices = c.get(PATH + "/browse-mounts").json()
    assert [entry["path"] for entry in choices["entries"]] == ["Q:/", "X:/"]
    for invalid in ("D:Movies", "/media/Movies", "ftp://example.org", r"\\?\share", "C:/file:alt", "//bad"):
        with pytest.raises(ValueError):
            folder_path(invalid, "windows")
    for val in (r"\\NAS\私人目录", "//NAS/私人目录"):
        assert folder_path(val, "windows") == "//NAS/私人目录"
    assert folder_path(' "d:\\Mixed 目录\\子目录" ', "windows") == "D:/Mixed 目录/子目录"


@pytest.mark.parametrize("mode,bad,good", [
    ("docker", "D:/媒体", "/media/影片"),
    ("docker", r"\\NAS\目录", "/media/影片"),
    ("windows", "/media/影片", "Q:/Movies"),
])
def test_only_local_path_change_uses_the_deployments_own_rules(api, mode, bad, good):
    c, ctx = api
    ctx.settings.server_environment = mode
    for provider in ("local", "strm"):
        payload = dict(name="测试", library_key=provider, provider=provider, read_only=True)
        assert c.post(PATH, json={**payload, "root_path": bad}).status_code == 400
        added = c.post(PATH, json={**payload, "root_path": '"' + good + '"'})
        assert added.is_success, added.text
        assert c.put(PATH + "/" + provider, json={"root_path": bad}).status_code == 400
        # An existing (perhaps temporarily offline) path still permits name edits.
        ctx.settings.server_environment = "windows" if mode == "docker" else "docker"
        changed = c.put(PATH + "/" + provider, json={"name": "新名称", "root_path": good})
        assert changed.is_success and changed.json()["root_path"] == good
        ctx.settings.server_environment = mode
        assert c.post(PATH + "/inspect-subfolders", json={"root_path": bad}).status_code == 400
        assert c.get(PATH + "/browse-mounts", params={"path": bad}).status_code == 400
    assert c.post(PATH, json=dict(name="远端", library_key="remote", provider="emby",
                                  root_path="https://media.example/emby")).is_success
