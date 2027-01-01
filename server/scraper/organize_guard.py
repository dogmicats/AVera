"""Writeback safety. Previews never create a file, even to test permissions."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount
from server.media.ffmpeg_guard import is_heavy_ffmpeg_busy
from server.providers.fs_probe import is_mount_read_only, PathState, probe_path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


@contextmanager
def exclusive(db):
    """A non-waiting cross-process lease in app data, never in a media library."""
    with (db.db_dir / ".organizer.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise ValueError("另一个整理批次正在执行，请稍后重新预览。") from err
        yield


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def safe(root, path, *, allow_leaf_link=False):
    root, path = Path(root), Path(path)
    require(root.is_absolute() and root.parent != root and path.is_absolute()
            and path.is_relative_to(root) and ".." not in path.parts
            and not str(path).startswith(("//", "\\\\")), "路径超出已授权的本地目录。")
    for part in path.parts[1:]:
        require(":" not in part and not part.endswith((" ", ".")), "存在不安全的路径段。")
    for directory in [*reversed(path.parents), path]:
        if directory == path and allow_leaf_link:
            break
        try:
            info = directory.lstat()
        except FileNotFoundError:
            break
        require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024,
                "目录或文件是链接、重解析点，已跳过。")
        if directory != path:
            require(stat.S_ISDIR(info.st_mode), "父路径不是目录。")
        if directory != root and directory.is_relative_to(root):
            require(info.st_dev == root.stat().st_dev and not (
                stat.S_ISDIR(info.st_mode) and os.path.ismount(directory)), "子挂载需要单独授权。")
    return path


def stamp(path, *, content=False):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(st.st_mode), "目标不是普通文件。")
    sig = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
    if content:
        require(st.st_size <= 16 * 1024 * 1024, "单份附件超过 16 MiB，保留原件。")
        with path.open("rb") as stream:
            sig.append(hashlib.sha256(stream.read(st.st_size + 1)).hexdigest())
        require(stamp(path) == sig[:4], "附件检查期间发生变化。")
    return sig


class Scope:
    def __init__(self, service, key):
        self.service, self.key = service, key
        with service.db.catalog_db() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT library_key,provider,name,root_path,read_only,writeback_enabled,updated_at FROM libraries")]
        self.lib = next((r for r in rows if r["library_key"] == key), None)
        if not self.lib:
            raise FileNotFoundError("此片库已移除。")
        clouds, self.cloud_roots = get_cloud_mount_scope(service.db)
        self.root = Path(self.lib["root_path"])
        self.listings = {}
        self.block = []
        self.nested = [Path(r["root_path"]) for r in rows if r["root_path"] and r["library_key"] != key
                       and Path(r["root_path"]).is_relative_to(self.root)]
        self.identity = None
        self.cloud = key in clouds and self.lib["provider"] == "local"
        self.grant = None
        self.revision = ""
        if self.cloud:
            from server.media.cloud_permissions import verify
            try:
                with service.db.catalog_db() as db:
                    _, _, self.grant, self.revision = verify(db, key)
                require(self.grant.writing, "尚未开放写入。")
            except (ValueError, OSError):
                self.block.append("网盘未授权整理或挂载已变更，请核对网盘高级权限。")
                return
            self.cloud_roots = [p for p in self.cloud_roots if Path(p) != self.root]
        if self.lib["provider"] != "local" or is_path_on_cloud_mount(self.root, self.cloud_roots):
            self.block.append("仅支持本地片库，网盘挂载和远程来源不可整理。")
        elif self.root in self.nested:
            self.block.append("多个库共用同一目录，请先核对片库授权。")
        else:
            safe(self.root, self.root)
            if probe_path(self.root).state != PathState.PRESENT_DIR:
                self.block.append("目录离线或挂载异常，请检查存储。")
            else:
                st = self.root.stat()
                self.identity = [str(self.root), st.st_dev, st.st_ino]
                if is_mount_read_only(self.root) or not os.access(self.root, os.W_OK):
                    self.block.append("挂载只读或目录无写入权限。")
        if self.lib["read_only"] or not self.lib["writeback_enabled"]:
            self.block.append("请先在文件夹设置中关闭只读保护、明确允许整理写回。")

    def path(self, path):
        p = Path(path)
        require(not p.is_relative_to(self.service.db.db_dir.absolute()) and
                not (self.service.assets and p.is_relative_to(self.service.assets)),
                "不可写入应用数据库或缓存。")
        require(not any(p.is_relative_to(sub) for sub in self.nested)
                and not is_path_on_cloud_mount(p, self.cloud_roots), "路径位于其他片库或网盘。")
        return safe(self.root, p)

    def validate_cloud(self, ops):
        if not self.cloud:
            return
        for op in ops:
            kind = op["kind"]
            if kind in {"image", "nfo"}:
                require(self.grant.images if kind == "image" else self.grant.nfo,
                        "该片库未授权写入" + ("图片。" if kind == "image" else " NFO。"))
                require(not op.get("before"), "网盘保留已有资料，请选择仅补缺失。")
            else:
                require(self.grant.move and op.get("mode") in {"rename", "move"},
                        "尚未授权移动，或挂载不支持此整理方式。")

    def assert_write(self):
        if self.block or not self.identity:
            raise PermissionError(" ".join(self.block))
        if not self.service.get_policy(self.key)["enabled"]:
            raise PermissionError("此库的整理策略未启用。")

    def idle(self, row):
        if self.service.playback_active() or is_heavy_ffmpeg_busy():
            raise ValueError("播放或转码正在进行，本次跳过。")
        with self.service.db.user_db() as db:
            active = db.execute(
                "SELECT 1 FROM download_tasks WHERE (canonical_key=? OR item_id=?) AND state NOT IN "
                "('completed','cancelled','failed','stopped_tracking') LIMIT 1",
                (row["canonical_key"], row["item_id"])).fetchone()
            copying = db.execute(
                "SELECT 1 FROM local_copy_jobs WHERE item_id=? AND state NOT IN "
                "('completed','done','failed','cancelled','paused','ready','succeeded') LIMIT 1",
                (row["item_id"],)).fetchone()
        require(not active and not copying, "下载或转存任务正在处理此作品，本次跳过。")
