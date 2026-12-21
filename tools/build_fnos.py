"""Stage the fnOS x86_64 package for an immutable, separately built manager.

Use the --fnos context from build_managed_container.py and the digest of
the image built from it. Inspect the result before running fnpack in that
directory. This tool does not sign, install, publish or contact a registry.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from PIL import Image
import yaml

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from deploy.upgrade.container import _image, _stamp
from deploy.upgrade.feed import location
from deploy.upgrade.packages import inspect_bundle, read_release, regular
from tools.release_files import checked, write_files


def _profile(context: Path, public_key: bytes):
    boot = context / "boot"
    seed, key = _image(boot)
    if key != public_key or seed["offline"]:
        raise ValueError("Expected the trusted online manager")
    location(seed["feed"])
    stamp = _stamp(seed)
    for path in (boot / "fnos.json", context / "fresh.json"):
        regular(path, 128)
        if json.loads(path.read_bytes()) != {"initial": stamp}:
            raise ValueError("Image and package initialization mismatch")
    edition, release = read_release(boot / "initial", seed["target"],
                                    Ed25519PublicKey.from_public_bytes(key), "linux-x86_64-py312")
    version = checked(ROOT, "VERSION").decode().strip()
    if edition.version != version or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-z0-9.]+)?", version):
        raise ValueError("Package and application versions must match")
    inspect_bundle(release.artifact, version)
    return stamp, version


def _revision(version: str):
    # fnpack accepts only integer revisions. Internal 0.x milestones use
    # base 100 per component, with zero reserved for an absent component.
    if re.fullmatch(r"\d+\.\d+\.\d+", version):
        return version
    m = re.fullmatch(r"(0\.\d+\.\d+)-m([1-9]\d?)(?:\.([1-9]\d?)(?:\.([1-9]\d?))?)?", version)
    if not m:
        raise ValueError("Unknown fnOS revision order")
    major, minor, patch = (int(n or "0") for n in m.groups()[1:])
    return f"{m[1]}-{major * 10000 + minor * 100 + patch}"


def _compose(digest: str):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected an immutable managed image digest")
    # Keep the ordinary manager's resource limits, rescue command, lifecycle,
    # read-only root and disabled external updater. No host directory input.
    service = yaml.safe_load(checked(ROOT, "deploy/compose.managed.yml"))["services"]["avera"]
    if (set(service) != {"image", "user", "read_only", "init", "cap_drop", "security_opt",
                         "restart", "stop_grace_period", "tmpfs", "ports", "environment",
                         "volumes", "labels"} or service["read_only"] is not True
            or service["cap_drop"] != ["ALL"] or service["security_opt"] != ["no-new-privileges:true"]
            or service["labels"] != {"com.centurylinklabs.watchtower.enable": "false"}):
        raise ValueError("Review the managed template before packaging")
    account = "${TRIM_UID:?Missing package user}:${TRIM_GID:?Missing package group}"
    service.update(
        image=f"ghcr.io/dogmicats/avera@sha256:{digest}",
        platform="linux/amd64", user=account, ports=["${TRIM_SERVICE_PORT:?Missing package port}:8780"],
        environment={"AVERA_FNOS_PACKAGE": account, "AVERA_SERVER_NAME": "AVera · 飞牛",
                     "AVERA_UPGRADE_ZONE": "Asia/Shanghai"},
        volumes=[
            dict(type="bind", source="${TRIM_PKGVAR:?Missing private state}/avera/state",
                 target="/var/lib/avera", bind={"create_host_path": False}),
            dict(type="bind", source="${TRIM_DATA_ACCESSIBLE_PATHS:?Authorize one media directory first}",
                 target="/media", read_only=True, bind={"create_host_path": False}),
        ],
    )
    return yaml.safe_dump({"services": {"avera": service}}, allow_unicode=True, sort_keys=False,
                          width=256).encode()


def _icons():
    with Image.open(io.BytesIO(checked(ROOT, "packages/design-tokens/assets/avera-icon-1024.png"))) as origin:
        if origin.size != (1024, 1024) or origin.format != "PNG":
            raise ValueError("Unexpected application icon")
        for side, title in ((64, "ICON.PNG"), (256, "ICON_256.PNG")):
            out = io.BytesIO()
            origin.resize((side, side), Image.Resampling.LANCZOS).save(out, format="PNG")
            yield title, out.getvalue()
            yield f"app/ui/images/icon_{side}.png", out.getvalue()


def _json(config: dict):
    return (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()


def _contents(context: Path, public_key: bytes, digest: str):
    if context.resolve() != context:
        raise ValueError("Invalid image context")
    stamp, version = _profile(context, public_key)
    compose = _compose(digest)
    manifest = dict(appname="avera", version=_revision(version), display_name="AVera", platform="x86",
                    desc="私人影音库。首次启动前，请在应用设置中授权一个片库根目录。影片将以只读方式访问。",
                    source="thirdparty", maintainer="AVera", distributor="AVera",
                    desktop_uidir="ui", desktop_applaunchname="avera.main", service_port="8780",
                    checkport="true", ctl_stop="true", disable_authorization_path="false")
    launch = dict(title="AVera", icon="images/icon_{0}.png", type="url", protocol="http",
                  port=manifest["service_port"], url="/", allUsers=False)
    privilege = {"defaults": {"run-as": "package"}, "username": "avera", "groupname": "avera"}
    resource = {"docker-project": {"projects": [{"name": "avera-fnos", "path": "docker"}]}}
    program = checked(ROOT, "deploy/managed/fnos.sh").decode().replace("\r\n", "\n")
    if program.count("@SEED@") != 1 or program.count("@IMAGE@") != 1:
        raise ValueError("Missing manager binding")
    files = {
        **dict(_icons()),
        "manifest": "".join(f"{name}={value}\n" for name, value in manifest.items()).encode(),
        "app/ui/config": _json({".url": {"avera.main": launch}}),
        "app/VERSION": (version + "\n").encode(),
        "app/docker/docker-compose.yaml": compose,
        "config/privilege": _json(privilege),
        "config/resource": _json(resource),
        "cmd/main": program.replace("@SEED@", stamp).replace("@IMAGE@", digest).encode(),
    }
    for action in ("install", "upgrade", "config", "uninstall"):
        for step in ("init", "callback"):
            name = f"{action}_{step}"
            files[f"cmd/{name}"] = f'#!/bin/bash\nexec /bin/bash "$(dirname "$0")/main" {name}\n'.encode()
    return files


def prepare(output: Path, context: Path, public_key: bytes, digest: str):
    if (output.exists() or output.resolve() != output or not output.parent.is_dir()
            or output.is_relative_to(context)):
        raise ValueError("Choose a new directory outside the image context")
    files = _contents(context, public_key, digest)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        folder = Path(td) / "avera"
        write_files(folder, files)
        (folder / "wizard").mkdir()
        for script in (folder / "cmd").iterdir():
            script.chmod(0o755)
        if output.exists():
            raise FileExistsError(output.name)
        folder.rename(output)


def _members(data: bytes, allowed: set[str], directories: set[str]):
    """Read a small known layout without extracting host files."""
    limit = 4 << 20
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
        raw = compressed.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Unexpected package size")
    result, seen = {}, set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            name = member.name
            if name in seen or member.mode & 0o7022:
                raise ValueError("Duplicate or unsafe package member")
            seen.add(name)
            if member.isdir() and name in directories:
                continue
            if (not member.isfile() or member.issparse() or name not in allowed
                    or not 0 < member.size < limit or name.startswith("cmd/") and not member.mode & 0o100):
                raise ValueError("Unexpected file or non-executable script")
            result[name] = archive.extractfile(member).read()
    if result.keys() != allowed or seen != allowed | directories:
        raise ValueError("Incomplete package")
    return result


def verify_debug(package: Path, context: Path, public_key: bytes, digest: str):
    """Check an unsigned fnpack --nosign result against fresh trusted inputs.

    Does not authenticate a signed package or replace fnOS signature checks.
    """
    regular(package, 4 << 20)
    files = _contents(context, public_key, digest)
    outer = {k: v for k, v in files.items() if not k.startswith("app/")}
    inner = {k[4:]: v for k, v in files.items() if k.startswith("app/")}
    # fnpack repeats both resource declarations inside the application.
    inner.update({k: v for k, v in outer.items() if k.startswith("config/")})
    data = _members(package.read_bytes(), set(outer) | {"app.tgz"}, {"cmd", "config", "wizard"})
    payload = data.pop("app.tgz")
    actual = _members(payload, set(inner), {"docker", "ui", "ui/images", "config"})
    # fnpack reformats the manifest and adds this non-security checksum.
    lines = data.pop("manifest").decode().splitlines()
    fields = [tuple(part.strip() for part in line.split("=", 1)) for line in lines]
    expected = [tuple(line.split("=", 1)) for line in outer.pop("manifest").decode().splitlines()]
    expected.append(("checksum", hashlib.md5(payload, usedforsecurity=False).hexdigest()))
    if data != outer or actual != inner or fields != expected:
        raise ValueError("Debug package differs from reviewed inputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New staging directory, or the FPK file with --check-debug")
    parser.add_argument("--check-debug", action="store_true", help="Verify a local fnpack build --nosign result")
    parser.add_argument("--context", required=True, type=Path)
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--image-sha256", required=True)
    args = parser.parse_args()
    trusted = args.public_key.absolute()
    regular(trusted, 32)
    action = verify_debug if args.check_debug else prepare
    action(args.output.absolute(), args.context.absolute(), trusted.read_bytes(), args.image_sha256)
