#!/usr/bin/env python3
"""Verify AVera frozen invariants against live codebase (Golden Rule 4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    manifest = json.loads((root / "tools" / "frozen_manifest.json").read_text(encoding="utf-8"))
    inv = manifest["frozen_invariants"]
    errors: list[str] = []

    tokens_path = root / "packages" / "design-tokens" / "tokens.json"
    if tokens_path.exists():
        tokens = json.loads(tokens_path.read_text(encoding="utf-8"))
        if tokens["colors"]["bgRoot"].upper() != inv["root_bg_hex"].upper():
            errors.append(f"bgRoot mismatch: {tokens['colors']['bgRoot']} != {inv['root_bg_hex']}")
        if tokens["defaultTheme"] != inv["default_theme_key"]:
            errors.append(f"defaultTheme mismatch: {tokens['defaultTheme']} != {inv['default_theme_key']}")
        if len(tokens["palettes"]) != inv["theme_count"]:
            errors.append(f"palette count mismatch: {len(tokens['palettes'])} != {inv['theme_count']}")
    else:
        errors.append("packages/design-tokens/tokens.json missing")

    config_path = root / "server" / "config.py"
    if config_path.exists():
        sys.path.insert(0, str(root))
        from server.config import DEFAULT_PORT, FINISH_RATIO, LOGIN_LOCKOUT_SECONDS, LOGIN_MAX_FAILURES, SQLITE_BUSY_TIMEOUT_MS, TRAILERS_ENABLED_DEFAULT

        checks = [
            ("sandbox_port", DEFAULT_PORT, inv["sandbox_port"]),
            ("sqlite_busy_timeout_ms", SQLITE_BUSY_TIMEOUT_MS, inv["sqlite_busy_timeout_ms"]),
            ("trailers_enabled_default", TRAILERS_ENABLED_DEFAULT, inv["trailers_enabled_default"]),
            ("finish_ratio", FINISH_RATIO, inv["finish_ratio"]),
            ("login_max_failures", LOGIN_MAX_FAILURES, inv["login_max_failures"]),
            ("login_lockout_seconds", LOGIN_LOCKOUT_SECONDS, inv["login_lockout_seconds"]),
        ]
        for name, actual, expected in checks:
            if actual != expected:
                errors.append(f"Frozen invariant {name}: actual={actual!r} != expected={expected!r}")

    if errors:
        print("[AVera Frozen Gate] FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print("[AVera Frozen Gate] OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
