"""AVera starter action plugin inheriting legacy single-source `local_delete` with strict safety boundaries."""

from __future__ import annotations

import errno
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _allowed_roots(cfg: dict[str, Any]) -> list[Path]:
    raw = str(cfg.get("writable_roots") or "").strip()
    roots: list[Path] = []
    for part in raw.split(","):
        p = part.strip()
        if p and Path(p).is_absolute():
            try:
                root = Path(p).resolve(strict=True)
                if root.is_dir() and root != root.parent:
                    roots.append(root)
            except OSError:
                continue
    return roots


def _is_strictly_under(path: Path, roots: list[Path]) -> Path | None:
    if not path.is_absolute() or path.is_symlink():
        return None
    try:
        resolved = path.resolve()
    except OSError:
        return None
    for r in roots:
        if resolved != r and r in resolved.parents:
            return r
    return None


def _identity(row: Any, canonical_key: str, path: Path, use_recycle: bool) -> dict[str, Any]:
    resolved = path.resolve(strict=True)
    stat = resolved.stat()
    return {
        "source_id": int(row["id"]), "canonical_key": canonical_key,
        "library_key": row["library_key"], "file_path": str(resolved),
        "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
        "dev": stat.st_dev, "ino": stat.st_ino, "use_recycle_bin": use_recycle,
    }


