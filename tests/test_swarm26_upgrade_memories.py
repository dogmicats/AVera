"""An installer must preserve user-owned lists, notes, tags and preferences."""
import json

import pytest

from deploy.upgrade.reconcile import ReconciliationError, capture_basis, verify_reconciliation
from deploy.upgrade.snapshot import capture_pair
from server.db.connection import DatabaseManager
from server.db.schema import USER_MIGRATIONS


def _memories(db):
    # Only columns available in a real v9 user database.
    with db.user_db() as c:
        c.executescript("""
            INSERT INTO users(id,username,password_hash,salt,created_at,updated_at)
                VALUES(1,'fixture','','','a','a');
            INSERT INTO watch_later VALUES(1,'fixture-work','a');
            INSERT INTO collections(id,user_id,name,created_at) VALUES(1,1,'private-list','a');
            INSERT INTO collection_items(user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at)
                VALUES(1,1,'fixture-work',0,0,'','a'),(1,1,'fixture-work',10,20,'private-note','b');
            INSERT INTO annotations(user_id,canonical_key,file_key,t_ms,body,created_at)
                VALUES(1,'fixture-work','first',12,'private-note','a');
            INSERT INTO moment_playlists(id,user_id,name,created_at,updated_at)
                VALUES(1,1,'private-playlist','a','a');
            INSERT INTO moment_playlist_items(playlist_id,canonical_key,start_ms,end_ms,label,created_at)
                VALUES(1,'fixture-work',11,19,'private-segment','a');
            INSERT INTO user_preferences VALUES(1,'{"ui_test":"private-value"}','a');
            INSERT INTO facet_hidden VALUES(1,'visual_channel','private-facet','a');
        """)


@pytest.mark.parametrize("old", [9, 15, 21])
def test_user_memory_migration_preserves_old_records_and_allows_new_defaults(tmp_path, old):
    source = tmp_path / "source"
    db = DatabaseManager(source / "db", source / "assets/backups")
    db.init_and_migrate(user_migrations=[m for m in USER_MIGRATIONS if m[0] <= old])
    _memories(db)
    before = capture_basis(source)
    target = tmp_path / "target"
    target.mkdir()
    capture_pair(source / "db", target / "db")
    upgraded = DatabaseManager(target / "db", target / "assets/backups")
    upgraded.init_and_migrate()
    with upgraded.user_db() as c:
        c.execute("UPDATE user_preferences SET updated_at='b'")
        c.execute("INSERT INTO app_settings VALUES('future_default','true',0,'b')")
    after = capture_basis(target)
    assert before["schema"]["user"] == old < after["schema"]["user"]
    verify_reconciliation(before, after)


@pytest.mark.parametrize("change", [
    "DELETE FROM watch_later",
    "UPDATE collections SET name='other'",
    "DELETE FROM collection_items WHERE end_ms=0",
    "UPDATE collection_items SET note='' WHERE end_ms=20",
    "UPDATE annotations SET t_ms=0",
    "UPDATE annotations SET source_stamp='changed'",
    "DELETE FROM user_preferences",
    "UPDATE user_preferences SET prefs_json='{}'",
    "DELETE FROM personal_tags",
    "UPDATE personal_tags SET removed=1",
    "DELETE FROM facet_hidden",
    "UPDATE moment_playlists SET quick_save=1",
    "UPDATE moment_playlist_items SET end_ms=22",
    "UPDATE moment_playlist_items SET file_key='unrelated'",
])
def test_upgrade_and_rollback_protect_saved_memories(tmp_path, change):
    db = DatabaseManager(tmp_path / "db", tmp_path / "assets/backups")
    db.init_and_migrate()
    _memories(db)
    with db.user_db() as c:
        c.execute("INSERT INTO personal_tags(user_id,canonical_key,name,updated_at) "
                  "VALUES(1,'fixture-work','private-tag','a')")
    before = capture_basis(tmp_path)
    assert "private-" not in json.dumps(before)
    with db.user_db() as c:
        assert c.execute(change).rowcount == 1
    after = capture_basis(tmp_path)
    for mode in ("upgrade", "rollback"):
        with pytest.raises(ReconciliationError):
            verify_reconciliation(before, after, mode=mode)
