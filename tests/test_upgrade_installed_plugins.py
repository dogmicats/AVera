"""Check real package layout and registry rows, never a user's installation."""
from __future__ import annotations

import json
import shutil
from contextlib import closing
import sqlite3

import pytest

from deploy.upgrade.plugins import PluginUnverified, fingerprint_tree, verify_plugin_copy, verify_plugins
from deploy.upgrade.reconcile import capture_basis, verify_reconciliation, ReconciliationError
from deploy.upgrade.snapshot import capture_pair
from test_plugin_removal import _change, _find, _plugin
from test_subscription_inventory import api

PID = "quiet_tool"
POLICY = {"supports_handoff": True, "idle_mode": "stateless"}


def declare(folder, value=POLICY):
    file = folder / "manifest.json"
    manifest = json.loads(file.read_text("utf8"))
    manifest["upgrade_policy"] = value
    file.write_text(json.dumps(manifest), encoding="utf8")
    return manifest


@pytest.fixture
def package(api):
    client, ctx = api
    folder = _plugin(ctx, PID, dirname="different-package")
    declare(folder)
    ctx.plugins.reload_all()
    assert _find(client, PID)["status"] == "loaded"
    assert ctx.plugins.invoke_action(PID, "greet", {"user_id": 1})["ok"]
    return client, ctx, folder


def paired(folder):
    expected = PID, "1.0", fingerprint_tree(folder)
    return lambda pid, version, tree: (pid, version, tree) == expected


def test_current_application_manifest_and_alias_are_bound_to_one_owner(tmp_path, package):
    client, ctx, folder = package
    assert not (folder / "plugin.json").exists()
    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path)
    check = paired(folder)
    active = verify_plugins(tmp_path, plugin_attest=check)
    assert active.plugins[0].enabled and active.plugins[0].plugin_id == PID
    assert active == verify_plugins(tmp_path, plugin_attest=check)
    assert "different-package" not in json.dumps(active.public_summary())
    assert str(folder) not in str(active.public_summary())
    assert PID not in str(active.public_summary())
    ctx.plugins.update_plugin(PID, config={"color": "rose"})
    changed = verify_plugins(tmp_path, plugin_attest=check)
    assert changed.commitment != active.commitment
    assert "rose" not in str(changed)
    row = _find(client, PID)
    assert _change(client, PID, row["removal_revision"]).is_success
    removed = verify_plugins(tmp_path, plugin_attest=check)
    assert not removed.plugins[0].enabled
    ctx.plugins.reload_all()
    assert PID not in ctx.plugins._loaded_modules
    assert removed == verify_plugins(tmp_path, plugin_attest=check)
    assert _change(client, PID, ctx.plugins.removed_plugins()[0]["revision"], restore=True).is_success
    restored = verify_plugins(tmp_path, plugin_attest=check)
    assert not restored.plugins[0].enabled and restored.commitment != removed.commitment


def test_a_missing_installed_package_is_not_a_clean_install(tmp_path, package):
    client, ctx, folder = package
    check = paired(folder)
    folder.rename(tmp_path / "not-in-plugins")
    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path, plugin_attest=check)
    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path)


@pytest.mark.parametrize("case", [
    "two-policies", "unmarked", "shadow", "fake-entry", "changed-source", "second-id",
    "stale-path", "stale-manifest", "stale-state", "disabled-active", "busy", "detached",
])
def test_inconsistent_install_cannot_attest_itself(tmp_path, package, case):
    _, ctx, folder = package
    original = paired(folder)
    if case == "two-policies":
        other = declare(folder)
        other["upgrade_policy"] = dict(POLICY, idle_mode="receipt_attested")
        (folder / "plugin.json").write_text(json.dumps(other))
    elif case == "unmarked":
        declare(folder, {})
    elif case == "shadow":
        shutil.copytree(folder, tmp_path / "plugins/second")
    elif case == "fake-entry":
        f = folder / "manifest.json"
        f.write_text(json.dumps(dict(declare(folder), entry="../plugin.py")))
    elif case == "changed-source":
        (folder / "plugin.py").write_text("raise RuntimeError('must not run')", encoding="utf8")
    elif case == "second-id":
        f = folder / "manifest.json"
        f.write_text(json.dumps(dict(declare(folder), id="other_tool")))
    elif case == "busy":
        with ctx.db.user_db() as c:
            c.execute("INSERT INTO work_sync_sources(scope,user_id,plugin_id,job_id,origin,last_job) "
                      "VALUES('j',1,?,'sync_job','demo','stale.1')", (PID,))
    else:
        change = {"stale-path": "source_path='elsewhere'", "stale-state": "status='error'",
                  "stale-manifest": "manifest_json='{}'", "disabled-active": "enabled=0",
                  "detached": "source_type='builtin_example'"}[case]
        with ctx.db.user_db() as c:
            c.execute("UPDATE plugin_registry SET " + change + " WHERE plugin_id=?", (PID,))
    check = original if case == "changed-source" else lambda *args: True
    with pytest.raises(PluginUnverified) as err:
        verify_plugins(tmp_path, plugin_attest=check)
    assert PID not in str(err.value) and str(folder) not in str(err.value)