def setup(api: Any) -> None:
    def preview_delete(payload: dict[str, Any]) -> dict[str, Any]:
        ck = str(payload.get("canonical_key") or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        roots = _allowed_roots(api.config)
        allow_folder = bool(api.config.get("allow_folder_delete", False))
        use_recycle = bool(api.config.get("use_recycle_bin", True))
        with api.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT s.id, s.library_key, s.provider, s.file_path, s.file_size, s.is_online, l.read_only "
                "FROM catalog_sources s JOIN catalog_items c ON c.id = s.item_id "
                "LEFT JOIN libraries l ON l.library_key=s.library_key WHERE c.canonical_key = ?",
                (ck,),
            ).fetchall()

        sources_out: list[dict[str, Any]] = []
        for r in rows:
            fp = Path(str(r["file_path"] or ""))
            matched_root = _is_strictly_under(fp, roots) if r["file_path"] else None
            can_file = bool(r["provider"] == "local" and r["read_only"] == 0 and matched_root and fp.is_file())
            reason = ""
            if r["provider"] != "local":
                reason = f"仅允许本地文件（当前为 {r['provider']}）"
            elif r["read_only"] != 0:
                reason = "来源库只读或已移除，不能清理文件"
            elif not roots:
                reason = "请先在插件设置里选择允许清理的本地目录"
            elif matched_root is None:
                reason = "文件路径不在允许清理的白名单根目录之下"
            elif not fp.is_file():
                reason = "源文件不存在或已离线"

            identity = None
            if can_file:
                try:
                    identity = _identity(r, ck, fp, use_recycle)
                except OSError:
                    can_file = False
                    reason = "无法读取源文件，请重新预览"
            can_folder = bool(can_file and allow_folder and fp.parent != matched_root)
            item = {
                "source_id": int(r["id"]),
                "library_key": r["library_key"],
                "file_path": str(fp),
                "file_size": identity["size"] if identity is not None else int(r["file_size"] or 0),
                "can_delete_file": can_file,
                "can_delete_folder": can_folder,
                "reason": reason or "允许安全清理",
            }
            if identity is not None:
                token = uuid.uuid4().hex + uuid.uuid4().hex
                now = datetime.now(timezone.utc)
                with api.db.user_db() as uconn:
                    uconn.execute(
                        "DELETE FROM legacy_ext_records WHERE ext_name='local_delete' "
                        "AND table_name='preview_token' AND migrated_at <= ?", (now.isoformat(),),
                    )
                    uconn.execute(
                        "INSERT INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                        "VALUES('local_delete', 'preview_token', ?, ?, ?)",
                        (token, json.dumps(identity, ensure_ascii=False), (now + timedelta(minutes=15)).isoformat()),
                    )
                item["preview_token"] = token
            sources_out.append(item)
        eligible = sum(s["can_delete_file"] for s in sources_out)
        if eligible:
            summary = f"有 {eligible} 个本地副本可清理。到「文件与版本」选择具体文件。"
        elif not roots:
            summary = "请先在插件设置里填写允许清理的本地目录。"
        else:
            summary = "当前没有符合清理条件的本地副本。"
        return {"canonical_key": ck, "sources": sources_out, "summary": summary,
                "use_recycle_bin": use_recycle}

    def delete_source(payload: dict[str, Any]) -> dict[str, Any]:
        source_id = int(payload.get("source_id") or 0)
        confirm = payload.get("confirm") is True
        mode = str(payload.get("mode") or "file").strip().lower()
        if not source_id:
            raise ValueError("缺少 source_id")
        if not confirm:
            return {"applied": False, "requires_confirm": True, "detail": "请先预览并传入 confirm=true 二次确认后执行。"}
        token = str(payload.get("preview_token") or "")
        retry_message = "预览已失效或文件、设置发生变化，请重新预览后再试。"
        if not token:
            raise ValueError(retry_message)
        # Claim and commit before inspecting the file. Concurrent requests cannot
        # both use the same preview, even if a later check or move fails.
        with api.db.user_db() as uconn:
            uconn.execute("BEGIN IMMEDIATE")
            saved = uconn.execute(
                "SELECT payload_json, migrated_at FROM legacy_ext_records WHERE ext_name='local_delete' "
                "AND table_name='preview_token' AND record_key=?", (token,),
            ).fetchone()
            if saved:
                uconn.execute(
                    "DELETE FROM legacy_ext_records WHERE ext_name='local_delete' "
                    "AND table_name='preview_token' AND record_key=?", (token,),
                )
        if not saved or saved["migrated_at"] <= datetime.now(timezone.utc).isoformat():
            raise ValueError(retry_message)
        try:
            expected = json.loads(saved["payload_json"])
        except (TypeError, ValueError):
            raise ValueError(retry_message) from None
        if not isinstance(expected, dict) or expected.get("source_id") != source_id:
            raise ValueError(retry_message)
        roots = _allowed_roots(api.config)
        if not roots:
            raise PermissionError(retry_message)

        with api.db.catalog_db() as cconn:
            cconn.execute("BEGIN IMMEDIATE")
            row = cconn.execute(
                "SELECT s.id, s.library_key, s.provider, s.file_path, c.canonical_key, l.read_only "
                "FROM catalog_sources s JOIN catalog_items c ON c.id = s.item_id "
                "LEFT JOIN libraries l ON l.library_key=s.library_key WHERE s.id = ?",
                (source_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError(retry_message)
            if row["read_only"] != 0:
                raise PermissionError(retry_message)
            if row["provider"] != "local":
                raise PermissionError(retry_message)

            fp = Path(str(row["file_path"] or ""))
            matched_root = _is_strictly_under(fp, roots)
            if matched_root is None:
                raise PermissionError(retry_message)
            if not fp.is_file():
                raise FileNotFoundError(retry_message)

            use_recycle = bool(api.config.get("use_recycle_bin", True))
            try:
                current = _identity(row, row["canonical_key"], fp, use_recycle)
            except OSError:
                raise FileNotFoundError(retry_message) from None
            if current != expected:
                raise ValueError(retry_message)
            recycled_to = ""
            try:
                if use_recycle:
                    rdir = matched_root / ".avera_recycle"
                    rdir.mkdir(parents=True, exist_ok=True)
                    if rdir.is_symlink() or rdir.resolve() != rdir:
                        raise PermissionError("回收站必须在允许清理的目录内。")
                    # Repeated imports can reuse a source ID. Keep earlier recoverable copies.
                    dst = rdir / f"{source_id}_{uuid.uuid4().hex}_{fp.name}"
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
