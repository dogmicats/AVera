#!/usr/bin/env python3
"""Export OpenAPI v1 schema from AVera FastAPI app to packages/api-schema/openapi-v1.json."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from server.app import create_app
from server.config import REPO_ROOT, AveraSettings


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        cfg = AveraSettings(
            db_dir=td / "db",
            assets_dir=td / "assets",
            signing_secret="schema-export-placeholder",
        )
        app = create_app(cfg)
        schema = app.openapi()
    out = REPO_ROOT / "packages" / "api-schema" / "openapi-v1.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Exported OpenAPI schema -> {out.relative_to(REPO_ROOT)} ({len(schema.get('paths', {}))} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
