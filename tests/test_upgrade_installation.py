"""Signed releases, real SQLite recovery and process admission. No network or media dependencies."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.upgrade.installer import Installation, architecture, initialize
from deploy.upgrade.locks import exclusive, writer_active
from deploy.upgrade.packages import atomic, inspect_bundle, read_release
from deploy.upgrade.recovery import clone_live, fingerprint, seal, verify
from deploy.upgrade.snapshot import DATABASES


def package(repo, key, version, *, source=(), expires=None, extra=None, arch=None):
    content = {"server/app.py": b"# controlled fixture", "server/upgrade_wire.py": b"# synthetic",
               "apps/web/dist/assets/avera-app.js": b"void 0", "apps/web/dist/assets/avera-app.css": b"body{}",
               "apps/web/dist/index.html": b"<main></main>", "VERSION": version.encode()}
    path = repo / "draft.zip"
    with zipfile.ZipFile(path, "x") as archive:
        for filename, data in {**content, **(extra or {})}.items():
            archive.writestr(filename, data)
    # On Windows ZipFile normalizes backslashes while constructing a member.
    # Use the actual serialized bytes to exercise a foreign archive instead.
    for name in extra or ():
        if "\\" in name:
            path.write_bytes(path.read_bytes().replace(name.replace("\\", "/").encode(), name.encode()))
            assert name.encode() in path.read_bytes()
    target = hashlib.sha256(path.read_bytes()).hexdigest()
    path.rename(repo / (target + ".zip"))
    document = json.dumps({"product": "AVera", "arch": arch or architecture(), "target": target,
                           "expires": expires or int(time.time()) + 3600, "version": version, "notes": "",
                           "format": "avera-app-v1", "from": list(source), "schema": {"catalog": 2, "user": 2}}).encode()
    atomic(repo / (target + ".json"), document)
    atomic(repo / (target + ".sig"), key.sign(document))
    return target


def fill(root):
    for name in DATABASES:
        with closing(sqlite3.connect(root / "db" / name)) as db:
            db.execute("CREATE TABLE schema_migrations(version INTEGER)")
            db.execute("INSERT INTO schema_migrations VALUES(2)")
            db.execute("CREATE TABLE changes(v TEXT)")
            db.execute("INSERT INTO changes VALUES('after rehearsal')")
            if name == "catalog.db":
                db.execute("CREATE TABLE libraries(provider TEXT, root_path TEXT)")
            db.commit()
    (root / "assets" / "user.txt").write_text("untouched")


@pytest.fixture
def installation(tmp_path):
    base = tmp_path.resolve()
    repo = base / "repository"
    repo.mkdir()
    key = Ed25519PrivateKey.generate()
    old = package(repo, key, "0.0.0-prev")
    root = base / "installation"
    initialize(root, key.public_key().public_bytes_raw(), repo, old, port=39480)
    next_version = package(root / "repository", key, "0.0.0-next", source=[old])
    channel = json.dumps({"product": "AVera", "arch": architecture(), "target": next_version,
                          "expires": int(time.time()) + 3600}).encode()
    atomic(root / "repository/channel.json", channel)
    atomic(root / "repository/channel.sig", key.sign(channel))
    return Installation(root), old, next_version


def test_active_release_signature_offline_identity_and_fresh_boot(installation):
    app, old, new = installation
    runtime = app.runtime
    assert app.offers(old) == (new, None)
    runtime._check_boot(old)
    with pytest.raises(ValueError):
        runtime._check_boot(new)
    fill(runtime.live)
    runtime._check_boot(old)
    (app.root / "first-boot.json").unlink()
    assert not writer_active(app.root)
    with exclusive(app.root, writer=True):
        assert writer_active(app.root)
    assert not writer_active(app.root)
    (runtime.live / "db/user.db").unlink()
    with pytest.raises(FileNotFoundError):
        runtime._check_boot(old)
    assert not (runtime.live / "db/user.db").exists()
    (app.repo / "channel.sig").write_bytes(b"\0" * 64)
    app.refresh()
    assert app.offers(old) == (None, None)
    (app.repo / (new + ".sig")).write_bytes(b"\0" * 64)
    with pytest.raises(InvalidSignature):
        read_release(app.repo, new, app.key, app.arch)


@pytest.mark.parametrize("bad", ["server/../../../outside", "server/a\\b.py", "server/NUL.txt",
                                  "apps/web/dist/.env", "server/__pycache__/foo.pyc", "server/data.db",
                                  "server/mixed.py:stream", "server/App.py", "scripts/start.cmd"])
def test_rejects_untrusted_members(tmp_path, bad):
    repo = tmp_path.resolve()
    target = package(repo, Ed25519PrivateKey.generate(), "test", extra={bad: b"wrong"})
    with pytest.raises(ValueError):
        inspect_bundle(repo / (target + ".zip"), "test")


def test_arch_time_and_mutation_are_rechecked(installation):
    app, old, new = installation
    key = Ed25519PrivateKey.generate()
    for kw in [{"arch": "wrong"}, {"expires": 1}]:
        denied = package(app.repo, key, "bad-" + next(iter(kw)), **kw)
        with pytest.raises(ValueError):
            read_release(app.repo, denied, key.public_key(), app.arch)
    installed = app.runtime._tree(old)
    (installed / "server/app.py").write_text("# replaced")
    with pytest.raises(ValueError, match="tree mismatch"):
        app.runtime._tree(old)
    (app.repo / (new + ".zip")).write_bytes(b"different")
    with pytest.raises(ValueError):
        app.runtime._tree(new)


def test_recovery_includes_latest_writes_and_refuses_unrelated_media(installation):
    app, old, _ = installation
    rt = app.runtime
    fill(rt.live)
    slot = rt._slot("1" * 32)
    rt.storage.allocate(slot)
    clone_live(rt.live, slot / "next")
    assert (slot / "next/assets/user.txt").read_text() == "untouched"
    for name in DATABASES:
        with closing(sqlite3.connect(slot / "next/db" / name)) as c:
            assert c.execute("SELECT v FROM changes").fetchone() == ("after rehearsal",)
    proof = seal(slot, rt.live, old, rt._metadata())
    verify(slot, rt.live, proof)
    (rt.live / "assets/user.txt").write_text("later")
    with pytest.raises(ValueError, match="recovery changed"):
        verify(slot, rt.live, proof)
    with closing(sqlite3.connect(rt.live / "db/catalog.db")) as c:
        c.execute("INSERT INTO libraries VALUES('local',?)", (str(rt.live / "assets"),))
        c.commit()
    with pytest.raises(ValueError, match="media inside"):
        fingerprint(rt.live)


def test_retention_never_prunes_current_or_unknown_and_attests_reverse(installation):
    app, old, new = installation
    rt = app.runtime
    fill(rt.live)
    paths = []
    for index in range(3):
        path = rt._slot(str(index) * 32)
        paths.append(path)
        rt.storage.allocate(path)
        clone_live(rt.live, path / "original")
        proof = seal(path, path / "original", old, rt._metadata())
        atomic(path / "expected", proof.encode())
        rt.storage.confirm(path)
    unrelated = rt.slots / "unrecognized"
    unrelated.mkdir()
    marker = unrelated / "keep.txt"
    marker.write_text("not ours")
    rt.storage.collect(paths[-1].name)
    assert paths[-1].exists() and sum(p.exists() for p in paths) == 2
    assert marker.read_text() == "not ours"
    assert not rt.reverse_edge(new, old)
    atomic(app.root / "active.json", json.dumps({"target": new, "previous": old,
                                                "checkpoint": paths[-1].name}).encode())
    assert app.offers(new) == (None, old)
    (paths[-1] / "confirmed").write_bytes(b"0" * 64)
    assert app.offers(new) == (None, None)
    with pytest.raises(ValueError):
        rt.storage.collect(paths[-1].name)


def test_scratch_reuse_requires_an_owned_marker(installation):
    rt = installation[0].runtime
    scratch = rt.storage.scratch()
    (scratch / "db").mkdir()
    assert rt.storage.scratch() == scratch and not (scratch / "db").exists()
    (scratch / ".owned").write_bytes(b"0" * 64)
    with pytest.raises(ValueError):
        rt.storage.clear_scratch()
    assert scratch.exists()
