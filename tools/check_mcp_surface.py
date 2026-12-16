"""Freeze the reviewed MCP mapping, never infer permission from an HTTP method."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from fastapi import routing

POLICY = Path(__file__).with_name("mcp_permissions.json")
# Optional UI shells, static mounts, and the framework's auto-generated docs
# are not programmatic AVera service methods.
WEB = {"/", "/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc",
       "/legacy-dev", "/legacy-dev/", "/logo.png", "/app-icon.png", "/tokens.css"}


def methods(app):
    discover = getattr(routing, "iter_route_contexts", iter)
    records = set()
    for route in discover(app.routes):
        path = getattr(route, "path_format", getattr(route, "path", None))
        if not path or path in WEB:
            continue
        for method in getattr(route, "methods", ()) or ():
            records.add(f"{method} {path}")
    return records


def reviewed():
    groups = json.loads(POLICY.read_text(encoding="utf8"))
    result = {}
    for group in groups:
        for method in group["methods"]:
            if method in result:
                raise ValueError("Repeated review: " + method)
            result[method] = {k: v for k, v in group.items() if k != "methods"}
    return result


def verify(app):
    from server.mcp.capabilities import GROUPS
    from server.mcp.server import MCP_TOOLS

    records, mapping = methods(app), reviewed()
    if records != mapping.keys():
        raise ValueError({"unreviewed": sorted(records - mapping.keys()), "retired": sorted(mapping.keys() - records)})
    registry = {item["name"]: item["scope"] for item in MCP_TOOLS}
    documented = [(name, row["level"]) for row in GROUPS for name in row["tools"]]
    if (len(registry) != len(MCP_TOOLS) or len(documented) != len(registry)
            or registry != dict(documented)):
        raise ValueError("The guide must describe every registered tool at its actual scope")
    for route, rule in mapping.items():
        if not rule["reason"] or not rule["subject"]:
            raise ValueError(route)
        if rule["access"] == "tool":
            if not rule["tools"] or not set(rule["tools"]) <= registry.keys():
                raise ValueError(route)
        elif rule["access"] not in {"owner", "blocked", "candidate", "transport"} or rule["tools"]:
            raise ValueError(route)
    return mapping


def report(app, output):
    mapping = verify(app)
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["方法和路径", "用途", "处理方式", "受控工具", "范围与原因"])
        for key, rule in sorted(mapping.items()):
            writer.writerow([key, rule["subject"], rule["access"], ", ".join(rule["tools"]), rule["reason"]])


if __name__ == "__main__":
    import secrets
    import sys
    import tempfile

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server.app import create_app
    from server.config import AveraSettings

    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, help="Export the reviewed inventory to a new file")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        instance = create_app(AveraSettings(
            db_dir=root / "db", assets_dir=root / "assets", plugins_dir=root / "plugins",
            signing_secret=secrets.token_hex(32), sandbox_mode=True, discovery_enabled=False,
        ))
        if options.csv:
            report(instance, options.csv)
        print(f"Reviewed {len(verify(instance))} HTTP operations")
