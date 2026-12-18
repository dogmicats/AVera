"""One bounded, authenticated exchange with the local installer. No remote URLs."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import struct
from dataclasses import dataclass, field
from pathlib import Path

MAX_FRAME = 16384
INSTANCE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _read(sock: socket.socket, n: int) -> bytes:
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("installer disconnected")
        data.extend(chunk)
    return bytes(data)


def _send(sock, key, purpose, payload):
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(body) > MAX_FRAME:
        raise ValueError("size")
    mac = hmac.digest(key, purpose + body, "sha256")
    sock.sendall(struct.pack("!I", len(body)) + mac + body)


def _receive(sock, key, purpose):
    size, = struct.unpack("!I", _read(sock, 4))
    if not 1 <= size <= MAX_FRAME:
        raise ValueError("size")
    mac = _read(sock, 32)
    body = _read(sock, size)
    if not hmac.compare_digest(mac, hmac.digest(key, purpose + body, "sha256")):
        raise PermissionError("unpaired")
    value = json.loads(body)
    if type(value) is not dict:
        raise ValueError("object")
    return value


def session_digest(session_id: str) -> str:
    return hashlib.sha256(b"AVera update session v1\0" + session_id.encode()).hexdigest()


@dataclass(frozen=True)
class Pair:
    directory: Path
    instance: str
    port: int
    key: bytes = field(repr=False)

    @classmethod
    def load(cls, directory: Path) -> Pair:
        # The installer alone may create or change this binding.
        if not directory.is_absolute() or directory.resolve() != directory or not directory.is_dir():
            raise ValueError("path")
        path = directory / "pair.json"
        stat = path.lstat()
        if (path.resolve() != path or not path.is_file() or stat.st_nlink != 1 or stat.st_size > 1024
                or (os.name == "posix" and stat.st_mode & 0o077)):
            raise ValueError("binding")
        raw = json.loads(path.read_bytes())
        if (set(raw) != {"instance", "port", "key"} or not INSTANCE.fullmatch(raw["instance"])
                or type(raw["port"]) is not int or not (raw["port"] == 0 or 1024 <= raw["port"] <= 65535)
                or not re.fullmatch("[0-9a-f]{64}", raw["key"])):
            raise ValueError("binding")
        return cls(directory, raw["instance"], raw["port"], bytes.fromhex(raw["key"]))

    @property
    def address(self):
        return ("127.0.0.1", self.port) if self.port else str(self.directory / "control.sock")

    def call(self, actor: int, session: str, change: dict | None) -> dict:
        with socket.socket(socket.AF_INET if self.port else socket.AF_UNIX) as sock:
            sock.settimeout(4)
            sock.connect(self.address)
            # Both sides contribute freshness. No reusable session or request is transmitted.
            client = secrets.token_bytes(32)
            sock.sendall(client)
            salt = client + _read(sock, 32)
            _send(sock, self.key, b"request" + salt, {
                "instance": self.instance, "actor": actor,
                "session": session_digest(session), "change": change,
            })
            return _receive(sock, self.key, b"reply" + salt)

    def answer(self, sock, handle):
        sock.settimeout(4)
        client = _read(sock, 32)
        challenge = secrets.token_bytes(32)
        sock.sendall(challenge)
        salt = client + challenge
        req = _receive(sock, self.key, b"request" + salt)
        if (set(req) != {"instance", "actor", "session", "change"} or req["instance"] != self.instance
                or type(req["actor"]) is not int or req["actor"] <= 0
                or not re.fullmatch("[0-9a-f]{64}", req["session"])):
            raise PermissionError()
        try:
            result = handle(req["actor"], req["session"], req["change"])
        except PermissionError:
            result = {"error": "denied"}
        except ValueError:
            result = {"error": "changed"}
        _send(sock, self.key, b"reply" + salt, result)
