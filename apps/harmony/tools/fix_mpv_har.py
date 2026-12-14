#!/usr/bin/env python3
"""Patch @mpv-ohos/mpv-arkts oh-package.json5 to restore missing `main` field.

Upstream `@mpv-ohos/mpv-arkts@1.0.0` ships with `"types":"Index.d.ets"` and omits `"main"`,
which causes hvigor to resolve it as a virtual external module (`\0hvigor_ignore_...`) and
fail at runtime with "the requested module ... does not exist".

Run after EVERY `ohpm install`:
    python tools/fix_mpv_har.py
    python tools/fix_mpv_har.py --check
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HAP = Path(__file__).resolve().parent.parent
PKG = "mpv-arkts"


def find_pkg_json() -> Path | None:
    cands = list((HAP / "oh_modules" / ".ohpm").glob("@mpv-ohos+mpv-arkts@*/oh_modules/@mpv-ohos/*/oh-package.json5"))
    if cands:
        return cands[0]
    fallback = HAP / "entry" / "oh_modules" / "@mpv-ohos" / PKG / "oh-package.json5"
    return fallback if fallback.exists() else None


def patch(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    obj = json.loads(text)
    if obj.get("main"):
        return f"already has main={obj['main']!r}"
    if obj.get("types") != "Index.d.ets":
        return f"unexpected types={obj.get('types')!r}, skipping"
    new = text.replace('"types":"Index.d.ets"', '"types":"Index.d.ets","main":"Index.ets"', 1)
    if new == text:
        new = text.replace('"types": "Index.d.ets"', '"types": "Index.d.ets", "main": "Index.ets"', 1)
    if new == text:
        return "could not locate types field, skipping"
    path.write_text(new, encoding="utf-8", newline="\n")
    return 'patched "main":"Index.ets"'


def main() -> int:
    ap = argparse.ArgumentParser(description="Fix @mpv-ohos/mpv-arkts missing main field")
    ap.add_argument("--check", action="store_true", help="Check only; exit 1 if unpatched")
    args = ap.parse_args()

    path = find_pkg_json()
    if path is None:
        print("ERROR: @mpv-ohos/mpv-arkts oh-package.json5 not found (run ohpm install first)")
        return 2

    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot read {path}: {exc}")
        return 2

    if obj.get("main"):
        print(f"OK  {path.relative_to(HAP)}  main={obj['main']!r}")
        return 0

    if args.check:
        print(f"FAIL {path.relative_to(HAP)} missing main field -> run python tools/fix_mpv_har.py")
        return 1

    print(f"FIX  {path.relative_to(HAP)}  {patch(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
