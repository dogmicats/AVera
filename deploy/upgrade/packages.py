"""Signed application bundles for an existing, ABI-compatible installer.

The release key and repository are owned by the installer. A web request only
selects a previously verified digest. No command, module or URL comes from it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .control import Edition
from .supervisor import Release

FORMAT = "avera-app-v1"
_MAX_SIZE = 512 * 1024 * 1024
_DIGEST = re.compile(r"[a-f0-9]{64}")
_REQUIRED = {"VERSION", "server/app.py", "server/upgrade_wire.py", "apps/web/dist/index.html",
             "apps/web/dist/assets/avera-app.js", "apps/web/dist/assets/avera-app.css"}


def regular(path: Path, maximum=None):
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or (maximum is not None and info.st_size > maximum)):
        raise ValueError("unexpected file")
    return info


def digest(path: Path):
    before = regular(path)
    with path.open("rb") as h:
        value = hashlib.file_digest(h, "sha256").hexdigest()
    after = regular(path)
    if (not os.path.samestat(before, after) or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
        raise ValueError("changed")
    return value


def sync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic(path: Path, data: bytes, mode=0o600):
    if path.resolve() != path:
        raise ValueError("unexpected path")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".update-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _check_name(name: str):
    if (not (name == "VERSION" or name.startswith(("server/", "apps/web/dist/", "packages/design-tokens/",
                                                   "apps/userscript/", "plugins-examples/", "apps/legacy-dev/")))
            or len(name) > 255 or re.search(r"[^A-Za-z0-9./_@+-]", name)
            or any(not part or part.startswith(".") or part.endswith(".") or part == "__pycache__"
                   or re.fullmatch(r"(?i:CON|AUX|NUL|PRN|COM\d|LPT\d)(?:\..*)?", part)
                   for part in name.split("/"))
            or name.lower().endswith((".pyo", ".pyc", ".exe", ".dll", ".so", ".pyd", ".db", ".env", ".log"))):
        raise ValueError("archive path")


def inspect_bundle(package: Path, version: str, *, extract: Path | None = None) -> dict[str, str]:
    regular(package, _MAX_SIZE)
    hashes, names, total = {}, set(), 0
    with zipfile.ZipFile(package, "r") as archive:
        if len(archive.infolist()) > 20000:
            raise ValueError("archive size")
        for item in archive.infolist():
            name = item.filename
            _check_name(name)
            total += item.file_size
            if (item.orig_filename != name or name.lower() in names or total > _MAX_SIZE
                    or item.flag_bits & 1 or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("archive entry")
            names.add(name.lower())
            checksum = hashlib.sha256()
            if extract:
                dest = extract / name
                dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                if dest.resolve() != dest or not dest.is_relative_to(extract):
                    raise ValueError("placement")
            with archive.open(item) as src:
                handle = dest.open("xb") if extract else None
                try:
                    count = 0
                    while chunk := src.read(1 << 20):
                        checksum.update(chunk)
                        count += len(chunk)
                        if count > item.file_size:
                            raise ValueError("entry length")
                        if handle:
                            handle.write(chunk)
                    if count != item.file_size:
                        raise ValueError("entry length")
                    if handle:
                        handle.flush()
                        os.fsync(handle.fileno())
                finally:
                    if handle:
                        handle.close()
            hashes[name] = checksum.hexdigest()
        if (not _REQUIRED <= hashes.keys() or archive.getinfo("VERSION").file_size > 128
                or archive.read("VERSION").decode().strip() != version):
            raise ValueError("app incomplete")
    return hashes


def read_description(repo: Path, target: str, key: Ed25519PublicKey, arch: str,
                     manifest: bytes, signature: bytes, *, installed=False):
    if not _DIGEST.fullmatch(target) or repo.resolve() != repo or len(manifest) > 16384 or len(signature) != 64:
        raise ValueError("edition")
    release = Release(repo / (target + ".zip"), manifest, signature)
    key.verify(release.signature, release.manifest)
    info = json.loads(release.manifest)
    if (set(info) != {"product", "arch", "target", "from", "expires", "format", "notes", "schema", "version"}
            or info["format"] != FORMAT or info["arch"] != arch or info["product"] != "AVera"
            or info["target"] != target or type(info["expires"]) is not int
            or not installed and info["expires"] <= time.time()
            or not isinstance(info["from"], list) or not all(_DIGEST.fullmatch(k) for k in info["from"])
            or not re.fullmatch(r"[A-Za-z0-9_+.-]{1,80}", info["version"])
            or type(info["notes"]) is not str or len(info["notes"]) > 600
            or type(info["schema"]) is not dict or set(info["schema"]) != {"catalog", "user"}
            or any(type(n) is not int or n < 1 for n in info["schema"].values())):
        raise ValueError("manifest")
    return Edition(target, info["version"], info["notes"]), release


def read_release(repo: Path, target: str, key: Ed25519PublicKey, arch: str, *, installed=False):
    if not _DIGEST.fullmatch(target) or repo.resolve() != repo:
        raise ValueError("edition")
    metadata = repo / (target + ".json")
    signature = repo / (target + ".sig")
    regular(metadata, 16384)
    regular(signature, 64)
    edition, release = read_description(repo, target, key, arch, metadata.read_bytes(),
                                        signature.read_bytes(), installed=installed)
    regular(release.artifact, _MAX_SIZE)
    if digest(release.artifact) != target:
        raise ValueError("package")
    return edition, release


def prepare_tree(root: Path, release: Release, edition: Edition) -> Path:
    """An installed tree can be reused only if it still matches the signed artifact."""
    if (not _DIGEST.fullmatch(edition.target) or root.resolve() != root or not root.is_dir()
            or digest(release.artifact) != edition.target):
        raise ValueError("artifact")
    path = root / edition.target
    if path.resolve() != path:
        raise ValueError("placement")
    if not path.exists():
        tmp = Path(tempfile.mkdtemp(dir=root, prefix=".unpack-"))
        try:
            expected = inspect_bundle(release.artifact, edition.version, extract=tmp)
            if digest(release.artifact) != edition.target:
                raise ValueError("changed")
            for folder, _, _ in os.walk(tmp, topdown=False):
                sync_dir(folder)
            tmp.rename(path)
            sync_dir(root)
        finally:
            if tmp.is_dir() and tmp.resolve() == tmp and tmp.parent == root:
                shutil.rmtree(tmp)
    else:
        expected = inspect_bundle(release.artifact, edition.version)
    verify_tree(path, expected)
    return path


def verify_tree(path: Path, expected: dict[str, str]):
    """Inspect an installed edition without unpacking a missing one."""
    if path.resolve() != path or not path.is_dir():
        raise ValueError("tree placement")
    actual = {}
    for p in path.rglob("*"):
        if p.resolve() != p:
            raise ValueError("tree link")
        if not p.is_dir():
            actual[p.relative_to(path).as_posix()] = digest(p)
    if actual != expected:
        raise ValueError("tree mismatch")
