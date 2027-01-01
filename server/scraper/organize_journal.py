"""Write-ahead, per-source file manifests. Keep completed actions reversible."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import uuid

from server.db.connection import utc_now_iso
from server.providers.base import canonical_source_path
from .organize_guard import Scope, require, safe, stamp
from .organize_export import file_data
from .cloud_move import move_new

MOVE = {"move", "rename"}
MAX_HISTORY = 256 * 1024 * 1024


def _guard(scope, record):
    live = Scope(scope.service, scope.key)
    live.assert_write()
    require(live.cloud == bool(record.get("cloud_revision")), "存储类型已变化，请重新预览。")
    if live.cloud:
        require(live.revision == record["cloud_revision"], "网盘权限已变更，请重新核对批次。")
        live.validate_cloud(record["files"])
    require(live.identity == record["root"], "片库路径或挂载身份变化，请核对。")
    live.idle(record)
    return live


def _save(scope, record, status="pending", error=""):
    payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    with scope.service.db.user_db() as db:
        db.execute("UPDATE organize_ledger SET created_files_json=?,status=?,error=? WHERE id=?",
                   (payload, status, error, record["id"]))


def _sync(scope, record, restore=False):
    src, dst = record["src"], record["dst"]
    if src == dst or record["mode"] not in MOVE:
        return
    old, new = (dst, src) if restore else (src, dst)
    key = record["canonical_key"]
    with scope.service.db.catalog_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM catalog_sources WHERE id=? AND library_key=? AND item_id=?",
                         (record["source_id"], scope.key, record["item_id"])).fetchone()
        require(row and Path(row["file_path"]) in (Path(old), Path(new)), "数据库片源已变化，请检查整理记录。")
        if Path(row["file_path"]) != Path(new):
            db.execute("UPDATE catalog_sources SET file_path=?,external_id=?,updated_at=? WHERE id=?",
                       (record["old_path"] if restore else canonical_source_path(new),
                        record["external_id"] if restore else canonical_source_path(new),
                        utc_now_iso(), record["source_id"]))
        if scope.cloud:
            updated = db.execute("SELECT * FROM catalog_sources WHERE id=?", (record["source_id"],)).fetchone()
            library = db.execute("SELECT * FROM libraries WHERE library_key=?", (scope.key,)).fetchone()
    with scope.service.db.user_db() as db:
        if scope.cloud:
            # Only a receipt that matched before this exact move can follow the file.
            from server.downloads import inboxes, reconcile
            root = dict(digest=inboxes.digest(library["id"], scope.key, library["root_path"], library["provider"]))
            for task in db.execute("""SELECT t.*,r.evidence FROM download_tasks t
                JOIN download_inventory_reviews r ON r.task_id=t.task_id AND r.user_id=t.user_id
                WHERE r.status='archived' AND r.source_id=? AND r.item_id=? AND t.issue='owned_unconfirmed'
                AND t.state='completed'""", (record["source_id"],record["item_id"])).fetchall():
                if task["evidence"] == reconcile._fingerprint(task, row, root):
                    db.execute("UPDATE download_inventory_reviews SET evidence=? WHERE task_id=? AND evidence=?",
                               (reconcile._fingerprint(task, updated, root), task["task_id"], task["evidence"]))
        for op in record["files"]:
            if op["kind"] == "subtitle" and op["mode"] in MOVE:
                before, after = op["src"], op["dst"]
                if restore:
                    before, after = after, before
                db.execute("UPDATE subtitle_choice SET subtitle_id=?,updated_at=? WHERE canonical_key=? "
                           "AND subtitle_id IN (?,?)", (after, utc_now_iso(), key, before, canonical_source_path(before)))


def _publish(out, data):
    out.write(data)
    out.flush()
    os.fsync(out.fileno())


def _copy(scope, record, src, out):
    expected = hashlib.sha256()
    with src.open("rb") as inp:
        count = 0
        while chunk := inp.read(2**20):
            if count % 32 == 0:
                _guard(scope, record)
            expected.update(chunk)
            out.write(chunk)
            count += 1
        out.flush()
        os.fsync(out.fileno())
    return expected.hexdigest()


def _check_src(scope, op):
    src = scope.path(op["src"])
    require(stamp(src, content=op["kind"] != "video") == op["proof"], "源文件或附件已变动。")
    return src


def _stage(scope, record, op, *, src=None, data=None, restoring=False):
    """Own an exclusive file and journal its identity before the first payload byte."""
    temp = scope.path(Path(op["dst"]).with_name(".avera-" + uuid.uuid4().hex + ".tmp"))
    with temp.open("xb") as out:
        st = os.fstat(out.fileno())
        proof = {"path": str(temp), "id": [st.st_dev, st.st_ino]}
        require(st.st_ino and stamp(temp)[:2] == proof["id"], "存储不提供稳定的文件标识。")
        if src is None:
            proof["digest"] = hashlib.sha256(data).hexdigest()
        op["partial"] = proof
        _save(scope, record, "restoring" if restoring else "pending")
        if src:
            digest = _copy(scope, record, src, out)
        else:
            _publish(out, data)
            digest = proof["digest"]
    current = stamp(scope.path(temp), content=op["kind"] != "video")
    require(current and current[:2] == proof["id"], "临时文件已变化，请检查批次。")
    if src:
        _check_src(scope, op)
        actual = hashlib.sha256()
        with temp.open("rb") as stream:
            for index, block in enumerate(iter(lambda: stream.read(2**20), b"")):
                if index % 32 == 0:
                    _guard(scope, record)
                actual.update(block)
        require(actual.hexdigest() == digest and stamp(temp) == current[:4], "复制校验失败，原件已保留。")
    else:
        require(current[-1] == digest, "导出校验失败，原件已保留。")
    proof["complete"] = current
    return temp


def _partial(scope, op, *, remove=False):
    proof = op.get("partial")
    if not proof:
        return
    path = scope.path(proof["path"])
    require(path.parent == Path(op["dst"]).parent and path.name.startswith(".avera-")
            and path.suffix == ".tmp", "临时文件清单不完整。")
    current = stamp(path, content=op["kind"] != "video")
    if current:
        changed = "临时文件曾被替换或改动，已保留现场，请核对。"
        require(current[:2] == proof["id"], changed)
        if "complete" in proof:
            require(current == proof["complete"], changed)
        elif current[2]:
            if "digest" in proof:
                require(current[-1] == proof["digest"], changed)
            else:
                # Interrupted copy: only a byte-for-byte prefix of this precise
                # source is ours. Never glob or remove by filename alone.
                src = _check_src(scope, op)
                with src.open("rb") as original, path.open("rb") as partial:
                    while chunk := partial.read(2**20):
                        require(chunk == original.read(len(chunk)), changed)
                _check_src(scope, op)
        if remove:
            require(stamp(scope.path(path), content=op["kind"] != "video") == current, changed)
            path.unlink()
    if remove:
        del op["partial"]


def _write(scope, record, op, item):
    scope = _guard(scope, record)
    dst = scope.path(op["dst"])
    for folder in reversed(dst.parents):
        if folder != scope.root and folder.is_relative_to(scope.root) and not scope.path(folder).exists():
            folder.mkdir()
            ident = scope.path(folder).stat()
            record["created_dirs"].append([str(folder), ident.st_dev, ident.st_ino])
            _save(scope, record)
    scope.path(dst)
    mode = op.get("mode")
    src = _check_src(scope, op) if mode else None
    if op.get("asset"):
        asset = safe(scope.service.assets, op["asset"])
        require(stamp(asset, content=True) == op["proof"], "图片已变化，请重新预览。")
    temp = None
    if mode in MOVE or mode == "hardlink":
        op["after"] = op["proof"]
    elif mode == "symlink":
        op["after"] = ["link", str(src)]
    else:
        if src:
            temp = _stage(scope, record, op, src=src)
        else:
            data = file_data(op, item, dst)
            require(len(data) <= 16 * 1024 * 1024, "导出文件过大。")
            if op.get("output"):
                require(hashlib.sha256(data).hexdigest() == op["output"], "元数据已改变。")
            temp = _stage(scope, record, op, data=data)
        op["after"] = op["partial"]["complete"]
    try:
        _save(scope, record)
        live = _guard(scope, record)
        live.path(dst)
        require(stamp(dst, content=op["before"] is not None) == op["before"], "目标已变化，请重新预览。")
        if src:
            _check_src(live, op)
        if temp:
            require(stamp(live.path(temp), content=op["kind"] != "video") == op["after"], "临时文件已变化。")
        if op["before"]:
            require(op.get("backup") and op["kind"] in {"nfo", "image"}, "缺少可用的旧资料备份。")
            require(stamp(live.path(dst), content=True) == op["before"], "原资料已变化。")
            dst.unlink()
        if live.cloud:
            move_new(temp or src, dst, op["after"], content=op["kind"] != "video")
            return
        if mode == "symlink":
            os.symlink(src, dst)
        else:
            # Atomic create-if-absent. No move/rename operation may replace a stranger.
            os.link(temp or src, dst, follow_symlinks=False)
        if mode in MOVE:
            live = _guard(scope, record)
            live.path(dst)
            require(os.path.samefile(src, dst), "归档目标校验失败。")
            _check_src(live, op).unlink()
    finally:
        if temp:
            _partial(_guard(scope, record), op, remove=True)


def _current(scope, op):
    if op.get("mode") == "symlink":
        path = Path(op["dst"])
        scope.path(path.parent)
        if path.is_symlink():
            return ["link", os.readlink(path)]
    return stamp(scope.path(op["dst"]), content=op["kind"] != "video")


def _can_restore(scope, record, pending):
    scope = _guard(scope, record)
    with scope.service.db.catalog_db() as db:
        row = db.execute("SELECT s.file_path FROM catalog_sources s JOIN catalog_items i ON i.id=s.item_id "
                         "WHERE s.id=? AND s.library_key=? AND i.canonical_key=? AND s.item_id=?",
                         (record["source_id"], scope.key, record["canonical_key"], record["item_id"])).fetchone()
    require(row and Path(row[0]) in (Path(record["src"]), Path(record["dst"])), "片源已经重新关联。")
    if record["src"] == record["dst"] or record["mode"] not in MOVE:
        require(stamp(scope.path(record["src"])) == record["source"], "原影片已被修改或移除。")
    for op in record["files"]:
        _partial(scope, op)
        if "after" not in op:
            continue
        current = _current(scope, op)
        if not pending or current is not None:
            require(current == op["after"] or (pending and current == op["before"]) or
                    (pending and op.get("backup") and current and current[-1] == op["before"][-1]),
                    "目标被修改或移除，已保留现场。")
        if op.get("mode") in MOVE:
            old = scope.path(op["src"])
            if os.path.lexists(old):
                require(pending and stamp(old, content=op["kind"] != "video") == op["proof"],
                        "原路径已被占用，请先处理冲突。")
            else:
                require(current == op["after"], "找不到可以恢复的文件。")
        elif op.get("src"):
            _check_src(scope, op)


def _restore(scope, record, pending):
    _can_restore(scope, record, pending)
    _save(scope, record, "restoring")
    for op in reversed(record["files"]):
        if op.get("partial"):
            _partial(_guard(scope, record), op, remove=True)
        if "after" not in op:
            continue
        live = _guard(scope, record)
        dst = Path(op["dst"])
        current = _current(live, op)
        if current == op["after"]:
            if op.get("mode") in MOVE:
                old = live.path(op["src"])
                old.parent.mkdir(parents=True, exist_ok=True)
                if live.cloud:
                    move_new(dst, old, op["after"], content=op["kind"] != "video")
                    continue
                if not os.path.lexists(old):
                    os.link(dst, old, follow_symlinks=False)
                require(os.path.samefile(old, dst), "原位置出现新文件。")
            require(_current(live, op) == op["after"], "文件已更改，停止撤销。")
            dst.unlink()
        elif current is not None:
            require(pending and (current == op["before"] or
                    (op.get("backup") and current[-1] == op["before"][-1])), "文件已更改。")
        if op.get("backup") and not os.path.lexists(dst):
            data = base64.b64decode(op["backup"], validate=True)
            require(hashlib.sha256(data).hexdigest() == op["before"][-1], "备份校验失败。")
            temp = _stage(live, record, op, data=data, restoring=True)
            live = _guard(scope, record)
            require(stamp(live.path(temp), content=True) == op["partial"]["complete"], "还原副本已变化。")
            os.link(temp, live.path(dst), follow_symlinks=False)
            _partial(live, op, remove=True)
    _sync(scope, record, True)
    for created in reversed(record["created_dirs"]):
        if isinstance(created, list):
            path = _guard(scope, record).path(created[0])
            if path.is_dir():
                st = path.stat()
                if [st.st_dev, st.st_ino] == created[1:] and not any(path.iterdir()):
                    path.rmdir()
    for op in record["files"]:
        op.pop("backup", None)
    _save(scope, record, "rolled_back")
    with scope.service.db.user_db() as db:
        db.execute("UPDATE organize_ledger SET rolled_back_at=? WHERE id=?", (utc_now_iso(), record["id"]))


def _begin(scope, batch, entry, policy):
    row = entry["_row"]
    src, dst = scope.path(entry["src_path"]), scope.path(entry["dst_path"])
    require(stamp(src) == entry["_source"], "原片已变化。")
    record = dict(version=1, cloud_revision=scope.revision, root=scope.identity, src=str(src), dst=str(dst), mode=policy["mode"],
                  old_path=row["file_path"], external_id=row["external_id"], source=entry["_source"],
                  item_id=row["item_id"], source_id=entry["source_id"], canonical_key=entry["canonical_key"],
                  files=entry["_ops"], created_dirs=[])
    live = _guard(scope, record)
    with live.service.db.catalog_db() as db:
        if live.cloud:
            from server.media.cloud_permissions import visible
            require(visible(db, record["item_id"]), "作品可见范围已变化，请重新预览。")
        current = db.execute("SELECT file_path,is_online,is_strm,provider FROM catalog_sources "
                             "WHERE id=? AND library_key=? AND item_id=?",
                             (record["source_id"], scope.key, record["item_id"])).fetchone()
    require(current and tuple(current) == (record["old_path"], 1, 0, "local"), "片源位置或来源已变化。")
    size = 0
    for op in record["files"]:
        path = scope.path(op["dst"])
        if op["before"]:
            require(stamp(path, content=True) == op["before"], "原资料已变动。")
            size += op["before"][2]
            require(size <= 32 * 1024 * 1024, "单片备份超过 32 MiB，请分项导出。")
            data = path.read_bytes()
            require(hashlib.sha256(data).hexdigest() == op["before"][-1], "备份期间旧资料有变化。")
            op["backup"] = base64.b64encode(data).decode("ascii")
    with scope.service.db.user_db() as db:
        db.execute("DELETE FROM organize_ledger WHERE status IN ('rolled_back','failed') AND id NOT IN "
                   "(SELECT id FROM organize_ledger ORDER BY id DESC LIMIT 1000)")
        used = db.execute("SELECT COALESCE(SUM(length(created_files_json)),0) FROM organize_ledger").fetchone()[0]
        payload = json.dumps(record, ensure_ascii=False)
        require(used + len(payload.encode()) + 1024 * len(record["files"]) < MAX_HISTORY,
                "撤销记录达到 256 MiB，请先检查旧批次。")
        record["id"] = db.execute(
            "INSERT INTO organize_ledger(batch_id,library_key,canonical_key,source_id,src_path,dst_path,"
            "sidecars_json,created_files_json,mode,status,executed_at) VALUES(?,?,?,?,?,?,?,?,?,'pending',?)",
            (batch, scope.key, row["canonical_key"], row["source_id"], str(src), str(dst),
             json.dumps(entry["sidecars"]), payload, policy["mode"], utc_now_iso())).lastrowid
    return record


def run(scope, entries, policy):
    batch = "org_" + uuid.uuid4().hex
    done = cleaned = sidecars = 0
    results = []
    for entry in entries:
        rec = None
        try:
            rec = _begin(scope, batch, entry, policy)
            for op in rec["files"]:
                _write(scope, rec, op, entry["_row"])
            _guard(scope, rec)
            _sync(scope, rec)
            _save(scope, rec, "applied")
            done += 1
            sidecars += len(entry["sidecars"])
            results.append(dict(source_id=entry["source_id"], status="applied"))
        except Exception as err:
            reason = str(err) if isinstance(err, (ValueError, PermissionError)) else "写入或校验失败，请检查存储。"
            if rec and scope.cloud and isinstance(err, OSError) and not isinstance(err, PermissionError):
                reason = "挂载未返回可靠结果，已停止，请核对批次后再恢复。"
                _save(scope, rec, "pending", reason)
            elif rec:
                try:
                    _restore(scope, rec, True)
                    _save(scope, rec, "failed", reason)
                except Exception:
                    reason += " 未自动还原，请检查此批次并恢复。"
            results.append(dict(source_id=entry["source_id"], status="failed", reason=reason))
            break
        if not scope.cloud and policy["cleanup_empty_dirs"] and rec["mode"] in MOVE and rec["src"] != rec["dst"]:
            parent = Path(rec["src"]).parent
            if parent != scope.root:
                try:
                    _guard(scope, rec).path(parent).rmdir()
                    cleaned += 1
                except (OSError, ValueError):
                    results[-1]["note"] = "原目录未清空，已保留。"
    return dict(ok=done == len(entries), batch_id=batch, executed=done, results=results,
                failed=len(results)-done, remaining=len(entries)-len(results), cleaned_dirs=cleaned,
                sidecars_moved=sidecars)


def rollback(service, batch):
    with service.db.user_db() as db:
        rows = db.execute("SELECT id,library_key,status,created_files_json FROM organize_ledger "
                          "WHERE batch_id=? AND status IN ('applied','pending','restoring') ORDER BY id DESC",
                          (batch,)).fetchall()
    if not rows:
        raise FileNotFoundError("没有可恢复的记录。")
    # Check every member before the first undo. Check each again at use.
    prepared = []
    for rid, key, status, raw in rows:
        record = json.loads(raw)
        require(isinstance(record, dict) and record.get("version") == 1,
                "旧版批次缺少原件指纹，不能自动撤销，请人工核对。")
        record["id"] = rid
        scope = Scope(service, key)
        if scope.cloud and record.get("cloud_revision"):
            # Only a new explicit undo can rebind. _guard still checks every operation,
            # the original root inode and the fresh revision before each write.
            scope.assert_write()
            scope.validate_cloud(record["files"])
            record["cloud_revision"] = scope.revision
        pending = status != "applied"
        _can_restore(scope, record, pending)
        prepared.append((scope, record, pending))
    for args in prepared:
        _restore(*args)
    return dict(ok=True, batch_id=batch, restored=len(prepared), errors=[])
