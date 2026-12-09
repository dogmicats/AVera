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
    # M3.5: unified domains, online subtitle workbench, HarmonyOS compat & M4 dependencies
    ("m35_compat_ping", "core", False, "/api/user/ping", ["ok"]),
    ("m35_compat_upstream", "core", True, "/api/user/upstream", ["reachable", "version", "caps"]),
    ("m35_compat_extensions", "core", True, "/api/user/extensions", ["items"]),
    ("m35_compat_daily", "core", True, "/api/user/daily", ["preset", "presets", "explore_ratio"]),
    ("m35_compat_banners", "full", True, "/api/user/banners", ["items"]),
    ("m35_compat_shorts", "full", True, "/api/user/shorts", ["ok", "items"]),
    ("m35_compat_facets_tag", "core", True, "/api/user/facets/tag", ["items", "total"]),
    ("m35_compat_vfacets", "full", True, "/api/user/virtual_facets", ["ok", "data"]),
    ("m35_compat_actors", "core", True, "/api/user/actors", ["items", "total"]),
    ("m35_compat_collections", "core", True, "/api/user/collections", ["items"]),
    ("m35_compat_watch_later", "full", True, "/api/user/watch_later", ["ids", "total"]),
    ("m35_compat_ratings", "full", True, "/api/user/ratings", ["items"]),
    ("m35_compat_hl_picks", "full", True, "/api/user/highlights/picks", ["items"]),
    ("m35_compat_preview_cfg", "full", True, "/api/user/preview/settings", ["ok", "enabled", "budget_mb"]),
    ("m35_compat_comments", "full", True, "/api/user/mycomments", ["items"]),
    ("m35_compat_annotations", "full", True, "/api/user/annotations", ["items"]),
    ("m35_compat_stills", "full", True, "/api/user/stills", ["items"]),
    ("m35_compat_stills_liked", "full", True, "/api/user/stills/liked", ["items"]),
    ("m35_compat_playcache", "full", True, "/api/user/playcache", ["enabled", "files", "used_mb"]),
    ("m35_sub_providers", "core", True, "/api/user/subtitles/providers", ["providers"]),
    ("m35_sub_health", "full", True, "/api/user/subtitles/health", ["items"]),
    ("m35_sub_queue", "full", True, "/api/user/subtitles/queue", ["items"]),
    ("m35_sub_versions", "full", True, "/api/user/subtitles/versions", ["items"]),
    ("m35_sub_javzimu", "full", True, "/api/user/subtitles/javzimu/status", ["verified", "need_captcha"]),
    ("m35_suggest", "core", True, "/api/user/suggest?q=a", ["items"]),
    ("m35_search_history", "full", True, "/api/user/search/history", ["items"]),
    ("m35_search_aliases", "full", True, "/api/user/search/aliases", ["items"]),
    ("m35_search_misses", "full", True, "/api/user/search/misses", ["items"]),
    ("m35_stats_legacy", "full", True, "/api/user/stats", ["favorites", "history", "library_items"]),
    ("m35_stats_overview", "core", True, "/api/user/stats/overview", ["ok", "version", "data"]),
    ("m35_stats_trend", "full", True, "/api/user/stats/trend", ["ok", "data"]),
    ("m35_stats_when", "full", True, "/api/user/stats/when", ["ok", "data"]),
    ("m35_stats_heat", "full", True, "/api/user/stats/heat", ["ok", "data"]),
    ("m35_stats_calendar", "full", True, "/api/user/stats/calendar", ["ok", "data"]),
    ("m35_stats_annual", "full", True, "/api/user/stats/annual", ["ok", "data"]),
    ("m35_stats_top", "full", True, "/api/user/stats/top?kind=actor", ["ok", "data"]),
    ("m35_stats_hygiene", "full", True, "/api/user/stats/tag-hygiene", ["ok", "data"]),
    ("m35_stats_dropoff", "full", True, "/api/user/stats/dropoff?kind=actor", ["ok", "data"]),
    ("m35_stats_dropcurve", "full", True, "/api/user/stats/dropcurve", ["ok", "data"]),
    ("m35_stats_idle", "full", True, "/api/user/stats/idle", ["ok", "data"]),
    ("m35_stats_funnel", "full", True, "/api/user/stats/funnel", ["ok", "data"]),
    ("m35_stats_conflict", "full", True, "/api/user/stats/conflict", ["ok", "data"]),
    ("m35_tier_snapshots", "full", True, "/api/user/tier/snapshots", ["ok", "version", "data"]),
    ("m35_storage", "core", True, "/api/user/storage", ["ok", "kinds", "total_mb"]),
    ("m35_cast_token", "full", True, "/api/user/cast/token", ["ok"]),
    ("m35_update_manifest", "full", True, "/api/user/update/manifest", ["server", "client", "checked_at"]),
    ("m35_v1_preferences", "core", True, "/api/v1/user/preferences", ["ok", "preferences"]),
    ("m35_v1_facets_top", "core", True, "/api/v1/facets/top", ["items"]),
    # M3.5.1 remediation AI & parity endpoints
    ("m351_search_recs", "core", True, "/api/v1/search/recommendations", ["ok", "items"]),
    ("m351_plot_tags", "core", True, "/api/v1/ai/plot-tags", ["ok", "items"]),
    ("m351_vision_status", "core", True, "/api/v1/ai/vision/status", ["ok", "indexed_embeddings"]),
    ("m351_chapters_wall", "core", True, "/api/v1/ai/chapters", ["ok", "items", "total"]),
    ("m351_llm_profiles", "full", True, "/api/v1/llm/profiles", ["ok", "items"]),
    ("m351_v1_sub_owned", "full", True, "/api/v1/subtitles/owned", ["items"]),
    ("m351_v1_sub_auto_tasks", "full", True, "/api/v1/subtitles/auto/tasks", ["items"]),
    ("m351_v1_search_misses", "full", True, "/api/v1/search/misses", ["items"]),
]


