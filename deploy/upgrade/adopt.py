"""Pair a supported portable installation without moving it or launching an updater from HTTP.

An operator on the machine supplies the signed *currently installed* build.
Neither new versions nor scripts can be selected in the handover request.
"""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from server.upgrade_enrollment import build_stamp, claim_lock, companion, verify_grant

from .activity import in_flight
from .continuity import catalog_journal, personal_journal
from .control import administrator
from .locations import enrolled_environment, live_data
from .packages import atomic, read_release, regular, sync_dir
from .plugins import PluginUnverified, verify_plugin_copy, verify_plugins
from .recovery import check_layout, clone_live, discard, fingerprint, seal, size, verify
from .snapshot import DATABASES
from .runtime import _schema, _check_portrait_storage


class Ineligible(Exception):
    """A local, bounded explanation only. Never render raw paths or database messages."""


def _baseline(data):
    # Opening a WAL-mode file read-only can create a zero-length WAL. Such
    # files contain no frames. Nonempty journals and all DB contents count.
    return {name: stamp for name, stamp in fingerprint(data).items()
            if name not in {"db/catalog.db-wal", "db/user.db-wal"} or stamp is None or stamp[1] != 0}


def _source_signature(data):
    return hashlib.sha256(json.dumps(_baseline(data), sort_keys=True).encode()).hexdigest()


@contextmanager
def _reserve(data):
    # The original installer and any independent SQLite writer cannot race the
    # final validation. A locked or unrecognizable database leaves the original intact.
    with ExitStack() as locks:
        for name in DATABASES:
            target = data / "db" / name
            regular(target)
            handle = locks.enter_context(closing(sqlite3.connect(
                target.as_uri() + "?mode=rw", uri=True, timeout=0)))
            handle.execute("PRAGMA trusted_schema=OFF")
            handle.execute("BEGIN IMMEDIATE")
        yield


@contextmanager
def _setup(root):
    # At most one abandoned preparation per installation, even after a hard crash.
    work = root.with_suffix(".avera-preparing")
    if work.exists() or work.is_symlink():
        raise Ineligible("上次接入未完成。请保留原资料和临时副本，先在安装器中核对恢复状态。")
    work.mkdir(mode=0o700)
    identity = work.lstat()
    try:
        yield work / "supervisor"
    finally:
        if os.path.samestat(work.lstat(), identity):
            discard(work, root.parent, frozenset({work.name}))


def _idle(data, cfg, *, plugin_attest=None, order_attest=None):
    try:
        plugin_snap = verify_plugins(data, plugin_attest=plugin_attest, order_attest=order_attest)
    except PluginUnverified:
        raise Ineligible("当前安装包含外部插件，请先核对插件接入能力。") from None
    activity = in_flight(data)
    if plugin_snap.orders_count > 0:
        allowed = (activity.get("transfer", 0) == plugin_snap.orders_count and
                   all(value == 0 for key, value in activity.items() if key != "transfer"))
    else:
        allowed = not any(activity.values())
    if not allowed:
        raise Ineligible("还有播放、取回、生成或待核对的回执。先保留当前安装。")
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((cfg["host"], cfg["port"]))
        except OSError:
            raise Ineligible("原端口仍在使用，请检查已运行的服务。") from None


def _permission(data):
    check_layout(data)
    private = data / "db/.signing_key"
    regular(private, 512)
    key = private.read_bytes().strip()
    if len(key) < 32:
        raise Ineligible("需要原安装有效的本机签名资料。")
    try:
        grant = verify_grant(data, key)
    except (FileNotFoundError, ValueError, TypeError, KeyError):
        raise Ineligible("许可已过期、已撤销或与此安装不符。请回到原版本重新准备接入。") from None
    if not administrator(data / "db/user.db", grant["owner"], grant["session"]):
        raise Ineligible("原管理员授权已失效，请回到原版本重新准备接入。")
    return grant


def _grant(data, *, plugin_attest=None, order_attest=None, portable_request=None):
    grant = _permission(data)
    if portable_request is not None:
        cfg = grant["config"]
        if (grant["request"] != portable_request or data.name != "data"
                or cfg["host"] != "127.0.0.1" or cfg["port"] != 8780
                or os.path.lexists(data.parent / ".avera-instance")):
            raise Ineligible("本机许可或安装位置有变化，请回到原版本重新准备接入。")
    _idle(data, grant["config"], plugin_attest=plugin_attest, order_attest=order_attest)
    return grant


