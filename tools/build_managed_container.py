"""Stage a clean, per-architecture Linux application manager build context.

Only a public verification key and three files of a previously signed release
enter the context. The command never reads deployment settings or signs/pushes
an image. Use the resulting directory, never the checkout, as build context.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tomllib
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from deploy.upgrade.container import _stamp
from deploy.upgrade.feed import location
from deploy.upgrade.packages import inspect_bundle, read_release, regular
from tools.release_files import notices, write_files

MODULES = (
    "activity", "admission", "adopt", "cache", "child", "container", "continuity", "control", "diagnose",
    "feed", "installer", "locations", "locks", "packages", "plugins", "reconcile", "recovery",
    "remote_orders", "runtime", "slots", "snapshot", "supervisor", "windows",
)


def _copy(src: Path, dest: Path):
    regular(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as incoming, dest.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing)


def prepare(output: Path, repo: Path, key: bytes, target: str, arch: str, feed: str | None,
            *, fnos: bool = False):
    if output.exists() or output.resolve() != output or not output.parent.is_dir():
        raise ValueError("Choose a new build directory")
    if arch not in ("linux-x86_64-py312", "linux-aarch64-py312"):
        raise ValueError("Unsupported image architecture")
    if fnos and arch != "linux-x86_64-py312":
        raise ValueError("The fnOS package is for x86_64 only")
    if feed is not None:
        location(feed)
    verifier = Ed25519PublicKey.from_public_bytes(key)
    read_release(repo, target, verifier, arch)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        context = Path(td) / "image"
        boot = context / "boot"
        initial = boot / "initial"
        for ending in (".zip", ".json", ".sig"):
            name = target + ending
            _copy(repo / name, initial / name)
        edition, release = read_release(initial, target, verifier, arch)
        contents = inspect_bundle(release.artifact, edition.version)
        for path in ("server/__init__.py", "server/upgrade_wire.py", "server/upgrade_enrollment.py"):
            _copy(ROOT / path, boot / path)
            if hashlib.sha256((boot / path).read_bytes()).hexdigest() != contents.get(path):
                raise ValueError("Incompatible application and installer")
        for module in MODULES:
            path = Path("deploy/upgrade") / (module + ".py")
            _copy(ROOT / path, boot / path)
        _copy(ROOT / "deploy/managed/boot.py", boot / "boot.py")
        _copy(ROOT / "deploy/managed/Dockerfile", context / "Dockerfile")
        _copy(ROOT / "LICENSE", boot / "LICENSE")
        write_files(boot, notices(ROOT, contents))
        config = dict(format="avera-container-v1", target=target, key=hashlib.sha256(key).hexdigest(),
                      feed=feed, offline=feed is None)
        (boot / "initial.json").write_text(json.dumps(config), encoding="ascii")
        if fnos:
            # Only this immutable image can accept an fnOS package account.
            (boot / "fnos.json").write_text(json.dumps({"initial": _stamp(config)}), encoding="ascii")
        (boot / "release.pub").write_bytes(key)
        (context / "fresh.json").write_text(json.dumps({"initial": _stamp(config)}), encoding="ascii")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]
        deps = project["dependencies"] + project["optional-dependencies"]["vision"]
        (context / "requirements.txt").write_text("\n".join(deps) + "\n", encoding="utf-8")
        if output.exists():
            raise FileExistsError(output.name)
        context.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repository", required=True, type=Path)
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--edition", required=True)
    parser.add_argument("--platform", required=True, choices=("amd64", "arm64"))
    parser.add_argument("--feed", required=True)
    parser.add_argument("--fnos", action="store_true", help="Build the separate fnOS manager image")
    args = parser.parse_args()
    architecture = "linux-" + {"amd64": "x86_64", "arm64": "aarch64"}[args.platform] + "-py312"
    prepare(args.output.absolute(), args.repository.resolve(strict=True),
            args.public_key.read_bytes(), args.edition, architecture, args.feed, fnos=args.fnos)
