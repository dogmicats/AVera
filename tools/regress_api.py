#!/usr/bin/env python3
"""Layer-1 graded read-only server smoke regression (DESIGN_ENGINEERING_GOVERNANCE.md §3).

Strictly READ-ONLY against a running AVera instance (default http://127.0.0.1:8780).
Never mutates catalog or user state.

Usage:
  python tools/regress_api.py --only health
  python tools/regress_api.py --group core --username admin --password <pass>
  python tools/regress_api.py --all --username admin --password <pass>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent

# Endpoint registry: (id, group, needs_auth, path, required_keys)
CHECKS: list[tuple[str, str, bool, str, list[str]]] = [
    ("health", "core", False, "/api/v1/health", ["ok", "service", "version", "port_default"]),
    ("capabilities", "core", False, "/api/v1/capabilities", ["version", "setup_required", "features", "storage"]),
    ("auth_status", "core", False, "/api/v1/auth/status", ["setup_required"]),
    ("web_root", "core", False, "/", []),
    ("tokens_css", "core", False, "/tokens.css", []),
    ("auth_me", "core", True, "/api/v1/auth/me", ["user_id", "username", "role"]),
    ("libraries", "core", True, "/api/v1/libraries", ["items"]),
    ("catalog_items", "core", True, "/api/v1/catalog/items?limit=10", ["items", "total", "limit", "offset"]),
    ("path_mappings", "full", True, "/api/v1/path-mappings", ["items"]),
    ("proxies", "full", True, "/api/v1/network/proxies", ["channels"]),
    ("backup_list", "full", True, "/api/v1/backup/list", ["items"]),
    ("backup_export", "full", True, "/api/v1/backup/export", ["format", "count", "counts", "items"]),
    ("compat_config", "core", True, "/api/user/config", ["version", "playback_source", "libraries"]),
    ("compat_home", "core", True, "/api/user/home", ["hero", "continue_watching", "daily", "libraries"]),
    ("compat_browse", "core", True, "/api/user/browse", ["items", "total", "sort", "order", "qmode"]),
    ("compat_favorites", "full", True, "/api/user/favorites", ["items", "total"]),
    ("compat_history", "full", True, "/api/user/history", ["items", "total"]),
    ("compat_taste", "full", True, "/api/user/taste", ["preset", "samples", "actors", "tags"]),
    ("compat_backup_export", "full", True, "/api/user/backup/export", ["format", "count", "items"]),
    ("m2_sources_health", "core", True, "/api/v1/scraper/sources/health", ["rule_pack_version", "configured_sources", "health"]),
    ("m2_rules", "full", True, "/api/v1/scraper/rules", ["active", "history"]),
    ("m2_affixes", "full", True, "/api/v1/scraper/affixes", ["items"]),
    ("m2_triage_inbox", "core", True, "/api/v1/triage/inbox", ["items", "total"]),
    ("m2_quality_redundant", "core", True, "/api/v1/quality/redundant", ["duplicate_groups", "reclaimable_gb", "groups"]),
    ("m2_recycle_bin", "full", True, "/api/v1/quality/recycle-bin", ["items", "total"]),
    ("m2_llm_usage", "core", True, "/api/v1/llm/usage", ["paused", "today_light_pool", "today_backfill_pool"]),
    ("m2_translate_plan", "full", True, "/api/v1/translate/plan", ["candidates", "total"]),
    ("m3_caretaker_digest", "core", True, "/api/v1/caretaker/digest", ["ok", "headline", "jobs", "open_incidents"]),
    ("m3_pool_items", "core", True, "/api/v1/pool/items", ["ok", "items", "total", "counts"]),
    ("m3_pool_tombstones", "full", True, "/api/v1/pool/tombstones", ["ok", "items", "total"]),
    ("m3_visual_channels", "core", True, "/api/v1/ai/visual-channels", ["ok", "items"]),
    ("m3_contrast_blindbox", "full", True, "/api/v1/ai/contrast-blindbox", ["ok", "items"]),
    ("m3_ai_taste", "full", True, "/api/v1/ai/taste", ["ok", "plot_axis", "visual_axis"]),
    ("m3_search_smart", "core", True, "/api/v1/search/smart?q=%E4%B8%89%E4%B8%8A", ["ok", "films", "total"]),
    ("m3_actor_radar", "full", True, "/api/v1/radar", ["ok", "follows", "regular_items", "folded_compilations"]),
    ("m3_shorts_feed", "core", True, "/api/v1/shorts/feed", ["ok", "show_heat_ui", "items"]),
    ("m3_plugins", "core", True, "/api/v1/plugins", ["ok", "items", "summary"]),
    ("m3_mcp_info", "core", False, "/mcp/info", ["ok", "endpoint", "scopes", "tools_count"]),
    ("m3_userscript", "full", False, "/userscript/avera-companion.user.js", []),
    ("m3_organizer_policies", "core", True, "/api/v1/organizer/policies", ["ok", "items"]),
    ("m3_organizer_ledger", "full", True, "/api/v1/organizer/ledger", ["ok", "items"]),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="AVera Layer-1 graded read-only API regression")
    ap.add_argument("--base-url", default="http://127.0.0.1:8780")
    ap.add_argument("--only", default="", help="Comma-separated check IDs (e.g. health,catalog_items)")
    ap.add_argument("--group", choices=("core", "all"), default="core")
    ap.add_argument("--all", action="store_true", help="Alias for --group all")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="")
    ap.add_argument("--token", default="", help="Optional Bearer token instead of username/password")
    args = ap.parse_args()

    if args.only:
        want_ids = {x.strip() for x in args.only.split(",") if x.strip()}
        selected = [c for c in CHECKS if c[0] in want_ids]
        if not selected:
            print(f"Unknown check id(s): {args.only}. Available: {', '.join(c[0] for c in CHECKS)}", file=sys.stderr)
            return 2
    elif args.all or args.group == "all":
        selected = list(CHECKS)
    else:
        selected = [c for c in CHECKS if c[1] == "core"]

    t0 = time.perf_counter()
    passed = 0
    failed = 0
    headers: dict[str, str] = {}

    with httpx.Client(base_url=args.base_url, timeout=10.0) as client:
        needs_auth = any(c[2] for c in selected)
        if needs_auth:
            if args.token:
                headers["Authorization"] = f"Bearer {args.token}"
            elif args.password:
                lr = client.post(
                    "/api/v1/auth/login",
                    json={"username": args.username, "password": args.password, "device_name": "RegressAPI", "device_type": "cli"},
                )
                if lr.status_code != 200:
                    print(f"[FAIL] auth_login -> HTTP {lr.status_code}: {lr.text}", file=sys.stderr)
                    return 1
                headers["Authorization"] = f"Bearer {lr.json()['bearer_token']}"

        for cid, _grp, req_auth, path, req_keys in selected:
            try:
                r = client.get(path, headers=headers if req_auth else None)
                ok = r.status_code == 200
                detail = f"HTTP {r.status_code}"
                if ok and req_keys:
                    data: Any = r.json()
                    missing = [k for k in req_keys if k not in data]
                    if missing:
                        ok = False
                        detail = f"missing keys: {missing}"
                elif ok and cid == "tokens_css":
                    if "--bg-root: #0B0B0F;" not in r.text:
                        ok = False
                        detail = "missing root obsidian token"
                if ok and cid == "catalog_items":
                    items = r.json().get("items") or []
                    if items and "marks" not in items[0]:
                        ok = False
                        detail = "catalog item missing unified 'marks' field (DESIGN_UI_RULES.md §2.2)"
            except Exception as exc:
                ok = False
                detail = str(exc)

            if ok:
                passed += 1
                print(f"[PASS] {cid:22s} {path}")
            else:
                failed += 1
                print(f"[FAIL] {cid:22s} {path} -> {detail}")

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"\n=== REGRESS_API ({elapsed}s): PASS {passed} / FAIL {failed} ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
