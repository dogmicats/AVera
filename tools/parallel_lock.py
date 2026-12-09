#!/usr/bin/env python3
"""Cross-worktree atomic resource lock for exclusive resources (:8780 sandbox, device, build).

Shares lock directory via `git rev-parse --git-common-dir` so all worktrees see the exact
same atomic `os.mkdir` lock state, with per-acquire verification token and TTL expiry takeover.

Usage:
  python tools/parallel_lock.py acquire sandbox-8780 --ttl 1800 --note "M1 acceptance"
  python tools/parallel_lock.py verify sandbox-8780 --token <hex>
  python tools/parallel_lock.py release sandbox-8780
  python tools/parallel_lock.py status
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git_common_dir() -> Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    p = Path(out)
    return p if p.is_absolute() else (ROOT / p).resolve()


def lock_dir(name: str) -> Path:
    base = git_common_dir() / "parallel-locks"
    base.mkdir(parents=True, exist_ok=True)
    if not name or not name.replace("-", "").replace("_", "").isalnum():
        print("Lock name must be alphanumeric with optional - or _", file=sys.stderr)
        raise SystemExit(2)
    return base / f"{name}.lock"


def read_lock(d: Path) -> dict:
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def is_expired(meta: dict) -> bool:
    ttl = int(meta.get("ttl", 0) or 0)
    if ttl <= 0:
        return False
    return time.time() > float(meta.get("at", 0)) + ttl


def describe(meta: dict) -> str:
    if not meta:
        return "(no metadata)"
    ttl = int(meta.get("ttl", 0) or 0)
    left = f", remaining={max(0, int(float(meta['at']) + ttl - time.time()))}s" if ttl else ""
    tstr = time.strftime("%H:%M:%S", time.localtime(float(meta.get("at", 0))))
    return f"who={meta.get('who')} host={meta.get('host')} at={tstr}{left} note={meta.get('note', '')}"


def acquire(name: str, ttl: int, note: str) -> int:
    d = lock_dir(name)
    meta = {
        "name": name,
        "who": os.environ.get("COMPUTERNAME") or os.environ.get("USER") or "unknown",
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "at": time.time(),
        "ttl": ttl,
        "note": note,
        "worktree": str(ROOT),
        "token": secrets.token_hex(4),
    }
    for attempt in (1, 2):
        try:
            os.mkdir(d)
        except FileExistsError:
            cur = read_lock(d)
            if attempt == 1 and is_expired(cur):
                try:
                    (d / "meta.json").unlink(missing_ok=True)
                    d.rmdir()
                except OSError:
                    pass
                print(f"[LOCK] {name} expired ({describe(cur)}), taking over", file=sys.stderr)
                continue
            print(f"[LOCK] {name} held by another session: {describe(cur)}", file=sys.stderr)
            return 3
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[LOCK] Acquired {name} (ttl={ttl}s): {describe(meta)}")
        print(f"       token={meta['token']}")
        return 0
    print(f"[LOCK] Failed to acquire {name}", file=sys.stderr)
    return 3


def verify(name: str, token: str) -> int:
    d = lock_dir(name)
    if not d.exists():
        print(f"[LOCK] {name} does not exist", file=sys.stderr)
        return 3
    meta = read_lock(d)
    if is_expired(meta):
        print(f"[LOCK] {name} expired: {describe(meta)}", file=sys.stderr)
        return 3
    want = str(meta.get("token") or "")
    if not want or token.strip() != want:
        print(f"[LOCK] {name} token mismatch: {describe(meta)}", file=sys.stderr)
        return 3
    print(f"[LOCK] Verified {name}: {describe(meta)}")
    return 0


def release(name: str) -> int:
    d = lock_dir(name)
    if not d.exists():
        print(f"[LOCK] {name} was not held")
        return 0
    try:
        (d / "meta.json").unlink(missing_ok=True)
        d.rmdir()
    except OSError as exc:
        print(f"[LOCK] Failed to release {name}: {exc}", file=sys.stderr)
        return 2
    print(f"[LOCK] Released {name}")
    return 0


def status() -> int:
    base = git_common_dir() / "parallel-locks"
    if not base.exists() or not any(base.iterdir()):
        print("[LOCK] No active locks")
        return 0
    for d in sorted(base.iterdir()):
        meta = read_lock(d)
        flag = " [EXPIRED]" if is_expired(meta) else ""
        print(f"{d.stem}: {describe(meta)}{flag}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AVera cross-worktree atomic resource lock")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("acquire")
    a.add_argument("name")
    a.add_argument("--ttl", type=int, default=1800)
    a.add_argument("--note", default="")
    r = sub.add_parser("release")
    r.add_argument("name")
    v = sub.add_parser("verify")
    v.add_argument("name")
    v.add_argument("--token", required=True)
    sub.add_parser("status")
    args = ap.parse_args()

    if args.cmd == "acquire":
        return acquire(args.name, args.ttl, args.note)
    if args.cmd == "release":
        return release(args.name)
    if args.cmd == "verify":
        return verify(args.name, args.token)
    return status()


if __name__ == "__main__":
    raise SystemExit(main())
