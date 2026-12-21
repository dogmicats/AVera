"""Read-only recovery check must work with the main app inoperative and without a login."""
from contextlib import closing
import json
import sqlite3

import pytest

from deploy.upgrade import admission, diagnose
from deploy.upgrade.locks import exclusive
from deploy.upgrade.packages import digest
from deploy.upgrade.recovery import clone_live, seal
from test_upgrade_installation import fill, installation as installation


def marks(root):
    return {f.relative_to(root): (digest(f) if f.is_file() else None, f.stat().st_mtime_ns)
            for f in root.rglob("*")}


def check(app, *, key=None):
    before = marks(app.root)
    status = diagnose.inspect(app.root, pinned=key)
    assert before == marks(app.root)
    assert all(v not in status.message for v in (
        app.pair.instance, app.pair.key.hex(), str(app.root), "user.txt", "catalog.db", "personal content",
    ))
    return status


@pytest.fixture
def stopped(installation):
    app, old, new = installation
    with exclusive(app.root), exclusive(app.root, writer=True):
        app.runtime._tree(old)
        fill(app.runtime.live)
        (app.root / "first-boot.json").unlink()
    return app, old, new


@pytest.fixture
def switched(stopped):
    app, old, new = stopped
    job = "1" * 32
    rt = app.runtime
    rt._tree(new)
    slot = app.root / "recovery" / job
    rt.storage.allocate(slot)
    clone_live(rt.live, slot / "original")
    checksum = seal(slot, slot / "original", old, rt._metadata())
    (slot / "expected").write_text(checksum, encoding="ascii")
    rt.storage.confirm(slot)
    (app.root / "active.json").write_text(json.dumps(dict(target=new, previous=old, checkpoint=job)))
    with closing(sqlite3.connect(app.root / "upgrade.sqlite")) as db, db:
        db.execute("INSERT INTO jobs (id,previous,target,owner,state,reason,start,stop,updated) "
                   "VALUES(?,?,?,1,'complete','{}',0,0,1)", (job, old, new))
    (rt.live / "assets/user.txt").write_text("personal content")
    return app, slot, old, new


def test_never_calls_app_or_creates_a_lease(installation, tmp_path):
    app, _, _ = installation
    status = check(app)
    assert status.code == 18
    assert not (app.root / "service.lock").exists() and not (app.root / "writer.lock").exists()
    absent = tmp_path / "absent"
    assert diagnose.inspect(absent).code == 18 and not absent.exists()


def test_unmodified_installation(stopped):
    app, old, _ = stopped
    assert check(app).code == 0
    assert "尚未执行" in check(app).message
    (app.root / "versions" / old / "server/app.py").unlink()
    status = check(app)
    assert status.code == 18 and "签名包未通过校验" in status.message
    assert not (app.root / "versions" / old / "server/app.py").exists()


def test_active_check_never_touches_db(stopped, monkeypatch):
    app, _, _ = stopped
    monkeypatch.setattr(diagnose.sqlite3, "connect", lambda *a, **k: pytest.fail("read while busy"))
    for writer in (False, True):
        with exclusive(app.root, writer=writer):
            assert diagnose.inspect(app.root).code == 19


def test_separate_backup_and_accepted_user_writes(switched):
    app, slot, old, new = switched
    status = check(app, key=app.key.public_bytes_raw())
    assert status.code == 0
    assert "0.0.0-prev" in status.message and "0.0.0-next" in status.message
    assert "不包含备份后的修改" in status.message and "未测试启动" in status.message
    assert check(app, key=bytes(32)).code == 18
    assert (app.runtime.live / "assets/user.txt").read_text() == "personal content"


@pytest.mark.parametrize("problem", ["archive", "slot", "signature", "approval", "data", "marker"])
def test_damaged_checkpoint_is_not_a_safe_restore(switched, problem):
    app, slot, old, _ = switched
    if problem == "archive":
        (app.repo / (old + ".zip")).write_bytes(b"changed")
    elif problem == "slot":
        (slot / "original/assets/user.txt").write_text("false")
    elif problem == "signature":
        (app.repo / (old + ".sig")).write_bytes(bytes(64))
    elif problem == "approval":
        (slot / "confirmed").write_bytes(bytes(64))
    elif problem == "data":
        (slot / "original/db/user.db").unlink()
    else:
        (slot / ".owned").write_bytes(bytes(64))
    status = check(app)
    assert status.code == 18 and "未通过完整核对" in status.message and "已核实恢复点" not in status.message
    assert "当前程序" in status.message and "请勿用它覆盖" in status.message


@pytest.mark.parametrize("area", ["app", "catalog", "live", "database", "busy", "journal", "schema", "mode"])
def test_no_writes_or_retry_after_uncertain_switch(switched, area):
    app, slot, old, new = switched
    if area == "app":
        (app.root / "versions" / new / "server/app.py").write_text("raise SystemExit('not executable')")
    elif area == "catalog":
        (app.runtime.live / "db/catalog.db").unlink()
    elif area == "live":
        app.runtime.live.rename(slot / "rejected")
    elif area == "database":
        (app.runtime.live / "db/user.db").write_bytes(bytes(4096))
    elif area == "busy":
        (app.runtime.live / "db/user.db-wal").write_bytes(b"nonempty")
    elif area == "schema":
        with closing(sqlite3.connect(app.runtime.live / "db/user.db")) as c, c:
            c.execute("INSERT INTO schema_migrations VALUES (3)")
    elif area == "journal":
        (app.root / "upgrade.sqlite-journal").write_bytes(b"pending")
    elif area == "mode":
        with closing(sqlite3.connect(app.root / "upgrade.sqlite")) as c, c:
            c.execute("UPDATE jobs SET state='rescue'")
    status = check(app)
    assert status.code == 18 and "已恢复" not in status.message and "重复提交" in status.message
    if area == "mode":
        assert "可能已有写入" in status.message
    if area == "live":
        assert not app.runtime.live.exists()
    if area in ("busy", "journal"):
        assert "未合并" in status.message


def test_pending_marker_is_left_intact(switched):
    app, slot, old, new = switched
    admission.arm(app.root, app.runtime.internal, slot.name, new, dict(target=old, previous="", checkpoint=""))
    result = check(app)
    assert result.code == 18 and "尚未确认接手" in result.message
    assert admission.blocked(app.root, app.runtime.internal)["target"] == new


def test_missing_job_is_not_evidence_of_a_fresh_installation(switched):
    app, _, _, _ = switched
    with closing(sqlite3.connect(app.root / "upgrade.sqlite")) as c, c:
        c.execute("DELETE FROM jobs")
    status = check(app)
    assert status.code == 18 and "尚未确认" in status.message and "尚未执行" not in status.message


def test_permission_failure_is_not_proof_of_data_loss(switched, monkeypatch):
    app, _, _, _ = switched

    def denied(*args):
        raise PermissionError("personal content")
    monkeypatch.setattr(diagnose, "_read_schema", denied)
    status = check(app)
    assert status.code == 18 and "权限" in status.message
    assert "未执行" not in status.message and "没有恢复点" not in status.message
