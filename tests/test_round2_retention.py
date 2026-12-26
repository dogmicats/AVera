import sqlite3
import zipfile

from test_subscription_inventory import api


def test_corruption_does_not_evict_recoverable_backups(api, tmp_path):
    _, ctx = api
    manager = ctx.backup
    manager.retention = 3
    root = manager.backups_dir
    valid = [root / manager.create_hot_backup()["filename"] for _ in range(2)]
    for i in range(3):
        (root / f"avera_hot_broken{i}.zip").write_bytes(b"PK")
    with zipfile.ZipFile(root / "avera_hot_wrong.zip", "w") as archive:
        archive.writestr("manifest.json", '{"format":"avera.hotbackup.v1"}')
        archive.writestr("user.db", b"bad")
    result = ctx.search_stats_tier.clean_storage("backup_keep3")
    assert (result["kept"], result["removed"], result["unverified"]) == (2, 0, 4)
    with zipfile.ZipFile(valid[0]) as archive:
        archive.extract("user.db", tmp_path / "restore")
    with sqlite3.connect(tmp_path / "restore" / "user.db") as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
    for _ in range(3):
        valid.append(root / manager.create_hot_backup()["filename"])
    assert [f for f in valid if f.exists()] == valid[-3:]
    assert len(list(root.glob("*.zip"))) == 7
