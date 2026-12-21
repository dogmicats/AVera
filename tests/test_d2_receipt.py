import pytest
from server.downloads import queue
from server.downloads.dispatch import _receipt


@pytest.mark.parametrize("prefix", ["_", "-"])
def test_opaque_remote_only(prefix):
    remote = prefix+"0123456789abcdefghij"
    task = dict(remote_id="", state="sending", account_ref="bound", progress=None)
    assert _receipt(task,dict(state="submitted",remote_id=remote),query=False)["remote_id"]==remote
    with pytest.raises(ValueError):
        queue.identifier(remote)
    for bad in (prefix, remote+"?", remote+"/", remote+"\n", remote[1:]+"/"):
        assert _receipt(task,dict(state="submitted",remote_id=bad),query=False)["state"]=="needs_review"



def test_mismatched_ack():
    task=dict(remote_id="", state="sending", account_ref="bound", request_id="mine", progress=None)
    assert _receipt(task,dict(state="running",remote_id="job",request_id="other"),
                    query=False)["state"]=="needs_review"


def test_upgrade_39_keeps_orders_and_receipts_across_failure_and_rollback(tmp_path):
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import USER_MIGRATIONS, USER_SCHEMA_V40

    old = [m for m in USER_MIGRATIONS if m[0] <= 39]
    db = DatabaseManager(tmp_path/"db", tmp_path/"snapshots")
    assert db.init_and_migrate(user_migrations=old)["user_version"] == 39
    with db.user_db() as c:
        c.execute("INSERT INTO users(id,username,password_hash,salt,created_at,updated_at) "
                  "VALUES(1,'example','','','created','created')")
        for i in range(100):
            state = "running" if i < 5 else "submitted"
            ident = "sample-" + str(i)
            c.execute("INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,"
                      "state,created_at,updated_at,request_id,remote_id,revision) VALUES(1,?,?,?,'test','pool',"
                      "?,'created','created',?,?,3)", (ident,ident,ident,state,"req-"+ident,"job-"+ident))
            c.execute("INSERT INTO download_receiver_pins VALUES(?,'test',?)", (ident,"a"*64))
            for n,(phase,event) in enumerate([("queued","selected"),("sending","reserve"),(state,"refresh")],1):
                c.execute("INSERT INTO download_receipts VALUES(1,?,?,?,?,?)", (ident,n,phase,event,"created"))

    def orders():
        with db.user_db() as c:
            return {t:[tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1,2,3")]
                    for t in ("download_tasks","download_receiver_pins","download_receipts")}

    baseline = orders()
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(user_migrations=old + [(40,"failure",USER_SCHEMA_V40+"BAD SQL;")])
    assert orders() == baseline
    with db.user_db() as c:
        assert c.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]==39
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='download_rotations'").fetchone()
    assert db.init_and_migrate()["user_version"]>=40 and orders()==baseline
    with db.user_db() as c:
        assert not c.execute("SELECT 1 FROM download_rotation_rules").fetchone()
        assert not c.execute("SELECT 1 FROM download_stop_evidence").fetchone()
        c.execute("INSERT INTO download_rotations VALUES('sample-0',1,'test','binding','pin',123,"
                  "'checking',0,'old','remote','job-sample-0','req-sample-0','folder',0)")
        c.execute("INSERT INTO download_cancel_requests VALUES('sample-0','binding','intermediate','unknown',123)")
    # A previous build sees its original tables. Downgrade by restoring code
    # only. Never replace the new cancellation journal with a pre-upgrade copy.
    db.init_and_migrate(user_migrations=old)
    assert orders() == baseline
    db.init_and_migrate()
    with db.user_db() as c:
        assert c.execute("SELECT outcome FROM download_rotations").fetchone()[0]=="checking"
        assert c.execute("SELECT status FROM download_cancel_requests").fetchone()[0]=="unknown"
        assert not c.execute("PRAGMA foreign_key_check").fetchone()
