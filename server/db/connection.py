"""Dual SQLite connection manager with WAL, busy_timeout=10000, and pre-upgrade snapshot/rollback."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from server.config import SQLITE_BUSY_TIMEOUT_MS
from server.db.ltx import repair_ltx_tags
from server.db.release_year import repair_group_years
from server.db.schema import (
    CATALOG_MIGRATIONS,
    PENDING_KEY_MIGRATIONS,
    CATALOG_SCHEMA_V3_COLUMNS,
    CATALOG_SCHEMA_V4_COLUMNS,
    CATALOG_SCHEMA_V5_COLUMNS,
    USER_MIGRATIONS,
    USER_SCHEMA_V6_COLUMNS,
    USER_SCHEMA_V9,
    USER_SCHEMA_V10,
    USER_SCHEMA_V10_COLUMNS,
)
from server.db.text_norm import rel_score
from server.load_metrics import db_start, mark
from time import perf_counter_ns


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ensure_creator_discover_schema(conn: sqlite3.Connection) -> None:
    """Seed on startup, including upgrades. Never overwrite live data or user choices."""
    conn.executescript(USER_SCHEMA_V9)
    path = Path(__file__).parents[1] / "domains" / "cn_creators_seed.json"
    now = utc_now_iso()
    for seed in json.loads(path.read_text(encoding="utf-8")):
        conn.execute(
            "INSERT OR IGNORE INTO creator_discover_entries("
            "canonical_key,canonical_name,display_name,kind,platform,tier,bio,aliases_json,handles_json,"
            "style_tags_json,signature_works_json,search_keywords_json,first_seen_at,last_seen_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (seed["canonical_name"].strip().lstrip("@").casefold(), seed["canonical_name"],
             seed["display_name"], seed["kind"], seed["platform"], seed["tier"], seed["bio"],
             *(json.dumps(seed[k], ensure_ascii=False) for k in
               ("aliases", "handles", "style_tags", "signature_works", "search_keywords")), now, now, now),
        )


def _configure_connection(conn: sqlite3.Connection, *, init_wal: bool = False) -> None:
    conn.row_factory = sqlite3.Row
    if init_wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA cache_size=-16000")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.create_function("avera_rel", 2, rel_score)


def sqlite_hot_copy(src_path: Path, dst_path: Path) -> Path:
    """Create a crash-consistent snapshot using SQLite Online Backup API."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(src_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
    dst = sqlite3.connect(str(dst_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    return dst_path


class SchemaUpgradeError(RuntimeError):
    """Raised when a schema migration fails and has been rolled back."""


class DatabaseManager:
    """Manages physically decoupled catalog.db and user.db."""

    def __init__(self, db_dir: Path, backups_dir: Path) -> None:
        self.db_dir = Path(db_dir)
        self.backups_dir = Path(backups_dir)
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self._key_migration_lock = threading.Lock()
        self.catalog_path = self.db_dir / "catalog.db"
        self.user_path = self.db_dir / "user.db"
        self._version_lock = threading.Lock()
        self._versions: dict[str, int] = {}

    def version(self, *tables: str) -> tuple[int, ...]:
        """Cheap cache dependency stamp, independent of WAL checkpoint timing."""
        with self._version_lock:
            return tuple(self._versions.get(table, 0) for table in tables)

    @contextmanager
    def _track_writes(self, conn: sqlite3.Connection, *, catalog=False) -> Iterator[sqlite3.Connection]:
        # Observe table names at statement preparation only. Never inspect query
        # values or invalidate on reads, unrelated telemetry or rolled back writes.
        touched: set[str] = set()

        def observe(action, table, column, database, trigger):
            if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
                touched.add(table)
            return sqlite3.SQLITE_OK

        conn.set_authorizer(observe)
        entered = db_start()
        try:
            yield conn
            if catalog and conn.total_changes and "actors" in touched:
                from server.domains.actor_merge import AccountCheck, reconcile
                with AccountCheck(self.user_path, assets=self.backups_dir.parent) as check:
                    reconcile(conn, check)
                    conn.commit()
            else:
                conn.commit()
            if conn.total_changes and touched:
                with self._version_lock:
                    for table in touched:
                        self._versions[table] = self._versions.get(table, 0) + 1
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if entered is not None:
                mark(3, perf_counter_ns() - entered)

    @contextmanager
    def catalog_db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.catalog_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        _configure_connection(conn)
        with self._track_writes(conn, catalog=True):
            yield conn

    @contextmanager
    def catalog_for_user(
        self, user_id: int, *, item_ids: Iterable[int] | None = None,
    ) -> Iterator[sqlite3.Connection]:
        """Opt-in read model. Writers, playback and scans keep the shared catalog.

        item_ids bounds the optional personal overlay for exact-ID readers only.
        Callers still filter IDs and enforce library access. Omit for global queries.
        """
        from server.db.personal_catalog import install
        conn = sqlite3.connect(self.catalog_path.resolve().as_uri() + "?mode=ro",
                               uri=True, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        _configure_connection(conn)
        with self._track_writes(conn):
            install(conn, self.user_path, user_id, item_ids=item_ids)
            conn.execute("PRAGMA query_only=ON")
            yield conn

    @contextmanager
    def user_db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.user_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        _configure_connection(conn)
        with self._track_writes(conn):
            yield conn

    def _quick_check_db(self, db_path: Path, db_label: str) -> None:
        """Intercept power-loss SQLite corruption before running any migrations or writes."""
        if not db_path.exists() or db_path.stat().st_size == 0:
            return
        conn = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
            status = str(row[0]).strip().lower() if row else "unknown"
            if status != "ok":
                raise SchemaUpgradeError(
                    f"检测到 {db_label}.db 数据库文件疑似异常断电损坏（PRAGMA quick_check={status}），"
                    f"已阻断启动以防扩大破坏，请从热备目录 {self.backups_dir} 恢复最近健康快照。"
                )
        except sqlite3.DatabaseError as exc:
            raise SchemaUpgradeError(
                f"检测到 {db_label}.db 数据库文件损坏无法读取（{exc}），"
                f"已阻断启动，请从热备目录 {self.backups_dir} 恢复最近健康快照。"
            ) from exc
        finally:
            conn.close()

    @staticmethod
    def _ensure_table_columns(conn: sqlite3.Connection, specs: list[tuple[str, str, str]]) -> None:
        """Idempotently add missing columns via ALTER TABLE without breaking existing databases."""
        by_table: dict[str, set[str]] = {}
        for table, col_name, col_def in specs:
            if table not in by_table:
                tbl_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if not tbl_exists:
                    by_table[table] = set()
                    continue
                by_table[table] = {
                    str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
            if by_table[table] and col_name not in by_table[table]:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
                by_table[table].add(col_name)

    def _ensure_annotations_columns(self, conn: sqlite3.Connection) -> None:
        self._ensure_table_columns(conn, USER_SCHEMA_V10_COLUMNS)

    def init_and_migrate(
        self,
        catalog_migrations: list[tuple[int, str, str]] | None = None,
        user_migrations: list[tuple[int, str, str]] | None = None,
    ) -> dict[str, int]:
        self._quick_check_db(self.catalog_path, "catalog")
        self._quick_check_db(self.user_path, "user")
        cat_migs = catalog_migrations or CATALOG_MIGRATIONS
        cur_cat = self._current_version(self.catalog_path)
        pre_snap = None
        if cur_cat >= 1:
            if any(ver > cur_cat for ver, _, _ in cat_migs):
                pre_snap = self._snapshot_before_upgrade(self.catalog_path, "catalog", cur_cat)
            with self.catalog_db() as cconn:
                self._ensure_table_columns(cconn, CATALOG_SCHEMA_V3_COLUMNS)
                self._ensure_table_columns(cconn, CATALOG_SCHEMA_V4_COLUMNS)
        cat_ver = self._run_migrations(
            self.catalog_path, "catalog", cat_migs, pre_snap=pre_snap
        )
        if cat_ver >= 3:
            with self.catalog_db() as cconn:
                self._ensure_table_columns(cconn, CATALOG_SCHEMA_V3_COLUMNS)
        if cat_ver >= 4:
            with self.catalog_db() as cconn:
                self._ensure_table_columns(cconn, CATALOG_SCHEMA_V4_COLUMNS)
        if cat_ver >= 5:
            with self.catalog_db() as cconn:
                self._ensure_table_columns(cconn, CATALOG_SCHEMA_V5_COLUMNS)
        # Ensure WAL mode is persisted once at startup (avoids per-request WAL lock churn)
        for p in (self.catalog_path, self.user_path):
            wconn = sqlite3.connect(str(p), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
            try:
                _configure_connection(wconn, init_wal=True)
            finally:
                wconn.close()
        usr_ver = self._run_migrations(
            self.user_path, "user", user_migrations or USER_MIGRATIONS
        )
        if usr_ver >= 6:
            with self.user_db() as uconn:
                self._ensure_table_columns(uconn, USER_SCHEMA_V6_COLUMNS)
                uconn.execute("CREATE INDEX IF NOT EXISTS idx_media_plot_tags_tag_name ON media_plot_tags(tag_name, canonical_key)")
                uconn.execute("CREATE INDEX IF NOT EXISTS idx_plot_tag_lookup ON media_plot_tags(lower(tag_name),created_at DESC)")
                from server.ai.plot_read import ensure_plot_facets
                ensure_plot_facets(uconn)
                # Keep untagged stills out of the daily ranking and visual
                # facet scans. Match both consumers' exact escape-aware predicate.
                uconn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_still_visual_subset ON still_attrs(1) "
                    "WHERE instr(attrs_json,'gallery_v1') OR instr(attrs_json,'\\u')"
                )
                from server.ai.gallery.observations import ensure_visual_facts
                ensure_visual_facts(uconn)
                from server.ai.gallery import generations
                generations.ensure(uconn)
                if usr_ver >= 9:
                    ensure_creator_discover_schema(uconn)
                if usr_ver >= 10:
                    self._ensure_annotations_columns(uconn)
                    uconn.executescript(USER_SCHEMA_V10)
        with self.catalog_db() as conn:
            conn.execute(PENDING_KEY_MIGRATIONS)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_source_library_item ON catalog_sources(library_key,item_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_item_actor_reverse ON item_actors(actor_id,item_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_item_recent ON catalog_items(updated_at DESC,id DESC)")
            if cat_ver >= 5:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_plot_catalog_art ON "
                             "catalog_items(canonical_key,fanart_path!='',extrafanart_json!='[]')")
            if cat_ver >= 14:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_plot_actor_lookup ON actor_name_keys(replace(name_key,' ',''),actor_id)")
                from server.domains.actor_merge import AccountCheck, reconcile
                with AccountCheck(self.user_path, assets=self.backups_dir.parent) as check:
                    reconcile(conn, check)
                    conn.commit()
        self.replay_key_migrations()
        self.ensure_fts_rowid_aligned()
        return {"catalog_version": cat_ver, "user_version": usr_ver}

    def replay_key_migrations(self) -> None:
        """Process committed key changes in order, including chains such as A -> B -> C."""
        from server.db.canonical_merge import migrate_user_canonical_key

        with self._key_migration_lock:
            with self.catalog_db() as conn:
                pending = conn.execute("SELECT id, old_key, new_key FROM pending_key_migrations ORDER BY id").fetchall()
            for row in pending:
                migrate_user_canonical_key(self, row["old_key"], row["new_key"])
                with self.catalog_db() as conn:
                    conn.execute("DELETE FROM pending_key_migrations WHERE id=?", (row["id"],))

    def _current_version(self, db_path: Path) -> int:
        if not db_path.exists() or db_path.stat().st_size == 0:
            return 0
        conn = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        try:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not row:
                return 0
            vrow = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            return int(vrow[0] or 0) if vrow else 0
        finally:
            conn.close()

    def _snapshot_before_upgrade(self, db_path: Path, db_label: str, current_ver: int) -> Path | None:
        if current_ver <= 0 or not db_path.exists():
            return None
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        pre_snap = self.backups_dir / f"pre_upgrade_{db_label}_v{current_ver}_{stamp}.db"
        sqlite_hot_copy(db_path, pre_snap)
        old = sorted((p for p in self.backups_dir.glob(f"pre_upgrade_{db_label}_*.db") if p != pre_snap),
                     key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        for path in old[9:]:
            path.unlink()
        return pre_snap

    def _run_migrations(
        self,
        db_path: Path,
        db_label: str,
        migrations: list[tuple[int, str, str]],
        pre_snap: Path | None = None,
    ) -> int:
        ordered = sorted(migrations, key=lambda x: x[0])
        current = self._current_version(db_path)
        pending = [m for m in ordered if m[0] > current]
        if not pending:
            return current

        if pre_snap is None:
            pre_snap = self._snapshot_before_upgrade(db_path, db_label, current)

        conn = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        _configure_connection(conn, init_wal=True)
        try:
            for ver, note, sql in pending:
                if db_label == "user" and ver == 6:
                    self._ensure_table_columns(conn, USER_SCHEMA_V6_COLUMNS)
                elif db_label == "user" and ver == 10:
                    self._ensure_annotations_columns(conn)
                elif db_label == "catalog" and ver == 3:
                    self._ensure_table_columns(conn, CATALOG_SCHEMA_V3_COLUMNS)
                elif db_label == "catalog" and ver == 4:
                    self._ensure_table_columns(conn, CATALOG_SCHEMA_V4_COLUMNS)
                elif db_label == "catalog" and ver == 5:
                    self._ensure_table_columns(conn, CATALOG_SCHEMA_V5_COLUMNS)
                conn.executescript(sql)
                if db_label == "catalog" and ver == 7:
                    repair_group_years(conn)
                elif db_label == "catalog" and ver == 9:
                    repair_ltx_tags(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations(version, applied_at, note) VALUES(?,?,?)",
                    (ver, utc_now_iso(), note),
                )
                conn.commit()
                current = ver
            return current
        except Exception as exc:
            conn.close()
            if pre_snap and pre_snap.exists():
                self._restore_db_file(pre_snap, db_path)
            raise SchemaUpgradeError(
                f"Schema migration failed for {db_label}.db at target version; "
                f"automatically rolled back to snapshot {pre_snap.name if pre_snap else 'N/A'}. "
                f"Cause: {exc}"
            ) from exc
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _restore_db_file(self, snapshot_path: Path, target_path: Path) -> None:
        # Remove stale WAL/SHM sidecars before replacing main DB file
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(target_path) + suffix)
            if sidecar.exists():
                sidecar.unlink(missing_ok=True)
        shutil.copy2(snapshot_path, target_path)

    def checkpoint_all(self) -> dict[str, tuple[int, int, int]]:
        """Run PRAGMA wal_checkpoint(TRUNCATE) on both DBs for housekeeping."""
        out: dict[str, tuple[int, int, int]] = {}
        for label, ctx in (("catalog", self.catalog_db), ("user", self.user_db)):
            with ctx() as conn:
                row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                out[label] = (int(row[0]), int(row[1]), int(row[2])) if row else (0, 0, 0)
        return out

    def ensure_fts_rowid_aligned(self) -> None:
        """Repair legacy FTS identities once at startup, including missing/orphan rows."""
        with self.catalog_db() as conn:
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'catalog_fts'"
            ).fetchone():
                return
            drifted = conn.execute(
                "SELECT 1 FROM catalog_fts f LEFT JOIN catalog_items c ON c.id = f.rowid "
                "WHERE c.id IS NULL OR f.canonical_key IS NOT c.canonical_key LIMIT 1"
            ).fetchone() or conn.execute(
                "SELECT 1 FROM catalog_items c WHERE NOT EXISTS "
                "(SELECT 1 FROM catalog_fts f WHERE f.rowid = c.id) LIMIT 1"
            ).fetchone()
        if drifted:
            self.rebuild_fts()

    def rebuild_fts(self) -> int:
        """Rebuild catalog_fts index from catalog_items."""
        import json

        with self.catalog_db() as conn:
            conn.execute("DELETE FROM catalog_fts")
            rows = conn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, studio, series FROM catalog_items"
            ).fetchall()
            count = 0
            for r in rows:
                actors = " ".join(json.loads(r["actors_json"] or "[]"))
                tags = " ".join(json.loads(r["tags_json"] or "[]"))
                conn.execute(
                    "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        r["id"],
                        r["canonical_key"],
                        r["number"],
                        r["title"],
                        r["plot"],
                        actors,
                        tags,
                        r["studio"],
                        r["series"],
                    ),
                )
                count += 1
        return count
