"""Personal records that can change without changing the overall resume position."""
import json

import pytest

from deploy.upgrade.reconcile import ReconciliationError, capture_basis, verify_reconciliation
from deploy.upgrade.snapshot import capture_pair
from server.db.connection import DatabaseManager
from server.db.schema import USER_MIGRATIONS


def _seed(db):
    with db.user_db() as c:
        c.executescript("""
            INSERT INTO users(id,username,password_hash,salt,created_at,updated_at)
                VALUES(1,'fixture','','','a','a');
            INSERT INTO history(user_id,canonical_key,position,played_at,file_key)
                VALUES(1,'fixture-work',91,'b','part2');
            INSERT INTO history_versions(user_id,canonical_key,file_key,position,duration,played_at)
                VALUES(1,'fixture-work','part1',23,600,'a'),(1,'fixture-work','part2',91,600,'b');
            INSERT INTO favorites VALUES(1,'fixture-work','a');
            INSERT INTO user_ratings VALUES(1,'fixture-work',5,'b');
            INSERT INTO app_settings VALUES
                ('history_clear:1:','100',1,'a'),('history_fast:1','{"private-receipt":110}',1,'b'),
                ('unrelated','0',0,'a');
        """)


def test_migrating_personal_records_and_settings(tmp_path):
    # Migrate a genuine pre-v46 schema. The new, initially empty table must
    # not prevent the update, and an unrelated preference may still change.
    source = tmp_path / "original"
    db = DatabaseManager(source / "db", source / "assets/backups")
    db.init_and_migrate(user_migrations=[m for m in USER_MIGRATIONS if m[0] < 46])
    _seed(db)
    before = capture_basis(source)
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    capture_pair(source / "db", candidate / "db")
    migrated = DatabaseManager(candidate / "db", candidate / "assets/backups")
    migrated.init_and_migrate()
    with migrated.user_db() as c:
        c.execute("UPDATE app_settings SET value_json='1' WHERE key='unrelated'")
    after = capture_basis(candidate)
    assert before["schema"]["user"] == 45 and after["schema"]["user"] >= 46
    verify_reconciliation(before, after)
    assert "fixture-work" not in json.dumps(after)
    assert "private-receipt" not in json.dumps(after)


@pytest.mark.parametrize("change", [
    "UPDATE history_versions SET position=0 WHERE file_key='part1'",
    "DELETE FROM history_versions WHERE file_key='part1'",
    "DELETE FROM app_settings WHERE key='history_clear:1:'",
    "DELETE FROM app_settings WHERE key='history_fast:1'",
    "UPDATE favorites SET created_at='other'",
    "UPDATE user_ratings SET updated_at='other'",
    "DELETE FROM user_satisfactions",
])
def test_hidden_personal_data_loss_blocks_both_directions(tmp_path, change):
    db = DatabaseManager(tmp_path / "db", tmp_path / "assets/backups")
    db.init_and_migrate()
    _seed(db)
    with db.user_db() as c:
        c.execute("INSERT INTO user_satisfactions(user_id,canonical_key,marked_date,note,created_at)"
                  " VALUES(1,'fixture-work','2026-01-01','private-note','b')")
    before = capture_basis(tmp_path)
    with db.user_db() as c:
        assert c.execute(change).rowcount == 1
    after = capture_basis(tmp_path)
    assert before["user"]["history"] == after["user"]["history"]
    for mode in ("upgrade", "rollback"):
        with pytest.raises(ReconciliationError):
            verify_reconciliation(before, after, mode=mode)
    assert "private-note" not in json.dumps(before)
