"""Check the original native playback configuration and package identities.

These fingerprints are from the referenced source snapshots, not claims about
properties inside the native binaries. In particular mpv-arkts takes a boolean
for hwdec. Keep the original exception for Shorts, which uses software decode.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_CFG = r"(?s)new PlayerConfig\(\{.*?\}\)"
_MPV = r"(?s)PlayerConfiguration\(.*?\)|await FrozenMpvConfig\.applyTo\(.+?\);"

# m4/harmony @ 93cfed4 and m4/mobile @ 00d5b55. No auto-update on mismatch.
_KERNELS = {
    "apps/harmony/entry/src/main/ets/common/PlayerPrefs.ets": (
        r"(?s).+",
        "54041bf94510252591b8bf94c97cc15aa73432d25573728f57a5bc66c6c56023",
    ),
    "apps/harmony/entry/src/main/ets/pages/PlayerPage.ets": (
        _CFG,
        "eba3bdc33e01dd89d13a38084b68206316194d507213378314524e31ced679ef",
    ),
    "apps/harmony/entry/src/main/ets/view/PlayerView.ets": (
        _CFG,
        "cfab5f44c3c7493d0e45aa6db2098c53bab65972aa5eada47669a1e9449d44ed",
    ),
    "apps/harmony/entry/src/main/ets/view/ShortsView.ets": (
        _CFG,
        "bcb021c2da0328e4dc8497024fd2b60ef5e5b03cdb860d37aa10708dc9688b2b",
    ),
    "apps/harmony/entry/src/main/ets/view/FloatPlayerCard.ets": (
        _CFG,
        "39db93373e6e7732b9be7f3f4bf8699e577382beab26932e811ca37f16297d53",
    ),
    "apps/mobile/lib/core/playback_bridge.dart": (
        r"(?ms)^class FrozenMpvConfig .*?^\}",
        "e1336729a8fb9b5d2213d8f16fd18d9ba2f9b6fe6d013649d87b3d3238d7491a",
    ),
    "apps/mobile/lib/pages/player_page.dart": (
        _MPV,
        "d4c104cf36267e3c87fc3eadf20d570935ae39ec4b439f9efd6a5042e1b87ca5",
    ),
    "apps/mobile/lib/pages/shorts_page.dart": (
        _MPV,
        "d782972cdfd721a1a7269aa00f237f7822f1d093c8e57482b975d67b9f7707a8",
    ),
}


def check_sources(root: Path) -> list[str]:
    errors = []
    for path, (pattern, digest) in _KERNELS.items():
        f = root / path
        if not f.is_file():
            errors.append(f"{path}: missing playback source")
            continue
        parts = re.findall(pattern, f.read_text(encoding="utf-8"))
        if not parts or hashlib.sha256("\n".join(parts).encode()).hexdigest() != digest:
            errors.append(f"{path}: compare playback configuration to the pinned native tree")
    return errors


def check_ids(root: Path) -> list[str]:
    package = json.loads((root / "tools/frozen_manifest.json").read_text(encoding="utf-8"))[
        "frozen_invariants"
    ]["package_id"]
    errors = []
    for path, regex in (
        ("apps/harmony/AppScope/app.json5", r'"bundleName"\s*:\s*"([^"]+)"'),
        ("apps/mobile/android/app/build.gradle.kts", r'^\s*applicationId\s*=\s*"([^"]+)"'),
        ("apps/mobile/ios/Runner.xcodeproj/project.pbxproj", r'^\s*PRODUCT_BUNDLE_IDENTIFIER\s*=\s*([^;]+);'),
    ):
        values = re.findall(regex, (root / path).read_text(encoding="utf-8"), re.MULTILINE)
        if package not in values or set(values) - {package, package + ".RunnerTests"}:
            errors.append(f"{path}: verify app identity against the frozen manifest")
    return errors


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    errors = check_ids(root) + check_sources(root)
    for error in errors:
        print(error)
    if errors:
        return 1
    print("Native source signatures match. Runtime playback requires separate device evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
