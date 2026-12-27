"""Exercise the downloadable Skill and optional archives against AVera's real host."""
import json
from pathlib import Path
import re
import runpy
import shutil
import zipfile

from test_wave123_backend import client, login
from tools import release_files


def test_unpack_validate_and_activate(client, tmp_path):
    admin = login(client, "admin")
    output = tmp_path / "downloads"
    unpacked = tmp_path / "unpacked"
    release_files.optional_extensions(release_files.ROOT, output)
    assert {p.stem for p in output.iterdir()} == {"avera-plugin-builder", "ok_rating", "favorite_ingest"}
    for archive in output.iterdir():
        with zipfile.ZipFile(archive) as z:
            assert all(n.startswith(archive.stem + "/") and ".." not in n for n in z.namelist())
            z.extractall(unpacked)
    skill = unpacked / "avera-plugin-builder"
    validate = runpy.run_path(str(skill / "scripts/validate_plugin.py"))["validate_plugin_dir"]
    examples = (skill / "references/templates.md").read_text("utf-8")
    manifest = json.loads(re.search(r"```json\n(.*?)\n```", examples, re.S)[1])
    snippets = re.findall(r"```python\n(.*?)\n```", examples, re.S)
    for code in snippets:
        compile(code, "example", "exec")
    folder = unpacked / manifest["id"]
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "plugin.py").write_text(snippets[0], encoding="utf-8")
    dirs = [folder, skill / "assets/custom_category_asmr", unpacked / "ok_rating", unpacked / "favorite_ingest"]
    for d in dirs:
        assert validate(d) == []
        assert json.loads((d / "manifest.json").read_text("utf-8"))["default_enabled"] is False
        shutil.copytree(d, tmp_path / "plugins" / d.name)
    api = "/api/v1/plugins"
    assert client.post(api + "/reload", headers=admin).json()["loaded"] == 0
    for d in dirs:
        assert client.put(f"{api}/{d.name}", headers=admin, json={"enabled": True}).status_code == 200
    assert client.post(api + "/reload", headers=admin).json()["loaded"] == 4
    assert "asmr" in {i["key"] for i in client.get("/api/v1/catalog/content-types", headers=admin).json()["items"]}
    endpoint = f"{api}/{folder.name}/actions/show_key"
    valid = client.post(endpoint, headers=admin, json={"payload": {"canonical_key": "DEMO-001"}}).json()
    assert valid["ok"] and valid["summary"] == "DEMO-001"
    missing = client.post(endpoint, headers=admin, json={"payload": {}}).json()
    assert missing["result"]["ok"] is False and missing["summary"] == "请先选择一部作品"
    for d in dirs:
        assert client.put(f"{api}/{d.name}", headers=admin, json={"enabled": False}).status_code == 200
    assert not client.post(api + "/reload", headers=admin).json()["registered_actions"]
    assert "asmr" not in {i["key"] for i in client.get("/api/v1/catalog/content-types", headers=admin).json()["items"]}


def test_validator_rejects_mistyped_flags_secret_defaults_and_bad_callback(tmp_path):
    script = Path("skills/avera-plugin-builder/scripts/validate_plugin.py")
    validate = runpy.run_path(str(script))["validate_plugin_dir"]
    folder = tmp_path / "trial"
    folder.mkdir()
    doc = dict(id="trial", name="Test", slot="actions", default_enabled="false",
               config_schema={"properties": {"api_key": {"format": "password", "default": "dummy"}}})
    (folder / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    (folder / "plugin.py").write_text("def setup(host, second): pass", encoding="utf-8")
    issues = validate(folder)
    for keyword in ("default_enabled", "Password", "setup"):
        assert any(keyword in error for error in issues)
