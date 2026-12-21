"""Proof that a candidate has not yet been allowed to accept requests or run with network access."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

from .packages import atomic, regular, sync_dir

_KEY = re.compile("[0-9a-f]{64}")
_ID = re.compile("[0-9a-f]{32}")
STARTUP_SECONDS = 90
STARTUP_EXPIRED = 75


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


def standby(root: Path, pair, job: str, target: str):
    """The previous edition still owns the pointer and no admission was attempted."""
    proof = blocked(root, pair)
    state = root / "active.json"
    regular(state, 128 * 1024)
    if (not proof or proof["job"] != job or proof["target"] != target
            or proof["active"] != json.loads(state.read_bytes())):
        raise ValueError("not a pending trial")
    return proof


@contextmanager
def startup(root: Path, pair, job: str, target: str):
    """Bound an orphaned trial even when the launcher itself dies during startup.

    Runs inside the new, still offline child under its writer lock. Only an
    authenticated ready check (or shutdown) retires the guard. A new launcher never
    sends an OS signal to a PID that it did not create.
    """
    proof = standby(root, pair, job, target)
    mutex = threading.Lock()
    done = False
    validating = False

    def expire(second=False):
        with mutex:
            if done or second != validating:
                return
            try:
                current = standby(root, pair, job, target)
            except (OSError, ValueError, KeyError, TypeError):
                return  # Missing or disputed proof is not permission to stop.
            if current == proof:
                os._exit(STARTUP_EXPIRED)

    timer = threading.Timer(STARTUP_SECONDS, expire)
    timer.daemon = True

    def ready(*, checking=False):
        nonlocal done, validating, timer
        with mutex:
            if not checking:
                done = True
                timer.cancel()
                return
            # A single transition, after loading the application under the same
            # writer lease. A late first timer cannot terminate the second phase.
            if done or validating or standby(root, pair, job, target) != proof:
                raise ValueError("invalid validation phase")
            validating = True
            timer.cancel()
            timer = threading.Timer(STARTUP_SECONDS, lambda: expire(True))
            timer.daemon = True
            timer.start()

    timer.start()
    try:
        yield ready
    finally:
        ready()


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
