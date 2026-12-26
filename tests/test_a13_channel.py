"""A stable-looking build must still be marked for release when explicitly checked."""

import json

from tools.check_version import check_versions


def test_release_requires_explicit_release_channel(tmp_path, capsys):
    version = "1.0.0"
    inputs = {
        "VERSION": version,
        "pyproject.toml": f'version = "{version}"',
        "CHANGELOG.md": f"## [{version}] - 2026-12-26 12:00",
        "CHANGELOG.user.md": f"**版本对齐演练。**\n\n## [{version}]",
        "apps/web/package.json": json.dumps({"version": version}),
        "apps/desktop/src-tauri/tauri.conf.json": json.dumps({"version": version}),
        "apps/mobile/pubspec.yaml": f"version: {version}+5",
        "apps/harmony/AppScope/app.json5": json.dumps({"app": {"versionName": version}}),
    }
    for name, contents in inputs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    manifest = {
        "server": version,
        "min_server": "0.3.5",
        "clients": dict.fromkeys(("web", "desktop", "mobile", "harmony"), version),
    }
    path = tmp_path / "release-manifest.json"
    for channel in ("dev", "rc", "release"):
        manifest["channel"] = channel
        path.write_text(json.dumps(manifest), encoding="utf-8")
        assert check_versions(tmp_path) == 0
        result = check_versions(tmp_path, release_mode=True)
        if channel == "release":
            assert result == 0
        else:
            assert result == 1
            assert "channel" in capsys.readouterr().err
