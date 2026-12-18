"""Proof that a candidate has not yet been allowed to accept requests or run with network access."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

from .packages import atomic, regular, sync_dir

_KEY = re.compile("[0-9a-f]{64}")
_ID = re.compile("[0-9a-f]{32}")


def _path(root):
    path = root / "internal" / "before-admission.json"
    if path.resolve() != path:
        raise ValueError("activation location")
    return path


def _sign(pair, info):
    header = b"AVera blocked activation v1\0" + pair.instance.encode("ascii") + b"\0"
    return hmac.new(pair.key, header + json.dumps(info, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def arm(root: Path, pair, job, target, previous):
    """Create once during the trial, never on a retried or recovered admission."""
    if not (_ID.fullmatch(job) and _KEY.fullmatch(target) and _KEY.fullmatch(previous["target"])
            and previous["target"] != target and set(previous) == {"target", "previous", "checkpoint"}):
        raise ValueError("activation")
    path = _path(root)
    if path.exists():
        raise ValueError("unresolved activation")
    info = {"job": job, "target": target, "active": previous}
    atomic(path, json.dumps([info, _sign(pair, info)]).encode())


def blocked(root: Path, pair):
    path = _path(root)
    if not path.exists():
        # Absence is never proof of failure. The previous process may have admitted writes.
        return None
    regular(path, 1024)
    info, signature = json.loads(path.read_bytes())
    if not hmac.compare_digest(_sign(pair, info), signature):
        raise ValueError("activation proof")
    return info


def release(root: Path, pair, active):
    """Invalidate before the first possible effect, even if the response to 'admit' is lost."""
    info = blocked(root, pair)
    if info is None:
        return
    if active != info["active"] and active != {
        "target": info["target"], "previous": info["active"]["target"], "checkpoint": info["job"]
    }:
        raise ValueError("wrong activation")
    path = _path(root)
    path.unlink()
    sync_dir(path.parent)
