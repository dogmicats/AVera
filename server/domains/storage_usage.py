"""Storage accounting and allowlisted maintenance of AVera-managed files."""
from __future__ import annotations

import shutil
import sqlite3
import stat
from collections import Counter
from pathlib import Path

from server.db.connection import DatabaseManager

MIB = 1024 * 1024
DERIVED = (
    "live_covers", "live_portraits", "home-previews", "portrait_cache", "portrait_analysis",
    "vhash_previews", "story_clips", "gifs", "frame_posters", "creator_discover",
)
LABELS = {
    "scrape_raw_cache": "刮削原始网页缓存", "plot_tags": "剧情标签词库", "media_plot_tags": "剧情标签索引",
    "media_chapters": "影片章节拆解", "still_embeddings": "剧照视觉向量", "still_attrs": "剧照视觉属性",
    "catalog_items": "影片主目录", "catalog_fts": "全文搜索索引", "translation_cache": "中文翻译缓存",
    "catalog_sources": "片源路径记录", "actors": "演员资料", "item_actors": "影片演员关联",
    "subtitle_item": "字幕关联", "subtitle_owned": "本地字幕记录", "history": "观看历史",
    "story_scripts": "故事脚本", "app_settings": "系统设置", "media_palettes": "影片配色",
}


def linked(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def active_files(db: DatabaseManager, *, catalog_only: bool = False):
    for base in ([db.catalog_path] if catalog_only else [db.catalog_path, db.user_path]):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = base.with_name(base.name + suffix)
            if not linked(path) and path.is_file():
                yield path


def stale_backups(root: Path):
    # Only direct deployment artifacts. Never descend into offline data such as r18dev.
    for path in root.iterdir():
        if linked(path):
            continue
        if path.name.startswith("pre_deploy_bak_") and path.is_dir() and not path.is_mount():
            yield path
        elif ".bak" in path.name.lower() and path.is_file():
            yield path


def trim_zips(root: Path) -> tuple[list[Path], int]:
    if linked(root) or not root.is_dir():
        return [], 0
    archives = [p for p in root.iterdir() if p.suffix.lower() == ".zip" and not linked(p) and p.is_file()]
    archives.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    return archives[3:], min(len(archives), 3)


def remove_files(roots, *, cutoff: float | None = None, prune: bool = False) -> tuple[int, int, int]:
    """Do not follow links, Windows junctions, or nested mounts. Count successful unlinks only."""
    freed = removed = failed = 0

    def visit(path: Path):
        nonlocal freed, removed, failed
        if linked(path):
            return
        try:
            if path.is_dir():
                if path.is_mount():
                    return
                for child in path.iterdir():
                    visit(child)
                if prune:
                    path.rmdir()
            elif path.is_file():
                info = path.stat()
                if cutoff is None or info.st_mtime < cutoff:
                    path.unlink()
                    removed += 1
                    if info.st_nlink == 1:
                        freed += info.st_size
        except OSError:
            failed += 1

    for path in roots:
        visit(path)
    return freed, removed, failed


def breakdown(conn: sqlite3.Connection) -> tuple[dict, int, int]:
    total = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
    parents = dict(conn.execute("SELECT name,tbl_name FROM sqlite_master WHERE type IN ('table','index')"))
    sizes = Counter()
    estimated = False
    try:
        for name, size in conn.execute("SELECT name, pgsize FROM dbstat WHERE aggregate=1"):
            table = parents.get(name, name)
            if table.startswith("catalog_fts_"):
                table = "catalog_fts"
            if not table.startswith("sqlite_") and table in parents:
                sizes[table] += size
    except sqlite3.OperationalError as exc:
        if "no such table: dbstat" not in str(exc) and "no such column: aggregate" not in str(exc):
            raise
        estimated = True

    def rows(table):
        quoted = table.replace('"', '""')
        return conn.execute(f'SELECT count(*) FROM "{quoted}"').fetchone()[0]

    raw = "scrape_raw_cache"
    raw_rows = rows(raw) if raw in parents else 0
    if estimated:
        # Bound payload reads on SQLite builds without dbstat. Other tables expose counts only.
        if raw_rows:
            avg = conn.execute(
                "SELECT avg(n) FROM (SELECT length(CAST(payload_json AS BLOB)) n FROM scrape_raw_cache LIMIT 32)"
            ).fetchone()[0]
            sizes[raw] = min(total, int(avg * raw_rows))
        for name in LABELS.keys() & parents.keys():
            sizes.setdefault(name, 0)
    tables = [
        {"name": name, "label": LABELS.get(name, name), "used_mb": round(size / MIB, 2), "rows": rows(name)}
        for name, size in sizes.most_common(10)
    ]
    return ({"total_mb": round(total / MIB, 2), "tables": tables, "estimated": estimated},
            sizes[raw] if raw_rows else 0, raw_rows)


def clear_scrape_cache(db: DatabaseManager) -> dict:
    def on_disk():
        total = 0
        for path in active_files(db, catalog_only=True):
            try:
                total += path.stat().st_size
            except FileNotFoundError:
                continue  # Another connection closed the last WAL handle.
        return total

    before = on_disk()
    deleted = None
    try:
        with db.catalog_db() as conn:
            # Leave room for the rebuild and its journal before committing the deletion.
            if shutil.disk_usage(db.db_dir).free < 2 * before:
                raise ValueError("可用空间不足，暂不能压缩片库，请先清理其他缓存。")
            deleted_rows = conn.execute("DELETE FROM scrape_raw_cache").rowcount
        deleted = deleted_rows
        # Separate autocommit connection: VACUUM may not run inside a transaction.
        with db.catalog_db() as conn:
            conn.execute("VACUUM")
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise sqlite3.OperationalError("busy checkpoint")
    except sqlite3.Error:
        message = ("原始网页缓存未清除，请稍后重试。" if deleted is None else
                   "已清除原始网页缓存，数据库空间尚未完全回收，请在片库空闲时重试。")
        return {"ok": False, "error": message, "removed_rows": deleted or 0, "freed_mb": 0.0}
    return {"ok": True, "removed_rows": deleted, "freed_mb": round(max(0, before - on_disk()) / MIB, 2)}