def test_reverify_after_independent_check(tmp_path, package):
    _, _, folder = package
    original = paired(folder)

    def change_while_checking(*args):
        assert original(*args)
        (folder / "plugin.py").write_text("raise RuntimeError('must not run')", encoding="utf8")
        return True

    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path, plugin_attest=change_while_checking)


def test_rehearsal_preserves_source_identity_and_configuration(tmp_path, package):
    _, _, folder = package
    checker = paired(folder)
    before = verify_plugins(tmp_path, plugin_attest=checker)
    stage = tmp_path / "staged"
    stage.mkdir()
    capture_pair(tmp_path / "db", stage / "db")
    shutil.copytree(tmp_path / "plugins", stage / "plugins")
    with pytest.raises(PluginUnverified):
        verify_plugins(stage, plugin_attest=checker)
    after = verify_plugin_copy(tmp_path, stage, plugin_attest=checker, expected=before)
    assert after == before
    first = capture_basis(tmp_path, plugin_snapshot=before)
    verify_reconciliation(first, capture_basis(stage, plugin_snapshot=after))
    with closing(sqlite3.connect(stage / "db/user.db")) as db, db:
        db.execute("UPDATE plugin_registry SET config_json=? WHERE plugin_id=?",
                   (json.dumps({"color": "different"}), PID))
    other = verify_plugins(stage, plugin_attest=checker, registry_root=tmp_path)
    with pytest.raises(ReconciliationError):
        verify_reconciliation(first, capture_basis(stage, plugin_snapshot=other))
    with pytest.raises(PluginUnverified):
        verify_plugin_copy(tmp_path, stage, plugin_attest=checker, expected=before)


def test_replaced_copy_cannot_start_even_during_rehearsal(tmp_path, package, monkeypatch):
    from types import SimpleNamespace
    from deploy.upgrade import runtime
    from deploy.upgrade.supervisor import Deferred

    _, _, folder = package
    original = tmp_path / "live"
    original.mkdir()
    for part in ("db", "assets", "plugins"):
        (tmp_path / part).mkdir(exist_ok=True)
        (tmp_path / part).rename(original / part)
    folder = original / "plugins" / folder.name
    with closing(sqlite3.connect(original / "db/user.db")) as db, db:
        db.execute("UPDATE plugin_registry SET source_path=? WHERE plugin_id=?", (str(folder), PID))
    snap = paired(folder)
    first = runtime.verify_plugins(original, plugin_attest=snap)
    stage = tmp_path / "rehearsal"
    stage.mkdir()
    slots = tmp_path / "recovery"
    slots.mkdir()
    (tmp_path / "active.json").write_text("{}")
    real = runtime._copy_plugins
    copied = []
    invoked = []

    def change(source, target):
        real(source, target)
        copied.append(target)
        (target / folder.name / "plugin.py").write_text("raise RuntimeError('should never load')")

    monkeypatch.setattr(runtime, "_copy_plugins", change)
    app = SimpleNamespace(root=tmp_path, slots=slots, live=original, current=lambda: "old",
                          plugin_attest=snap, order_attest=None, _tree=lambda target: tmp_path,
                          _space=lambda target: None, storage=SimpleNamespace(
                              scratch=lambda: stage, clear_scratch=lambda: None),
                          _launch=lambda *a, **kwargs: invoked.append(True))
    with pytest.raises(Deferred) as error:
        runtime.ManagedRuntime.rehearse(app, "test", "new")
    assert error.value.reason["plugin"] == 1
    assert copied == [stage / "plugins"] and not invoked
    assert verify_plugins(original, plugin_attest=snap) == first


def test_host_sidecar_requires_the_same_identity_and_independent_approval(tmp_path, package):
    _, ctx, folder = package
    raw = json.loads((folder / "manifest.json").read_text())
    raw.pop("upgrade_policy")
    (folder / "manifest.json").write_text(json.dumps(raw))
    (folder / "plugin.json").write_text(json.dumps({
        "id": PID, "version": "1.0", "slot": "automations", "upgrade_policy": POLICY
    }))
    ctx.plugins.reload_all()
    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path)
    assert verify_plugins(tmp_path, plugin_attest=paired(folder)).plugins[0].plugin_id == PID
    (folder / "plugin.json").write_text(json.dumps({
        "id": "unrelated", "version": "1.0", "slot": "automations", "upgrade_policy": POLICY
    }))
    with pytest.raises(PluginUnverified):
        verify_plugins(tmp_path, plugin_attest=paired(folder))
