"""M0 Governance Gate Tests: tokens sync, secret scanner, version/changelog gate, frozen manifest."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from server.config import REPO_ROOT


def _run_tool(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / script), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_design_tokens_sync_and_contents() -> None:
    res = _run_tool("gen_tokens.py", "--check")
    assert res.returncode == 0, res.stderr

    css = (REPO_ROOT / "packages/design-tokens/generated/tokens.css").read_text(encoding="utf-8")
    arkts = (REPO_ROOT / "packages/design-tokens/generated/ThemeTokens.ets").read_text(encoding="utf-8")
    dart = (REPO_ROOT / "packages/design-tokens/generated/avera_tokens.dart").read_text(encoding="utf-8")

    for palette in ("rose", "violet", "indigo", "teal", "mint", "amber", "coral", "graphite"):
        assert f'data-theme="{palette}"' in css
        assert f"key: '{palette}'" in arkts
        assert f"key: '{palette}'" in dart
    assert "#0B0B0F" in css and "#0B0B0F" in arkts and "0xFF0B0B0F" in dart
    assert ".avera-edge-light" in css


def test_version_and_dual_changelog_gate() -> None:
    res = _run_tool("check_version.py")
    assert res.returncode == 0, res.stdout + res.stderr


def test_frozen_invariants_gate() -> None:
    res = _run_tool("check_frozen.py")
    assert res.returncode == 0, res.stdout + res.stderr


def test_secret_scanner_blocks_leaks_and_passes_clean_text() -> None:
    from tools.check_secrets import check_path, scan_text

    assert check_path(".env") is not None
    assert check_path("deploy/.env.example") is None
    assert check_path("catalog.db") is not None
    assert check_path("server/config.py") is None

    fake_key = "sk-" + "A" * 30
    hits = scan_text("server/demo.py", f'API_KEY = "{fake_key}"')
    assert len(hits) >= 1
    assert scan_text("server/demo.py", 'API_KEY = "<REDACTED>"') == []
