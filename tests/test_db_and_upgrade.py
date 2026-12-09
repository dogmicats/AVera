"""Dual SQLite architecture, canonical_key, CJK normalization, backup, and pre-upgrade rollback tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.db.backup import BackupManager
from server.db.canonical import normalize_number, parse_media_identity
from server.db.connection import DatabaseManager, SchemaUpgradeError, utc_now_iso
from server.db.schema import USER_MIGRATIONS
from server.db.text_norm import norm_query, rel_score, to_pinyin_keys


def test_canonical_key_and_version_tags() -> None:
    p1 = parse_media_identity("/media/hhd800.com@SSIS-406-UC-CD1.mp4")
    assert p1.canonical_key == "SSIS-406"
    assert p1.disc_part == "CD1"
    assert "破解" in p1.version_tags and "中字" in p1.version_tags
    assert not p1.is_non_standard

    p2 = parse_media_identity("/media/[site.cc] FC2-PPV-1234567 4K 中字.mkv")
    assert p2.canonical_key == "FC2-PPV-1234567"
    assert "4K" in p2.version_tags and "中字" in p2.version_tags

    p3 = parse_media_identity("/media/1pondo_010123_001.mp4")
    assert p3.canonical_key == "1PONDO-010123-001"

    p4 = parse_media_identity("/media/private/summer_vlog_trip.mp4")
    assert p4.is_non_standard is True
    assert p4.canonical_key.startswith("NONSTD-")
    assert normalize_number("ipzz0932") == "IPZZ-0932"


def test_cjk_normalization_and_relevance() -> None:
    assert norm_query("癡女") == "痴女"
    assert norm_query("亜衣") == "亚衣"
    assert rel_score("SSIS-406", "ssis406") == 0
    assert rel_score("三上悠亜", "三上") == 1
    assert rel_score("Yui Hatano", "hatano") == 2
    initials, full = to_pinyin_keys("三上")
    assert len(initials) == 2 and len(full) >= 4


def test_dual_db_wal_user_id_and_pre_upgrade_rollback(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    vers = db.init_and_migrate()
    assert vers["catalog_version"] >= 2 and vers["user_version"] >= 1
    assert (tmp_path / "db" / "catalog.db").is_file()
    assert (tmp_path / "db" / "user.db").is_file()

    # Check WAL mode and user_id column reservation on core user tables
    with db.user_db() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
        for tbl in ("favorites", "history", "user_ratings", "watch_later", "collections", "meta_override"):
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            assert "user_id" in cols, f"{tbl} missing user_id column"
        conn.execute(
            "INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'SSIS-406', ?)",
            (utc_now_iso(),),
        )

    # Simulate a broken next-version schema migration -> MUST snapshot first and auto-rollback cleanly!
    cur_ver = int(vers["user_version"])
    next_ver = cur_ver + 1
    broken_migrations = list(USER_MIGRATIONS) + [
        (next_ver, f"broken v{next_ver}", "DELETE FROM favorites; INVALID SQL STATEMENT HERE;")
    ]
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(user_migrations=broken_migrations)

    # Verify pre-upgrade snapshot was created and original data survived untouched
    pre_snaps = list((tmp_path / "backups").glob(f"pre_upgrade_user_v{cur_ver}_*.db"))
    assert len(pre_snaps) == 1
    with db.user_db() as conn:
        row = conn.execute("SELECT canonical_key FROM favorites WHERE canonical_key = 'SSIS-406'").fetchone()
        assert row is not None
        ver = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert ver == cur_ver


def test_hot_backup_portable_export_import_and_rollback(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / "backups", retention=2)

    with db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'IPZZ-932', '2026-12-01T00:00:00Z')")
        conn.execute("INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(1, 'IPZZ-932', 5, '2026-12-01T00:00:00Z')")

    # Test hot backup + retention pruning (create 3 -> keep 2)
    for i in range(3):
        res = bm.create_hot_backup(kind="manual", note=f"snap-{i}")
        assert res["ok"] is True
    assert len(bm.list_backups()) <= 2

    exported = bm.export_portable(user_id=1)
    assert exported["counts"]["favorites"] == 1
    assert exported["items"][0]["canonical_key"] == "IPZZ-932"

    # Overwrite with a new backup payload, then rollback to previous state
    new_payload = {
        "items": [
            {
                "canonical_key": "SSIS-999",
                "favorite_at": "2026-12-05T00:00:00Z",
                "rating": 4,
            }
        ]
    }
    imp = bm.import_portable(new_payload, mode="replace", dry_run=False, user_id=1)
    assert imp["ok"] is True
    assert imp["applied"]["favorites"] == 1
    assert bm.latest_rollback_info()["available"] is True

    rb = bm.rollback_last_import(user_id=1)
    assert rb["ok"] is True
    after = bm.export_portable(user_id=1)
    cks = [x["canonical_key"] for x in after["items"]]
    assert "IPZZ-932" in cks and "SSIS-999" not in cks
