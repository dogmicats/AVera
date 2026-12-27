#!/usr/bin/env python3
"""Standalone validator for third-party AVera plugins (manifest + Python entry + secret hygiene)."""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

VALID_SLOTS = ("sources", "scrapers", "enrichers", "actions", "automations", "themes_widgets")
VALID_PURPOSES = {"discover", "metadata", "transfer", "organize", "media", "automation", "appearance", "other"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
SENSITIVE_NAME = re.compile(r"cookie|token|secret|password|passwd|api_?key|auth", re.I)
SECRET_PATTERNS = (
    (re.compile(r"(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,})"), "Suspected hardcoded API key/token"),
    (re.compile(r"(?i)(?:cookie|authorization)\s*[:=]\s*['\"][^'\"]{24,}['\"]"), "Suspected hardcoded Cookie/Authorization header"),
    (re.compile(r"(?i)password\s*=\s*['\"][^'\"]{4,}['\"]"), "Suspected hardcoded password"),
)


def validate_plugin_dir(plugin_dir: Path) -> list[str]:
    errors: list[str] = []
    if plugin_dir.is_symlink() or not plugin_dir.is_dir():
        return [f"Directory does not exist: {plugin_dir}"]

    manifest_path = plugin_dir / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return [f"Missing manifest.json in {plugin_dir}"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON in manifest.json: {exc}"]

    if not isinstance(manifest, dict):
        return ["manifest.json root must be a JSON object"]

    pid = str(manifest.get("id") or "").strip()
    if not SLUG_RE.fullmatch(pid):
        errors.append(f"Invalid id {pid!r}: must match ^[a-z0-9][a-z0-9_-]{{1,48}}$")
    elif plugin_dir.name != pid:
        errors.append(f"Folder name {plugin_dir.name!r} should match manifest id {pid!r}")

    if not str(manifest.get("name") or "").strip():
        errors.append("Missing required non-empty field: name")

    slot = str(manifest.get("slot") or "").strip()
    if slot not in VALID_SLOTS:
        errors.append(f"Invalid slot {slot!r}: must be one of {VALID_SLOTS}")

    purposes = manifest.get("purposes")
    if purposes is not None:
        if not isinstance(purposes, list) or any(not isinstance(p, str) or p not in VALID_PURPOSES for p in purposes):
            errors.append(f"purposes must be a list drawn from {sorted(VALID_PURPOSES)}")

    if "default_enabled" in manifest and type(manifest["default_enabled"]) is not bool:
        errors.append("default_enabled must be true or false, not a string")
    schema = manifest.get("config_schema", {})
    props = schema.get("properties", {}) if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        errors.append("config_schema.properties must be an object")
    else:
        for name, field in props.items():
            if not isinstance(field, dict):
                errors.append("Invalid config field definition")
                continue
            hidden = field.get("format") == "password"
            if SENSITIVE_NAME.search(name) and not hidden:
                errors.append("Sensitive configuration needs format=password")
            if hidden and field.get("default"):
                errors.append("Password fields cannot contain a default value")

    entry = str(manifest.get("entry") or "plugin.py").strip()
    if (not entry.endswith(".py") or ":" in entry or "\\" in entry
            or any(part in {"", ".", ".."} for part in entry.split("/"))):
        errors.append(f"Unsafe entry path: {entry!r}")
        return errors

    source_path = plugin_dir / entry
    if source_path.is_symlink():
        return errors + ["Symbolic links are not valid plugin entry points"]
    entry_path = source_path.resolve()
    try:
        entry_path.relative_to(plugin_dir.resolve())
    except ValueError:
        errors.append(f"Entry path escapes plugin directory: {entry!r}")
        return errors

    if not entry_path.is_file():
        errors.append(f"Entry file not found: {entry_path}")
        return errors

    try:
        source = entry_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return errors + ["Cannot read Python entry as UTF-8"]
    try:
        tree = ast.parse(source, filename=str(entry_path))
    except SyntaxError as exc:
        errors.append(f"Python syntax error in {entry}: line {exc.lineno}: {exc.msg}")
        return errors

    has_setup = any(
        isinstance(node, ast.FunctionDef) and node.name == "setup"
        and len(node.args.posonlyargs + node.args.args) >= 1
        and len(node.args.posonlyargs + node.args.args) - len(node.args.defaults) <= 1
        and all(d is not None for d in node.args.kw_defaults)
        for node in tree.body
    )
    if not has_setup:
        errors.append(f"{entry} must define a top-level `def setup(host):` function")

    for pattern, reason in SECRET_PATTERNS:
        if pattern.search(source) or pattern.search(json.dumps(manifest)):
            errors.append(f"Security check failed in {entry}: {reason}")

    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: python validate_plugin.py <path/to/plugin_dir>", file=sys.stderr)
        return 2
    target = Path(argv[1])
    errors = validate_plugin_dir(target)
    if errors:
        print(f"FAILED ({len(errors)} issue(s)) for {target}:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"OK: {target} passed AVera plugin validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
