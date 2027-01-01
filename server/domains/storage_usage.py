"""Storage accounting and allowlisted maintenance of AVera-managed files."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import tempfile
import zipfile
import zlib
from contextlib import closing
import shutil
import sqlite3
import stat
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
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
    "catalog_sources": "片源路径记录", "actors": "演员资料库", "item_actors": "影片演员关联",
    "subtitle_item": "字幕关联", "subtitle_owned": "已保存字幕索引", "history": "观看历史",
    "story_scripts": "视觉小说成稿", "app_settings": "系统设置", "media_palettes": "影片氛围色卡",

    # 片库、片源与刮削
    "catalog_comments": "影片评论缓存", "item_completeness": "资料完整度索引", "libraries": "媒体库设置",
    "video_fingerprints": "视频指纹索引", "duplicate_candidates": "疑似重复影片", "path_mappings": "路径映射",
    "catalog_metadata_changes": "影片资料变更记录", "retired_catalog_ids": "已停用的影片编号",
    "source_observations": "片源参数检测记录", "source_locations": "片源位置索引", "inventory_changes": "片库变更记录",
    "source_correction_ops": "片源纠错记录", "removed_review_sources": "已移除的待核对片源",
    "smart_groups": "智能分组", "group_members": "分组内影片", "local_copy_proofs": "本地副本校验记录",
    "learned_affix_rules": "已学习的文件名规则", "affix_rule_tombstones": "已停用的文件名规则",
    "scrape_triage_inbox": "刮削待核对条目", "scraper_source_health": "刮削源可用性记录",
    "rule_pack_versions": "规则包版本", "recycle_bin_records": "回收站记录", "task_logs": "任务日志",
    "pending_key_migrations": "待更新的影片编号", "schema_migrations": "数据库升级记录",

    # 演员与创作者
    "actor_name_keys": "演员姓名索引", "actor_credit_evidence": "参演资料来源", "actor_name_changes": "演员改名记录",
    "actor_identity_review": "待核对的演员身份", "actor_identity_merges": "演员合并记录",
    "actor_favorites": "收藏的演员", "actor_gallery": "演员相册", "actor_photos": "演员照片索引",
    "actor_photo_fingerprints": "演员照片指纹", "actor_photo_prewarm": "演员照片预加载记录",
    "actor_sns_links": "演员社交账号", "actor_source_ids": "演员站外编号", "creator_packs": "创作者资料包",
    "creator_blocklist": "已屏蔽的创作者", "creator_claim_batches": "创作者认领批次",
    "creator_exact_rules": "创作者匹配规则", "creator_discover_entries": "创作者发现记录",

    # 观看、收藏与搜索
    "favorites": "收藏的影片", "play_progress": "播放进度", "watch_later": "稍后观看",
    "history_versions": "观看历史版本", "stream_choice": "片源选择记录", "annotations": "影片批注",
    "user_ratings": "个人评分", "user_comments": "个人影评", "collections": "收藏夹",
    "collection_items": "收藏夹条目", "smart_collections": "智能收藏夹", "shorts_feedback": "短视频反馈",
    "moment_playlists": "片段播放列表", "moment_playlist_items": "播放列表片段",
    "search_history": "搜索历史", "search_alias": "搜索别名", "search_miss": "无结果的搜索记录",
    "name_variant": "名称变体", "name_pinyin": "名称拼音索引", "tier_snapshot": "榜单快照",
    "stats_daily": "每日观看统计", "stats_hour": "分时观看统计", "stats_heat": "观看热度统计",
    "stats_meta": "统计更新记录", "meta_override": "手动修改的影片资料", "cover_override": "自定义封面",
    "temp_cover": "临时封面", "facet_hidden": "隐藏的分类", "facet_rating": "分类评分", "self_facets": "自定义分类",

    # 画廊、字幕与视觉小说
    "visual_channels": "视觉主题频道", "gallery_runs": "画廊更新记录", "gallery_links": "画廊图片关联",
    "still_likes": "喜欢的剧照", "frame_picks": "精选画面", "highlight_scores": "精彩片段评分",
    "banner_ok": "可用横幅图缓存", "img_dims": "图片尺寸缓存", "plot_tag_aliases": "剧情标签别名",
    "subtitle_choice": "字幕选择记录", "subtitle_version": "字幕版本", "subtitle_sidecars": "外挂字幕索引",
    "subtitle_queue": "字幕处理队列", "subtitle_auto_tasks": "自动字幕任务", "subtitle_auto_plans": "自动字幕计划",
    "subtitle_progress": "字幕翻译进度", "story_chapter_voices": "章节配音", "reading_jobs": "视觉小说写作任务",
    "ai_stage_snapshots": "AI 展示快照", "llm_usage_log": "AI 调用记录",

    # 追更与订阅
    "radar_catalogue": "追更作品目录", "radar_card_media": "追更封面缓存", "radar_follows": "追更的演员",
    "radar_items": "追更条目", "radar_checks": "追更检查记录", "radar_subscriptions": "追更订阅",
    "radar_provider_health": "追更源可用性记录", "pq_titles": "订阅片名索引",
    "subscription_pool_items": "订阅池待选条目", "pool_channels": "订阅频道", "pool_deliveries": "订阅推送记录",
    "pool_sniff_checks": "订阅资源检查记录", "sniff_resources": "发现的资源链接", "sniff_scoped": "个人资源链接",
    "tombstone_ledger": "已跳过的作品", "short_drama_sources": "短剧来源", "short_drama_follows": "追更的短剧",
    "drama_boards": "剧集榜单", "drama_tracking": "追剧进度", "drama_library_follows": "片库追剧记录",

    # 个人作品与同步
    "personal_works": "个人作品记录", "personal_cast": "个人作品演员表", "personal_tags": "个人标签",
    "personal_updates": "个人资料更新记录", "personal_hidden_metadata": "个人隐藏的资料",
    "personal_source_checks": "个人片源检查记录", "work_origins": "作品来源", "work_decisions": "作品确认记录",
    "work_prior_choices": "作品历史选择", "work_review_cache": "作品核对缓存", "work_review_options": "作品核对选项",
    "work_unresolved": "待核对的作品", "work_issue_details": "作品问题详情", "work_sync_sources": "作品同步来源",
    "work_sync_entries": "作品同步条目", "work_sync_pending": "待同步的作品", "work_sync_undo": "作品同步撤销记录",

    # 入库与整理
    "ingest_pipeline_jobs": "入库任务记录", "ingest_flywheel_daily": "每日入库统计",
    "library_dir_mtimes": "媒体库目录更新时间", "cloud_dir_index": "云盘目录索引",
    "organize_policies": "整理规则", "organize_ledger": "整理记录", "local_copy_jobs": "本地复制任务",
    "local_copy_batches": "本地复制批次", "local_copy_interruptions": "本地复制中断记录",

    # 下载与取回
    "download_tasks": "下载任务记录", "download_accounts": "下载账号", "download_destinations": "下载目标目录",
    "download_routes": "下载分流规则", "download_receipts": "下载回执", "download_upgrade_permissions": "版本升级下载授权",
    "download_selection_permissions": "订阅池下载授权", "download_confirmations": "下载确认记录",
    "download_saved_links": "已保存的下载链接", "download_places": "下载位置名称", "download_folder_rules": "下载目录规则",
    "download_intents": "下载请求", "download_receiver_pins": "下载接收端绑定", "download_inboxes": "下载接收目录",
    "download_matches": "下载匹配记录", "download_order_routes": "下载订单去向", "download_batch_choices": "批量下载选择",
    "download_target_changes": "下载目标变更记录", "download_recoveries": "下载恢复记录",
    "download_observations": "下载状态记录", "download_queue_evidence": "下载队列核对记录",
    "download_cancel_requests": "下载取消请求", "download_inventory_reviews": "下载清单核对记录",
    "download_inventory_cursor": "下载清单检查进度", "download_rotation_rules": "下载轮换规则",
    "download_lane_samples": "下载通道状态记录", "download_rotations": "下载轮换记录",
    "download_stop_evidence": "下载停止核对记录",

    # 账号与系统
    "users": "用户账号", "user_preferences": "个人偏好", "device_sessions": "设备登录记录",
    "scoped_tokens": "访问授权记录", "cast_tokens": "投屏授权记录", "login_attempts": "登录尝试记录",
    "qr_login_sessions": "扫码登录记录", "backup_history": "备份历史", "legacy_ext_records": "旧版扩展资料",
    "caretaker_jobs": "管家任务", "caretaker_runs": "管家运行记录", "caretaker_incidents": "管家异常记录",
    "assistant_changes": "助手更改记录", "plugin_registry": "插件列表",
}


def linked(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


# One bounded, atomic, display-only snapshot. Never use it to choose files for deletion.
_REPORT_NAME = "storage-report-v1.json"
_REPORT_LIMIT = 256 * 1024


def load_report(root: Path) -> dict | None:
    path = root / _REPORT_NAME
    try:
        if linked(path) or not path.is_file() or path.stat().st_size > _REPORT_LIMIT:
            return None
        data = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(data, dict) or not data.get("ok"):
            return None
        measured = dt.datetime.fromisoformat(data["measured_at"].replace("Z", "+00:00"))
        age = dt.datetime.now(dt.timezone.utc) - measured
        if not dt.timedelta() <= age <= dt.timedelta(days=7):
            return None
        if not all(isinstance(data[name], list) and all(isinstance(v, dict) for v in data[name])
                   for name in ("groups", "blocks", "kinds")):
            return None
        if not all(isinstance(g.get("sub_items"), list) and all(isinstance(v, dict) for v in g["sub_items"])
                   for g in data["groups"]):
            return None
        if not isinstance(data["total_mb"], (float, int)) or not isinstance(data["db_breakdown"], dict):
            return None
        return data
    except (OSError, KeyError, AttributeError, ValueError, TypeError, RecursionError):
        return None


def save_report(root: Path, report: dict) -> None:
    raw = json.dumps(report, ensure_ascii=False).encode("utf8")
    if len(raw) > _REPORT_LIMIT:
        return
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix=".storage-") as scratch:
            path = Path(scratch) / _REPORT_NAME
            path.write_bytes(raw)
            path.replace(root / _REPORT_NAME)
    except OSError:
        logging.getLogger(__name__).warning("Storage report persistence unavailable")


def _by_inode(entries):
    """Read nearby inodes together on NAS. Never materialize a whole large directory."""
    if os.name != "posix":
        yield from entries
        return
    while batch := list(islice(entries, 2048)):
        try:
            batch.sort(key=lambda entry: entry.inode())
        except OSError:
            pass  # A disappearing entry is handled by the per-file checks below.
        yield from batch


def report_stem(value: str) -> str:
    """Avoid building a Path for every ordinary artwork name during a report."""
    leaf = value.rsplit("/", 1)[-1]
    if (not leaf or leaf.startswith(".") or leaf.endswith(".")
            or ":" in value or "\\" in value or value.startswith("//")):
        return Path(value).stem
    return leaf.rpartition(".")[0] or leaf


def _resource_branch(folder, relative, refs, stems, shards=None):
    protected = protected_count = expendable = expendable_count = 0
    stack = [(folder, relative)]
    while stack:
        path, prefix = stack.pop()
        if linked(path):
            continue
        try:
            with os.scandir(path) as entries:
                for entry in _by_inode(entries):
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            child = (Path(entry.path), prefix + entry.name + "/")
                            (shards if shards is not None else stack).append(child)
                        elif entry.is_file(follow_symlinks=False):
                            size = entry.stat(follow_symlinks=False).st_size
                            rel = (prefix + entry.name).replace("\\", "/").lower()
                            if rel in refs or report_stem(entry.name).lower() in stems:
                                protected += size
                                protected_count += 1
                            else:
                                expendable += size
                                expendable_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return protected, protected_count, expendable, expendable_count


def resource_totals(root, refs, stems):
    """One walk per shard, two lanes at most. No assumptions about in-place file changes."""
    shards = []
    totals = list(_resource_branch(root, "", refs, stems, shards))

    def scan(branch):
        return _resource_branch(*branch, refs, stems)

    def add(result):
        for i, amount in enumerate(result):
            totals[i] += amount

    if len(shards) < 8:
        for branch in shards:
            add(scan(branch))
    else:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="storage-art") as workers:
            for offset in range(0, len(shards), 32):
                for result in workers.map(scan, shards[offset:offset + 32]):
                    add(result)
    return dict(zip(("ref_bytes", "ref_files", "cache_bytes", "cache_files"), totals))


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


def valid_hot_backup(path: Path) -> bool:
    """Only count a backup after checking the manifest and its actual SQLite payload."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if names.count("manifest.json") != 1 or names.count("user.db") != 1:
                return False
            meta = json.loads(archive.read("manifest.json"))
            if not isinstance(meta, dict) or meta.get("format") != "avera.hotbackup.v1":
                return False
            with tempfile.TemporaryDirectory() as tmp:
                db = Path(tmp) / "user.db"
                with archive.open("user.db") as src, db.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                with closing(sqlite3.connect(db.as_uri() + "?immutable=1&mode=ro", uri=True)) as conn:
                    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='favorites'").fetchone()
                                and conn.execute("PRAGMA quick_check").fetchone() == ("ok",))
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error, sqlite3.Error):
        return False


def trim_zips(root: Path, keep: int = 3, *, automatic=False) -> tuple[list[Path], int, int]:
    if linked(root) or not root.is_dir():
        return [], 0, 0
    archives = [p for p in root.iterdir()
                if p.name.lower().startswith("avera_hot_") and p.suffix.lower() == ".zip"
                and not linked(p) and p.is_file()]
    if automatic and len(archives) <= keep:
        return [], 0, 0
    archives.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    valid = [p for p in archives if valid_hot_backup(p)]
    return valid[keep:], min(len(valid), keep), len(archives) - len(valid)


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
