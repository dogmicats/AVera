"""Global FFmpeg concurrency, CPU-thread & low-priority guardrails.

Prevents bursty HTTP requests (e.g. 15 parallel chapter thumbnails or hover live-covers)
and background prewarmers from ever spawning dozens of all-core `ffmpeg` processes
simultaneously and choking a NAS CPU/disk.

Hard ceilings across the entire server process:
- Heavy encodes (animated WebP, GIF, preview sprite): max 1 concurrent, `-threads 2`, `nice +10`.
- Lightweight single-frame snaps / probes / subtitle extract: max 2 concurrent, `-threads 1`, `nice +10`.
"""

from __future__ import annotations

import os
import subprocess
import threading
from typing import Any

# Hard global process concurrency caps (overrideable via env, bounded safely)
_MAX_HEAVY = max(1, min(2, int(os.environ.get("AVERA_FFMPEG_MAX_HEAVY", "1") or 1)))
_MAX_SNAP = max(1, min(4, int(os.environ.get("AVERA_FFMPEG_MAX_SNAP", "2") or 2)))
_HEAVY_THREADS = max(1, min(4, int(os.environ.get("AVERA_FFMPEG_THREADS", "2") or 2)))
_SNAP_THREADS = 1

FFMPEG_HEAVY_SEM = threading.Semaphore(_MAX_HEAVY)
FFMPEG_SNAP_SEM = threading.Semaphore(_MAX_SNAP)

_state_lock = threading.Lock()
_active_heavy = 0
_active_snap = 0
_cv2_limited = False


class FFmpegBusyError(RuntimeError):
    """Raised when the global FFmpeg concurrency cap is saturated and fast-fail wait expired."""


def limit_cv2_threads() -> None:
    """Cap OpenCV's internal threadpool to 1 thread so portrait/face scoring never spawns 8-16 threads."""
    global _cv2_limited
    if _cv2_limited:
        return
    try:
        import cv2

        cv2.setNumThreads(1)
        _cv2_limited = True
    except Exception:
        pass


def is_heavy_ffmpeg_busy() -> bool:
    with _state_lock:
        return _active_heavy > 0


def ffmpeg_stats() -> dict[str, int]:
    with _state_lock:
        return {
            "active_heavy": _active_heavy,
            "max_heavy": _MAX_HEAVY,
            "active_snap": _active_snap,
            "max_snap": _MAX_SNAP,
            "heavy_threads": _HEAVY_THREADS,
            "snap_threads": _SNAP_THREADS,
        }


def inject_ffmpeg_threads(cmd: list[str], *, threads: int) -> list[str]:
    """Ensure `-threads <N>` is set right after the ffmpeg binary so it never defaults to all host cores."""
    if not cmd:
        return list(cmd)
    if "-threads" in cmd:
        return list(cmd)
    return [cmd[0], "-threads", str(max(1, int(threads))), *cmd[1:]]


def _low_prio_preexec():
    if os.name != "posix":
        return None

    def _nice() -> None:
        try:
            os.nice(10)
        except OSError:
            pass

    return _nice


def run_ffmpeg_guarded(
    cmd: list[str],
    *,
    mode: str = "snap",
    timeout: float = 15.0,
    wait_timeout: float | None = None,
    check: bool = False,
    stdout: Any = subprocess.DEVNULL,
    stderr: Any = subprocess.DEVNULL,
    nice: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Execute `ffmpeg` under the global concurrency semaphore, `-threads` cap, and low CPU priority."""
    global _active_heavy, _active_snap

    is_heavy = mode == "heavy"
    sem = FFMPEG_HEAVY_SEM if is_heavy else FFMPEG_SNAP_SEM
    threads = _HEAVY_THREADS if is_heavy else _SNAP_THREADS

    acquired = sem.acquire(timeout=wait_timeout) if wait_timeout is not None else sem.acquire()
    if not acquired:
        raise FFmpegBusyError("当前视频处理队列繁忙，已自动跳过或降级处理")

    with _state_lock:
        if is_heavy:
            _active_heavy += 1
        else:
            _active_snap += 1
    try:
        safe_cmd = inject_ffmpeg_threads(cmd, threads=threads)
        kw: dict[str, Any] = {
            "stdout": stdout,
            "stderr": stderr,
            "timeout": timeout,
            "check": check,
        }
        preexec = _low_prio_preexec() if nice else None
        if preexec is not None:
            kw["preexec_fn"] = preexec
        return subprocess.run(safe_cmd, **kw)
    finally:
        with _state_lock:
            if is_heavy:
                _active_heavy = max(0, _active_heavy - 1)
            else:
                _active_snap = max(0, _active_snap - 1)
        sem.release()
