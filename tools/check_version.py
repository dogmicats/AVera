#!/usr/bin/env python3
"""AVera Version & Dual-Changelog Gate (Golden Rule 6).

Checks:
  1. Root VERSION file follows SemVer (with optional prerelease e.g. 0.1.0-m1).
  2. pyproject.toml base version matches VERSION base version.
  3. CHANGELOG.md contains an entry for current VERSION with precise timestamp (YYYY-MM-DD HH:MM).
  4. CHANGELOG.user.md contains an entry for current VERSION and does NOT leak internal
     DB table names, port numbers (:8780 / :8770), or internal API routes (/api/v1/...).
"""

from __future__ import annotations

import re
import json
import argparse
import sys
from pathlib import Path

SEMVER_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:-[a-z0-9.]+)?$")
DEV_ENTRY_RE = re.compile(r"^##\s+\[([^\]]+)\]\s+-\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})", re.M)
USER_FORBIDDEN_RE = re.compile(
    r"(/api/(?:v1|user)/|catalog_items|catalog_sources|item_completeness|scrape_raw_cache|:8780|:8770|migrate_v3\.py|会话安全底座|缩略图管线|\bWAL\b|\bHMAC\b|\bCSRF\b|canonical_key|\bRemux\b|\bWebP\b)",
    re.I,
)


def check_versions(root: Path, release_mode: bool = False) -> int:
    root = Path(root)
    errors: list[str] = []

    version_file = root / "VERSION"
    if not version_file.exists():
        print("ERROR: VERSION file missing", file=sys.stderr)
        return 1
    version = version_file.read_text(encoding="utf-8").strip()
    m = SEMVER_RE.match(version)
    if not m:
        errors.append(f"Invalid VERSION format: {version!r}")
    base_ver = m.group(1) if m else ""

    pyproj = root / "pyproject.toml"
    if pyproj.exists():
        py_txt = pyproj.read_text(encoding="utf-8")
        pm = re.search(r'^version\s*=\s*"([^"]+)"', py_txt, re.M)
        if not pm or pm.group(1) != base_ver:
            errors.append(
                f"pyproject.toml version ({pm.group(1) if pm else 'missing'}) != VERSION base ({base_ver})"
            )

    dev_log = root / "CHANGELOG.md"
    if not dev_log.exists():
        errors.append("CHANGELOG.md missing")
    else:
        dev_txt = dev_log.read_text(encoding="utf-8")
        dev_entries = DEV_ENTRY_RE.findall(dev_txt)
        versions_seen = [v for v, _ts in dev_entries]
        if len(versions_seen) != len(set(versions_seen)):
            errors.append("Duplicate version entries found in CHANGELOG.md")
        if version not in versions_seen:
            errors.append(f"CHANGELOG.md missing timestamped heading for [{version}]")

    user_log = root / "CHANGELOG.user.md"
    if not user_log.exists():
        errors.append("CHANGELOG.user.md missing")
    else:
        user_txt = user_log.read_text(encoding="utf-8")
        first_non_empty = next((ln.strip() for ln in user_txt.splitlines() if ln.strip()), "")
        if not (first_non_empty.startswith("**") and first_non_empty.endswith("**") and len(first_non_empty) > 6):
            errors.append("CHANGELOG.user.md first line must be a bold one-sentence summary (AGENTS.md §5.3)")
        if f"[{version}]" not in user_txt:
            errors.append(f"CHANGELOG.user.md missing entry for [{version}]")
        leak = USER_FORBIDDEN_RE.search(user_txt)
        if leak:
            errors.append(
                f"CHANGELOG.user.md leaks internal technical detail: {leak.group(0)!r} (Rule 6 / §5.3)"
            )

    # Platform suffixes identify builds, while the three-part version is the
    # compatibility contract shared by the manifest and each client.
    def base(value, label):
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", str(value))
        if not match:
            errors.append(f"{label}: invalid version {value!r}")
            return None
        return tuple(map(int, match.groups()))

    manifest_path = root / "release-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("clients"), dict):
            raise ValueError("expected object with clients object")
        channel = manifest.get("channel")
        if channel not in ("dev", "rc", "release"):
            errors.append(f"release-manifest.json: invalid channel {channel!r}")
        elif release_mode and channel != "release":
            errors.append(f"release-manifest.json: --release requires channel 'release', found {channel!r}")
        server_base = base(manifest.get("server"), "manifest server")
        min_base = base(manifest.get("min_server"), "manifest min_server")
        actual_server = base(version, "VERSION")
        if manifest.get("server") != version:
            errors.append(f"manifest server {manifest.get('server')!r} != VERSION {version!r}")
        if server_base and min_base and server_base < min_base:
            errors.append(f"min_server {manifest['min_server']} > server {manifest['server']}")
        paths = {"web": "apps/web/package.json", "desktop": "apps/desktop/src-tauri/tauri.conf.json", "mobile": "apps/mobile/pubspec.yaml", "harmony": "apps/harmony/AppScope/app.json5"}
        for client, path in paths.items():
            expected = base(manifest["clients"].get(client), f"manifest clients.{client}")
            try:
                raw = (root / path).read_text(encoding="utf-8")
                if client in ("web", "desktop"):
                    declared = json.loads(raw)["version"]
                else:
                    pattern = r'^\s*version:\s*["\']?([^\s"\']+)' if client == "mobile" else r'["\']versionName["\']\s*:\s*["\']([^"\']+)'
                    match = re.search(pattern, raw, re.M)
                    if not match:
                        raise ValueError("version declaration missing")
                    declared = match.group(1)
                actual = base(declared, path)
                if expected and actual and expected != actual:
                    errors.append(f"{client}: {declared} in {path} != manifest {manifest['clients'][client]}")
                if (release_mode or channel in ("rc", "release")) and actual and actual_server and actual[:2] != actual_server[:2]:
                    errors.append(f"{client}: {declared} major.minor != server {version}")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f"{path}: {exc}")
    except (OSError, ValueError, TypeError) as exc:
        errors.append(f"release-manifest.json: {exc}")

    if errors:
        print("[AVera Version Gate] FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"[AVera Version Gate] OK (version={version})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    return check_versions(Path(__file__).resolve().parent.parent, release_mode=args.release)


if __name__ == "__main__":
    raise SystemExit(main())
