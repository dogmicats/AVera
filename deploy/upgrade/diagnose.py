"""Offline recovery inspection. Never construct the installer, load the application, or open a writer."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sqlite3

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from server.upgrade_wire import Pair
from . import admission
from .installer import architecture
from .locations import live_data, enrolled_environment
from .locks import inspect_idle, InUse
from .packages import read_release, regular, inspect_bundle, verify_tree
from .recovery import assert_private_tree, check_layout, verify
from .runtime import _data, installation_stamp
from .slots import Slots
from .snapshot import DATABASES
from .supervisor import recovery_wait

_HEADER = "恢复检查只读取本机资料，不会启动、更新、还原或清理。"
_HOLD = "请保留整套安装与恢复资料，不要重装、覆盖资料或重复提交任务。"
_ID = re.compile(r"[a-f0-9]{32}")
_HASH = re.compile(r"[a-f0-9]{64}")
_SWITCH = {"fencing", "snapshot", "trial", "committed", "restoring", "rescue"}
_OTHER = {"scheduled", "waiting", "preparing", "complete", "restored", "failed", "cancelled"}
_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, InvalidSignature,
           sqlite3.Error, RecursionError, RuntimeError)


@dataclass(frozen=True)
class Report:
    code: int
    lines: tuple[str, ...]

    @property
    def message(self):
        return "\n".join((_HEADER, *self.lines))


class Pending(Exception):
    """An immutable read of a database could omit committed changes."""


def _exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    if path.resolve() != path or path.is_symlink():
        raise ValueError("placement")
    return True


def _settled(path):
    # immutable=1 is safe only when there is no uncheckpointed data. Never
    # cause SQLite to create a WAL or recover a hot journal as a side effect.
    info = regular(path)
    if info.st_size < 512:
        raise ValueError("database missing")
    for suffix in ("-wal", "-journal"):
        sibling = path.with_name(path.name + suffix)
        if _exists(sibling) and regular(sibling).st_size:
            raise Pending()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(path, read):
    before = _settled(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
            raise ValueError("invalid database")
        result = read(db)
    if _settled(path) != before:
        raise Pending()
    return result


def _history(root, instance):
    def read(db):
        if db.execute("SELECT name FROM installation WHERE id=1").fetchone() != (instance,):
            raise ValueError("different instance")
        return db.execute("SELECT id,state,previous,target,reason FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone()
    last = _read(root / "upgrade.sqlite", read)
    if not last:
        return "", "", "", "", ""
    uid, state, previous, target, reason = last
    if (not _ID.fullmatch(uid) or state not in _SWITCH | _OTHER
            or not _HASH.fullmatch(previous) or not _HASH.fullmatch(target) or target == previous):
        raise ValueError("invalid history")
    return uid, state, previous, target, recovery_wait({"state": state, "reason": reason})


def _read_schema(location):
    assert_private_tree(location)
    result = {}
    for name in DATABASES:
        path = location / "db" / name
        result[path.stem] = _read(path, lambda db: db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])
    check_layout(location, immutable=True)
    return result


def _program(root, key, target, *, installed=False):
    edition, release = read_release(root / "repository", target, key, architecture(), installed=True)
    contents = inspect_bundle(release.artifact, edition.version)
    tree = root / "versions" / target
    if installed or _exists(tree):
        verify_tree(tree, contents)
    return edition.version, json.loads(release.manifest)["schema"]


def _checkpoint(root, state, pair, key, stamp):
    checkpoint = state["checkpoint"]
    if not checkpoint:
        marker = root / "enrollment/expected"
        if not _exists(marker):
            return None
        regular(marker, 64)
        expected = marker.read_text("ascii")
        if expected != _data(root / "installation.json")["enrollment_proof"]:
            raise ValueError("untrusted enrollment")
        original = marker.parent / "original"
        actual = _read_schema(original)
        saved = verify(marker.parent, original, expected, immutable=True)
        if saved["settings"]["instance"] != pair.instance or saved["previous"] != state["target"]:
            raise ValueError("enrollment")
    else:
        if not _ID.fullmatch(checkpoint) or not _HASH.fullmatch(state["previous"]):
            raise ValueError("no such slot")
        slots = Slots(root, pair)
        slot = root / "recovery" / checkpoint
        actual = _read_schema(slot / "original")
        saved = slots._verified(slot, immutable=True)
        if saved["settings"] != stamp or saved["previous"] != state["previous"]:
            raise ValueError("foreign recovery")
    version, expected_schema = _program(root, key, saved["previous"])
    if actual != expected_schema:
        raise ValueError("schema mismatch")
    return version


def _report(root: Path, pinned: bytes | None):
    conf = _data(root / "installation.json")
    instance = conf["instance"]
    pair = Pair.load(root / "internal")
    if pair.instance != instance or Pair.load(root / "channel").instance != instance:
        raise ValueError("different identity")
    enrolled_environment(conf)
    data = live_data(root, conf)
    regular(root / "release.pub", 32)
    public = (root / "release.pub").read_bytes()
    if pinned is not None and public != pinned:
        raise ValueError("different release authority")
    key = Ed25519PublicKey.from_public_bytes(public)
    stamp = installation_stamp(root, instance)
    state = _data(root / "active.json")
    if (set(state) != {"target", "previous", "checkpoint"} or not _HASH.fullmatch(state["target"])
            or bool(state["previous"]) != bool(state["checkpoint"])):
        raise ValueError("unknown activation")
    job, phase, previous, target, waiting = _history(root, instance)
    first = _exists(root / "first-boot.json")
    pending = admission.blocked(root, pair)
    unsettled = phase in _SWITCH or pending or _exists(root / "enrollment-pending")
    if not job and state["checkpoint"]:
        unsettled = True
    if phase == "complete" and (state["target"] != target or state["checkpoint"] != job):
        unsettled = True
    elif phase in {"restored", "scheduled", "waiting", "preparing", "failed", "cancelled"} and state["target"] != previous:
        unsettled = True
    lines = []
    code = 0
    schema = None
    try:
        version, schema = _program(root, key, state["target"], installed=not first)
        lines.append(f"已核实本机安装包 {version}。" if first else f"当前程序 {version} 与签名包一致。")
    except PermissionError:
        raise
    except _ERRORS:
        code = 18
        lines.append("当前程序或签名包未通过校验。请核对原安装包，保留资料目录。")
    try:
        actual = _read_schema(data)
        if schema is None or actual != schema:
            code = 18
            lines.append("已读到片库和个人记录，尚不能确认能否与当前程序一起使用。")
        else:
            lines.append("片库和个人记录可以读取，数据版本与当前程序一致。")
    except Pending:
        code = 18
        lines.append("有尚未合并的写入，暂时无法核实最新资料。不要删除临时文件。")
    except PermissionError:
        raise
    except _ERRORS:
        code = 18
        lines.append("暂时无法核实当前资料。请检查原存储是否在线、可读，这不表示记录已经丢失。")
    try:
        backup = _checkpoint(root, state, pair, key, stamp)
        if backup:
            lines.append(f"已核实恢复点 {backup} 的程序包和备份内容。它不包含备份后的修改。")
        elif not unsettled and not job:
            lines.append("尚未执行应用更新。")
        else:
            lines.append("当前没有可独立核实的已确认恢复点。")
    except PermissionError:
        raise
    except (*_ERRORS, Pending):
        code = 18
        lines.append("原恢复点未通过完整核对，请勿用它覆盖当前资料。")
    if (stamp != installation_stamp(root, instance) or _data(root / "active.json") != state
            or _history(root, instance) != (job, phase, previous, target, waiting)):
        raise Pending()
    if unsettled:
        code = 18
        lines.append("上次交接尚未确认，新版可能已有写入。" if not pending
                     else "上次切换没有完成，新版尚未确认接手。")
        if waiting == "recovery_space":
            lines.append("恢复时安装盘空间不足。请在安装和恢复目录以外腾出空间，保留原版和本次尝试的资料。")
        elif waiting == "port":
            lines.append("恢复时原端口被占用。请核实占用程序并等端口空闲，不要强行结束正在工作的程序。")
        if phase != "rescue":
            lines.append("请从原安装入口重新启动，让更新助手接着核对。")
    elif phase == "restored":
        lines.append("上次升级未通过，更新助手已记录恢复原版。")
    elif phase in ("scheduled", "waiting", "preparing"):
        lines.append("上次安排仍在等待，重新启动后可在「版本与更新」查看或取消。")
    elif phase == "failed":
        lines.append("上次检查未通过，未切换到新版。")
    if code:
        lines.append(_HOLD)
    else:
        lines.append("本次未测试启动。请从原安装入口打开，再到「版本与更新」查看运行状态。")
    return Report(code, tuple(lines))


def inspect(root: Path, *, pinned: bytes | None = None) -> Report:
    """Static, redacted result only. API callers cannot request an inspection."""
    try:
        if root.resolve() != root or not root.is_absolute() or os.name == "posix" and root.stat().st_mode & 0o077:
            raise ValueError("placement")
        with inspect_idle(root), inspect_idle(root, writer=True):
            return _report(root, pinned)
    except InUse:
        return Report(19, ("服务或更新助手可能仍在工作，已跳过离线检查。请先查看「版本与更新」，不要强行退出。",))
    except Pending:
        return Report(18, ("发现未合并的写入或检查期间资料有变化。无法确认最新状态。", _HOLD))
    except PermissionError:
        return Report(18, ("没有权限核实安装和恢复资料。请使用原安装账号检查读取权限。", _HOLD))
    except Exception:
        return Report(18, ("无法核实这套安装。请检查原安装目录、配对和读取权限。", _HOLD))


def output(report: Report):
    print(report.message, flush=True)
    return report.code
