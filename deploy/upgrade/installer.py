"""Independent managed installation. The HTTP application cannot choose paths or execute commands."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import secrets
import shutil
import sqlite3
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from server.upgrade_wire import Pair

from .control import Controls, administrator, listen
from .feed import Repository, location
from .locks import exclusive
from .packages import atomic, read_release, regular
from .runtime import ManagedRuntime, _data
from .supervisor import PortInUse, Supervisor, _TERMINAL
from .windows import NightWindow


def architecture():
    return f"{sys.platform}-{platform.machine().lower()}-py{sys.version_info.major}{sys.version_info.minor}"


def _write(path, data):
    atomic(path, json.dumps(data, sort_keys=True, ensure_ascii=False).encode())


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def initialize(root: Path, pubkey: bytes, origin: Path, target: str, *, host="127.0.0.1", port=8780,
               name="AVera", zone="UTC", start=60, end=300, reserve=1024**3, slot_limit=32 * 1024**3, feed=None):
    """New installations only. Never adopt an existing data directory implicitly."""
    if (root.resolve() != root or root.exists() or not root.parent.is_dir()
            or host not in ("127.0.0.1", "0.0.0.0") or not 1024 <= port <= 65535
            or not name.strip() or len(name) > 80 or reserve < 0 or slot_limit <= 0):
        raise ValueError("installation")
    if feed is not None:
        location(feed)
    NightWindow(zone, start, end).bounds(time.time())
    key = Ed25519PublicKey.from_public_bytes(pubkey)
    read_release(origin, target, key, architecture())
    root.mkdir(mode=0o700)
    instance = secrets.token_hex(16)
    for sub in ("repository", "versions", "recovery", "channel", "internal", "live",
                "live/db", "live/assets", "live/plugins"):
        (root / sub).mkdir(mode=0o700)
    used = {port}
    for sub in ("channel", "internal"):
        p = _port()
        while p in used:
            p = _port()
        used.add(p)
        _write(root / sub / "pair.json", dict(instance=instance, port=p, key=secrets.token_hex(32)))
    atomic(root / "release.pub", pubkey)
    for ext in (".zip", ".json", ".sig"):
        src = origin / (target + ext)
        shutil.copyfile(src, root / "repository" / src.name)
    read_release(root / "repository", target, key, architecture())
    _write(root / "active.json", dict(target=target, previous="", checkpoint=""))
    _write(root / "first-boot.json", dict(instance=instance, target=target))
    _write(root / "installation.json", dict(instance=instance, host=host, port=port, name=name,
                                            zone=zone, start=start, end=end, reserve=reserve, slot_limit=slot_limit, feed=feed))


class Installation:
    def __init__(self, root, *, executable=sys.executable, plugin_attest=None, order_attest=None):
        self.root = root
        if root.resolve() != root or os.name == "posix" and root.stat().st_mode & 0o077:
            raise ValueError("installation")
        conf = _data(root / "installation.json")
        self.conf = conf
        self.pair = Pair.load(root / "channel")
        if conf["instance"] != self.pair.instance:
            raise ValueError("identity")
        self.key = Ed25519PublicKey.from_public_bytes((root / "release.pub").read_bytes())
        self.repo = root / "repository"
        self.arch = architecture()
        self.night = NightWindow(conf["zone"], conf["start"], conf["end"])
        state = _data(self.root / "active.json")
        edition, release = read_release(self.repo, state["target"], self.key, self.arch, installed=True)
        # Only the trusted launcher can supply these read-only witnesses.
        # No adapter path, arguments or bypass bits are accepted from the app.
        self.runtime = ManagedRuntime(root, [edition], {edition.target: release}, executable=executable,
                                      plugin_attest=plugin_attest, order_attest=order_attest)
        self.engine = Supervisor(root, conf["instance"], self.key, self.arch, self.runtime.releases, self.runtime)
        self.controls = Controls(self.engine, conf["name"], self.night, [edition],
                                 lambda actor, session: administrator(self.runtime.live / "db/user.db", actor, session),
                                 self.offers)
        self.feed = (Repository(root, conf["feed"], self.key, self.arch, conf["reserve"])
                     if conf.get("feed") else None)
        if self.feed:
            self.engine.obtain = self.feed.obtain
        self.next_target = self.previous = None
        self._seen = None
        self.refresh()

    def _load(self, target, *, installed=False):
        edition, release = read_release(self.repo, target, self.key, self.arch, installed=installed)
        self.runtime.releases[target] = self.engine.releases[target] = release
        self.runtime.editions[target] = self.controls.by_hash[target] = edition

    def refresh(self, *, online=False):
        """Inspect a local, signed channel without holding up status reads during hashing."""
        channel = self.repo / "channel.json"
        state = _data(self.root / "active.json")
        previous, target = state.get("previous"), None
        if self.feed is None and channel.exists():
            try:
                regular(channel, 8192)
                signature = self.repo / "channel.sig"
                regular(signature, 64)
                raw = channel.read_bytes()
                self.key.verify(signature.read_bytes(), raw)
                info = json.loads(raw)
                if (set(info) == {"product", "arch", "target", "expires"} and info["product"] == "AVera"
                        and info["arch"] == self.arch and type(info["expires"]) is int
                        and info["expires"] > time.time() and re.fullmatch("[a-f0-9]{64}", info["target"])):
                    target = info["target"]
            except Exception:
                target = None
        job = self.engine.status()
        pending = job["target"] if job and job["state"] not in _TERMINAL else None
        if self.feed:
            idle = bool(online and self.runtime.running and not pending and not self.engine._busy())
            remote = self.feed.poll(state["target"], pending=pending, idle=idle)
            self.controls.source_issue = self.feed.issue
            if remote and remote[0].target not in (state["target"], previous):
                edition, release = remote
                target = edition.target
                self.runtime.releases[target] = self.engine.releases[target] = release
                self.runtime.editions[target] = self.controls.by_hash[target] = edition
        stamp = (state["target"], target, previous, pending)
        if self._seen == stamp:
            return
        invalid = set()
        for wanted in {target, previous, pending} - {None, "", state["target"]}:
            if self.feed and wanted == target and not self.runtime.releases[target].artifact.exists():
                continue
            try:
                self._load(wanted, installed=wanted == previous or wanted == pending)
            except Exception:
                invalid.add(wanted)
        self.next_target = target if target not in invalid else None
        self.previous = previous if previous not in invalid else None
        self._seen = None if invalid else stamp

    def offers(self, current):
        def eligible(target, rollback=False):
            if not target or target == current or target not in self.engine.releases:
                return None
            info = json.loads(self.engine.releases[target].manifest)
            if (info["expires"] <= time.time() or
                    (self.runtime.reverse_edge(current, target) is False if rollback else current not in info["from"]) or
                    any(info["schema"][k] < v for k, v in json.loads(self.engine.releases[current].manifest)["schema"].items())):
                return None
            return target
        previous = _data(self.root / "active.json").get("previous")
        upgrade = eligible(self.next_target)
        try:
            rollback = eligible(previous, True) if previous != upgrade else None
        except (OSError, ValueError):
            rollback = None
        return upgrade, rollback

    def start(self):
        rt = self.runtime
        job = self.engine.status()
        version = rt.current()
        pending = job["target"] if job and job["state"] not in _TERMINAL else None
        trial_job = job["id"] if job and job["state"] in {"trial", "restoring"} else ""
        try:
            status = rt.attach((version, pending), trial_job=trial_job)
        except PortInUse:
            if not trial_job:
                raise
            # Only the journaled trial can enter pre-admission recovery.
            self.engine.tick()
            return
        if job and job["state"] in {"fencing", "snapshot", "trial", "restoring", "committed", "rescue"}:
            self.engine.tick()
            return
        if not status:
            rt._launch(version)
        if not status or not status["live"]:
            rt.serve("", version)

    def tick(self):
        self.refresh(online=True)
        self.engine.tick()

    @contextmanager
    def serving(self):
        with exclusive(self.root), listen(self.pair, self.controls):
            self.start()
            yield self


def main():
    parser = argparse.ArgumentParser(description="AVera managed installation")
    parser.add_argument("action", choices=("init", "run", "status", "inspect", "adopt", "recovery-check"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--edition")
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--public-key", type=Path)
    parser.add_argument("--feed", help="Trusted HTTPS directory for this installation (init only)")
    parser.add_argument("--zone", default="UTC")
    parser.add_argument("--name", default="AVera")
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--listen-lan", action="store_true")
    args = parser.parse_args()
    root = args.root.absolute()
    if args.action in {"inspect", "adopt"}:
        from .adopt import Ineligible, adopt
        if not (args.repository and args.public_key and args.edition):
            parser.error("请用配套安装器选择已签名的当前版本。")
        try:
            report = adopt(root, args.public_key.read_bytes(), args.repository.absolute(), args.edition,
                           apply=args.action == "adopt", zone=args.zone, feed=args.feed)
        except Ineligible as exc:
            parser.exit(2, f"{exc}\n")
        except Exception:
            parser.exit(2, "接入检查未通过。请确认许可仍然有效，程序签名、原安装目录和资料完整。\n")
        print("已接入，保留原资料和恢复点。请用配套安装器的 run 命令指定原资料目录启动。" if report["installed"]
              else "初步检查通过。接入时还会用副本验证启动和权限。")
        return
    if args.action == "init":
        if not (args.repository and args.public_key and args.edition):
            parser.error("installation requires a trusted release, repository and public key")
        initialize(root, args.public_key.read_bytes(), args.repository.absolute(), args.edition,
                   host="0.0.0.0" if args.listen_lan else "127.0.0.1", port=args.port,
                   name=args.name, zone=args.zone, feed=args.feed)
        return
    # An enrolled operator uses the original data location for every action.
    from server.upgrade_enrollment import companion
    if root.name and not (root / "installation.json").exists():
        adjacent = companion(root)
        if (adjacent / "installation.json").is_file():
            root = adjacent
    if args.action == "recovery-check":
        from .diagnose import inspect, output
        raise SystemExit(output(inspect(root)))
    if args.action == "status":
        # Offline inspection never starts or switches a server.
        with contextlib.closing(sqlite3.connect((root / "upgrade.sqlite").as_uri() + "?mode=ro", uri=True)) as conn:
            print(conn.execute("SELECT state,updated FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone())
        return
    app = Installation(root)
    with app.serving():
        while True:
            app.tick()
            time.sleep(3)


if __name__ == "__main__":
    main()
