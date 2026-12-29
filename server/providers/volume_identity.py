"""Identity checks for newly registered physical libraries.

Legacy libraries without an identity remain unchanged and need explicit review.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path


CONFIG_KEY = "_physical_volume_identity"


def identify(path: str | Path) -> str:
    path = Path(path).resolve(strict=True)
    if not path.is_dir():
        raise OSError("片库目录不可用")
    if os.name != "nt":
        return f"posix-dev:{path.stat().st_dev}"
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    mount = ctypes.create_unicode_buffer(32768)
    volume = ctypes.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(path), mount, len(mount)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetVolumeNameForVolumeMountPointW(mount.value, volume, len(volume)):
        raise ctypes.WinError(ctypes.get_last_error())
    return "windows-volume:" + volume.value.casefold()
