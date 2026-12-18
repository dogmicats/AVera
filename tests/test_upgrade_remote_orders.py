"""An application receipt alone must never let an updater interrupt a transfer."""
from contextlib import closing
import hashlib
import sqlite3

import pytest

from deploy.upgrade.activity import in_flight
from deploy.upgrade.remote_orders import Unconfirmed, Witness, checkpoint
from server.db.connection import DatabaseManager


def independent(task):
    return Witness("d" * 64, hashlib.sha256(task["request_id"].encode()).hexdigest())


def inspect(path, *, at=1000, attest=independent):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        return checkpoint(c, attest, now=at)


def change(path, sql):
    with closing(sqlite3.connect(path)) as c, c:
        c.execute(sql)


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    root = tmp_path_factory.mktemp("local-receipts")
    db = DatabaseManager(root / "db", root / "bak")
    db.init_and_migrate()
    with db.user_db() as c:
        c.execute("INSERT INTO users(id,username,role,password_hash,salt,created_at,updated_at) "
                  "VALUES(1,'test','admin','','','2025','2025')")
        c.execute("INSERT INTO plugin_registry(plugin_id,name,version,slot,updated_at) "
                  "VALUES('test','test','1','actions','2025')")
        c.execute("INSERT INTO download_accounts(user_id,provider,account_ref,plugin_id,state,updated_at) "
                  "VALUES(1,'example','my-account','test','ready','2025')")
        c.execute("INSERT INTO download_destinations VALUES(1,'example','my-account','in','box','Inbox')")
        for i in range(3):
            tid = f"order-{i}"
            c.execute("""INSERT INTO download_tasks
                (user_id,task_id,work_key,canonical_key,resource_id,uri,provider,provider_plugin,destination_key,
                origin,source_ref,state,created_at,updated_at,revision,progress,not_before,request_id,remote_id,
                account_ref,folder_id,checked_at)
                VALUES(1,?,?,?,?,?,'example','test','in','test',?,'running','2025','2025',5,0,1050,?,?,
                'my-account','box',990)""", (tid, tid, tid, str(i)*64, "private-"+tid, tid, "request-"+tid, "remote-"+tid))
            c.execute("INSERT INTO download_receiver_pins VALUES(?,'example',?)", (tid, "d"*64))
            for rev, pair in enumerate([("queued","selected"), ("queued","location"), ("sending","reserve"),
                                        ("submitted","refresh"), ("running","refresh")], 1):
                c.execute("INSERT INTO download_receipts VALUES(1,?,?,?,?,'2025')", (tid, rev, *pair))
    return db.user_path


@pytest.fixture
def path(original, tmp_path):
    copy = tmp_path / "cold.db"
    with closing(sqlite3.connect(original)) as a, closing(sqlite3.connect(copy)) as b:
        a.backup(b)
    return copy


def test_check_cold_copy_live_poll_restart_and_late_changes(original, path):
    expected = inspect(original)
    assert expected.count == 3 and len(expected.commitment) == 64
    assert "order-" not in repr(expected)
    assert inspect(path) == expected
    change(path, "UPDATE download_tasks SET checked_at=1050,not_before=1110")
    assert inspect(path, at=1060) == expected
    assert inspect(original) == expected
    change(path, "UPDATE download_tasks SET progress=1 WHERE id=3")
    assert inspect(path, at=1060) != expected
    # The generic update path still blocks an installation without a proven receiver.
    assert in_flight(original.parent.parent)["transfer"] == 3


@pytest.mark.parametrize("change_sql", [
    "UPDATE download_tasks SET state='sending' WHERE id=3",
    "UPDATE download_tasks SET state='needs_review' WHERE id=2",
    "UPDATE download_tasks SET state='submitted' WHERE id=2",
    "UPDATE download_tasks SET paused=1 WHERE id=3",
    "UPDATE download_tasks SET migration_hold=1 WHERE id=3",
    "UPDATE download_tasks SET issue='wait' WHERE id=3",
    "UPDATE download_tasks SET remote_id='' WHERE id=3",
    "UPDATE download_tasks SET remote_id='remote-order-0' WHERE id=3",
    "UPDATE download_tasks SET request_id='request-order-0' WHERE id=3",
    "UPDATE download_tasks SET checked_at=1001 WHERE id=2",
    "UPDATE download_tasks SET not_before=1299 WHERE id=3",
    "UPDATE download_tasks SET progress=100 WHERE id=3",
    "UPDATE download_tasks SET item_id=2 WHERE id=2",
    "UPDATE download_receipts SET event='reserve' WHERE revision=2",
    "UPDATE download_receipts SET event='unknown' WHERE revision=4",
    "UPDATE download_receipts SET user_id=3 WHERE revision=4",
    "DELETE FROM download_receipts WHERE revision=1",
    "DELETE FROM download_receiver_pins WHERE task_id='order-1'",
    "UPDATE download_receiver_pins SET revision=lower(hex(randomblob(32)))",
    "UPDATE download_accounts SET state='waiting_login'",
    "UPDATE download_accounts SET account_ref='another'",
    "UPDATE download_destinations SET folder_id='new'",
    "UPDATE users SET is_disabled=1",
    "UPDATE plugin_registry SET enabled=0",
])
def test_evidence_is_mandatory_for_every_order(path, change_sql):
    change(path, change_sql)
    with pytest.raises(Unconfirmed):
        inspect(path)


def test_reject_store_errors_without_exposing_accounts(path):
    with pytest.raises(Unconfirmed):
        inspect(path, at=1141)
    with pytest.raises(Unconfirmed):
        inspect(path, attest=lambda task: True)
    with pytest.raises(Unconfirmed):
        inspect(path, attest=lambda task: Witness("d"*64, "a"*64))

    def interrupted(task):
        raise RuntimeError(task["uri"])

    with pytest.raises(Unconfirmed) as exc:
        inspect(path, attest=interrupted)
    assert exc.value.__context__ is None
    assert "private" not in str(exc.value)
    with closing(sqlite3.connect(path)) as c:
        with pytest.raises(Unconfirmed):
            checkpoint(c, independent, now=1000)
        c.execute("BEGIN")
        with pytest.raises(Unconfirmed):
            checkpoint(c, independent, now=1000)
