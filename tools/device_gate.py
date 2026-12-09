#!/usr/bin/env python3
"""Cross-session physical device / emulator access gate (DESIGN_ENGINEERING_GOVERNANCE.md §2).

Single source of truth stored in `.avera-local/device-access.json` (gitignored).
Fail-safe default: missing or corrupt state file returns DENIED (exit code 1).

Usage:
  python tools/device_gate.py                       # check: 0=allowed, 1=denied
  python tools/device_gate.py grant --note "..."    # grant device access
  python tools/device_gate.py deny  --note "..."    # revoke device access
  python tools/device_gate.py status                # print status (always exit 0)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / ".avera-local" / "device-access.json"


def now_local() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M")


def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"granted": False, "note": "状态文件缺失，默认禁止操作设备", "since": "", "updated_at": ""}


def save_state(data: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, STATE_PATH)


def show(data: dict, tag: str) -> None:
    state = "GRANTED (device operations allowed)" if data.get("granted") else "DENIED (device operations blocked)"
    print(f"[{tag}] {state}")
    print(f"  note: {data.get('note') or '(none)'}")
    print(f"  since: {data.get('since') or '(none)'}  updated: {data.get('updated_at') or '(none)'}")
    print(f"  file: {STATE_PATH}")


def main() -> int:
    ap = argparse.ArgumentParser(description="AVera cross-session device gate")
    ap.add_argument("action", nargs="?", default="check", choices=["check", "grant", "deny", "status"])
    ap.add_argument("--note", default="", help="Reason and timestamp")
    args = ap.parse_args()

    data = load_state()
    if args.action == "check":
        show(data, "check")
        return 0 if data.get("granted") else 1
    if args.action == "status":
        show(data, "status")
        return 0

    want = args.action == "grant"
    now = now_local()
    data["granted"] = want
    data["note"] = args.note.strip() or ("用户授回设备" if want else "用户收回设备授权")
    data["updated_at"] = now
    if want:
        if not data.get("since"):
            data["since"] = now
        data.pop("denied_at", None)
    else:
        data["since"] = ""
        data["denied_at"] = now
    save_state(data)
    show(data, args.action)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
