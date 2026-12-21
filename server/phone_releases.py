"""Authenticated, read-only access to an installer-approved Android release.

Never reuse the legacy server version as a client version. The request cannot
select a release directory, URL or public key. The device independently checks
its installed APK signer, package name and increasing build number before export.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from server.config import VERSION

PACKAGE = "io.github.dogmicats.avera"
MAX_APK = 512 * 1024 * 1024
SIGNING_CONTEXT = b"AVera Android release v1\0"
ABIS = frozenset(("arm64-v8a", "armeabi-v7a", "x86_64"))
HEX = re.compile("[0-9a-f]{64}")
VERSION_NAME = re.compile("[0-9][a-zA-Z0-9.+_-]{0,79}")


def _regular(path: Path, limit: int):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path
            or not 0 < info.st_size <= limit):
        raise ValueError("invalid release object")
    return info


def _open(path: Path, limit: int):
    before = _regular(path, limit)
    f = path.open("rb")
    try:
        if not os.path.samestat(before, os.fstat(f.fileno())):
            raise ValueError("changed release object")
        return f
    except BaseException:
        f.close()
        raise


def _read(path: Path, maximum: int) -> bytes:
    with _open(path, maximum) as f:
        raw = f.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError("release too large")
        return raw


def _channel():
    location = os.environ.get("AVERA_CLIENT_RELEASES", "")
    key = os.environ.get("AVERA_CLIENT_PUBLIC_KEY", "")
    if location or key:
        if not location or not HEX.fullmatch(key):
            raise ValueError("incomplete release channel")
        folder = Path(location)
        public = bytes.fromhex(key)
    elif link := os.environ.get("AVERA_UPGRADE_CONNECTION"):
        channel = Path(link)
        if channel.name != "channel":
            return None
        folder = channel.parent / "repository" / "android"
        if not folder.exists():
            return None
        public = _read(channel.parent / "release.pub", 32)
    else:
        return None
    if not folder.is_absolute() or folder.resolve(strict=True) != folder or not folder.is_dir():
        raise ValueError("invalid release directory")
    return folder, Ed25519PublicKey.from_public_bytes(public)


def _unique_fields(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("duplicate release field")
    return dict(pairs)


def _validate(data, now):
    if not isinstance(data, dict) or set(data) != {
        "format", "package", "code", "version", "notes", "min_sdk", "abis", "size",
        "sha256", "signer", "expires", "servers",
    }:
        raise ValueError("release fields")
    if (data["format"] != "avera-android-v1" or data["package"] != PACKAGE
            or not VERSION_NAME.fullmatch(data["version"])
            or not HEX.fullmatch(data["sha256"]) or not HEX.fullmatch(data["signer"])):
        raise ValueError("release identity")
    for k, low, high in (("code", 1, 2100000000), ("min_sdk", 1, 1000), ("size", 1, MAX_APK),
                         ("expires", now + 1, 2**53 - 1)):
        if type(data[k]) is not int or not low <= data[k] <= high:
            raise ValueError("release constraints")
    for k, limit in (("abis", len(ABIS)), ("servers", 64)):
        values = data[k]
        if (not isinstance(values, list) or not 1 <= len(values) <= limit
                or any(not isinstance(v, str) for v in values) or len(values) != len(set(values))):
            raise ValueError("compatibility")
    if not set(data["abis"]) <= ABIS or not all(VERSION_NAME.fullmatch(v) for v in data["servers"]):
        raise ValueError("compatibility")
    notes = data["notes"]
    if not isinstance(notes, str) or len(notes) > 1600 or any(not ch.isprintable() and ch != "\n" for ch in notes):
        raise ValueError("notes")


@dataclass(frozen=True)
class AndroidRelease:
    path: Path
    data: dict

    @property
    def compatible(self):
        return VERSION in self.data["servers"]

    def public(self):
        return {k: v for k, v in self.data.items() if k not in ("servers", "format")}

    def verified_stream(self) -> BinaryIO:
        f = _open(self.path, self.data["size"])
        try:
            if os.fstat(f.fileno()).st_size != self.data["size"] or f.read(4) != b"PK\x03\x04":
                raise ValueError("not an apk")
            f.seek(0)
            if hashlib.file_digest(f, "sha256").hexdigest() != self.data["sha256"]:
                raise ValueError("wrong apk")
            f.seek(0)
            return f
        except BaseException:
            f.close()
            raise


def current() -> AndroidRelease | None:
    channel = _channel()
    if channel is None:
        return None
    folder, key = channel
    raw = _read(folder / "android.json", 16384)
    key.verify(_read(folder / "android.sig", 64), SIGNING_CONTEXT + raw)
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    _validate(data, int(time.time()))
    path = folder / (data["sha256"] + ".apk")
    if _regular(path, data["size"]).st_size != data["size"]:
        raise ValueError("incomplete apk")
    return AndroidRelease(path, data)
