#!/usr/bin/env python3
"""Export OpenAPI v1 schema from AVera FastAPI app to packages/api-schema/openapi-v1.json."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from server.app import create_app
from server.config import REPO_ROOT, AveraSettings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Compare the public schema without writing files")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        cfg = AveraSettings(
            db_dir=td / "db",
            assets_dir=td / "assets",
            plugins_dir=td / "plugins",
            discovery_enabled=False,
            sandbox_mode=True,
            signing_secret="schema-export-placeholder",
        )
        app = create_app(cfg)
        schema = app.openapi()
        # FastAPI releases differ on the optional binary hint for multipart uploads.
        for model in schema.get("components", {}).get("schemas", {}).values():
            for field in model.get("properties", {}).values():
                if field.get("contentMediaType") == "application/octet-stream":
                    field.setdefault("format", "binary")
    out = REPO_ROOT / "packages" / "api-schema" / "openapi-v1.json"
    ids = [op["operationId"] for path in schema["paths"].values() for op in path.values()
           if isinstance(op, dict) and "operationId" in op]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate operationId in public API")
    if args.check:
        if json.loads(out.read_text(encoding="utf-8")) != schema:
            raise SystemExit("OpenAPI schema differs. Run python -m tools.export_openapi")
        print(f"OpenAPI verified ({len(ids)} operations)")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Exported OpenAPI schema -> {out.relative_to(REPO_ROOT)} ({len(schema.get('paths', {}))} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
