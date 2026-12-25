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
from server.media.metadata_common import anime_location
from server.providers.base import canonical_source_path, upsert_catalog_item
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


def is_anime_source(conn: sqlite3.Connection, file_path: str, library_key: str) -> bool:
    from server.media.classifier import infer_dir_default_content_type, normalize_content_type

    folder, _, name = str(file_path).replace("\\", "/").rpartition("/")
    if anime_location(folder, name):
        return True
    if not library_key:
        return False
    lib = conn.execute("SELECT name,root_path,config_json FROM libraries WHERE library_key=?",
                       (library_key,)).fetchone()
    if not lib:
        return False
    kind = normalize_content_type(json.loads(lib["config_json"] or "{}").get("default_content_type"))
    return (kind or infer_dir_default_content_type(lib["name"], lib["root_path"])) == "anime"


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
        from server.scraper.source_policy import SourcePolicy
        self.policy = SourcePolicy()
        self.breaker = SourceCircuitBreaker(db)
        self.affix = AffixLearner(db)
        self.normalizer = CanonicalNormalizer(rules)
        self.mirrors: Any = None
        self.creator_enrichment: Any = None
        if adapters is not None:
            self._adapters = {a.source_id: a for a in adapters}
        else:
            built = build_default_adapters(rules, proxy_router, transport=transport)
            self._adapters = {a.source_id: a for a in built}

    def register_adapter(self, adapter: BaseScraperAdapter) -> None:
        self._adapters[adapter.source_id] = adapter

    def unregister_adapter(self, source_id: str) -> None:
        self._adapters.pop(source_id, None)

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
            rec = ScrapedRawRecord.from_dict(json.loads(row["payload_json"]))
            if rec.source_id == source_id and rec.canonical_key == canonical_key and rec.number in ("", canonical_key):
                return rec
            return None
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
        learn_prefix: bool = True,
    ) -> tuple[dict[str, ScrapedRawRecord], dict[str, str]]:
        records, errors, _telemetry = self.fetch_sources_with_telemetry(
            canonical_key, tiers=tiers, use_cache=use_cache, cache_results=cache_results,
            only_sources=only_sources, learn_prefix=learn_prefix,
        )
        return records, errors

    def _load_learned_giga_prefixes(self) -> set[str]:
        """Load dynamically learned GIGA prefixes from user.db:app_settings (zero hardcoded maintenance)."""
        cached = getattr(self, "_learned_giga_prefixes_cache", None)
        if cached is not None:
            return cached
        learned: set[str] = set()
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT value_json FROM app_settings WHERE key='learned_giga_prefixes_v1'"
                ).fetchone()
            if row and row[0]:
                arr = json.loads(row[0])
                if isinstance(arr, list):
                    learned = {str(p).strip().upper() for p in arr if re.fullmatch(r"[A-Za-z]{2,6}", str(p).strip())}
        except Exception:
            learned = set()
        self._learned_giga_prefixes_cache = learned
        return learned

    def _learn_giga_prefix(self, canonical_key: str) -> str:
        """Persist a newly discovered GIGA prefix so future works in that series hit GIGA Official on Pass 1."""
        m = re.match(r"^([A-Za-z]{2,6})-\d+", (canonical_key or "").strip())
        if not m:
            return ""
        pfx = m.group(1).upper()
        learned = set(self._load_learned_giga_prefixes())
        if pfx in learned:
            return pfx
        learned.add(pfx)
        self._learned_giga_prefixes_cache = learned
        try:
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO app_settings(key, value_json, is_secret, updated_at) VALUES(?,?,0,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    ("learned_giga_prefixes_v1", json.dumps(sorted(learned), ensure_ascii=False), utc_now_iso()),
                )
        except Exception:
            pass
        return pfx

    def _is_giga_studio(self, studio: str) -> bool:
        s = (studio or "").strip()
        return bool(s and re.search(r"(?<![a-z])giga(?![a-z])|ギガ", s, re.I))

    def _detect_hint_sources(self, library_key: str = "", file_path: str = "") -> set[str]:
        """Infer brand-routed source hints from library name/path so future studio prefixes work automatically."""
        hints: set[str] = set()
        fp = (file_path or "").replace("\\", "/")
        if fp and re.search(r"(?:^|/)giga(?:/|$)", fp, re.I):
            hints.add("giga")
        if library_key and "giga" not in hints:
            try:
                with self.db.catalog_db() as conn:
                    row = conn.execute(
                        "SELECT name, root_path FROM libraries WHERE library_key = ?",
                        (library_key,),
                    ).fetchone()
                if row:
                    hay = f"{row['name'] or ''} {row['root_path'] or ''}"
                    if re.search(r"(?<![a-z])giga(?![a-z])", hay, re.I):
                        hints.add("giga")
            except Exception:
                pass
        return hints

    def _is_niche_brand_code(self, canonical_key: str, hint_sources: set[str] | None = None) -> bool:
        """True for niche/brand-routed codes (GIGA, FC2, uncensored, amateur) that general JAV indexes often omit."""
        if hint_sources and "giga" in hint_sources:
            return True
        ck = (canonical_key or "").upper()
        if re.match(r"^(?:FC2-|\d{6}[-_]\d{2,3}|1PONDO|CARIB|10MUSUME|PACO|MURAMURA|TOKYOHOT|HEYZO)", ck):
            return True
        giga_ad = self._adapters.get("giga")
        if giga_ad is not None and giga_ad.applies_to(ck):
            return True
        mg_ad = self._adapters.get("mgstage")
        if mg_ad is not None and mg_ad.applies_to(ck):
            return True
        return False

    def fetch_sources_with_telemetry(
        self,
        canonical_key: str,
        *,
        tiers: tuple[int, ...] = (0, 1, 2),
        use_cache: bool = True,
        cache_results: bool = True,
        only_sources: list[str] | None = None,
        hint_sources: set[str] | None = None,
        learn_prefix: bool = True,
    ) -> tuple[dict[str, ScrapedRawRecord], dict[str, str], list[dict[str, Any]]]:
        """Query enabled, healthy adapters respecting circuit breaker & brand routing with live telemetry."""
        records: dict[str, ScrapedRawRecord] = {}
        errors: dict[str, str] = {}
        telemetry: list[dict[str, Any]] = []
        to_fetch: list[tuple[str, BaseScraperAdapter]] = []
        hinted = set(hint_sources or ())
        pfx_m = re.match(r"^([A-Za-z]{2,6})-\d+", (canonical_key or "").strip())
        if pfx_m and pfx_m.group(1).upper() in self._load_learned_giga_prefixes():
            hinted.add("giga")

        for src_id, adapter in list(self._adapters.items()):
            if only_sources and src_id not in only_sources:
                continue
            if adapter.tier not in tiers:
                continue
            # Installing the optional index explicitly enables offline lookup,
            # independently of the network adapter and its circuit breaker.
            local = src_id == "r18dev" and self.r18.ready
            is_hinted = src_id == "giga" and src_id in hinted
            if (not local and not adapter.is_enabled()) or (not is_hinted and not adapter.applies_to(canonical_key)):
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
                if src_id in hinted and src_id == "giga":
                    rec = adapter.fetch(canonical_key, force_apply=True)  # type: ignore[call-arg]
                else:
                    rec = adapter.fetch(canonical_key)
                if rec and (rec.canonical_key != canonical_key or rec.source_id != src_id
                            or rec.number not in ("", canonical_key)):
                    raise ValueError("来源返回的作品编号不符，已跳过")
                return src_id, adapter, rec, int(round((time.perf_counter() - t0) * 1000)), None
            except Exception as exc:
                return src_id, adapter, None, int(round((time.perf_counter() - t0) * 1000)), exc

        # Keep mock runs deterministic. Even one live automatic lookup needs a deadline.
        results: list[tuple[str, BaseScraperAdapter, Any, int, Exception | None]] = []
        if self._transport is not None or not to_fetch:
            for src_id, adapter in to_fetch:
                results.append(_run_one(src_id, adapter))
        else:
            if not only_sources and cache_results:
                results, deferred = self.policy.fetch(to_fetch, _run_one, canonical_key)
                for sid in deferred:
                    telemetry.append(dict(source_id=sid, status="deferred", from_cache=False, latency_ms=0,
                                          tier=dict(to_fetch)[sid].tier, channel="scraper_proxy"))
                    if not records and not any(r[2] for r in results):
                        errors[sid] = "本轮未能完成查询，保留现有资料"
            else:
                with ThreadPoolExecutor(max_workers=min(5, len(to_fetch))) as pool:
                    futs = [pool.submit(_run_one, sid, ad) for sid, ad in to_fetch]
                    for fut in as_completed(futs):
                        results.append(fut.result())

        silent_miss_sources: list[str] = []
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
                    if src_id != "metatube":
                        silent_miss_sources.append(src_id)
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
                if self._transport is None and self.mirrors is not None and failure.get("state") == "tripped":
                    self.mirrors.trigger_auto_failover_async(src_id, rules=self.rules, breaker=self.breaker)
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
                failure = self.breaker.record_failure(src_id, str(exc), immediate_trip=False)
                if self._transport is None and self.mirrors is not None and failure.get("state") == "tripped":
                    self.mirrors.trigger_auto_failover_async(src_id, rules=self.rules, breaker=self.breaker)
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

        # Studio-triggered 2nd-pass for newly rolled-over GIGA prefixes outside GIGA folders:
        # if Pass 1 hit a general source whose studio is GIGA/ギガ and GIGA Official didn't run yet,
        # query GIGA Official once and learn the new prefix on hit (zero hardcoded list maintenance).
        giga_ad = self._adapters.get("giga")
        if (
            records
            and "giga" not in records
            and "giga" not in errors
            and giga_ad is not None
            and (not only_sources or "giga" in only_sources)
            and giga_ad.tier in tiers
            and giga_ad.is_enabled()
            and self.breaker.is_available("giga")
            and any(self._is_giga_studio(r.studio) for r in records.values())
        ):
            hinted.add("giga")
            t_g0 = time.perf_counter()
            try:
                g_rec = giga_ad.fetch(canonical_key, force_apply=True)  # type: ignore[call-arg]
                g_ms = int(round((time.perf_counter() - t_g0) * 1000))
                if g_rec is not None:
                    self.breaker.record_success("giga")
                    if cache_results:
                        self._save_cached_raw(g_rec)
                    records["giga"] = g_rec
                    if learn_prefix:
                        self._learn_giga_prefix(canonical_key)
                    telemetry.append({
                        "source_id": "giga",
                        "tier": giga_ad.tier,
                        "channel": str(giga_ad.source_config().get("channel") or "scraper_proxy"),
                        "status": "hit",
                        "from_cache": False,
                        "latency_ms": g_ms,
                    })
                else:
                    errors["giga"] = "未命中该番号"
            except Exception as exc:
                errors["giga"] = str(exc)

        # Peer-confirmed silent-miss detection: if other sources found this work, a source that
        # repeatedly returns empty HTTP 200 likely changed its domain or HTML layout.
        # IMPORTANT: Do NOT penalize general JAV sources for missing niche/brand-routed codes
        # (GIGA / FC2 / uncensored / amateur) that only specialist or archival sites carry.
        if records and silent_miss_sources and not self._is_niche_brand_code(canonical_key, hinted):
            for src_id in silent_miss_sources:
                miss_info = self.breaker.record_silent_miss(src_id)
                if miss_info.get("suspect_changed"):
                    errors[src_id] = str(miss_info.get("last_error") or "可能换了网址或页面改版")
                    for entry in telemetry:
                        if entry.get("source_id") == src_id and entry.get("status") == "miss":
                            entry["status"] = "suspect_changed"
                            entry["error"] = errors[src_id]
                            break

        return records, errors, telemetry

    def _collect_cover_candidates(
        self,
        merged: Any,
        records: dict[str, ScrapedRawRecord],
    ) -> list[str]:
        """Build an ordered, deduplicated cross-source cover relay list so 403/timeout on one host silently falls back."""
        prio = self.rules.active.get("field_priority") or {}
        placeholders = self.rules.active.get("placeholder_image_patterns") or []
        from server.scraper.cropper import select_best_image_url

        ordered: list[str] = []
        # Relay all HD landscape fanart URLs across hit sources BEFORE falling back to poster URLs,
        # so a 403 on the primary image host still yields a full-res landscape fanart + face-cropped poster.
        if getattr(merged, "fanart_url", "").startswith(("http://", "https://")):
            ordered.append(merged.fanart_url)
        fanart_chain = list(dict.fromkeys([*(prio.get("fanart_url") or []), *records.keys()]))
        for sid in fanart_chain:
            rec = records.get(sid)
            u = getattr(rec, "fanart_url", "") if rec else ""
            if u and u.startswith(("http://", "https://")) and u not in ordered:
                if select_best_image_url([u], placeholders):
                    ordered.append(u)
        if getattr(merged, "poster_url", "").startswith(("http://", "https://")) and merged.poster_url not in ordered:
            ordered.append(merged.poster_url)
        poster_chain = list(dict.fromkeys([*(prio.get("poster_url") or []), *records.keys()]))
        for sid in poster_chain:
            rec = records.get(sid)
            u = getattr(rec, "poster_url", "") if rec else ""
            if u and u.startswith(("http://", "https://")) and u not in ordered:
                if select_best_image_url([u], placeholders):
                    ordered.append(u)
        return ordered

    def _download_and_crop_cover(
        self,
        canonical_key: str,
        fanart_url: str,
        poster_url: str,
        *,
        backup_urls: list[str] | None = None,
        output_dir: Path | None = None,
    ) -> dict[str, Any] | None:
        """Download high-res cover via ProxyRouter + Referer and run face-aware smart_crop_poster."""
        if not self.assets_dir or self._transport is not None:
            return None
        raw_list = list(backup_urls) if backup_urls else [fanart_url, poster_url]
        for u in (fanart_url, poster_url):
            if u and u not in raw_list:
                raw_list.append(u)
        urls = list(dict.fromkeys(
            u for u in raw_list
            if u and u.startswith(("http://", "https://"))
        ))
        if not urls:
            return None

        import hashlib
        import io
        import tempfile
        from PIL import Image
        from server.scraper.source_checks import portrait_asset
        from server.scraper.cropper import is_placeholder_image_bytes
        from server.media.media_optimizer import transcode_image_to_webp

        posters_dir = output_dir or self.assets_dir / "posters"
        posters_dir.mkdir(parents=True, exist_ok=True)
        best = None
        rank = 0
        for u in urls:
            if portrait_asset(u):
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
                "timeout": 12.0,
                "follow_redirects": True,
                "headers": {"User-Agent": BROWSER_UA, "Referer": referer},
            }
            if proxy:
                kwargs["proxy"] = proxy
            try:
                site = view.match(u, view.overrides)
                with httpx.Client(**view.client_options(site, u, kwargs)) as client:
                    with client.stream("GET", u) as resp:
                        if resp.status_code != 200 or portrait_asset(resp.url):
                            continue
                        data = bytearray()
                        for block in resp.iter_bytes(65536):
                            data.extend(block)
                            if len(data) > 16 * 1024 * 1024:
                                break
                if not 0 < len(data) <= 16 * 1024 * 1024:
                    continue
                if is_placeholder_image_bytes(bytes(data), min_width=300, min_height=440):
                    continue
                with Image.open(io.BytesIO(data)) as im:
                    width, height = im.size
                    if (min(im.size) < 300 or height < 440 or width * height > 24000000
                            or not 0.45 <= width / height <= 2.25):
                        continue
                    im.load()
                    lo, hi = im.convert("L").getextrema()
                    if lo == hi:
                        continue
                    score = min(height, int(width * 1.5))
                    if score > rank:
                        best, rank = (data, u), score
                    if rank >= 720:
                        break
            except Exception:
                continue
        if best is None:
            return None
        data, used_url = best
        digest = hashlib.sha256(data).hexdigest()[:24]
        with tempfile.TemporaryDirectory(dir=posters_dir) as stage:
            raw = Path(stage) / "cover.jpg"
            raw.write_bytes(data)
            try:
                result = smart_crop_poster(raw, Path(stage))
                ok, wide, _, _ = transcode_image_to_webp(
                    raw, Path(stage) / f"fanart_{digest}.webp", max_edge=1920, quality=88)
                if not ok or not wide.is_file() or wide == raw:
                    return None
                for key, path in (("output_path", Path(result["output_path"])), ("raw_fanart_path", wide)):
                    dest = posters_dir / path.name
                    if not dest.exists():
                        path.replace(dest)
                    result[key] = str(dest)
                result["source_url"] = used_url
                return result
            except (ValueError, OSError, KeyError):
                return None

    def _collect_still_candidate_groups(self, merged, records):
        from server.scraper.cropper import is_placeholder_url
        chain = list(dict.fromkeys([*(self.rules.active.get("field_priority", {}).get("extrafanart") or []), *records]))
        groups = []
        for sid in chain:
            record = records.get(sid)
            if not record or record.source_id != sid or record.canonical_key != merged.canonical_key or record.number not in ("", merged.canonical_key):
                continue
            urls = list(dict.fromkeys(u for u in record.extrafanart if isinstance(u, str) and u.startswith(("http://", "https://")) and not is_placeholder_url(u, self.rules.active.get("placeholder_image_patterns") or [])))
            if urls:
                groups.append((sid, urls))
        return groups

    def _localize_stills_webp(self, canonical_key: str, still_urls: list[str]) -> list[str]:
        """Download ALL deduplicated stills from the single best source as crisp local WebP (0ms offline + CLIP ready)."""
        if not self.assets_dir or self._transport is not None or not still_urls:
            return list(still_urls)
        from server.media.media_optimizer import transcode_image_to_webp
        from server.scraper.cropper import is_placeholder_image_bytes
        from server.scraper.cropper import is_placeholder_url

        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", canonical_key)
        prefix = (safe_key[:2] if len(safe_key) >= 2 else "00").lower()
        out_dir = self.assets_dir / "stills" / prefix
        out_dir.mkdir(parents=True, exist_ok=True)

        localized: list[str] = []
        for idx, u in enumerate(still_urls, 1):
            if not u or is_placeholder_url(u, self.rules.active.get("placeholder_image_patterns") or []):
                continue
            if not u.startswith(("http://", "https://")):
                localized.append(u)
                continue
            import hashlib
            asset_id = hashlib.sha256(u.encode()).hexdigest()[:16]
            dst_webp = out_dir / f"{safe_key}_{idx:02d}_{asset_id}.webp"
            if dst_webp.is_file() and not is_placeholder_image_bytes(dst_webp.read_bytes(), min_width=240, min_height=160):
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
            tmp_raw = out_dir / f".{safe_key}_{idx:02d}_{asset_id}.raw.jpg"
            try:
                site = view.match(u, view.overrides)
                raw_buf = bytearray()
                ct = ""
                status_ok = False
                with httpx.Client(**view.client_options(site, u, kwargs)) as client:
                    with client.stream("GET", u) as resp:
                        if resp.status_code == 200:
                            ct = (resp.headers.get("content-type") or "").lower()
                            status_ok = True
                            for chunk in resp.iter_bytes():
                                raw_buf.extend(chunk)
                                if len(raw_buf) > 16 * 1024 * 1024:
                                    status_ok = False
                                    break
                raw_bytes = bytes(raw_buf)
                if status_ok and raw_bytes and not is_placeholder_image_bytes(raw_bytes, min_width=240, min_height=160):
                    if "image" in ct or raw_bytes[:3] in (b"\xff\xd8\xff", b"\x89PN", b"RIF"):
                        tmp_raw.write_bytes(raw_bytes)
                        ok_w, final_p, _, _ = transcode_image_to_webp(tmp_raw, dst_webp, max_edge=1280, quality=80)
                        tmp_raw.unlink(missing_ok=True)
                        if ok_w and final_p.is_file():
                            localized.append(str(final_p).replace("\\", "/"))
                            continue
            except Exception:
                tmp_raw.unlink(missing_ok=True)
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

    def _anime_target(self, file_path: str, library_key: str):
        """Only match the exact imported file. Never bind a guessed JAV number to an animation."""
        path = canonical_source_path(file_path)
        with self.db.catalog_db() as conn:
            if not is_anime_source(conn, path, library_key):
                return None
            rows = conn.execute(
                "SELECT DISTINCT i.id,i.canonical_key,i.content_type FROM catalog_sources s "
                "JOIN catalog_items i ON i.id=s.item_id WHERE s.file_path=? AND s.library_key=? LIMIT 2",
                (path, library_key),
            ).fetchall() if path and library_key else []
        return dict(rows[0]) if len(rows) == 1 and rows[0]["content_type"] == "anime" else {}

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
        if file_path or library_key:
            anime = self._anime_target(file_path, library_key)
            if anime is not None:
                if not anime or not persist or not self.creator_enrichment or only_sources:
                    return {"ok": False, "content_type": "anime", "reason_code": "ANIME_LIBRARY",
                            "reason_human": "请先扫描动画库，再从作品详情补全动画资料。"}
                result = self.creator_enrichment.enrich_item_non_jav(anime["id"])
                provider = result.get("provider")
                return {**result, "content_type": "anime", "canonical_key": anime["canonical_key"],
                        "sources_hit": [provider] if provider else []}
        ck = normalize_number(raw_number)
        if persist and ck:
            from server.db.number_alias import catalog_pairs, sibling
            if sibling(ck):
                with self.db.catalog_db() as catalog:
                    ck = catalog_pairs(catalog, [ck]).get(ck, ck)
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

        legacy_plot = ""
        if persist and not use_cache:
            with self.db.catalog_db() as conn:
                cached = conn.execute("SELECT payload_json FROM scrape_raw_cache WHERE source_id='jav321' AND canonical_key=?", (ck,)).fetchone()
                if cached:
                    try:
                        payload = json.loads(cached[0])
                        if not payload.get("verified_synopsis"):
                            legacy_plot = payload.get("plot") or ""
                    except (ValueError, TypeError, AttributeError):
                        pass
        t_start = time.perf_counter()
        hint_sources = self._detect_hint_sources(library_key=library_key, file_path=file_path)
        records, errors, telemetry = self.fetch_sources_with_telemetry(
            ck, use_cache=use_cache, only_sources=only_sources, hint_sources=hint_sources,
        )
        if not records:
            healthy_miss_sources = [
                sid for sid, err in errors.items()
                if err == "未命中该番号" and not self.breaker.is_suspect_changed(sid)
            ]
            blocked_sources = [
                sid for sid, err in errors.items()
                if self.breaker.is_suspect_changed(sid)
                or any(k in err for k in ("403", "429", "地区限制", "Cloudflare", "熔断", "network error", "timed out", "改版", "本轮未能完成"))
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
        validate = self.assets_dir and self._transport is None
        poster_to_save = ""
        fanart_to_save = ""
        if persist:
            cover_candidates = self._collect_cover_candidates(merged, records)
            poster_crop = self._download_and_crop_cover(
                ck, merged.fanart_url, merged.poster_url, backup_urls=cover_candidates,
            )
            if validate and not poster_crop:
                tier1.update(poster_url="pending_enrich", fanart_url="pending_enrich")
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
                    title=merged.title if merged.title != merged.canonical_key else "",
                    original_title=merged.original_title,
                    plot=merged.plot,
                    actors=merged.actors,
                    male_actors=merged.male_actors,
                    tags=merged.tags,
                    studio=merged.studio,
                    series=merged.series,
                    publisher=merged.publisher,
                    director=merged.director,
                    release_date=merged.release_date,
                    runtime_sec=merged.runtime_sec,
                    poster_path=poster_to_save,
                    fanart_path=fanart_to_save,
                    extrafanart=[] if validate else merged.extrafanart,
                    scores=merged.scores,
                    trailer_urls=merged.trailer_urls,
                )
                if not use_cache and not merged.plot:
                    from server.scraper.source_checks import risky_plot
                    from server.providers.base import refresh_item_index
                    existing = conn.execute("SELECT plot,title,locked_fields_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
                    try:
                        locks = json.loads(existing[2] or "[]")
                        old_plot = existing[0] or ""
                        import hashlib
                        cached_translation = bool(legacy_plot and conn.execute(
                            "SELECT 1 FROM translation_cache WHERE src_hash=? AND target_lang='zh-CN' AND field_type='plot' AND translated_text=? LIMIT 1",
                            (hashlib.sha256(legacy_plot.strip().encode("utf-8")).hexdigest(), old_plot),
                        ).fetchone())
                        if (isinstance(locks, list) and "plot" not in locks and old_plot and
                                (risky_plot(old_plot, merged.title or existing[1] or "", ck) or cached_translation or (legacy_plot and old_plot == legacy_plot))):
                            conn.execute("UPDATE catalog_items SET plot='', updated_at=? WHERE id=?", (now, item_id))
                            refresh_item_index(conn, item_id, None, set(), now)
                    except (ValueError, TypeError):
                        pass
                from server.scraper.actor_aliases import learn
                learn(conn, item_id, merged, records, now)
                still_row = conn.execute("SELECT extrafanart_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
                previous_stills = json.loads(still_row[0] or "[]")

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
            still_groups = self._collect_still_candidate_groups(merged, records)
            if self.assets_dir and self._transport is None and still_groups and item_id > 0:
                from concurrent.futures import ThreadPoolExecutor

                pool = getattr(self, "_still_localize_pool", None)
                if pool is None:
                    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="avera-still-webp")
                    self._still_localize_pool = pool

                def _bg_localize_stills(c_key: str, iid: int, groups) -> None:
                    try:
                        loc = []
                        for _source, urls in groups:
                            loc = self._localize_stills_webp(c_key, list(urls)[:20])
                            if loc:
                                break
                        if loc:
                            with self.db.catalog_db() as c2:
                                c2.execute("BEGIN IMMEDIATE")
                                current = c2.execute("SELECT locked_fields_json,extrafanart_json FROM catalog_items "
                                                     "WHERE id=?", (iid,)).fetchone()
                                if (not current or json.loads(current[1] or "[]") != previous_stills or
                                        set(json.loads(current[0] or "[]")) & {"stills","extrafanart","extrafanart_json"}):
                                    return
                                c2.execute(
                                    "UPDATE catalog_items SET extrafanart_json = ?, updated_at = ? WHERE id = ?",
                                    (json.dumps(loc, ensure_ascii=False), utc_now_iso(), iid),
                                )
                    except (ValueError, OSError):
                        return

                pool.submit(_bg_localize_stills, ck, item_id, still_groups)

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
                rec = ScrapedRawRecord.from_dict(json.loads(r["payload_json"]))
                if (rec.source_id == r["source_id"] and rec.canonical_key == canonical_key
                        and rec.number in ("", canonical_key)):
                    records[r["source_id"]] = rec
            except Exception:
                continue
        if not records:
            return {"ok": False, "canonical_key": canonical_key, "detail": "没有与该作品匹配的有效缓存，请重新刮削"}
        merged = self.normalizer.merge_records(canonical_key, records)
        if persist:
            with self.db.catalog_db() as conn:
                # Preserve existing local cropped poster / downloaded fanart (e.g. v3_poster_*.webp / raw_*.jpg)
                # so zero-network cache recompute NEVER clobbers local assets with remote URLs!
                existing = conn.execute(
                    "SELECT poster_path, fanart_path, extrafanart_json FROM catalog_items WHERE canonical_key = ?",
                    (canonical_key,),
                ).fetchone()
                # A cached URL is not a verified replacement for current artwork.
                poster_to_save = "" if existing else merged.poster_url
                fanart_to_save = "" if existing else merged.fanart_url
                stills_to_save = merged.extrafanart
                if existing:
                    ex_poster = str(existing["poster_path"] or "")
                    ex_fanart = str(existing["fanart_path"] or "")
                    if ex_poster and not ex_poster.startswith(("http://", "https://")) and Path(ex_poster).is_file():
                        poster_to_save = ex_poster
                    if ex_fanart and not ex_fanart.startswith(("http://", "https://")) and Path(ex_fanart).is_file():
                        fanart_to_save = ex_fanart
                    try:
                        ex_stills = json.loads(existing["extrafanart_json"] or "[]")
                    except Exception:
                        ex_stills = []
                    if isinstance(ex_stills, list) and any(
                        isinstance(p, str) and p and not p.startswith(("http://", "https://")) and Path(p).is_file()
                        for p in ex_stills
                    ):
                        stills_to_save = ex_stills

                item_id = upsert_catalog_item(
                    conn,
                    canonical_key=canonical_key,
                    number=merged.number,
                    title=merged.title if merged.title != merged.canonical_key else "",
                    original_title=merged.original_title,
                    plot=merged.plot,
                    actors=merged.actors,
                    male_actors=merged.male_actors,
                    tags=merged.tags,
                    studio=merged.studio,
                    series=merged.series,
                    publisher=merged.publisher,
                    director=merged.director,
                    release_date=merged.release_date,
                    runtime_sec=merged.runtime_sec,
                    poster_path=poster_to_save,
                    fanart_path=fanart_to_save,
                    extrafanart=stills_to_save,
                    scores=merged.scores,
                    trailer_urls=merged.trailer_urls,
                )
                from server.scraper.actor_aliases import learn
                if len(rows) == len(records):
                    learn(conn, item_id, merged, records, utc_now_iso())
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
