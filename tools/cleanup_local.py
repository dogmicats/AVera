#!/usr/bin/env python3
"""Local build artifact & cache cleanup (DESIGN_ENGINEERING_GOVERNANCE.md §7.3).

Defaults to --dry-run (reports reclaimable space without deleting anything).
NEVER touches git-tracked files, model caches, or dependency directories (node_modules/.venv).

Usage:
  python tools/cleanup_local.py         # dry-run report only
  python tools/cleanup_local.py --yes   # actually clean
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTECTED_DIRS = {".git", "node_modules", ".venv", "venv", "oh_modules", ".model-cache", "docs", "server", "packages"}


def tracked_set() -> set[str]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {line.strip().lower().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()}


def size_of(p: Path) -> int:
    try:
        if p.is_file():
            return p.stat().st_size
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    except OSError:
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AVera local build/cache cleanup (default dry-run)")
    ap.add_argument("--yes", action="store_true", help="Actually delete listed items")
    ap.add_argument("--dist-keep", type=int, default=10, help="Keep latest N dist packages")
    ap.add_argument("--log-max-mb", type=int, default=5, help="Flag root/temp logs larger than N MB")
    args = ap.parse_args()

    tracked = tracked_set()
    candidates: list[tuple[Path, str]] = []

    # 1. __pycache__ & .pytest_cache
    for pattern, label in (("__pycache__", "Python bytecode cache"), (".pytest_cache", "pytest cache")):
        for p in ROOT.rglob(pattern):
            if any(part in {".git", "node_modules", ".venv", "venv", "oh_modules"} for part in p.parts):
                continue
            candidates.append((p, label))

    # 2. Old packages in dist/ (keep latest N)
    dist_dir = ROOT / "dist"
    if dist_dir.is_dir():
        pkgs = sorted(
            (p for p in dist_dir.iterdir() if p.is_file() and p.suffix.lower() in {".hap", ".apk", ".ipa", ".exe", ".dmg", ".zip"}),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        for old in pkgs[args.dist_keep:]:
            rel = str(old.relative_to(ROOT)).lower().replace("\\", "/")
            if rel not in tracked:
                candidates.append((old, f"Old build artifact (keeping latest {args.dist_keep})"))

    # 3. Oversized untracked .log files in repo root
    max_log_bytes = args.log_max_mb * 1024 * 1024
    for p in ROOT.glob("*.log"):
        rel = str(p.relative_to(ROOT)).lower().replace("\\", "/")
        if rel not in tracked and p.stat().st_size > max_log_bytes:
            candidates.append((p, f"Log larger than {args.log_max_mb} MB"))

    total_bytes = sum(size_of(p) for p, _ in candidates)
    print(f"Scanning {ROOT}")
    if not candidates:
        print("Nothing to clean.")
        return 0

    for p, why in candidates[:25]:
        print(f"  {p.relative_to(ROOT)}  ({why}, {size_of(p) / 1048576:.2f} MB)")
    if len(candidates) > 25:
        print(f"  ... and {len(candidates) - 25} more items")
    print(f"Total reclaimable: {total_bytes / 1048576:.2f} MB across {len(candidates)} item(s)")

    if not args.yes:
        print("(dry-run: nothing deleted; pass --yes to apply)")
        return 0

    removed = 0
    for p, _ in candidates:
        rel = str(p.relative_to(ROOT)).lower().replace("\\", "/")
        if rel in tracked:
            continue
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
            removed += 1
        except OSError as exc:
            print(f"  Skipped {p}: {exc}")
    print(f"Cleaned {removed} item(s), freed ~{total_bytes / 1048576:.2f} MB at {time.strftime('%H:%M:%S')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
