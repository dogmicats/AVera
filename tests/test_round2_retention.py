import sqlite3
import zipfile
from contextlib import closing

from test_subscription_inventory import _catalog, api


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


def test_hot_rotation_keeps_independent_upgrade_snapshots(api):
    _, ctx = api
    db, manager = ctx.db, ctx.backup
    manager.retention = 3
    _catalog(ctx, "RESTORE-101")
    catalog = db._snapshot_before_upgrade(db.catalog_path, "catalog", db._current_version(db.catalog_path))
    user_version = db._current_version(db.user_path)
    users = [db._snapshot_before_upgrade(db.user_path, "user", user_version) for _ in range(3)]

    results = [manager.create_hot_backup() for _ in range(4)]
    assert [r["pruned"] for r in results] == [0, 0, 0, 1]
    assert {p.name for p in manager.backups_dir.glob("avera_hot_*.zip")} == {r["filename"] for r in results[1:]}
    assert catalog.is_file() and all(p.is_file() for p in users)
    with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert conn.execute("SELECT count(*) FROM catalog_items WHERE canonical_key='RESTORE-101'").fetchone() == (1,)
