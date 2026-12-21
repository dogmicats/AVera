"""A tray must resume only its own signed release. Never replace an older data directory."""
from contextlib import nullcontext
import json
import shutil
from types import SimpleNamespace

import pytest

from deploy.upgrade.runtime import ManagedRuntime
from deploy.windows import managed
from server.upgrade_enrollment import companion
from test_upgrade_enrollment import portable as portable, signed
from tools.build_portable import signed_application


@pytest.fixture
def folder(portable, monkeypatch):
    monkeypatch.setattr(managed, "check_port", lambda host, port: None)
    _, example = portable
    _, key, repo, target = signed(example)
    root = example.parent / "signed application"
    root.mkdir()
    signed_application(root / "app", repo, target, key, "UTC", None)
    (root / "runtime").mkdir()
    (root / "runtime/python.exe").write_bytes(b"test only")

    def offline(runtime, version, *, rehearsal):
        assert rehearsal and version == target and runtime.conf["offline"]
        assert not (root / "data").exists()
        shutil.copytree(example, runtime.root / "rehearsal", dirs_exist_ok=True)
    monkeypatch.setattr(ManagedRuntime, "_launch", offline)
    return root


@pytest.mark.parametrize("restore", [True, False])
def test_legacy_is_never_enrolled_on_open(tmp_path, restore):
    root = tmp_path.resolve()
    data = root / "data"
    if not restore:
        data.mkdir()
        (data / "previous.txt").write_text("original")
    assert managed.select(root, "127.0.0.1", restore) is None
    assert not companion(data).exists()
    if restore:
        assert not data.exists()
    else:
        assert (data / "previous.txt").read_text() == "original"


def test_paired_target_does_not_follow_side_by_side_settings(folder):
    data = folder / "data"
    a = managed.select(folder, "127.0.0.4", False)
    assert a.runtime.live == data and a.runtime.conf["host"] == "127.0.0.4"
    assert a.runtime.conf["enrolled"]["config"]["host"] == "127.0.0.1"
    assert not a.runtime.conf["enrolled"]["config"]["discovery_enabled"]
    target = a.runtime.current()
    info = json.loads(a.runtime.releases[target].manifest)
    status = dict(target=target, schema=info["schema"], version=info["version"], address="127.0.0.4")
    a.runtime._check_health(status, target)
    b = managed.select(folder, "127.0.0.1", False)
    assert a.pair.instance == b.pair.instance
    with pytest.raises(ValueError, match="different portable"):
        b.runtime._check_health(status, target)
    with pytest.raises(FileExistsError):
        managed.select(folder, "127.0.0.4", True)
    assert (data / "assets/favorite.txt").read_text() == "latest"


@pytest.mark.parametrize("phase", ["before_move", "after_move", "changed", "collision"])
def test_initial_handoff_interruption(folder, phase):
    data = folder / "data"
    install = companion(data)
    seed = managed._seed(folder)
    managed._prepare(folder, seed)
    staged = install / "initial-data"
    assert staged.exists() and not data.exists()
    if phase in ("after_move", "changed"):
        staged.rename(data)
    if phase == "changed":
        (data / "assets/favorite.txt").write_text("newer")
    if phase == "collision":
        data.mkdir()
        (data / "user").write_text("not ours")
    if phase in ("changed", "collision"):
        with pytest.raises(ValueError):
            managed.select(folder, "127.0.0.1", False)
        assert (install / "portable-pending").exists()
        if phase == "collision":
            assert (data / "user").read_text() == "not ours" and staged.is_dir()
        else:
            assert (data / "assets/favorite.txt").read_text() == "newer"
        return
    app = managed.select(folder, "127.0.0.1", False)
    assert app.runtime.live == data and not staged.exists() and not (install / "portable-pending").exists()


@pytest.mark.parametrize("change", ["missing", "modified", "renamed", "host", "lease", "deleted_data"])
def test_refuse_mismatched_installation_without_fallback(folder, change):
    data = folder / "data"
    install = companion(data)
    if change == "lease":
        install.with_suffix(".avera-lease").write_bytes(b"0")
        with pytest.raises(ValueError):
            managed.select(folder, "127.0.0.1", False)
        assert not data.exists()
        return
    app = managed.select(folder, "127.0.0.1", False)
    host = "127.0.0.1"
    if change == "missing":
        install.rename(folder / "previous")
    elif change == "modified":
        (install / "release.pub").write_bytes(bytes(32))
    elif change == "host":
        host = "0.0.0.0"
    elif change == "renamed":
        moved = folder.with_name("moved")
        folder.rename(moved)
        folder = moved
    elif change == "deleted_data":
        data.rename(folder / "original")
        with pytest.raises((ValueError, OSError)):
            app.runtime._check_boot(app.runtime.current())
        assert not data.exists()
        return
    with pytest.raises(ValueError):
        managed.select(folder, host, False)
    assert (folder / "data/assets/favorite.txt").read_text() == "latest"


def test_quit_waits_for_writers_and_is_withdrawable(monkeypatch):
    events = []
    busy = iter([True, False])
    rt = SimpleNamespace(
        _control=lambda op: dict(live=True, blocked=False),
        _check_health=lambda *a: None, current=lambda: "ok",
        _stop_idle=lambda: not next(busy), running="ok", child=None,
    )
    app = SimpleNamespace(serving=lambda: nullcontext(), runtime=rt, engine=SimpleNamespace(status=lambda: None),
                          tick=lambda: events.append("checked"))
    commands = iter(["stop", "stay", "stop"])
    monkeypatch.setattr(managed.time, "sleep", lambda seconds: None)
    assert managed.supervise(app, lambda: next(commands), events.append, interval=0) == 0
    assert events[1:] == ["AVERA_EXIT_WAIT", "checked", "AVERA_LOCAL"]
