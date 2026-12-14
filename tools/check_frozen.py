#!/usr/bin/env python3
"""Verify AVera frozen invariants against live codebase (Golden Rule 4)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from unittest.mock import patch


def check_mounts(compose: str) -> list[str]:
    """Pin the sandbox's five known short-form volume mappings. Fail closed on format changes."""
    expected = {
        "MEDIA_LOCAL_DIR": "/media",
        "MEDIA_CLOUD_DIR": "/media2",
        "LEGACY_AMANE_DATA_DIR": "/legacy/amane-data",
        "LEGACY_USER_DATA_DIR": "/legacy/amane-user-data",
        "LEGACY_RESOURCES_DIR": "/legacy/amane-resources",
    }
    mounts = [line.split("#", 1)[0].strip() for line in compose.splitlines() if line.lstrip().startswith("- ")]
    errors = []
    for var, dest in expected.items():
        prefix = "- ${AVERA_" + var + ":-"
        found = [line for line in mounts if line.startswith(prefix) or re.search(rf":{re.escape(dest)}(?::|$)", line)]
        if len(found) != 1 or not found[0].startswith(prefix) or not found[0].endswith("}:" + dest + ":ro"):
            errors.append(f"Expected one read-only sandbox mount AVERA_{var} -> {dest}")
    return errors


def check_codecs(command: list[str], expected: dict[str, str]) -> list[str]:
    errors = []
    for flag, key in (("-c:v", "video_codec"), ("-c:a", "audio_codec")):
        positions = [i for i, item in enumerate(command) if item == flag]
        if len(positions) != 1 or command[positions[0] + 1:positions[0] + 2] != [expected[key]]:
            errors.append(f"Web remux requires {flag} {expected[key]}")
    return errors


def check_desktop(source: str, expected: dict[str, str]) -> list[str]:
    """Static tripwire for Rust defaults, not a substitute for playback on hardware."""
    code = " ".join(line.split("//", 1)[0].strip() for line in source.splitlines())
    code = " ".join(code.split())
    errors = []
    for option in ("hwdec", "vo"):
        value = json.dumps(expected[option])
        required = (
            f'fn default_{option}() -> String {{ {value}.to_string() }}',
            f'let {option} = if payload.{option}.is_empty() {{ {value} }} else {{ payload.{option}.as_str() }};',
            f'Self::set_opt(&rt.lib, handle, "{option}", {option});',
        )
        if not all(fragment in code for fragment in required):
            errors.append(f"Review desktop {option} defaults and binding (expected {value})")
    return errors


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
    else:
        errors.append("server/config.py missing")

    if inv["default_media_readonly"] is not True:
        errors.append("Read-only policy must stay enabled")
    errors.extend(check_mounts((root / "deploy/compose.dev-sandbox.yml").read_text(encoding="utf-8")))
    desktop = root / "apps/desktop/src-tauri"
    if json.loads((desktop / "tauri.conf.json").read_text(encoding="utf-8"))["identifier"] != inv["package_id"]:
        errors.append("Desktop package identifier changed")
    kernels = manifest["player_kernels"]
    errors.extend(check_desktop((desktop / "src/mpv_engine.rs").read_text(encoding="utf-8"),
                                kernels["desktop"]["frozen_params"]))
    if config_path.exists():
        from server.media.streaming import build_remux_command

        with patch("shutil.which", return_value="ffmpeg"):
            for cloud in (False, True):
                cmd = build_remux_command("sample.mkv", start_sec=1.5, is_cloud_mount=cloud)
                errors.extend(check_codecs(cmd, kernels["web"]["frozen_params"]))

    if errors:
        print("[AVera Frozen Gate] FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print("[AVera Frozen Gate] OK (main only; mobile kernels require separate verification)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
