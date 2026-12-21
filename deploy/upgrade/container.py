"""Opt-in single-volume Linux installation. The image never controls a container engine.

The read-only image is the rescue program. Only a signed application and its
matching data slot move. The ordinary standalone template is not enrolled here.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading

from .adopt import _setup
from .installer import Installation, _write, initialize
from .locks import exclusive
from .packages import digest, regular, sync_dir
from .runtime import _data, _swap
from .supervisor import recovery_wait

BOOT = Path("/opt/avera-manager")
STATE = Path("/var/lib/avera")
MEDIA = Path("/media")
NAME = "AVera · 本机容器"
PORT = 8780


def _stamp(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _mounts(text, *, inspecting=False):
    found = {}
    state, media, boot = STATE.as_posix(), MEDIA.as_posix(), BOOT.as_posix()
    for line in text.splitlines():
        left, right = line.split(" - ", 1)
        fields = left.split()
        if len(fields) < 6 or len(right.split()) < 3:
            raise ValueError("unknown mount")
        place = fields[4]
        for root in (state, media, boot):
            if place.startswith(root + "/"):
                raise ValueError("nested mount")
        if place in ("/", state, media, boot):
            if place in found:
                raise ValueError("overlapping mount")
            found[place] = (set(fields[5].split(",")), fields[3], *right.split()[:2])
    if not {"/", state, media} <= found.keys():
        raise ValueError("missing dedicated mount")
    for path in ("/", media, boot):
        if found.get(path, found["/"])[0] & {"ro", "rw"} != {"ro"}:
            raise ValueError("writable application or media")
    if found[state][0] & {"ro", "rw"} != {"rw"} and not (
            inspecting and found[state][0] & {"ro", "rw"} == {"ro"}):
        raise ValueError("missing dedicated mount")
    return found


def _package_user(boot: Path, uid: int, gid: int, account: str | None):
    """A package owner is permitted only in the dedicated read-only fnOS image."""
    marker = boot / "fnos.json"
    if not os.path.lexists(marker):
        if (uid, gid) != (65532, 65532) or account is not None:
            raise ValueError("unexpected manager account")
        return None
    regular(marker, 128)
    if (min(uid, gid) <= 0 or 65534 in (uid, gid) or account != f"{uid}:{gid}"
            or _data(marker) != {"initial": _stamp(_image(boot)[0])}):
        raise ValueError("unexpected package account")
    return account


def environment(*, inspecting=False):
    if (sys.platform != "linux" or not sys.flags.isolated or not sys.dont_write_bytecode
            or Path(__file__).resolve().parents[2] != BOOT
            or any(os.path.lexists(path) for path in ("/run/docker.sock", "/var/run/docker.sock",
                                                       "/run/containerd/containerd.sock", "/run/podman/podman.sock"))):
        raise ValueError("not the paired image")
    account = _package_user(BOOT, os.geteuid(), os.getegid(), os.environ.get("AVERA_FNOS_PACKAGE"))
    status = dict(row.split(":", 1) for row in Path("/proc/self/status").read_text().splitlines() if ":" in row)
    if (int(status["NoNewPrivs"]) != 1 or int(status["CapEff"], 16)
            or int(status["CapPrm"], 16) or int(status["CapBnd"], 16)):
        raise ValueError("unexpected privilege")
    mounts = _mounts(Path("/proc/self/mountinfo").read_text(errors="surrogateescape"), inspecting=inspecting)
    for path in (STATE, MEDIA, BOOT):
        if path.resolve() != path or not path.is_dir():
            raise ValueError("placement")
    owner = STATE.stat()
    if (owner.st_uid != os.geteuid() or owner.st_mode & 0o077
            or account is not None and owner.st_gid != os.getegid()):
        raise ValueError("state ownership")
    media = MEDIA.stat()
    if not os.access(MEDIA, os.R_OK | os.X_OK):
        raise ValueError("unavailable media")
    # Keep no host paths in the record. Detect substitution without scanning
    # directories, opening a media file or assuming that an empty root is gone.
    identity = [mounts[MEDIA.as_posix()][1:], media.st_ino]
    if account is not None:
        identity.append(account)
    return _stamp(identity)


def _image(boot):
    config = _data(boot / "initial.json")
    regular(boot / "release.pub", 32)
    key = (boot / "release.pub").read_bytes()
    if (set(config) != {"format", "target", "feed", "offline", "key"} or len(key) != 32
            or config["format"] != "avera-container-v1"
            or config["key"] != hashlib.sha256(key).hexdigest()
            or not re.fullmatch("[a-f0-9]{64}", config["target"])
            or config["offline"] is not (config["feed"] is None) or config["feed"] == ""):
        raise ValueError("unexpected image")
    return config, key


def _identity(parent: Path, conf):
    return dict(instance=conf["instance"], program=digest(parent / "installation.json"),
                channel=digest(parent / "channel/pair.json"), internal=digest(parent / "internal/pair.json"))


def _check(parent, seed, key, media):
    conf = _data(parent / "installation.json")
    regular(parent / "release.pub", 32)
    if (conf.get("container") != {"image": _stamp(seed), "media": media}
            or conf.get("offline") is not seed["offline"] or conf.get("feed") != seed["feed"]
            or (parent / "release.pub").read_bytes() != key or "enrolled" in conf
            or conf.get("port") != PORT or conf.get("host") != "0.0.0.0"):
        raise ValueError("different manager or mount")
    return _identity(parent, conf)


def recheck(root):
    if root != STATE / "instance" or _data(STATE / "paired.json") != _check(root, *_image(BOOT), environment()):
        raise ValueError("deployment changed")


def open_installation(volume: Path, boot: Path, media: str, *, name=NAME, zone="Asia/Shanghai"):
    """Only an image-created empty volume can be initialized. Lost state is never a first install."""
    seed, key = _image(boot)
    fresh = volume / "fresh.json"
    mark = volume / "paired.json"
    parent = volume / "instance"
    entries = {p.name for p in volume.iterdir()}
    if (volume.resolve() != volume or parent.resolve() != parent or not re.fullmatch("[a-f0-9]{64}", media)
            or not entries <= {"instance", "fresh.json", "paired.json", "service.lock"}
            or not ({"fresh.json", "paired.json"} & entries)):
        raise ValueError("unexpected storage")
    if "fresh.json" in entries:
        if _data(fresh) != {"initial": _stamp(seed)}:
            raise ValueError("unexpected initial marker")
        if "instance" not in entries:
            if "paired.json" in entries:
                raise ValueError("paired data missing")
            with _setup(parent) as stage:
                initialize(stage, key, boot / "initial", seed["target"], host="0.0.0.0",
                           port=PORT, name=name, zone=zone, feed=seed["feed"])
                conf = _data(stage / "installation.json")
                conf.update(container=dict(image=_stamp(seed), media=media), offline=seed["offline"])
                _write(stage / "installation.json", conf)
                _swap(stage, parent)
        if (_data(parent / "active.json") != dict(target=seed["target"], previous="", checkpoint="")
                or _data(parent / "first-boot.json") != dict(instance=_data(parent / "installation.json")["instance"],
                                                           target=seed["target"])
                or any((parent / "live/db").iterdir())):
            raise ValueError("refuse to initialize old state")
        identity = _check(parent, seed, key, media)
        if "paired.json" not in entries:
            _write(mark, identity)
        if _data(mark) != identity:
            raise ValueError("different instance")
        fresh.unlink()
        sync_dir(volume)
    if _data(mark) != _check(parent, seed, key, media):
        raise ValueError("changed pairing")
    app = Installation(parent)
    if name != app.conf["name"] or zone != app.conf["zone"]:
        raise ValueError("settings changed")
    return app


def serve(stop):
    media = environment()
    name = os.environ.get("AVERA_SERVER_NAME", NAME).strip()
    zone = os.environ.get("AVERA_UPGRADE_ZONE", "Asia/Shanghai")
    if re.search(r"[\x00-\x1f\x7f]", name):
        raise ValueError("server name")
    with exclusive(STATE):
        app = open_installation(STATE, BOOT, media, name=name, zone=zone)
        with app.serving():
            print("已连接本机升级助手。只更新应用，基础镜像和部署设置保持不变。", flush=True)
            waiting = ""
            while True:
                if stop.is_set():
                    if recovery_wait(app.engine.status()) or app.runtime._stop_idle():
                        return 0
                    # A stop request cannot become a forced handoff on timeout.
                    threading.Event().wait(2)
                    continue
                app.tick()
                last = app.engine.status()
                if last and last["state"] == "rescue":
                    raise RuntimeError("recovery required")
                reason = recovery_wait(last)
                if reason and waiting != reason:
                    print(app.controls._job(last)["message"], flush=True)
                waiting = reason
                if app.runtime.child is not None and app.runtime.child.poll() is not None:
                    raise RuntimeError("application exited")
                stop.wait(3)


def main():
    if sys.argv[1:] == ["recovery-check"]:
        return recovery_check()
    if len(sys.argv) != 1:
        return 2
    os.umask(0o077)
    stop = threading.Event()
    for kind in (signal.SIGINT, signal.SIGTERM):
        signal.signal(kind, lambda *_: stop.set())
    try:
        return serve(stop)
    except Exception:
        print("未能安全启动。请保留资料卷，检查原镜像、卷权限与只读媒体挂载。不要初始化空库。", file=sys.stderr)
        recovery_check()
        return 3


def recovery_check():
    from .diagnose import Report, inspect, output
    try:
        media = environment(inspecting=True)
        seed, public = _image(BOOT)
        root = STATE / "instance"
        if _data(STATE / "paired.json") != _check(root, seed, public, media):
            raise ValueError("pairing")
        report = inspect(root, pinned=public)
    except Exception:
        report = Report(18, ("暂时无法确认资料卷或配对。请保留整份资料，检查原镜像、媒体目录和读取权限。",))
    return output(report)
