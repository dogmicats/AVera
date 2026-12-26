"""AVera starter action plugin inheriting legacy single-source `local_delete` with strict safety boundaries."""

from __future__ import annotations

import errno
import json
import os
import shutil
from pathlib import Path
from typing import Any


def _allowed_roots(cfg: dict[str, Any]) -> list[Path]:
    raw = str(cfg.get("writable_roots") or "").strip()
    roots: list[Path] = []
    for part in raw.split(","):
        p = part.strip()
        if p:
            try:
                roots.append(Path(p).resolve())
            except OSError:
                continue
    return roots


def _is_strictly_under(path: Path, roots: list[Path]) -> Path | None:
    try:
        resolved = path.resolve()
    except OSError:
        return None
    for r in roots:
        if resolved != r and r in resolved.parents:
            return r
    return None


def setup(api: Any) -> None:
    def preview_delete(payload: dict[str, Any]) -> dict[str, Any]:
        ck = str(payload.get("canonical_key") or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        roots = _allowed_roots(api.config)
        allow_folder = bool(api.config.get("allow_folder_delete", False))
        with api.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT s.id, s.library_key, s.provider, s.file_path, s.file_size, s.is_online "
                "FROM catalog_sources s JOIN catalog_items c ON c.id = s.item_id WHERE c.canonical_key = ?",
                (ck,),
            ).fetchall()

        sources_out: list[dict[str, Any]] = []
        for r in rows:
            fp = Path(str(r["file_path"] or ""))
            matched_root = _is_strictly_under(fp, roots) if r["file_path"] else None
            can_file = bool(r["provider"] == "local" and fp.is_file() and matched_root is not None)
            reason = ""
            if r["provider"] != "local":
                reason = f"仅允许本地文件（当前为 {r['provider']}）"
            elif not roots:
                reason = "尚未在插件配置中填写允许清理的根目录白名单（writable_roots）"
            elif matched_root is None:
                reason = "文件路径不在允许清理的白名单根目录之下"
            elif not fp.is_file():
                reason = "源文件不存在或已离线"

            can_folder = bool(can_file and allow_folder and fp.parent != matched_root)
            sources_out.append({
                "source_id": int(r["id"]),
                "library_key": r["library_key"],
                "file_path": str(fp),
                "file_size": int(r["file_size"] or 0),
                "can_delete_file": can_file,
                "can_delete_folder": can_folder,
                "reason": reason or "允许安全清理",
            })
        return {"canonical_key": ck, "sources": sources_out, "use_recycle_bin": bool(api.config.get("use_recycle_bin", True))}

    def delete_source(payload: dict[str, Any]) -> dict[str, Any]:
        source_id = int(payload.get("source_id") or 0)
        confirm = bool(payload.get("confirm", False))
        mode = str(payload.get("mode") or "file").strip().lower()
        if not source_id:
            raise ValueError("缺少 source_id")
        if not confirm:
            return {"applied": False, "requires_confirm": True, "detail": "请先预览并传入 confirm=true 二次确认后执行。"}
        roots = _allowed_roots(api.config)
        if not roots:
            raise PermissionError("插件 writable_roots 白名单为空，已拒绝执行删除。")

        with api.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT s.id, s.provider, s.file_path, c.canonical_key "
                "FROM catalog_sources s JOIN catalog_items c ON c.id = s.item_id WHERE s.id = ?",
                (source_id,),
            ).fetchone()
        if not row:
            raise FileNotFoundError(f"副本 #{source_id} 不存在")
        if row["provider"] != "local":
            raise PermissionError(f"拒绝清理非本地副本：{row['provider']}")

        fp = Path(str(row["file_path"] or ""))
        matched_root = _is_strictly_under(fp, roots)
        if matched_root is None:
            raise PermissionError("目标文件不在 writable_roots 白名单之下，已拦截。")
        if not fp.is_file():
            raise FileNotFoundError(f"文件不存在：{fp}")

        use_recycle = bool(api.config.get("use_recycle_bin", True))
        recycled_to = ""
        try:
            if use_recycle:
                rdir = matched_root / ".avera_recycle"
                rdir.mkdir(parents=True, exist_ok=True)
                dst = rdir / f"{row['canonical_key']}_{source_id}_{fp.name}"
                os.replace(fp, dst)
                recycled_to = str(dst)
            else:
                fp.unlink()
            if mode == "folder" and bool(api.config.get("allow_folder_delete", False)):
                if fp.parent != matched_root and not any(fp.parent.iterdir()):
                    fp.parent.rmdir()
        except OSError as exc:
            if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                raise PermissionError(f"磁盘为只读挂载（:ro）或无写权限，已安全拦截：{exc}") from exc
            raise

        now = api.now_iso()
        with api.db.catalog_db() as cconn:
            cconn.execute("UPDATE catalog_sources SET is_online = 0, updated_at = ? WHERE id = ?", (now, source_id))
        with api.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                "VALUES('local_delete', 'delete_audit', ?, ?, ?) "
                "ON CONFLICT(ext_name, table_name, record_key) DO UPDATE SET payload_json=excluded.payload_json, migrated_at=excluded.migrated_at",
                (
                    f"src:{source_id}",
                    json.dumps({"canonical_key": row["canonical_key"], "src": str(fp), "recycled_to": recycled_to}, ensure_ascii=False),
                    now,
                ),
            )
        return {"applied": True, "source_id": source_id, "canonical_key": row["canonical_key"], "recycled_to": recycled_to}

    api.register_action("preview_delete", preview_delete)
    api.register_action("delete_source", delete_source)
