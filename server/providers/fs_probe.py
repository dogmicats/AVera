"""FUSE / SMB / CloudDrive2 mount-safe filesystem probing (DESIGN_ENGINEERING_GOVERNANCE.md §5.1).

NEVER use os.path.exists() / Path.exists() to decide whether a media file was deleted:
on transient FUSE/SMB disconnects, stat() raises ENOTCONN/EIO/ESTALE which exists() swallows as False.
Only errno.ENOENT proves a path is genuinely absent on a healthy filesystem.
"""

from __future__ import annotations

import errno
import os
import stat
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

_MOUNT_UNAVAILABLE_ERRNOS = {
    getattr(errno, name, -1)
    for name in ("ENOTCONN", "EIO", "EACCES", "EPERM", "ESTALE", "ETIMEDOUT", "EHOSTUNREACH", "ENETUNREACH", "ENXIO")
}
# Windows SMB / offline drive winerror codes: NOT_READY(21), BAD_NETPATH(53), DEV_NOT_EXIST(55), NETNAME_DELETED(64), BAD_NET_NAME(67), NETWORK_UNREACHABLE(1231)
_WINDOWS_MOUNT_UNAVAILABLE_ERRORS = {21, 53, 55, 64, 67, 1231}


class PathState(str, Enum):
    PRESENT_FILE = "present_file"
    PRESENT_DIR = "present_dir"
    MISSING = "missing"                  # Confirmed ENOENT
    MOUNT_UNAVAILABLE = "mount_unavailable"  # Transient FUSE/SMB/permission/IO failure


@dataclass(frozen=True)
class ProbeResult:
    state: PathState
    errno_code: int | None = None
    winerror_code: int | None = None
    detail: str = ""
    stat: os.stat_result | None = None

    @property
    def is_present(self) -> bool:
        return self.state in (PathState.PRESENT_FILE, PathState.PRESENT_DIR)


def probe_path(path: str | Path) -> ProbeResult:
    """Distinguish confirmed ENOENT from FUSE/SMB mount disconnects."""
    try:
        st = os.stat(str(path))
    except OSError as exc:
        winerr = getattr(exc, "winerror", None)
        if winerr in _WINDOWS_MOUNT_UNAVAILABLE_ERRORS:
            return ProbeResult(
                state=PathState.MOUNT_UNAVAILABLE,
                errno_code=exc.errno,
                winerror_code=winerr,
                detail=f"Mount channel unavailable (winerror={winerr}): {exc}",
            )
        if exc.errno in _MOUNT_UNAVAILABLE_ERRNOS:
            return ProbeResult(
                state=PathState.MOUNT_UNAVAILABLE,
                errno_code=exc.errno,
                winerror_code=winerr,
                detail=f"Mount channel unavailable (errno={exc.errno}): {exc}",
            )
        if exc.errno == errno.ENOENT:
            return ProbeResult(
                state=PathState.MISSING,
                errno_code=exc.errno,
                winerror_code=winerr,
                detail="Path confirmed absent (ENOENT)",
            )
        # Conservative default: treat unknown OS error as mount_unavailable so we never falsely wipe inventory
        return ProbeResult(
            state=PathState.MOUNT_UNAVAILABLE,
            errno_code=exc.errno,
            winerror_code=winerr,
            detail=f"Unexpected stat error treated as mount_unavailable: {exc}",
        )

    if stat.S_ISDIR(st.st_mode):
        return ProbeResult(state=PathState.PRESENT_DIR, stat=st)
    return ProbeResult(state=PathState.PRESENT_FILE, stat=st)


def is_mount_read_only(path: str | Path) -> bool:
    """Fast zero-disk-I/O Linux `/proc/mounts` check to detect Docker `:ro` / kernel read-only mounts.

    Never touches cloud FUSE files directly; safely returns False on Windows/macOS.
    """
    raw = str(path or "").strip().replace("\\", "/")
    if not raw.startswith("/"):
        return False
    proc_mounts = Path("/proc/mounts")
    if not proc_mounts.is_file():
        return False
    best_mp = ""
    best_ro = False
    try:
        for line in proc_mounts.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            mp = parts[1].replace("\\040", " ")
            if raw == mp or (mp == "/" and raw.startswith("/")) or raw.startswith(mp.rstrip("/") + "/"):
                if len(mp) >= len(best_mp):
                    best_mp = mp
                    best_ro = "ro" in parts[3].split(",")
    except OSError:
        return False
    return best_ro
