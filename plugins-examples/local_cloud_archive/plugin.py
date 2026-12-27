"""Local + Cloud Dual-Backup & Archive Wash-Exemption Plugin.

Demonstrates AVera's 6-slot plugin architecture end-to-end:
  1. `api.register_wash_filter(...)`: Automatically protects local+cloud backup pairs, archive directories,
     and user-archived films from appearing as wash-deletion candidates.
  2. `api.register_action("archive_film" / "unarchive_film")`: Adds 1-click archive actions into DetailPage's
     "More" menu, optionally moving the cloud copy into `cloud_archive_dir` (gracefully handling `:ro` mounts).
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
from typing import Any

_LEDGER_KEY = "plugin_local_cloud_archive_keys"


def _load_archived_keys(db: Any) -> dict[str, dict[str, Any]]:
    try:
        with db.user_db() as uconn:
            row = uconn.execute("SELECT value_json FROM app_settings WHERE key = ?", (_LEDGER_KEY,)).fetchone()
        if row and row["value_json"]:
            data = json.loads(row["value_json"])
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_archived_keys(db: Any, data: dict[str, dict[str, Any]], now_iso: str) -> None:
    with db.user_db() as uconn:
        uconn.execute(
            "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (_LEDGER_KEY, json.dumps(data, ensure_ascii=False), now_iso),
        )


def _move_new(src: Path, dst: Path) -> None:
    if os.name == "nt":
        src.rename(dst)  # Windows refuses an existing destination.
        return
    # Reserve the name before renaming on platforms where rename overwrites.
    with dst.open("xb") as reserved:
        identity = os.fstat(reserved.fileno())
    try:
        src.replace(dst)
    except OSError:
        if dst.exists() and os.path.samestat(identity, dst.lstat()) and dst.stat().st_size == 0:
            dst.unlink()
        raise


def setup(api: Any) -> None:
    def filter_wash_groups(groups: list[dict[str, Any]]) -> dict[str, str]:
        cfg = api.config or {}
        protect_cross = bool(cfg.get("protect_cross_storage_backups", True))
        raw_kw = str(cfg.get("archive_library_keywords", "归档,archive,备份") or "")
        keywords = [k.strip().lower() for k in raw_kw.split(",") if k.strip()]
        archived = _load_archived_keys(api.db)

        protected: dict[str, str] = {}
        for g in groups:
            ck = str(g.get("canonical_key") or "").strip()
            if not ck:
                continue
            if ck in archived:
                protected[ck] = "已手动归档保护（备份归档插件）"
                continue
            all_sources = []
            if isinstance(g.get("keep_best"), dict):
                all_sources.append(g["keep_best"])
            all_sources.extend(g.get("redundant") or [])
            if keywords:
                hit_kw = False
                for s in all_sources:
                    hay = f"{s.get('library_name') or ''} {s.get('library_key') or ''} {s.get('file_path') or ''}".lower()
                    if any(kw in hay for kw in keywords):
                        hit_kw = True
                        break
                if hit_kw:
                    protected[ck] = "归档/备份目录自动豁免洗版"
                    continue
            if protect_cross and bool(g.get("is_cross_storage_backup")):
                protected[ck] = "本地+网盘双份备份自动豁免洗版"
        return protected

    def archive_film(payload: dict[str, Any]) -> dict[str, Any]:
        ck = str(payload.get("canonical_key") or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        cfg = api.config or {}
        target_dir_raw = str(cfg.get("cloud_archive_dir") or "").strip()
        now = api.now_iso()

        archived = _load_archived_keys(api.db)
        move_note = ""
        moved_to = ""

        if target_dir_raw:
            with api.db.catalog_db() as cconn:
                item = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()
                cloud_srcs = []
                if item:
                    for s in cconn.execute(
                        "SELECT cs.id, cs.file_path, cs.library_key, l.config_json, l.provider, l.read_only "
                        "FROM catalog_sources cs LEFT JOIN libraries l ON l.library_key = cs.library_key "
                        "WHERE cs.item_id = ? AND cs.is_online = 1",
                        (int(item["id"]),),
                    ).fetchall():
                        lcfg = json.loads(s["config_json"] or "{}")
                        if bool(lcfg.get("is_cloud_mount")) or str(s["provider"] or "") == "strm":
                            cloud_srcs.append(dict(s))
                if len(cloud_srcs) > 1:
                    move_note = "；有多个网盘副本，仅标记归档，未移动文件"
                elif cloud_srcs and cloud_srcs[0]["read_only"] != 0:
                    move_note = "；来源库只读，仅标记归档，未移动文件"
                elif cloud_srcs:
                    src = cloud_srcs[0]
                    orig = Path(str(src["file_path"] or ""))
                    dst_dir = Path(target_dir_raw)
                    dst = dst_dir / orig.name
                    try:
                        if not dst_dir.is_absolute() or not orig.is_absolute() or orig.is_symlink():
                            move_note = "；请核对来源和归档目录，仅标记归档，未移动文件"
                        elif orig.is_file() and str(orig) != str(dst):
                            dst_dir.mkdir(parents=True, exist_ok=True)
                            _move_new(orig, dst)
                            moved_to = str(dst).replace("\\", "/")
                            cconn.execute(
                                "UPDATE catalog_sources SET file_path = ?, updated_at = ? WHERE id = ?",
                                (moved_to, now, int(src["id"])),
                            )
                            move_note = f"；网盘副本已移至 {moved_to}"
                        else:
                            move_note = f"；目标路径：{dst}"
                    except FileExistsError:
                        move_note = "；归档目录已有同名文件，仅标记归档，未覆盖文件"
                    except OSError as exc:
                        if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.EXDEV):
                            move_note = f"；网盘目录为只读挂载未移动文件，建议手动移至 {dst}"
                        else:
                            move_note = f"；移动网盘副本未完成（{exc}）"

        archived[ck] = {"archived_at": now, "moved_to": moved_to}
        _save_archived_keys(api.db, archived, now)
        return {
            "ok": True,
            "canonical_key": ck,
            "archived": True,
            "moved_to": moved_to,
            "summary": ("已归档并移动网盘副本" if moved_to else
                        "已标记归档，网盘文件未移动" if target_dir_raw else "已标记归档，洗版时会跳过"),
            "message": f"已归档「{ck}」并加入洗版豁免保护{move_note}",
        }

    def unarchive_film(payload: dict[str, Any]) -> dict[str, Any]:
        ck = str(payload.get("canonical_key") or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        now = api.now_iso()
        archived = _load_archived_keys(api.db)
        existed = archived.pop(ck, None) is not None
        _save_archived_keys(api.db, archived, now)
        return {
            "ok": True,
            "canonical_key": ck,
            "archived": False,
            "message": f"已取消「{ck}」的归档标记" if existed else f"「{ck}」原本未在归档清单中",
        }

    api.register_wash_filter(filter_wash_groups)
    api.register_action("archive_film", archive_film)
    api.register_action("unarchive_film", unarchive_film)
