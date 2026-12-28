"""Exercise the downloadable Skill and optional archives against AVera's real host."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import runpy
import shutil
import zipfile

import pytest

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


@pytest.fixture
def local_delete_case(client, tmp_path):
    admin = login(client, "admin")
    root = tmp_path / "media"
    root.mkdir()
    source = root / "copy.mp4"
    source.write_bytes(b"original media")
    ctx = client.app.state.ctx
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,read_only,created_at,updated_at) "
                   "VALUES('local-delete-test','Local','local',?,0,'t','t')", (str(root),))
        item_id = db.execute("INSERT INTO catalog_items(canonical_key,number,created_at,updated_at) "
                             "VALUES('DELETE-001','DELETE-001','t','t')").lastrowid
        source_id = db.execute("INSERT INTO catalog_sources(item_id,library_key,provider,file_path,file_size,"
                               "is_online,created_at,updated_at) VALUES(?, 'local-delete-test','local',?,?,1,'t','t')",
                               (item_id, str(source), source.stat().st_size)).lastrowid
    base = "/api/v1/plugins/local_delete"
    response = client.put(base, headers=admin, json={"enabled": True, "config": {
        "writable_roots": str(root), "use_recycle_bin": True,
    }})
    assert response.status_code == 200, response.text
    assert client.post("/api/v1/plugins/reload", headers=admin).json()["failed"] == 0

    def preview():
        response = client.post(base + "/actions/preview_delete", headers=admin,
                               json={"payload": {"canonical_key": "DELETE-001"}})
        assert response.status_code == 200, response.text
        item = response.json()["result"]["sources"][0]
        assert item["can_delete_file"] and item["source_id"] == source_id
        assert isinstance(item["preview_token"], str) and item["preview_token"]
        return item["preview_token"]

    def delete(token=None):
        payload = {"source_id": source_id, "confirm": True}
        if token is not None:
            payload["preview_token"] = token
        return client.post(base + "/actions/delete_source", headers=admin, json={"payload": payload})

    return {"client": client, "admin": admin, "ctx": ctx, "root": root, "source": source,
            "source_id": source_id, "preview": preview, "delete": delete, "base": base}


def assert_local_delete_rejected(response, case, expected=b"original media"):
    assert response.status_code >= 400 or not response.json().get("ok"), response.text
    assert "预览" in response.text
    assert case["source"].read_bytes() == expected
    assert not (case["root"] / ".avera_recycle").exists()
    with case["ctx"].db.catalog_db() as db:
        assert db.execute("SELECT is_online FROM catalog_sources WHERE id=?", (case["source_id"],)).fetchone()[0] == 1
    with case["ctx"].db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM legacy_ext_records WHERE ext_name='local_delete' "
                          "AND table_name='delete_audit'").fetchone()[0] == 0


def test_local_delete_requires_preview_token(local_delete_case):
    case = local_delete_case
    assert_local_delete_rejected(case["delete"](), case)


def test_local_delete_rejects_same_name_replacement(local_delete_case):
    case = local_delete_case
    token = case["preview"]()
    original_stat = case["source"].stat()
    # Keep the old inode alive and preserve size and mtime so identity matters.
    case["source"].rename(case["root"] / "old.mp4")
    replacement = b"new media data"
    assert len(replacement) == len(b"original media")
    case["source"].write_bytes(replacement)
    os.utime(case["source"], ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert case["source"].stat().st_mtime_ns == original_stat.st_mtime_ns
    assert_local_delete_rejected(case["delete"](token), case, replacement)
    assert (case["root"] / "old.mp4").read_bytes() == b"original media"


def test_local_delete_rejects_reused_source_id(local_delete_case):
    case = local_delete_case
    token = case["preview"]()
    with case["ctx"].db.catalog_db() as db:
        item = db.execute("INSERT INTO catalog_items(canonical_key,number,created_at,updated_at) "
                          "VALUES('DELETE-002','DELETE-002','t','t')").lastrowid
        db.execute("UPDATE catalog_sources SET item_id=? WHERE id=?", (item, case["source_id"]))
    assert_local_delete_rejected(case["delete"](token), case)


@pytest.mark.parametrize("change", ["expired", "read_only", "recycle_setting", "writable_roots", "modified"])
def test_local_delete_rejects_changes_after_preview(local_delete_case, change, tmp_path):
    case = local_delete_case
    token = case["preview"]()
    expected = b"original media"
    if change == "expired":
        with case["ctx"].db.user_db() as db:
            db.execute("UPDATE legacy_ext_records SET migrated_at='2000-01-01T00:00:00+00:00' "
                       "WHERE ext_name='local_delete' AND table_name='preview_token' AND record_key=?", (token,))
    elif change == "read_only":
        with case["ctx"].db.catalog_db() as db:
            db.execute("UPDATE libraries SET read_only=1 WHERE library_key='local-delete-test'")
    elif change in ("recycle_setting", "writable_roots"):
        other = tmp_path / "other"
        other.mkdir()
        config = {"writable_roots": str(other if change == "writable_roots" else case["root"]),
                  "use_recycle_bin": change != "recycle_setting"}
        response = case["client"].put(case["base"], headers=case["admin"], json={"config": config})
        assert response.status_code == 200, response.text
    else:
        expected = b"modified media"
        case["source"].write_bytes(expected)
    assert_local_delete_rejected(case["delete"](token), case, expected)


def test_local_delete_single_use_recycles_and_reconciles(local_delete_case):
    case = local_delete_case
    token = case["preview"]()
    response = case["delete"](token)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    recycled = Path(result["recycled_to"])
    assert result["applied"] is True and not case["source"].exists()
    assert recycled.parent == case["root"] / ".avera_recycle"
    assert recycled.read_bytes() == b"original media"
    with case["ctx"].db.catalog_db() as db:
        assert db.execute("SELECT is_online FROM catalog_sources WHERE id=?", (case["source_id"],)).fetchone()[0] == 0
    with case["ctx"].db.user_db() as db:
        row = db.execute("SELECT payload_json FROM legacy_ext_records WHERE ext_name='local_delete' "
                         "AND table_name='delete_audit' AND record_key=?", (f"src:{case['source_id']}",)).fetchone()
    audit = json.loads(row[0])
    assert audit["canonical_key"] == "DELETE-001" and audit["src"] == str(case["source"])
    assert audit["recycled_to"] == str(recycled)
    # A later file at the old path must not be removed by replaying the token.
    case["source"].write_bytes(b"later media")
    replay = case["delete"](token)
    assert replay.status_code >= 400 or not replay.json().get("ok"), replay.text
    assert "预览" in replay.text and case["source"].read_bytes() == b"later media"
    assert list((case["root"] / ".avera_recycle").iterdir()) == [recycled]


def test_local_delete_single_token_concurrent_requests(local_delete_case):
    case = local_delete_case
    token = case["preview"]()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: case["delete"](token), range(2)))
    successes = [r for r in results if r.status_code == 200 and r.json().get("ok")]
    assert len(successes) == 1
    assert len(list((case["root"] / ".avera_recycle").iterdir())) == 1
