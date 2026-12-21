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


@pytest.mark.parametrize("case", ["missing", "present", "custom", "permission"])
def test_legacy_layout_prepares_only_the_local_empty_slot(tmp_path, monkeypatch, case, capsys):
    from pathlib import Path
    from deploy.windows.launcher import _legacy_layout

    data = tmp_path.resolve() / "data"
    (data / "db").mkdir(parents=True)
    (data / "assets").mkdir()
    plugins = data / "plugins"
    if case == "present":
        plugins.mkdir()
        (plugins / "record.txt").write_text("do not change")
    elif case == "custom":
        (data / "unrelated").mkdir()
    elif case == "permission":
        def denied(*_args, **_kwargs):
            raise PermissionError
        monkeypatch.setattr(Path, "mkdir", denied)
    _legacy_layout(data)
    assert not companion(data).exists()
    if case == "missing":
        assert plugins.is_dir() and not list(plugins.iterdir())
    elif case == "present":
        assert (plugins / "record.txt").read_text() == "do not change"
    else:
        assert not plugins.exists()
    if case == "permission":
        assert "保留原启动方式" in capsys.readouterr().err


@pytest.fixture
def existing_tray(portable, monkeypatch):
    from deploy.upgrade import adopt as installer
    from deploy.upgrade.installer import _port
    from test_upgrade_enrollment import approve

    data, key, repo, target = approve(portable)
    root = data.parent
    assert data == root / "data"
    signed_application(root / "app", repo, target, key, "UTC", "https://updates.example.invalid/feed/")
    (root / "runtime").mkdir()
    (root / "runtime/python.exe").write_bytes(b"fixture")
    # Exercise the real work and receipt checks without reserving a user's normal port in CI.
    original = installer._idle
    launches = []

    def check_idle(path, cfg, **kwargs):
        assert (cfg["host"], cfg["port"]) == ("127.0.0.1", 8780)
        return original(path, dict(cfg, port=_port()), **kwargs)

    def check_copy(rt, edition, *, rehearsal):
        assert rehearsal and rt.live != data and edition == target
        assert (rt.root / "rehearsal/assets/favorite.txt").read_text() == "latest"
        launches.append(edition)

    monkeypatch.setattr(installer, "_idle", check_idle)
    monkeypatch.setattr(ManagedRuntime, "_launch", check_copy)
    return root, target, launches


@pytest.mark.parametrize("portable", ["tray"], indirect=True)
def test_explicit_tray_enrollment_and_reopen(existing_tray):
    root, target, launches = existing_tray
    data, address = root / "data", "127.0.0.1"
    assert managed.select(root, address, False) is None
    assert managed.select(root, address, False, confirm=lambda: False) is None
    assert not companion(data).exists() and not launches
    app = managed.select(root, address, False, confirm=lambda: True)
    assert launches == [target] and app.conf["portable"] == target and app.conf["offline"] is False
    assert app.runtime.live == data and app.runtime.current() == target
    assert (app.root / "enrollment/original/assets/favorite.txt").read_text() == "latest"
    app.runtime._verify_enrollment(target)
    (data / "assets/favorite.txt").write_text("after enrollment")
    reopened = managed.select(root, address, False, confirm=lambda: pytest.fail("repeat approval"))
    reopened.runtime._verify_enrollment(target)
    assert reopened.pair.instance == app.pair.instance and launches == [target]
    assert (data / "assets/favorite.txt").read_text() == "after enrollment"
    (root / ".avera-instance").unlink()
    with pytest.raises((ValueError, OSError)):
        managed.select(root, address, False)
    assert not (root / ".avera-instance").exists()