def _extract_media_urls(obj: Any, img_urls: list[str], stream_urls: list[str], raw_leaks: list[str]) -> None:
    """Recursively collect returned image/stream URLs and detect raw disk path leaks (P2-4)."""
    if isinstance(obj, dict):
        has_poster = bool(obj.get("poster")) if "poster" in obj else True
        for k, v in obj.items():
            kl = str(k).lower()
            if kl == "urls" and not has_poster and isinstance(v, dict):
                # Only probe play streams from `urls` when item actually has no poster image
                for sk, sv in v.items():
                    if sk in ("play_direct", "play_remux") and isinstance(sv, str) and sv.startswith("/api/v1/media/play/"):
                        stream_urls.append(sv)
                continue
            if isinstance(v, str) and v.strip():
                s = v.strip()
                if kl in ("poster", "fanart", "thumb", "thumb_sm", "thumb_md", "thumb_orig", "cover", "still_preview", "still_url", "actor_img", "image"):
                    if s.startswith(("/data/", "C:\\", "D:\\", "E:\\", "F:\\", "c:\\", "f:\\")):
                        raw_leaks.append(f"{k}={s[:60]}")
                    elif s.startswith("/") and ("/media/" in s or "/photo/" in s or "/highlights/" in s or "/preview/" in s):
                        img_urls.append(s)
                elif kl == "url" and s.startswith("/") and ("/media/asset" in s or "/media/proxy" in s or "/photo/" in s or "/highlights/" in s):
                    img_urls.append(s)
                elif kl in ("play_direct", "play_remux") and s.startswith("/api/v1/media/play/"):
                    stream_urls.append(s)
            elif isinstance(v, (dict, list)):
                _extract_media_urls(v, img_urls, stream_urls, raw_leaks)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, str) and item.strip().startswith(("/data/", "C:\\", "F:\\")):
                raw_leaks.append(item[:60])
            else:
                _extract_media_urls(item, img_urls, stream_urls, raw_leaks)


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

        # P2-4: Zero-Header Anonymous Media & Range Verification (when authenticated & running --all)
        if (args.all or args.group == "all") and headers:
            img_urls: list[str] = []
            stream_urls: list[str] = []
            raw_leaks: list[str] = []
            probe_eps = [
                "/api/v1/catalog/items?limit=5",
                "/api/user/home",
                "/api/v1/stills?limit=6",
                "/api/v1/shorts/feed?limit=4",
                "/api/v1/highlights/picks?limit=6",
                "/api/v1/ai/contrast-blindbox?limit=4",
            ]
            sample_ck = ""
            for ep in probe_eps:
                try:
                    pr = client.get(ep, headers=headers)
                    if pr.status_code == 200:
                        pj = pr.json()
                        _extract_media_urls(pj, img_urls, stream_urls, raw_leaks)
                        if ep.startswith("/api/v1/catalog/items") and not sample_ck:
                            its = pj.get("items") or []
                            if its:
                                sample_ck = str(its[0].get("canonical_key") or "")
                except Exception:
                    pass
            if sample_ck:
                try:
                    dr = client.get(f"/api/v1/catalog/items/{sample_ck}", headers=headers)
                    if dr.status_code == 200:
                        _extract_media_urls(dr.json(), img_urls, stream_urls, raw_leaks)
                except Exception:
                    pass

            if raw_leaks:
                failed += 1
                print(f"[FAIL] {'p24_no_raw_disk_paths':22s} leaked raw paths: {raw_leaks[:3]}")
            else:
                passed += 1
                print(f"[PASS] {'p24_no_raw_disk_paths':22s} zero raw disk paths in JSON responses")

            with httpx.Client(base_url=args.base_url, timeout=10.0, follow_redirects=False) as anon:
                uniq_imgs = list(dict.fromkeys(img_urls))[:12]
                img_fail: list[str] = []
                for iu in uniq_imgs:
                    # Skip remote proxy URLs in offline/sandbox mode if upstream is unreachable (only assert zero 401/403!)
                    ar = anon.get(iu)
                    if ar.status_code in (401, 403) or (ar.status_code >= 500):
                        img_fail.append(f"{iu[:60]} -> HTTP {ar.status_code}")
                    elif "/media/proxy" not in iu and ar.status_code != 200:
                        img_fail.append(f"{iu[:60]} -> HTTP {ar.status_code}")
                if img_fail:
                    failed += 1
                    print(f"[FAIL] {'p24_anon_image_fetch':22s} {img_fail[:3]}")
                else:
                    passed += 1
                    print(f"[PASS] {'p24_anon_image_fetch':22s} checked {len(uniq_imgs)} signed image URLs without Cookie/Auth")

                uniq_streams = list(dict.fromkeys(stream_urls))[:3]
                st_fail: list[str] = []
                for su in uniq_streams:
                    if "?token=" in su:
                        st_fail.append(f"forbidden ?token= in {su}")
                        continue
                    sr = anon.get(su, headers={"Range": "bytes=0-1023"})
                    if sr.status_code in (401, 403) or sr.status_code >= 500:
                        st_fail.append(f"{su[:60]} -> HTTP {sr.status_code}")
                if st_fail:
                    failed += 1
                    print(f"[FAIL] {'p24_anon_stream_range':22s} {st_fail[:3]}")
                else:
                    passed += 1
                    print(f"[PASS] {'p24_anon_stream_range':22s} checked {len(uniq_streams)} signed stream URLs without Cookie/Auth")

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"\n=== REGRESS_API ({elapsed}s): PASS {passed} / FAIL {failed} ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
