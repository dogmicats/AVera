"""Local tray host for a verified Windows application and its independent updater.

The distribution carries the initial signed archive and the launcher's pinned
public key. Neither a browser nor an inherited environment chooses a path or a
release. Existing standalone installations require their own explicit enrollment.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

from cryptography.exceptions import InvalidSignature

from deploy.upgrade.adopt import Ineligible, _permission, _setup, _source_signature, adopt
from deploy.upgrade.installer import Installation, initialize, _write
from deploy.upgrade.locks import exclusive
from deploy.upgrade.packages import regular, sync_dir
from deploy.upgrade.recovery import verify
from deploy.upgrade.runtime import _data, _schema, _swap, check_port
from deploy.upgrade.supervisor import recovery_wait
from server.config import AveraSettings
from server.upgrade_enrollment import companion, location_id, profile


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise ValueError("unexpected installation alias")
    return True


def _seed(root: Path):
    info = _data(root / "app/portable.json")
    if (set(info) != {"target", "key", "zone", "feed", "format", "offline"}
            or info["format"] != "avera-portable-v1"
            or not all(re.fullmatch(r"[a-f0-9]{64}", info[k]) for k in ("target", "key"))
            or info["offline"] is not (info["feed"] is None) or info["feed"] == ""):
        raise ValueError("invalid original edition")
    return info


def _prepare(root: Path, seed):
    data = root / "data"
    install = companion(data)
    # The initial schema is created at an independent, offline location. A
    # restart can only finish this exact move, never replace an existing data set.
    with _setup(install) as stage:
        initialize(stage, bytes.fromhex(seed["key"]), root / "app/initial", seed["target"],
                   name="这台电脑", zone=seed["zone"], feed=seed["feed"])
        conf = _data(stage / "installation.json")
        conf.update(portable=seed["target"], offline=seed["offline"])
        _write(stage / "installation.json", conf)
        app = Installation(stage, executable=root / "runtime/python.exe")
        trial = stage / "rehearsal"
        trial.mkdir(mode=0o700)
        for name in ("db", "assets", "plugins"):
            (trial / name).mkdir(mode=0o700)
        app.runtime._launch(seed["target"], rehearsal=True)
        if _schema(trial) != json.loads(app.runtime.releases[seed["target"]].manifest)["schema"]:
            raise ValueError("invalid installed schema")
        for name in ("db", "assets", "plugins"):
            (stage / "live" / name).rmdir()
        (stage / "live").rmdir()
        (stage / "first-boot.json").unlink()
        _swap(trial, stage / "initial-data")
        settings = AveraSettings(host=conf["host"], port=conf["port"], server_name=conf["name"],
                                 discovery_enabled=False, discovery_mdns_enabled=False)
        conf["enrolled"] = dict(location=location_id(data), config=profile(settings))
        _write(stage / "installation.json", conf)
        _write(stage / "portable-pending", dict(instance=app.pair.instance, target=seed["target"],
                                                source=_source_signature(stage / "initial-data")))
        if _present(data) or _present(root / ".avera-instance"):
            raise ValueError("existing installation")
        _swap(stage, install)


def _finish(root: Path, seed):
    data = root / "data"
    install = companion(data)
    conf = _data(install / "installation.json")
    regular(install / "release.pub", 32)
    if ((install / "release.pub").read_bytes().hex() != seed["key"]
            or conf.get("portable") != seed["target"] or conf.get("feed") != seed["feed"]
            or conf.get("offline") is not seed["offline"] or conf.get("zone") != seed["zone"]
            or conf["enrolled"]["location"] != location_id(data)
            or conf["host"] != "127.0.0.1" or conf["port"] != 8780):
        raise ValueError("different installation")
    identity = dict(instance=conf["instance"], location=location_id(data))
    token = root / ".avera-instance"
    marker = install / "portable-pending"
    if _present(token) and _data(token) != identity:
        raise ValueError("different tray")
    if "enrollment_proof" in conf:
        if _present(marker) or _present(install / "initial-data") or _present(install / "first-boot.json"):
            raise ValueError("conflicting installations")
        if not _present(token):
            # The directory rename committed, but the tray might have exited
            # before recording its identity. Never recreate it after first use.
            pending = install / "enrollment-pending"
            regular(pending, 64)
            expected = conf["enrollment_proof"]
            snapshot = install / "enrollment"
            saved = verify(snapshot, snapshot / "original", expected)
            if (pending.read_bytes() != expected.encode() or saved["previous"] != seed["target"]
                    or _data(install / "active.json") != dict(target=seed["target"], checkpoint="", previous="")
                    or saved["settings"] != dict(instance=conf["instance"], source=_source_signature(data))
                    or _present(token)):
                raise ValueError("different enrollment")
            # The server independently checks this proof under the database
            # locks immediately before the first managed writer starts.
            _write(token, identity)
    elif _present(marker):
        proof = _data(marker)
        source = install / "initial-data"
        pending = _present(source)
        if (pending == _present(data) or _present(install / "first-boot.json")
                or _data(install / "active.json") != dict(target=seed["target"], checkpoint="", previous="")
                or proof != dict(instance=conf["instance"], target=seed["target"],
                                 source=_source_signature(source if pending else data))):
            raise ValueError("unexpected first launch")
        if pending:
            _swap(source, data)
        if not _present(token):
            _write(token, identity)
        marker.unlink()
        sync_dir(install)
    if _data(token) != identity or _present(install / "initial-data"):
        raise ValueError("installation identity missing")


def _offer_enrollment(root, confirm):
    data = root / "data"
    if not _present(data / "db/.update-enrollment"):
        return False
    seed = _seed(root)
    if seed["offline"]:
        return False
    try:
        grant = _permission(data)
    except Ineligible:
        return False  # An expired or revoked grant must not block the old launch path.
    cfg = grant["config"]
    if cfg["host"] != "127.0.0.1" or cfg["port"] != 8780 or confirm() is not True:
        return False
    if _seed(root) != seed:
        raise Ineligible("安装包已经变化，请重新打开原安装器。")
    try:
        report = adopt(data, bytes.fromhex(seed["key"]), root / "app/initial", seed["target"],
                       executable=root / "runtime/python.exe", apply=True, zone=seed["zone"],
                       feed=seed["feed"], portable_request=grant["request"])
    except InvalidSignature:
        raise Ineligible("安装包未通过验证，请使用原版配套的安装器。") from None
    if not report["installed"]:
        raise ValueError("unconfirmed enrollment")
    return True


def select(root: Path, host: str, restore: bool, *, confirm=None):
    if root.resolve() != root or host not in ("127.0.0.1", "127.0.0.4"):
        raise ValueError("not a local installation")
    data = root / "data"
    install = companion(data)
    legacy = _present(data)
    if not _present(install):
        if _present(root / ".avera-instance") or _present(install.with_suffix(".avera-preparing")):
            raise ValueError("installation missing or incomplete")
        if restore:
            return None
        if legacy:
            if host != "127.0.0.1" or confirm is None or not _offer_enrollment(root, confirm):
                return None
        else:
            if _present(install.with_suffix(".avera-lease")):
                raise ValueError("existing installation")
            check_port(host, 8780)
            _prepare(root, _seed(root))
    elif restore:
        raise FileExistsError("paired installation")
    with exclusive(install):
        _finish(root, _seed(root))
        app = Installation(install, executable=root / "runtime/python.exe")
    # Only this run may use the alternate local address. No write to paired settings.
    app.runtime.conf["host"] = host
    return app


def recovery_check(root):
    from deploy.upgrade.diagnose import Report, inspect, output
    try:
        data = root / "data"
        install = companion(data)
        seed = _seed(root)
        config = _data(install / "installation.json")
        if (config.get("portable") != seed["target"] or root.resolve() != root
                or config.get("host") != "127.0.0.1" or config.get("port") != 8780
                or _data(root / ".avera-instance") != dict(instance=config["instance"], location=location_id(data))):
            raise ValueError("unverified pairing")
        report = inspect(install, pinned=bytes.fromhex(seed["key"]))
    except Exception:
        report = Report(18, ("无法确认本机更新服务。请保留原安装文件夹，检查读取权限。旧安装仍用原来的恢复方式。",))
    return output(report)


def supervise(app, commands, notify, *, interval=2.0):
    """Handle the tray pipe on the same thread that owns the switch and rescue lock."""
    rt = app.runtime

    def announce():
        status = rt._control("check")
        rt._check_health(status, rt.current())
        if status.get("live") is not True or status.get("blocked") is not False:
            raise RuntimeError("local server not ready")
        tools = all(shutil.which(exe) for exe in ("ffmpeg", "ffprobe"))
        notify("AVERA_READY" if tools else "AVERA_READY_NO_TOOLS")

    waits = {"port": "AVERA_PORT_WAIT", "recovery_space": "AVERA_SPACE_WAIT"}
    with app.serving():
        state = waits.get(recovery_wait(app.engine.status()), "")
        starting = bool(state)
        if starting:
            notify(state)
        else:
            announce()
        leaving = False
        check_after = 0.
        while True:
            command = commands()
            if command == "stop":
                leaving, check_after = True, 0.
            elif command == "stay":
                leaving, check_after, state = False, 0., ""
            if time.monotonic() >= check_after:
                if leaving:
                    if recovery_wait(app.engine.status()) or rt._stop_idle():
                        return 0
                    message = "AVERA_EXIT_WAIT"
                else:
                    job = app.engine.status()
                    if job and job["state"] in {"scheduled", "preparing"}:
                        notify("AVERA_CHECKING")
                        state = "AVERA_CHECKING"
                    app.tick()
                    job = app.engine.status()
                    if job and job["state"] == "rescue":
                        raise RuntimeError("recovery required")
                    reason = recovery_wait(job)
                    if reason:
                        message = waits[reason]
                    elif not rt.running or rt.child is not None and rt.child.poll() is not None:
                        raise RuntimeError("lost local server")
                    else:
                        if starting:
                            announce()
                            starting = False
                        message = {"waiting": "AVERA_WAITING", "restored": "AVERA_RESTORED",
                                   "failed": "AVERA_FAILED"}.get(job["state"] if job else "", "AVERA_LOCAL")
                if state != message:
                    notify(message)
                    state = message
                check_after = time.monotonic() + interval
            time.sleep(.15)


def _confirm_enrollment():
    print("AVERA_ENROLL_OFFER", flush=True)
    answer = sys.stdin.buffer.readline(24).strip()
    if answer not in (b"enroll", b"legacy"):
        raise SystemExit(0)  # Closed tray or a pending exit is never consent.
    return answer == b"enroll"


def run(root, host, restore, *, offer=False):
    app = select(root, host, bool(restore), confirm=_confirm_enrollment if offer else None)
    if app is None:
        if _seed(root)["offline"]:
            os.environ.update(AVERA_DISABLE_BG_PREWARM="1", AVERA_SANDBOX_MODE="1")
        print("AVERA_LEGACY", flush=True)
        return None
    fd = sys.stdin.fileno()
    os.set_blocking(fd, False)
    buffer = bytearray()

    disconnected = False

    def commands():
        nonlocal disconnected
        if disconnected:
            return ""
        try:
            chunk = os.read(fd, 64)
        except BlockingIOError:
            return ""
        except BrokenPipeError:
            chunk = b""
        if not chunk:
            disconnected = True
            return "stop"
        buffer.extend(chunk)
        if len(buffer) > 256:
            raise ValueError("invalid tray command")
        if b"\n" not in buffer:
            return ""
        *lines, pending = buffer.split(b"\n")
        buffer[:] = pending
        return lines[-1].strip().decode("ascii")

    def notify(line):
        if not disconnected:
            try:
                print(line, flush=True)
            except BrokenPipeError:
                # Parent was closed while the upgrade was running. Only request
                # a safe shutdown once stdin confirms that the pipe is gone.
                return

    return supervise(app, commands, notify)
