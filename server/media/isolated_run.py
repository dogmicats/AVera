"""Launch Linux media commands from a clean descriptor table.

A subprocess created by a request thread closes *all* inherited descriptors
before exec. Closing a duplicated cloud file may block on FUSE FLUSH. Until
then even an HTTP socket already closed by the server can remain established.
Warm the stdlib forkserver before opening media, and fork workers only there.
"""
from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

_lock = threading.Lock()
_pool: ProcessPoolExecutor | None = None
_users = 0


def _lower_priority() -> None:
    try:
        os.nice(10)
    except OSError:
        pass


def _execute(cmd, nice, options, deadline=None):
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(cmd, options["timeout"])
        options["timeout"] = remaining
    if nice and os.name == "posix":
        options["preexec_fn"] = _lower_priority
    return subprocess.run(cmd, **options)


def _new_pool():
    # Keep both existing semaphore budgets and room for independent metadata
    # probes. The forkserver creates additional workers only under contention.
    from server.media.ffmpeg_guard import ffmpeg_stats
    limits = ffmpeg_stats()
    return ProcessPoolExecutor(
        max_workers=limits["max_heavy"] + limits["max_snap"] + 3,
        mp_context=multiprocessing.get_context("forkserver"),
    )


def start() -> None:
    global _users, _pool
    if not sys.platform.startswith("linux"):
        return
    with _lock:
        if _pool is None:
            pool = _new_pool()
            try:
                pool.submit(os.getpid).result()
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            _pool = pool
        _users += 1


def stop() -> None:
    global _users, _pool
    with _lock:
        if not _users:
            return
        _users -= 1
        if _users:
            return
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=True)


def run(cmd, *, nice=False, **options):
    """Only internal FFmpeg/ffprobe commands. Never retry a possibly started job."""
    global _pool
    with _lock:
        pool = _pool
    if pool is None:
        # Non-Linux platforms and standalone tools without an ASGI lifecycle.
        return _execute(cmd, nice, options)
    if (os.path.basename(cmd[0]) not in {"ffmpeg", "ffprobe"}
            or options.keys() - {"input", "capture_output", "stdin", "stdout",
                                 "stderr", "timeout", "check", "text"}
            or any(options.get(k) not in (None, subprocess.DEVNULL, subprocess.PIPE)
                   for k in ("stdin", "stdout", "stderr"))):
        raise ValueError("Unsupported media command or file descriptor")
    try:
        timeout = options.get("timeout")
        deadline = None if timeout is None else time.monotonic() + timeout
        # Await actual child cleanup before releasing the caller's semaphore.
        return pool.submit(_execute, cmd, nice, options, deadline).result()
    except BrokenProcessPool as exc:
        with _lock:
            if _pool is pool:
                _pool = _new_pool()
                pool.shutdown(wait=False, cancel_futures=True)
        raise OSError("Media worker stopped") from exc