def _payload(data, grant):
    cfg = grant["config"]
    payload = dict(enrolled={"config": cfg, "location": grant["location"]},
                   host=cfg["host"], port=cfg["port"], name=cfg["server_name"] or "AVera")
    enrolled_environment(payload)
    if live_data(companion(data), payload) != data:
        raise ValueError("placement")
    return payload


def _inventory(data):
    """Compare stable account, catalog and receipt facts without touching media or exporting rows."""
    result = hashlib.sha256()
    for file, tables in (
        ("catalog.db", (
            "SELECT id,library_key,provider,root_path,read_only,writeback_enabled FROM libraries ORDER BY id",
            "SELECT id,canonical_key,title FROM catalog_items ORDER BY id",
            "SELECT id,item_id,provider,library_key,file_path,is_online FROM catalog_sources ORDER BY id",
        )),
        ("user.db", (
            "SELECT id,role,is_disabled FROM users ORDER BY id",
            "SELECT user_id,canonical_key,created_at FROM favorites ORDER BY 1,2",
            "SELECT user_id,canonical_key,score FROM user_ratings ORDER BY 1,2",
            "SELECT user_id,canonical_key,position FROM history ORDER BY 1,2",
            "SELECT user_id,task_id,state,request_id,remote_id FROM download_tasks ORDER BY task_id",
            "SELECT user_id,job_id,item_id,source_id,state FROM local_copy_jobs ORDER BY job_id",
            "SELECT user_id,ticket,canonical_key,state FROM reading_jobs ORDER BY ticket",
        )),
    ):
        with closing(sqlite3.connect((data / "db" / file).as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=1")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            version = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            journal = catalog_journal if file == "catalog.db" else personal_journal
            try:
                result.update(json.dumps(journal(db, version), sort_keys=True).encode())
            except Exception:
                raise Ineligible("订阅或下载记录核对失败。请保留原安装，检查原有任务和资料。") from None
            for statement in tables:
                result.update(statement.encode())
                for row in db.execute(statement):
                    result.update(json.dumps(row, separators=(",", ":")).encode() + b"\n")
    return result.digest()


def _validate_schema(data, release, expected):
    if _schema(data) != json.loads(release.manifest)["schema"]:
        raise Ineligible("资料格式与安装包不一致，请使用原版本配套的安装器。")
    # An administrator with an active grant must survive the boot rehearsal.
    if not administrator(data / "db/user.db", expected["owner"], expected["session"]):
        raise Ineligible("副本登录核验没有通过，仍保留原安装。")


def _guard_placement(data, repo):
    root = companion(data)
    if (data.resolve() != data or not data.is_dir() or root.exists() or root.is_symlink()
            or repo.resolve() != repo or data in repo.parents or repo == data
            or root.with_suffix(".avera-lease").resolve() != root.with_suffix(".avera-lease")
            or data.is_mount() or data.stat().st_dev != data.parent.stat().st_dev):
        raise Ineligible("目录已配对或不符合接入条件，请检查原安装位置。")
    if (os.name == "posix" and (data.stat().st_uid != os.geteuid()
                               or data.parent.stat().st_mode & 0o002 and not data.parent.stat().st_mode & 0o1000)):
        raise Ineligible("需要使用原安装账号和受保护的安装目录。")
    return root


def adopt(data: Path, pubkey: bytes, origin: Path, target: str, *, executable=None,
          apply=False, zone="UTC", feed=None, reserve=1024**3, slot_limit=32 * 1024**3,
          plugin_attest=None, order_attest=None, portable_request=None):
    """Inspection by default. A failed check never replaces or initializes the old data."""
    from .installer import initialize, Installation, architecture, _write

    if portable_request is not None and (
            not apply or origin != data.parent / "app/initial" or executable != data.parent / "runtime/python.exe"
            or not feed or not isinstance(portable_request, str) or len(portable_request) != 32):
        raise Ineligible("请使用同一目录内配套的本机安装器接入。")
    root = _guard_placement(data, origin)
    edition, release = read_release(origin, target, Ed25519PublicKey.from_public_bytes(pubkey), architecture())
    lease = root.with_suffix(".avera-lease")
    if not lease.exists():
        raise Ineligible("请先在原版本的“版本与更新”中准备接入。")
    regular(lease, 8)
    try:
        with claim_lock(data) as held:
            def current_grant():
                return _grant(data, plugin_attest=plugin_attest, order_attest=order_attest,
                              portable_request=portable_request)

            grant = current_grant()
            info = _payload(data, grant)
            if grant["version"] != edition.version:
                raise Ineligible("请先用与运行中程序相同的签名版本接入，升级可在接入后安排。")
            _validate_schema(data, release, grant)
            initial = size(data)
            need = initial * 2 + 4 * release.artifact.stat().st_size + reserve
            if initial > slot_limit or need > shutil.disk_usage(data.parent).free:
                raise Ineligible("原安装所在磁盘无法容纳安全恢复点。请先在本机腾出空间。")
            report = dict(compatible=True, version=edition.version, installed=False, bytes=initial)
            if not apply:
                return report
            # The staging directory is private, adjacent to the installation, never nested in it.
            with _setup(root) as stage:
                initialize(stage, pubkey, origin, target, host=info["host"], port=info["port"],
                           name=info["name"], zone=zone, feed=feed, reserve=reserve, slot_limit=slot_limit)
                if portable_request is not None:
                    settings = stage / "installation.json"
                    config = json.loads(settings.read_bytes())
                    config.update(portable=target, offline=False)
                    _write(settings, config)
                manager = Installation(stage, plugin_attest=plugin_attest, order_attest=order_attest,
                                       **({"executable": executable} if executable else {}))
                rt = manager.runtime
                tree = rt._tree(target)
                if build_stamp(tree) != grant["program"]:
                    raise Ineligible("启动文件与已签名的版本不同，请核对当前程序来源。")
                _check_portrait_storage(data, tree)
                # Keep an independently bootable baseline. Never operate on media directories.
                snapshot = stage / "enrollment"
                snapshot.mkdir(mode=0o700)
                checkpoint = snapshot / "original"
                baseline = _source_signature(data)
                clone_live(data, checkpoint)
                if _source_signature(data) != baseline:
                    raise Ineligible("备份期间原资料有变化。请等待原服务完全退出，再重新检查。")
                proof = seal(snapshot, checkpoint, target, {"instance": manager.pair.instance, "source": baseline})
                verify(snapshot, checkpoint, proof)
                atomic(snapshot / "expected", proof.encode())
                trial = stage / "rehearsal"
                clone_live(checkpoint, trial)
                try:
                    original = verify_plugin_copy(data, trial, plugin_attest=plugin_attest,
                                                  order_attest=order_attest)
                    rt._launch(target, rehearsal=True)
                    verify_plugin_copy(data, trial, expected=original, plugin_attest=plugin_attest,
                                       order_attest=order_attest)
                except PluginUnverified:
                    raise Ineligible("扩展或关联任务有变化。请检查原安装中的插件状态，稍后再试。") from None
                _validate_schema(trial, release, grant)
                if _inventory(trial) != _inventory(data):
                    raise Ineligible("试运行时片库、个人记录或任务核对失败。请保留原安装，检查配套程序。")
                if (grant != current_grant()
                        or _source_signature(data) != baseline
                        or _guard_placement(data, origin) != root):
                    raise Ineligible("准备期间资料或授权有变化，已保留原安装。请重新检查。")
                # All directories below stage were created by this transaction. Never remove data.
                discard(trial, stage, frozenset({"rehearsal"}))
                conf = dict(manager.conf, **info, enrollment_proof=proof)
                atomic(stage / "installation.json", json.dumps(conf, sort_keys=True).encode())
                (stage / "first-boot.json").unlink()
                for child in ("assets", "plugins", "db"):
                    (stage / "live" / child).rmdir()
                (stage / "live").rmdir()
                verify(snapshot, checkpoint, proof)
                atomic(stage / "enrollment-pending", proof.encode())
                sync_dir(stage)
                with _reserve(data):
                    if (_grant(data, portable_request=portable_request) != grant or _source_signature(data) != baseline
                            or _guard_placement(data, origin) != root or stage.resolve() != stage
                            or not os.path.samestat(lease.lstat(), held)):
                        raise Ineligible("交接前原安装有变化，请再次检查。")
                    stage.rename(root)
                    sync_dir(root.parent)
                report["installed"] = True
                return report
    except (PermissionError, BlockingIOError):
        raise Ineligible("原服务仍在使用资料，或目录权限不足。请等待正常退出后再检查。") from None
