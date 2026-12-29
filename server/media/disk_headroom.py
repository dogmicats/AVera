"""Reserve local disk space before writing disposable derived images."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

DEFAULT_RESERVE = 512 * 1024 * 1024


def has_headroom(directory: Path, needed: int = 0) -> bool:
    try:
        reserve = max(0, int(os.environ.get("AVERA_DERIVED_DISK_RESERVE_BYTES", DEFAULT_RESERVE)))
        return shutil.disk_usage(directory).free >= reserve + max(0, needed)
    except (OSError, ValueError):
        return False
