"""Pairing is a one-time decision, not a web shell or a new empty installation."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from deploy.upgrade.adopt import Ineligible, adopt
from deploy.upgrade.installer import Installation, _port, architecture
from deploy.upgrade.locations import live_data, enrolled_environment
from deploy.upgrade.packages import digest
from deploy.upgrade.runtime import ManagedRuntime, _schema
from server import upgrade_enrollment as enroll
from server.app import create_app
from server.config import AveraSettings, VERSION
from test_subscription_inventory import _login

URL = "/api/v1/update/enrollment"
STATUS = "/api/v1/update/server"


@pytest.fixture()
def portable(tmp_path, monkeypatch, request):
    for name in ("AVERA_UPGRADE_CONNECTION", "AVERA_SIGNING_SECRET", "AVERA_CORS_ORIGINS", "AVERA_TRUSTED_PROXIES"):
        monkeypatch.delenv(name, raising=False)
    tray = getattr(request, "param", None) == "tray"
    base = tmp_path.resolve() / ("data" if tray else "existing data")
    for k in ("db", "assets", "plugins"):
        (base / k).mkdir(parents=True, mode=0o700)
    secret = secrets.token_hex(32)
    (base / "db/.signing_key").write_text(secret)
    settings = AveraSettings(db_dir=base/"db", assets_dir=base/"assets", plugins_dir=base/"plugins",
                             port=8780 if tray else _port(), host="127.0.0.1", signing_secret=secret, server_name="Test",
                             discovery_enabled=False, discovery_mdns_enabled=False)
    # A miniature installed *program*, independent of any developer build output.
    program = base.parent / "program"
    root = Path(__file__).resolve().parents[1]
    for name in ("server/app.py", "server/config.py", "server/upgrade_enrollment.py",
                 "server/api/v1/server_update.py", "server/upgrade_wire.py"):
        (program / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, program / name)
    (program / "apps/web/dist/assets").mkdir(parents=True)
    for name, content in (("VERSION", VERSION), ("apps/web/dist/index.html", "<main></main>"),
                          ("apps/web/dist/assets/avera-app.js", "void 0"),
                          ("apps/web/dist/assets/avera-app.css", "body{}")):
        (program / name).write_bytes(content.encode())
    monkeypatch.setattr(enroll, "_PROGRAM", program)
    app = create_app(settings)
    client = TestClient(app)
    credentials = dict(username="admin", password=secrets.token_urlsafe(20))
    assert client.post("/api/v1/auth/setup", json=credentials).is_success
    client.headers.update(_login(client, credentials))
    (base/"assets"/"favorite.txt").write_text("latest")
    try:
        yield client, base
    finally:
        client.close()
        enroll._release()


def signed(base):
    key = Ed25519PrivateKey.generate()
    origin = base.parent / "store"
    origin.mkdir()
    root = Path(__file__).resolve().parents[1]
    path = origin / "app.zip"
    with zipfile.ZipFile(path, "x") as bundle:
        for name in ("server/app.py", "server/config.py", "server/upgrade_enrollment.py",
                     "server/api/v1/server_update.py", "server/upgrade_wire.py"):
            bundle.write(root/name, name)
        bundle.writestr("VERSION", VERSION)
        bundle.writestr("apps/web/dist/index.html", b"<main></main>")
        bundle.writestr("apps/web/dist/assets/avera-app.js", b"void 0")
        bundle.writestr("apps/web/dist/assets/avera-app.css", b"body{}")
    target = digest(path)
    path.rename(origin / (target + ".zip"))
    doc = dict(product="AVera", arch=architecture(), target=target, version=VERSION, expires=2145000000,
               notes="", format="avera-app-v1", schema=_schema(base))
    doc["from"] = []
    manifest = json.dumps(doc).encode()
    (origin/(target+".json")).write_bytes(manifest)
    (origin/(target+".sig")).write_bytes(key.sign(manifest))
    return base, key.public_key().public_bytes_raw(), origin, target


def test_status_no_mutation_and_revoke(portable):
    client,data=portable
    before=set(data.iterdir())
    assert client.get(STATUS).json()["enrollment"]["state"]=="ready"
    assert set(data.iterdir())==before and not enroll._state(data).exists()
    reply=client.post(URL,json={"action":"prepare","cmd":"do-not-run"})
    assert reply.status_code==422 and "do-not-run" not in reply.text
    ready=client.post(URL,json={"action":"prepare"})
    assert ready.is_success and not ready.json()["paired"]
    expiry=ready.json()["enrollment"]["expires"]
    assert str(data) not in ready.text and "session" not in ready.text
    assert client.post(URL,json={"action":"prepare"}).json()["enrollment"]["expires"]==expiry
    assert client.post(URL,json={"action":"cancel"}).json()["enrollment"]["state"]=="ready"
    assert not enroll._state(data).exists()
    client.headers.clear()
    client.cookies.clear()
    assert client.post(URL,json={"action":"prepare"}).status_code==401
    assert not enroll._state(data).exists()


def test_live_process_prevents_takeover_even_after_browser_closed(portable,monkeypatch):
    client, data = portable
    assert client.post(URL,json={"action":"prepare"}).is_success
    args=signed(data)
    client.close()
    with pytest.raises((Ineligible,OSError)):
        adopt(*args,apply=True)
    assert not enroll.companion(data).exists()
    enroll._release()
    assert adopt(*args)["installed"] is False
    boot=[]
    def launch(rt, target, *, rehearsal):
        boot.append(target)
        assert rehearsal and rt.live!=data
    monkeypatch.setattr(ManagedRuntime,"_launch",launch)
    assert adopt(*args,apply=True)["installed"]
    assert boot==[args[-1]]
    root=enroll.companion(data)
    inst=Installation(root)
    assert inst.runtime.live==data and (data/"assets/favorite.txt").read_text()=="latest"
    assert (root/"enrollment/original/assets/favorite.txt").read_text()=="latest"
    assert not (root/"first-boot.json").exists()
    assert not (root/"live").exists()
    assert enrolled_environment(inst.conf)["AVERA_DISCOVERY_ENABLED"]=="False"
    with pytest.raises(RuntimeError):
        enroll.check_legacy_start(data)
    with pytest.raises(Ineligible):
        adopt(*args,apply=True)
    with pytest.raises(ValueError):
        live_data(root.parent/".another.avera-service",inst.conf)


def approve(portable):
    client, data = portable
    before = client.post(URL, json={"action": "prepare"})
    assert before.status_code == 200 and before.headers["cache-control"] == "private, no-store"
    assert 0 < before.json()["enrollment"]["remaining_seconds"] <= 1800
    client.close()
    enroll._release()
    return signed(data)


@pytest.mark.parametrize("problem", ["revoke", "role", "time", "signature", "changed", "plugin", "busy"])
def test_unauthorized_or_unready_cannot_join(portable, monkeypatch, problem):
    client, data = portable
    args = approve(portable)
    root = enroll.companion(data)
    if problem in {"revoke", "role"}:
        with closing(sqlite3.connect(data / "db/user.db")) as c, c:
            if problem == "revoke":
                c.execute("UPDATE device_sessions SET revoked_at=datetime('now')")
            else:
                c.execute("UPDATE users SET is_disabled=1")
    elif problem == "time":
        current = enroll.time.time()
        monkeypatch.setattr(enroll.time, "time", lambda: current + 1801)
    elif problem == "signature":
        (data / "db/.signing_key").write_text(secrets.token_hex(32))
    elif problem == "changed":
        record = json.loads(enroll._state(data).read_bytes())
        record["claim"]["config"]["port"] += 1
        enroll._state(data).write_text(json.dumps(record))
    elif problem == "plugin":
        (data / "plugins" / "unknown").mkdir()
    else:
        monkeypatch.setattr("deploy.upgrade.adopt.in_flight", lambda d: {"receipt": 1})
    with pytest.raises(Ineligible):
        adopt(*args, apply=True)
    assert not root.exists() and (data / "assets/favorite.txt").read_text() == "latest"


def test_changed_during_rehearsal_and_replaced_installed_web(portable, monkeypatch):
    _, data = portable
    args = approve(portable)
    root = enroll.companion(data)
    def launch(*args, **kwargs):
        (data / "assets/favorite.txt").write_bytes(b"after backup")
    monkeypatch.setattr(ManagedRuntime, "_launch", launch)
    with pytest.raises(Ineligible):
        adopt(*args, apply=True)
    assert not root.exists() and (data / "assets/favorite.txt").read_bytes() == b"after backup"
    assert not root.with_suffix(".avera-preparing").exists()
    key = (data / "db/.signing_key").read_bytes()
    approved = enroll.verify_grant(data, key)
    (enroll._PROGRAM / "apps/web/dist/assets/avera-app.js").write_bytes(b"void 1")
    approved["program"] = enroll.build_stamp(enroll._PROGRAM)
    enroll._record(enroll._state(data), approved, key)
    with pytest.raises(Ineligible, match="签名"):
        adopt(*args, apply=True)
    assert not root.exists()


def test_denies_unknown_location_and_interrupted_prepare(portable, monkeypatch):
    _, data = portable
    args = approve(portable)
    root = enroll.companion(data)
    unfinished = root.with_suffix(".avera-preparing")
    unfinished.mkdir()
    marker = unfinished / "keep"
    marker.write_bytes(b"interrupted")
    with pytest.raises(Ineligible, match="未完成"):
        adopt(*args, apply=True)
    assert not root.exists() and marker.read_bytes() == b"interrupted"
    root.mkdir()
    root.with_suffix(".avera-lease").unlink()
    monkeypatch.setenv("AVERA_UPGRADE_CONNECTION", str(root / "channel"))
    monkeypatch.setenv("AVERA_DATA_DIR", str(data))
    monkeypatch.delenv("AVERA_DB_DIR", raising=False)
    with pytest.raises(RuntimeError, match="安装器"):
        AveraSettings.from_env()
    with pytest.raises(RuntimeError, match="安装器"):
        enroll.check_legacy_start(data)


def test_broken_first_managed_boot_leaves_original(portable, monkeypatch):
    _, data = portable
    args = approve(portable)
    root = enroll.companion(data)
    monkeypatch.setattr(ManagedRuntime, "_launch", lambda *a, **k: None)
    adopt(*args, apply=True)
    rt = Installation(root).runtime
    fresh = data / "assets/favorite.txt"
    prior = root / "enrollment/original/assets/favorite.txt"
    fresh.write_bytes(b"new")
    with pytest.raises(ValueError, match="changed"):
        rt._verify_enrollment(args[-1])
    assert (root / "enrollment-pending").is_file()
    assert fresh.read_bytes() == b"new" and prior.read_bytes() == b"latest"
    fresh.write_bytes(b"latest")
    prior.write_bytes(b"unreadable")
    with pytest.raises(ValueError):
        rt._verify_enrollment(args[-1])
    assert (root / "enrollment-pending").is_file() and fresh.read_bytes() == b"latest"


def test_unpaired_custom_installation_is_not_touched(portable, monkeypatch):
    c, data = portable
    monkeypatch.setenv("AVERA_MOUNTED_ROOTS_FILE", "fixture")
    assert c.get(STATUS).json()["enrollment"]["state"] == "unsupported"
    assert c.post(URL, json={"action": "prepare"}).status_code == 409
    assert not enroll._state(data).exists() and not enroll.companion(data).exists()


def test_refuse_linked_or_relocated_data(portable):
    _, data = portable
    args = approve(portable)
    raw = data / "assets/favorite.txt"
    other = data.parent / "outside"
    os.link(raw, other)
    with pytest.raises(ValueError):
        adopt(*args, apply=True)
    assert not enroll.companion(data).exists() and other.read_text() == "latest"
    shifted = data.parent / "relocated"
    data.rename(shifted)
    enroll.companion(shifted).with_suffix(".avera-lease").write_bytes(b"0")
    with pytest.raises(Ineligible):
        adopt(shifted, *args[1:], apply=True)
    assert not enroll.companion(shifted).exists()


def test_rehearsal_cannot_change_prior_decisions(portable, monkeypatch):
    _, data = portable
    args = approve(portable)
    def changed(rt, target, *, rehearsal):
        assert rehearsal
        with closing(sqlite3.connect(rt.root / "rehearsal/db/user.db")) as db, db:
            db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'demo','2026-01-14')")
    monkeypatch.setattr(ManagedRuntime, "_launch", changed)
    with pytest.raises(Ineligible, match="核对失败"):
        adopt(*args, apply=True)
    assert not enroll.companion(data).exists()
    with closing(sqlite3.connect((data / "db/user.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert not db.execute("SELECT 1 FROM favorites").fetchone()


def test_enrollment_cannot_change_owner_source_snapshot(portable, monkeypatch):
    client, data = portable
    with closing(sqlite3.connect(data / "db/user.db")) as db, db:
        db.execute("INSERT INTO work_sync_sources(scope,user_id,plugin_id,job_id,origin,generation) "
                   "VALUES('snapshot',1,'sample','sync_job','demo',7)")
    args = approve(portable)

    def changed(rt, target, *, rehearsal):
        assert rehearsal
        with closing(sqlite3.connect(rt.root / "rehearsal/db/user.db")) as db, db:
            db.execute("UPDATE work_sync_sources SET generation=8")

    monkeypatch.setattr(ManagedRuntime, "_launch", changed)
    with pytest.raises(Ineligible, match="核对失败"):
        adopt(*args, apply=True)
    assert not enroll.companion(data).exists()
    with closing(sqlite3.connect((data / "db/user.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT generation FROM work_sync_sources").fetchone() == (7,)


def test_restart_unmanaged_requires_new_approval(portable):
    _, data = portable
    args = approve(portable)
    enroll.check_legacy_start(data)
    assert not enroll._state(data).exists()
    enroll._release()
    with pytest.raises(Ineligible, match="许可"):
        adopt(*args, apply=True)
    assert not enroll.companion(data).exists() and (data / "assets/favorite.txt").read_bytes() == b"latest"


def test_locked_and_replaced_lease_fail_closed(portable, monkeypatch):
    _, data = portable
    args = approve(portable)
    original = enroll.companion(data).with_suffix(".avera-lease")
    def changed(*args, **kwargs):
        # Windows denies deletion of an open locked file. Simulate removal of its
        # identity only after checking the launch, leaving the real lock in place.
        same = os.path.samestat
        info = original.stat()
        def match(a, b):
            if b.st_ino == info.st_ino and b.st_dev == info.st_dev:
                return False
            return same(a, b)
        monkeypatch.setattr(os.path, "samestat", match)
    monkeypatch.setattr(ManagedRuntime, "_launch", changed)
    with pytest.raises(Ineligible):
        adopt(*args, apply=True)
    assert (data / "assets/favorite.txt").read_text() == "latest" and not enroll.companion(data).exists()
