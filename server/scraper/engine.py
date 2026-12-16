"""Tier 0/1/2 Anti-Fragile Scraper Engine with raw snapshot cache, Dry-Run, and Triage routing."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from server.plugins.site_adapters import sites
from server.scraper.r18_offline import OfflineR18

from server.config import ProxyRouter
from server.db.canonical import normalize_number
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item
from server.scraper.adapters import (
    BROWSER_UA,
    R18DevAdapter,
    BaseScraperAdapter,
    ScrapedRawRecord,
    SourceBlockedError,
    SourceUnavailableError,
    build_default_adapters,
)
from server.scraper.affix_learner import AffixLearner
from server.scraper.circuit_breaker import SourceCircuitBreaker
from server.scraper.cropper import smart_crop_poster
from server.scraper.field_registry import FieldRegistry
from server.scraper.normalizer import CanonicalNormalizer, NormalizedMetadata
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import needs_translation

RAW_CACHE_TTL_DAYS = 14


def find_triage_tombstone(
    conn: sqlite3.Connection, file_path: str, extracted_number: str = "", canonical_key: str = "",
) -> sqlite3.Row | None:
    keys = tuple(dict.fromkeys(v.strip().upper() for v in (file_path, extracted_number, canonical_key) if v and v.strip()))
    if not keys:
        return None
    ph = ",".join("?" for _ in keys)
    return conn.execute(
        "SELECT * FROM scrape_triage_inbox WHERE status IN ('ignored','non_standard') "
        f"AND (file_path=? OR upper(file_path) IN ({ph}) OR upper(extracted_number) IN ({ph}) "
        f"OR upper(resolved_canonical_key) IN ({ph})) ORDER BY (file_path=?) DESC, id LIMIT 1",
        (file_path, *keys, *keys, *keys, file_path),
    ).fetchone()


class ScraperEngine:
    def __init__(
        self,
        db: DatabaseManager,
        rules: RulePackManager,
        proxy_router: ProxyRouter,
        *,
        adapters: list[BaseScraperAdapter] | None = None,
        transport: httpx.BaseTransport | None = None,
        assets_dir: Path | None = None,
        translator: Any = None,
    ) -> None:
        self.db = db
        self.rules = rules
        self.proxy_router = proxy_router
        self.assets_dir = Path(assets_dir) if assets_dir else None
        self._transport = transport
        self.translator = translator
        self.r18 = OfflineR18(db, proxy_router)
        self.registry = FieldRegistry()
        self.breaker = SourceCircuitBreaker(db)
        self.affix = AffixLearner(db)
        self.normalizer = CanonicalNormalizer(rules)
        if adapters is not None:
            self._adapters = {a.source_id: a for a in adapters}
        else:
            built = build_default_adapters(rules, proxy_router, transport=transport)
            self._adapters = {a.source_id: a for a in built}

    def register_adapter(self, adapter: BaseScraperAdapter) -> None:
        self._adapters[adapter.source_id] = adapter

    def _get_cached_raw(self, source_id: str, canonical_key: str) -> ScrapedRawRecord | None:
        now = utc_now_iso()
        with self.db.catalog_db() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM scrape_raw_cache WHERE source_id = ? AND canonical_key = ?",
                (source_id, canonical_key),
            ).fetchone()
        if not row:
            return None
        if row["expires_at"] and row["expires_at"] < now:
            return None
        try:
            return ScrapedRawRecord.from_dict(json.loads(row["payload_json"]))
        except Exception:
            return None

    def _save_cached_raw(self, record: ScrapedRawRecord) -> None:
        now_dt = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        exp_iso = (now_dt + dt.timedelta(days=RAW_CACHE_TTL_DAYS)).isoformat().replace("+00:00", "Z")
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO scrape_raw_cache(source_id, canonical_key, payload_json, fetched_at, expires_at) "
                "VALUES(?,?,?,?,?)",
                (
                    record.source_id,
                    record.canonical_key,
                    json.dumps(record.to_dict(), ensure_ascii=False),
                    now_dt.isoformat().replace("+00:00", "Z"),
                    exp_iso,
                ),
            )

    def fetch_sources(
        self,
        canonical_key: str,
        *,
        tiers: tuple[int, ...] = (0, 1, 2),
        use_cache: bool = True,
        cache_results: bool = True,
        only_sources: list[str] | None = None,
    ) -> tuple[dict[str, ScrapedRawRecord], dict[str, str]]:
        records, errors, _telemetry = self.fetch_sources_with_telemetry(
            canonical_key, tiers=tiers, use_cache=use_cache, cache_results=cache_results, only_sources=only_sources
        )
        return records, errors

    def fetch_sources_with_telemetry(
        self,
        canonical_key: str,
        *,
        tiers: tuple[int, ...] = (0, 1, 2),
        use_cache: bool = True,
        cache_results: bool = True,
        only_sources: list[str] | None = None,
    ) -> tuple[dict[str, ScrapedRawRecord], dict[str, str], list[dict[str, Any]]]:
        """Query enabled, healthy adapters respecting circuit breaker & brand routing with live telemetry."""
        records: dict[str, ScrapedRawRecord] = {}
        errors: dict[str, str] = {}
        telemetry: list[dict[str, Any]] = []
        to_fetch: list[tuple[str, BaseScraperAdapter]] = []

        for src_id, adapter in self._adapters.items():
            if only_sources and src_id not in only_sources:
                continue
            if adapter.tier not in tiers:
                continue
            # Installing the optional index explicitly enables offline lookup,
            # independently of the network adapter and its circuit breaker.
            local = src_id == "r18dev" and self.r18.ready
            if (not local and not adapter.is_enabled()) or not adapter.applies_to(canonical_key):
                continue
            if local:
                started = time.perf_counter()
                hit = self.r18.lookup(canonical_key)
                if hit and (record := R18DevAdapter.from_detail(canonical_key, hit)):
                    records[src_id] = record
                    telemetry.append({
                        "source_id": src_id, "tier": adapter.tier, "channel": "local_direct",
                        "status": "offline_hit", "from_cache": True,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                    })
                    continue
                if not adapter.is_enabled():
                    errors[src_id] = "未命中该番号"
                    continue

            if use_cache:
                cached = self._get_cached_raw(src_id, canonical_key)
                if cached is not None:
                    records[src_id] = cached
                    telemetry.append({
                        "source_id": src_id,
                        "tier": adapter.tier,
                        "channel": str(adapter.source_config().get("channel") or "scraper_proxy"),
                        "status": "cache_hit",
                        "from_cache": True,
                        "latency_ms": 0,
                    })
                    continue

            if not self.breaker.is_available(src_id):
                errors[src_id] = "熔断冷却中（已跳过，不阻塞入库）"
                telemetry.append({
                    "source_id": src_id,
                    "tier": adapter.tier,
                    "channel": str(adapter.source_config().get("channel") or "scraper_proxy"),
                    "status": "circuit_skipped",
                    "from_cache": False,
                    "latency_ms": 0,
                })
                continue

            to_fetch.append((src_id, adapter))

        def _run_one(src_id: str, adapter: BaseScraperAdapter) -> tuple[str, BaseScraperAdapter, Any, int, Exception | None]:
            t0 = time.perf_counter()
            try:
                rec = adapter.fetch(canonical_key)
                return src_id, adapter, rec, int(round((time.perf_counter() - t0) * 1000)), None
            except Exception as exc:
                return src_id, adapter, None, int(round((time.perf_counter() - t0) * 1000)), exc

        # Run sequentially under mock transport for deterministic tests; concurrently on live network for <3s Tier 0
        results: list[tuple[str, BaseScraperAdapter, Any, int, Exception | None]] = []
        if self._transport is not None or len(to_fetch) <= 1:
            for src_id, adapter in to_fetch:
                results.append(_run_one(src_id, adapter))
        else:
            with ThreadPoolExecutor(max_workers=min(5, len(to_fetch))) as pool:
                futs = [pool.submit(_run_one, sid, ad) for sid, ad in to_fetch]
                for fut in as_completed(futs):
                    results.append(fut.result())

        for src_id, adapter, rec, latency_ms, exc in results:
            channel = str(adapter.source_config().get("channel") or "scraper_proxy")
            if exc is None:
                if rec is not None:
                    self.breaker.record_success(src_id)
                    if cache_results:
                        self._save_cached_raw(rec)
                    records[src_id] = rec
                    telemetry.append({
                        "source_id": src_id,
                        "tier": adapter.tier,
                        "channel": channel,
                        "status": "hit",
                        "from_cache": False,
                        "latency_ms": latency_ms,
                    })
                else:
                    errors[src_id] = "未命中该番号"
                    telemetry.append({
                        "source_id": src_id,
                        "tier": adapter.tier,
                        "channel": channel,
                        "status": "miss",
                        "from_cache": False,
                        "latency_ms": latency_ms,
                    })
            elif isinstance(exc, SourceBlockedError):
                failure = self.breaker.record_failure(
                    src_id, str(exc), immediate_trip=bool(getattr(exc, "is_cloudflare", False))
                )
                errors[src_id] = str(exc)
                telemetry.append({
                    "source_id": src_id,
                    "tier": adapter.tier,
                    "channel": channel,
                    "status": "blocked_tripped" if failure["state"] == "tripped" else "degraded",
                    "from_cache": False,
                    "latency_ms": latency_ms,
                    "error": str(exc),
                })
            else:
                self.breaker.record_failure(src_id, str(exc), immediate_trip=False)
                errors[src_id] = str(exc)
                telemetry.append({
                    "source_id": src_id,
                    "tier": adapter.tier,
                    "channel": channel,
                    "status": "error",
                    "from_cache": False,
                    "latency_ms": latency_ms,
                    "error": str(exc),
                })

        return records, errors, telemetry

    def _download_and_crop_cover(
        self,
        canonical_key: str,
        fanart_url: str,
        poster_url: str,
    ) -> dict[str, Any] | None:
        """Download high-res cover via ProxyRouter + Referer and run face-aware smart_crop_poster."""
        if not self.assets_dir or self._transport is not None:
            return None
        urls = [u for u in (fanart_url, poster_url) if u and u.startswith(("http://", "https://"))]
        if not urls:
            return None

        posters_dir = self.assets_dir / "posters"
        posters_dir.mkdir(parents=True, exist_ok=True)
        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", canonical_key)
        raw_path = posters_dir / f"raw_{safe_key}.jpg"

        downloaded = False
        used_url = ""
        for u in urls:
            view = sites(self.proxy_router)
            u = view.asset(u)
            parsed = urlparse(u)
            referer = f"{parsed.scheme}://{parsed.netloc}/"
            if "jdbstatic.com" in parsed.netloc:
                referer = view.origin("javdb") + "/"
            elif "javbus" in parsed.netloc:
                referer = view.origin("javbus") + "/"
            _eff, proxy = self.proxy_router.resolve(u, channel="scraper_proxy")
            kwargs: dict[str, Any] = {
                "trust_env": False,
                "timeout": 12.0,
                "follow_redirects": True,
                "headers": {"User-Agent": BROWSER_UA, "Referer": referer},
            }
            if proxy:
                kwargs["proxy"] = proxy
            try:
                site = view.match(u, view.overrides)
                with httpx.Client(**view.client_options(site, u, kwargs)) as client:
                    resp = client.get(u)
                if resp.status_code == 200 and len(resp.content) >= 3000:
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "image" in ct or resp.content[:3] in (b"\xff\xd8\xff", b"\x89PN", b"RIF"):
                        raw_path.write_bytes(resp.content)
                        downloaded = True
                        used_url = u
                        break
            except Exception:
                continue

        if not downloaded or not raw_path.is_file():
            return None

        try:
            crop_res = smart_crop_poster(raw_path, posters_dir)
            from server.media.media_optimizer import transcode_image_to_webp

            fanart_webp = posters_dir / f"fanart_{safe_key}.webp"
            ok_w, final_fanart, _, _ = transcode_image_to_webp(raw_path, fanart_webp, max_edge=1280, quality=82)
            if ok_w and final_fanart.is_file():
                raw_path.unlink(missing_ok=True)
                crop_res["raw_fanart_path"] = str(final_fanart)
            else:
                crop_res["raw_fanart_path"] = str(raw_path)
            crop_res["source_url"] = used_url
            return crop_res
        except Exception:
            return {"ok": False, "raw_fanart_path": str(raw_path), "output_path": str(raw_path), "source_url": used_url}

    def _localize_stills_webp(self, canonical_key: str, still_urls: list[str]) -> list[str]:
        """Download ALL deduplicated stills from the single best source as crisp local WebP (0ms offline + CLIP ready)."""
        if not self.assets_dir or self._transport is not None or not still_urls:
            return list(still_urls)
        from server.media.media_optimizer import transcode_image_to_webp

        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", canonical_key)
        prefix = (safe_key[:2] if len(safe_key) >= 2 else "00").lower()
        out_dir = self.assets_dir / "stills" / prefix
        out_dir.mkdir(parents=True, exist_ok=True)

        localized: list[str] = []
        for idx, u in enumerate(still_urls, 1):
            if not u:
                continue
            if not u.startswith(("http://", "https://")):
                localized.append(u)
                continue
            dst_webp = out_dir / f"{safe_key}_{idx:02d}.webp"
            if dst_webp.is_file() and dst_webp.stat().st_size > 100:
                localized.append(str(dst_webp).replace("\\", "/"))
                continue
            view = sites(self.proxy_router)
            u = view.asset(u)
            parsed = urlparse(u)
            referer = f"{parsed.scheme}://{parsed.netloc}/"
            if "jdbstatic.com" in parsed.netloc:
                referer = view.origin("javdb") + "/"
            elif "javbus" in parsed.netloc:
                referer = view.origin("javbus") + "/"
            _eff, proxy = self.proxy_router.resolve(u, channel="scraper_proxy")
            kwargs: dict[str, Any] = {
                "trust_env": False,
                "timeout": 10.0,
                "follow_redirects": True,
                "headers": {"User-Agent": BROWSER_UA, "Referer": referer},
            }
            if proxy:
                kwargs["proxy"] = proxy
            tmp_raw = out_dir / f".{safe_key}_{idx:02d}.raw.jpg"
            try:
                site = view.match(u, view.overrides)
                with httpx.Client(**view.client_options(site, u, kwargs)) as client:
                    resp = client.get(u)
                if resp.status_code == 200 and len(resp.content) >= 2000:
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "image" in ct or resp.content[:3] in (b"\xff\xd8\xff", b"\x89PN", b"RIF"):
                        tmp_raw.write_bytes(resp.content)
                        ok_w, final_p, _, _ = transcode_image_to_webp(tmp_raw, dst_webp, max_edge=1280, quality=80)
                        tmp_raw.unlink(missing_ok=True)
                        if ok_w and final_p.is_file():
                            localized.append(str(final_p).replace("\\", "/"))
                            continue
            except Exception:
                tmp_raw.unlink(missing_ok=True)
            localized.append(u)
        return localized

    def _compute_completeness(self, merged: NormalizedMetadata, canonical_key: str) -> tuple[str, dict[str, str], dict[str, str]]:
        tier0_ok = bool(merged.number and merged.title)
        tier1: dict[str, str] = {}
        tier2: dict[str, str] = {}
        for spec in self.registry.by_tier(1):
            val = getattr(merged, spec.name, None)
            if spec.name in merged.fallback_substituted:
                sub = merged.fallback_substituted[spec.name]
                tier1[spec.name] = f"fallback:{sub['used']}(want:{sub['preferred']})"
            else:
                tier1[spec.name] = "ok" if val not in (None, "", 0, []) else "pending_enrich"

        for spec in self.registry.by_tier(2):
            if not self.registry.applies_to(spec.name, canonical_key):
                tier2[spec.name] = "not_applicable"
                continue
            if spec.name == "community_score":
                tier2[spec.name] = "ok" if merged.scores else "pending_enrich"
            elif spec.name == "giga_tags":
                tier2[spec.name] = "ok" if "giga" in merged.field_sources.values() or any("giga" in k for k in merged.scores) else "pending_enrich"
            elif spec.name == "trailer_urls":
                tier2[spec.name] = "ok" if merged.trailer_urls else "pending_enrich"
            else:
                tier2[spec.name] = "pending_enrich"

        return ("ok" if tier0_ok else "missing"), tier1, tier2

    def scrape_number(
        self,
        raw_number: str,
        *,
        file_path: str = "",
        library_key: str = "",
        use_cache: bool = True,
        persist: bool = True,
        only_sources: list[str] | None = None,
    ) -> dict[str, Any]:
        """Scrape, normalize through 6 stages, persist to catalog.db, or route failure to Triage Inbox."""
        ck = normalize_number(raw_number)
        if not ck:
            return self._record_triage(
                file_path=file_path or raw_number,
                library_key=library_key,
                extracted_number="",
                status="red",
                reason_code="NO_NUMBER_EXTRACTED",
                reason_human="文件名中未能识别出标准番号（可能包含未知下载站广告前后缀，或是无番号私藏视频）。",
                impact_scope="暂未刮削入库，不影响已入库的其他影片。",
                suggested_fixes=[
                    {"action": "manual_number", "label": "手动输入番号重新识别"},
                    {"action": "learn_affix", "label": "纠偏时顺便记住此站广告前缀"},
                    {"action": "mark_non_standard", "label": "标记为无番号 / 私藏内容"},
                ],
                diagnostics={"raw_input": raw_number, "file_path": file_path},
            )

        t_start = time.perf_counter()
        records, errors, telemetry = self.fetch_sources_with_telemetry(
            ck, use_cache=use_cache, only_sources=only_sources
        )
        if not records:
            healthy_miss_sources = [sid for sid, err in errors.items() if err == "未命中该番号"]
            blocked_sources = [
                sid for sid, err in errors.items()
                if any(k in err for k in ("403", "429", "Cloudflare", "熔断", "network error", "timed out"))
            ]
            # Only classify as SOURCES_BLOCKED when NO healthy source completed a normal lookup
            if blocked_sources and not healthy_miss_sources:
                reason_code = "SOURCES_BLOCKED"
                reason_human = f"全部可用数据源均被风控拦截或处于熔断冷却，暂未查到 {ck}。"
            else:
                reason_code = "ALL_SOURCES_MISS"
                checked_note = f"（已正常查询 {len(healthy_miss_sources)} 个活源均无此片）" if healthy_miss_sources else ""
                reason_human = f"线上数据源未收录番号 {ck}{checked_note}，可能为片商跳号、拼写有误或冷门非标作品。"
            fixes = [
                {"action": "manual_number", "label": "核对并修改正确番号重新识别"},
                {"action": "mark_non_standard", "label": "标记为无番号 / 私藏内容"},
                {"action": "test_proxy", "label": "检查并测通海外代理出口"},
            ]
            res_triage = self._record_triage(
                file_path=file_path or ck,
                library_key=library_key,
                extracted_number=ck,
                status="red",
                reason_code=reason_code,
                reason_human=reason_human,
                impact_scope="暂未入库；单源熔断会在冷却后自动恢复，不会卡死其他影片。",
                suggested_fixes=fixes,
                diagnostics={"canonical_key": ck, "source_errors": errors},
            )
            res_triage["telemetry"] = telemetry
            res_triage["elapsed_ms"] = int(round((time.perf_counter() - t_start) * 1000))
            return res_triage

        merged = self.normalizer.merge_records(ck, records)
        if persist and self.translator is not None:
            cache_only = self._transport is not None and getattr(self.translator, "_free_transport", None) is None
            for field in ("title", "plot"):
                text = getattr(merged, field)
                if not needs_translation(text, field):
                    continue
                if field == "title":
                    merged.original_title = merged.original_title or text
                try:
                    if cache_only:
                        translated = self.translator.lookup_cache(text, field)
                    else:
                        result = self.translator.translate_field(
                            text, field, ignore_window=True, item_key=ck, allow_free_fallback=True,
                        )
                        translated = result.get("text") if result.get("ok") else None
                    if translated:
                        setattr(merged, field, translated)
                except Exception:
                    continue  # Translation failures must never prevent catalog ingestion.
        tier0_status, tier1, tier2 = self._compute_completeness(merged, ck)
        triage_state = "yellow" if merged.fallback_substituted else "green"

        poster_crop: dict[str, Any] | None = None
        poster_to_save = merged.poster_url
        fanart_to_save = merged.fanart_url
        if persist:
            poster_crop = self._download_and_crop_cover(ck, merged.fanart_url, merged.poster_url)
            if poster_crop and poster_crop.get("output_path"):
                poster_to_save = str(poster_crop["output_path"])
                fanart_to_save = str(poster_crop.get("raw_fanart_path") or merged.fanart_url)

        item_id = 0
        if persist:
            now = utc_now_iso()
            with self.db.catalog_db() as conn:
                item_id = upsert_catalog_item(
                    conn,
                    canonical_key=ck,
                    number=merged.number,
                    title=merged.title,
                    original_title=merged.original_title,
                    plot=merged.plot,
                    actors=merged.actors,
                    tags=merged.tags,
                    studio=merged.studio,
                    series=merged.series,
                    publisher=merged.publisher,
                    director=merged.director,
                    release_date=merged.release_date,
                    runtime_sec=merged.runtime_sec,
                    poster_path=poster_to_save,
                    fanart_path=fanart_to_save,
                    extrafanart=merged.extrafanart,
                    scores=merged.scores,
                    trailer_urls=merged.trailer_urls,
                )
                # Persist actor aliases discovered during canonicalization
                for alias_raw, canon_name in merged.actor_aliases_used.items():
                    row = conn.execute("SELECT id, aliases_json FROM actors WHERE canonical_name = ?", (canon_name,)).fetchone()
                    if row:
                        cur_aliases = set(json.loads(row["aliases_json"] or "[]"))
                        cur_aliases.add(alias_raw)
                        conn.execute(
                            "UPDATE actors SET aliases_json = ?, updated_at = ? WHERE id = ?",
                            (json.dumps(sorted(cur_aliases), ensure_ascii=False), now, row["id"]),
                        )

                conn.execute(
                    "INSERT INTO item_completeness(item_id, tier0_status, tier1_json, tier2_json, next_retry_at, updated_at) "
                    "VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(item_id) DO UPDATE SET tier0_status=excluded.tier0_status, "
                    "tier1_json=excluded.tier1_json, tier2_json=excluded.tier2_json, updated_at=excluded.updated_at",
                    (
                        item_id,
                        tier0_status,
                        json.dumps(tier1, ensure_ascii=False),
                        json.dumps(tier2, ensure_ascii=False),
                        "",
                        now,
                    ),
                )
                # If file previously sat in red triage inbox, mark it resolved!
                if file_path:
                    conn.execute(
                        "UPDATE scrape_triage_inbox SET status='resolved', resolved_canonical_key=?, updated_at=? "
                        "WHERE file_path=? AND status NOT IN ('ignored','non_standard')",
                        (ck, now, file_path),
                    )
            # Localize ALL single-best-source stills to crisp local WebP asynchronously (keeps Tier 0 < 3s!)
            if self.assets_dir and self._transport is None and merged.extrafanart and item_id > 0:
                import threading

                stills_snapshot = list(merged.extrafanart)

                def _bg_localize_stills(c_key: str, iid: int, urls: list[str]) -> None:
                    try:
                        loc = self._localize_stills_webp(c_key, urls)
                        if loc and loc != urls:
                            with self.db.catalog_db() as c2:
                                c2.execute(
                                    "UPDATE catalog_items SET extrafanart_json = ?, updated_at = ? WHERE id = ?",
                                    (json.dumps(loc, ensure_ascii=False), utc_now_iso(), iid),
                                )
                    except Exception:
                        pass

                threading.Thread(
                    target=_bg_localize_stills,
                    args=(ck, item_id, stills_snapshot),
                    name=f"avera-still-webp-{ck}",
                    daemon=True,
                ).start()

        elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
        return {
            "ok": True,
            "triage_state": triage_state,
            "item_id": item_id,
            "canonical_key": ck,
            "elapsed_ms": elapsed_ms,
            "sources_hit": sorted(records.keys()),
            "source_errors": errors,
            "telemetry": telemetry,
            "poster_crop": poster_crop,
            "fallback_substituted": merged.fallback_substituted,
            "completeness": {"tier0": tier0_status, "tier1": tier1, "tier2": tier2},
            "metadata": {
                "number": merged.number,
                "title": merged.title,
                "original_title": merged.original_title,
                "plot": merged.plot,
                "actors": merged.actors,
                "tags": merged.tags,
                "studio": merged.studio,
                "series": merged.series,
                "release_date": merged.release_date,
                "runtime_sec": merged.runtime_sec,
                "scores": merged.scores,
            },
        }

    def recompute_from_cache(self, canonical_key: str, *, persist: bool = False) -> dict[str, Any]:
        """Zero-network-request re-normalization from scrape_raw_cache (Dry-Run rule preview!)."""
        records: dict[str, ScrapedRawRecord] = {}
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT source_id, payload_json FROM scrape_raw_cache WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchall()
        for r in rows:
            try:
                records[r["source_id"]] = ScrapedRawRecord.from_dict(json.loads(r["payload_json"]))
            except Exception:
                continue
        if not records:
            return {"ok": False, "canonical_key": canonical_key, "detail": "原始抓取缓存为空，无法零请求重算"}
        merged = self.normalizer.merge_records(canonical_key, records)
        if persist:
            with self.db.catalog_db() as conn:
                # Preserve existing local cropped poster / downloaded fanart (e.g. v3_poster_*.webp / raw_*.jpg)
                # so zero-network cache recompute NEVER clobbers local assets with remote URLs!
                existing = conn.execute(
                    "SELECT poster_path, fanart_path FROM catalog_items WHERE canonical_key = ?",
                    (canonical_key,),
                ).fetchone()
                poster_to_save = merged.poster_url
                fanart_to_save = merged.fanart_url
                if existing:
                    ex_poster = str(existing["poster_path"] or "")
                    ex_fanart = str(existing["fanart_path"] or "")
                    if ex_poster and not ex_poster.startswith(("http://", "https://")) and Path(ex_poster).is_file():
                        poster_to_save = ex_poster
                    if ex_fanart and not ex_fanart.startswith(("http://", "https://")) and Path(ex_fanart).is_file():
                        fanart_to_save = ex_fanart

                upsert_catalog_item(
                    conn,
                    canonical_key=canonical_key,
                    number=merged.number,
                    title=merged.title,
                    original_title=merged.original_title,
                    plot=merged.plot,
                    actors=merged.actors,
                    tags=merged.tags,
                    studio=merged.studio,
                    series=merged.series,
                    publisher=merged.publisher,
                    director=merged.director,
                    release_date=merged.release_date,
                    runtime_sec=merged.runtime_sec,
                    poster_path=poster_to_save,
                    fanart_path=fanart_to_save,
                    extrafanart=merged.extrafanart,
                    scores=merged.scores,
                    trailer_urls=merged.trailer_urls,
                )
        return {
            "ok": True,
            "zero_network": True,
            "persisted": persist,
            "canonical_key": canonical_key,
            "cached_sources": sorted(records.keys()),
            "preview": {
                "title": merged.title,
                "actors": merged.actors,
                "tags": merged.tags,
                "studio": merged.studio,
                "release_date": merged.release_date,
                "scores": merged.scores,
            },
        }

    def _record_triage(
        self,
        *,
        file_path: str,
        library_key: str,
        extracted_number: str,
        status: str,
        reason_code: str,
        reason_human: str,
        impact_scope: str,
        suggested_fixes: list[dict[str, str]],
        diagnostics: dict[str, Any],
        force_reopen: bool = False,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        # Sanitize diagnostics to guarantee zero secret/token/cookie leakage
        safe_diag = sanitize_diagnostics(diagnostics)
        with self.db.catalog_db() as conn:
            if not force_reopen:
                # Serialize the check with concurrent ignores and sibling inserts.
                conn.execute("BEGIN IMMEDIATE")
                prior = find_triage_tombstone(conn, file_path, extracted_number)
                if prior:
                    return {
                        "ok": False, "triage_id": int(prior["id"]), "triage_state": prior["status"],
                        "reason_code": prior["reason_code"], "reason_human": prior["reason_human"],
                        "impact_scope": prior["impact_scope"],
                        "suggested_fixes": json.loads(prior["suggested_fixes_json"] or "[]"),
                        "diagnostics": sanitize_diagnostics(json.loads(prior["diagnostics_json"] or "{}")),
                    }
            conn.execute(
                "INSERT INTO scrape_triage_inbox("
                "file_path, library_key, extracted_number, status, reason_code, reason_human, "
                "impact_scope, suggested_fixes_json, diagnostics_json, created_at, updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(file_path) DO UPDATE SET extracted_number=excluded.extracted_number, "
                "status=excluded.status, reason_code=excluded.reason_code, reason_human=excluded.reason_human, "
                "impact_scope=excluded.impact_scope, suggested_fixes_json=excluded.suggested_fixes_json, "
                "diagnostics_json=excluded.diagnostics_json, updated_at=excluded.updated_at",
                (
                    file_path,
                    library_key,
                    extracted_number,
                    status,
                    reason_code,
                    reason_human,
                    impact_scope,
                    json.dumps(suggested_fixes, ensure_ascii=False),
                    json.dumps(safe_diag, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT id FROM scrape_triage_inbox WHERE file_path = ?", (file_path,)).fetchone()
        return {
            "ok": False,
            "triage_id": int(row["id"]) if row else 0,
            "triage_state": status,
            "reason_code": reason_code,
            "reason_human": reason_human,
            "impact_scope": impact_scope,
            "suggested_fixes": suggested_fixes,
            "diagnostics": safe_diag,
        }


def sanitize_diagnostics(obj: Any) -> Any:
    """Recursively strip tokens, API keys, cookies, and passwords from MCP diagnostic bundles."""
    secret_keys = ("token", "api_key", "apikey", "password", "passwd", "secret", "cookie", "authorization")
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(sk in str(k).lower() for sk in secret_keys):
                out[k] = "<REDACTED>"
            else:
                out[k] = sanitize_diagnostics(v)
        return out
    if isinstance(obj, list):
        return [sanitize_diagnostics(x) for x in obj]
    if isinstance(obj, str):
        import re
        s = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9_\-.=]{12,}", r"\1<REDACTED>", obj)
        s = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "<REDACTED>", s)
        s = re.sub(r"(?i)\b(token|api_key|apikey|password|passwd|secret|cookie)\s*[:=]\s*[^\s,;\"']+", r"\1=<REDACTED>", s)
        s = re.sub(r"://([^:@/\s]+):([^@/\s]+)@", r"://\1:<REDACTED>@", s)
        return s
    return obj