@pytest.mark.parametrize("portable", ["tray"], indirect=True)
@pytest.mark.parametrize("change", ["revoke", "replace", "busy", "account", "unsigned", "occupied"])
def test_tray_rechecks_approval_after_prompt(existing_tray, monkeypatch, change):
    import secrets
    import sqlite3
    from contextlib import closing
    from deploy.upgrade.adopt import Ineligible
    from server import upgrade_enrollment as enrollment

    root, target, launches = existing_tray
    data = root / "data"
    prompts = []

    def decide():
        prompts.append(True)
        if change == "revoke":
            enrollment._state(data).unlink()
        elif change == "replace":
            key = (data / "db/.signing_key").read_bytes()
            grant = enrollment.verify_grant(data, key)
            enrollment._record(enrollment._state(data), dict(grant, request=secrets.token_hex(16)), key)
        elif change == "busy":
            monkeypatch.setattr("deploy.upgrade.adopt.in_flight", lambda _: {"transfer": 1})
        elif change == "account":
            with closing(sqlite3.connect(data / "db/user.db")) as db, db:
                db.execute("UPDATE device_sessions SET revoked_at=datetime('now')")
        elif change == "unsigned":
            (root / "app/initial" / (target + ".sig")).write_bytes(b"invalid")
        else:
            (root / ".avera-instance").write_text("occupied")
        return True

    with pytest.raises((Ineligible, OSError, ValueError)):
        managed.select(root, "127.0.0.1", False, confirm=decide)
    assert prompts == [True] and not companion(data).exists() and not launches
    assert (data / "assets/favorite.txt").read_text() == "latest"
    if change == "occupied":
        assert (root / ".avera-instance").read_text() == "occupied"


@pytest.mark.parametrize("portable", ["tray"], indirect=True)
@pytest.mark.parametrize("change", ["none", "cancelled", "expired", "port", "address", "parallel", "restore"])
def test_tray_only_offers_a_current_local_grant(existing_tray, change, monkeypatch):
    from server import upgrade_enrollment as enrollment

    root, _, launches = existing_tray
    data = root / "data"
    if change == "cancelled":
        enrollment._state(data).unlink()
    elif change == "expired":
        now = enrollment.time.time()
        monkeypatch.setattr(enrollment.time, "time", lambda: now + 1801)
    elif change in ("port", "address"):
        key = (data / "db/.signing_key").read_bytes()
        grant = enrollment.verify_grant(data, key)
        grant["config"].update({"port": 18785} if change == "port" else {"host": "0.0.0.0"})
        enrollment._record(enrollment._state(data), grant, key)
    address = "127.0.0.4" if change == "parallel" else "127.0.0.1"
    confirm = None if change == "none" else lambda: pytest.fail("unavailable consent")
    assert managed.select(root, address, change == "restore", confirm=confirm) is None
    assert not launches and not companion(data).exists()


@pytest.mark.parametrize("portable", ["tray"], indirect=True)
@pytest.mark.parametrize("problem", ["none", "new_write", "damaged", "collision", "missing_proof"])
def test_tray_recovers_only_interrupted_enrollment(existing_tray, monkeypatch, problem):
    root, target, launches = existing_tray
    data, token = root / "data", root / ".avera-instance"
    install = companion(data)
    write = managed._write

    def interrupt(path, value):
        if path == token:
            raise OSError("installation closed")
        return write(path, value)

    with monkeypatch.context() as isolated:
        isolated.setattr(managed, "_write", interrupt)
        with pytest.raises(OSError, match="installation closed"):
            managed.select(root, "127.0.0.1", False, confirm=lambda: True)
    assert not token.exists() and (install / "enrollment-pending").is_file()
    if problem == "none":
        app = managed.select(root, "127.0.0.1", False)
        assert app.runtime.live == data and launches == [target]
        app.runtime._verify_enrollment(target)
        assert not (install / "enrollment-pending").exists()
        return
    if problem == "new_write":
        (data / "assets/favorite.txt").write_text("newer")
    elif problem == "damaged":
        (install / "enrollment/original/assets/favorite.txt").write_text("damaged")
    elif problem == "collision":
        token.write_text("unrelated")
    else:
        (install / "enrollment-pending").unlink()
    with pytest.raises((ValueError, OSError)):
        managed.select(root, "127.0.0.1", False)
    if problem == "collision":
        assert token.read_text() == "unrelated"
    else:
        assert not token.exists()
    assert (data / "assets/favorite.txt").read_text() == ("newer" if problem == "new_write" else "latest")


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
