"""A managed volume is paired with one application manager and immutable media placement."""
from pathlib import Path
import json
import shutil
import time
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from deploy.upgrade import container as managed
from deploy.upgrade.packages import digest
from deploy.upgrade.supervisor import Deferred
from test_upgrade_supervisor import update as update
from tools.build_managed_container import prepare


def bundle(origin, arch, *, version="1.0-test"):
    key = Ed25519PrivateKey.generate()
    original = Path(__file__).resolve().parents[1]
    origin.mkdir()
    with zipfile.ZipFile(origin / "edition.zip", "x") as archive:
        for name in ("server/__init__.py", "server/upgrade_wire.py", "server/upgrade_enrollment.py"):
            archive.write(original / name, name)
        archive.writestr("server/app.py", "# fixture")
        archive.writestr("VERSION", version)
        for name in ("index.html", "assets/avera-app.css", "assets/avera-app.js"):
            archive.writestr("apps/web/dist/" + name, "test")
    target = digest(origin / "edition.zip")
    (origin / "edition.zip").rename(origin / (target + ".zip"))
    doc = dict(product="AVera", target=target, arch=arch, version=version, format="avera-app-v1",
               schema=dict(user=1, catalog=1), notes="", expires=int(time.time()) + 1200)
    doc["from"] = []
    raw = json.dumps(doc).encode()
    (origin / (target + ".json")).write_bytes(raw)
    (origin / (target + ".sig")).write_bytes(key.sign(raw))
    return target, key.public_key().public_bytes_raw()


@pytest.fixture
def container(tmp_path, monkeypatch):
    arch = "linux-x86_64-py312"
    root = tmp_path.resolve()
    src = root / "source"
    target, key = bundle(src, arch)
    (src / "unrelated.db").write_bytes(b"never pack")
    (src / "not-for-release.txt").write_text("external")
    context = root / "context"
    prepare(context, src, key, target, arch, None)
    assert {f.name for f in (context / "boot/initial").iterdir()} == {
        target + ext for ext in (".zip", ".sig", ".json")
    }
    volume = root / "state"
    volume.mkdir()
    shutil.copyfile(context / "fresh.json", volume / "fresh.json")
    monkeypatch.setattr("deploy.upgrade.installer.architecture", lambda: arch)
    return volume, context / "boot", "1" * 64


def test_bootstrap_leaves_ordinary_legacy_installation_alone(container):
    volume, boot, media = container
    (volume / "user-library").mkdir()
    with pytest.raises(ValueError):
        managed.open_installation(volume, boot, media)
    assert not (volume / "instance").exists() and (volume / "fresh.json").exists()
    (volume / "user-library").rmdir()
    (volume / "fresh.json").unlink()
    with pytest.raises(ValueError):
        managed.open_installation(volume, boot, media)
    assert not list(volume.iterdir())


def test_startup_recovers_recorded_move_only(container):
    volume, boot, media = container
    marker = (volume / "fresh.json").read_bytes()
    a = managed.open_installation(volume, boot, media)
    identity = a.pair.instance
    assert a.conf["name"] == managed.NAME and a.runtime.conf["port"] == 8780
    assert "只更新 AVera 应用" in a.controls.status()["message"]
    (volume / "fresh.json").write_bytes(marker)
    b = managed.open_installation(volume, boot, media)
    assert b.pair.instance == identity
    assert not (volume / "fresh.json").exists()
    assert a.runtime.live == volume / "instance/live"
    assert b.runtime.current() == a.runtime.current()


@pytest.mark.parametrize("tamper", ["media", "binding", "key", "volume", "config", "pair", "old_data"])
def test_cannot_use_another_mount_or_reinitialize_a_known_instance(container, tamper):
    volume, boot, media = container
    app = managed.open_installation(volume, boot, media)
    witness = app.runtime.live / "db/old-data"
    witness.write_text("original")
    if tamper == "media":
        media = "2" * 64
    if tamper == "binding":
        (volume / "paired.json").unlink()
    if tamper == "key":
        (app.root / "release.pub").write_bytes(bytes(32))
    if tamper == "volume":
        app.root.rename(volume.parent / "detached")
        witness = volume.parent / "detached/live/db/old-data"
    if tamper == "config":
        cfg = dict(app.conf, host="127.0.0.1")
        (app.root / "installation.json").write_text(json.dumps(cfg))
    if tamper == "pair":
        (app.root / "internal/pair.json").write_text("{}")
    if tamper == "old_data":
        shutil.copyfile(boot.parent / "fresh.json", volume / "fresh.json")
    with pytest.raises((OSError, ValueError)):
        managed.open_installation(volume, boot, media)
    assert witness.read_text() == "original"


def test_recheck_before_fence_holds_without_stopping(container, monkeypatch):
    volume, boot, media = container
    app = managed.open_installation(volume, boot, media)
    monkeypatch.setattr(managed, "STATE", volume)
    monkeypatch.setattr(managed, "BOOT", boot)
    monkeypatch.setattr(managed, "environment", lambda: media)
    app.runtime._deployment()
    monkeypatch.setattr(managed, "environment", lambda: "2" * 64)
    monkeypatch.setattr(app.runtime, "_stop_idle", lambda: pytest.fail("stopped old app"))
    with pytest.raises(Deferred, match="deployment"):
        app.runtime.fence("test")


def test_validate_linux_mount_roles():
    valid = ("1 0 1:2 / / ro - overlay overlay ro\n"
             "2 1 1:3 /state /var/lib/avera rw - ext4 disk rw\n"
             "3 1 1:3 /files /media ro,nosuid - ext4 disk rw\n")
    assert "/media" in managed._mounts(valid)
    for other in ("", "truncated", valid.splitlines()[0], valid.replace("media ro", "media rw"),
                  valid.replace("media ro", "media ro,rw"), valid.replace("avera rw", "avera ro"),
                  valid.replace("/media ", "/media/sub "), valid.replace("/ / ro", "/ / rw"),
                  valid + "4 1 1:4 / /media ro - ext4 other ro\n"):
        with pytest.raises(ValueError):
            managed._mounts(other)


def test_replaced_media_just_before_switch_keeps_old_instance_and_cancel(update, monkeypatch):
    reopen, runtime, target = update
    manager = reopen()
    job = manager.request("local", 1, target)

    def refuse_before_closing(uid):
        assert uid == job["id"]
        raise Deferred("deployment", seconds=120)

    monkeypatch.setattr(runtime, "fence", refuse_before_closing)
    manager.tick()
    state = reopen().status()
    assert state["state"] == "waiting" and json.loads(state["reason"])["deployment"] == 1
    assert runtime.events == ["rehearse"] and runtime.current() == job["previous"]
    manager.cancel("local", 1, state["id"], revision=state["revision"])
    assert reopen().status()["state"] == "cancelled"


@pytest.mark.parametrize("change", ["arch", "signature", "code", "feed"])
def test_immutable_image_input_refuses_foreign_release(tmp_path, change):
    root = tmp_path.resolve()
    src = root / "repo"
    arch = "linux-x86_64-py312"
    target, key = bundle(src, arch)
    feed = "https://updates.example.invalid/stable/"
    if change == "arch":
        arch = "linux-aarch64-py312"
    if change == "signature":
        (src / (target + ".sig")).write_bytes(bytes(64))
    if change == "code":
        (src / (target + ".zip")).write_bytes(b"not this image")
    if change == "feed":
        feed = "file:///tmp/archive/"
    from cryptography.exceptions import InvalidSignature
    with pytest.raises((ValueError, InvalidSignature)):
        prepare(root / "dist", src, key, target, arch, feed)
    assert not (root / "dist").exists()
