#!/usr/bin/env python3
"""Install AVera git hooks into .git/hooks/."""

from __future__ import annotations

import shutil
import stat
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    src = root / "tools" / "git-hooks" / "pre-push"
    dst = root / ".git" / "hooks" / "pre-push"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    try:
        dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    print(f"Installed pre-push hook -> {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
