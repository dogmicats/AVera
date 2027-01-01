"""Application runtime context wiring all AVera services together cleanly."""

from __future__ import annotations

import datetime as dt
import json
import threading
from functools import partial
from pathlib import Path
from typing import Any

from server.ai.llm_core import LLMCore
from server.ai.palette import PaletteService
from server.ai.search_and_curate import SearchAndCurateService
from server.ai.shorts import ShortsWaveEngine
from server.ai.subtitles import SubtitlePlotService
from server.ai.vision import VisionIntelligenceService
from server.auth import AuthService
from server.caretaker.service import CaretakerService
from server.config import (
    REPO_ROOT,
    AveraSettings,
    PathMapper,
    PathMappingRule,
    ProxyChannelsConfig,
    ProxyRouter,
)
from server.db.backup import BackupManager
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.import_jvedio import JvedioImporter
from server.db.migrate_v3 import LegacyMigrationEngine
from server.domains.creator_enrichment import (
    AutoCreatorBootstrapService,
    CreatorPackManager,
    MetadataProvidersConfigService,
)
from server.domains.creator_visuals import CreatorVisualsService
from server.domains.creators import CreatorHubService, ingest_creator_trends
from server.domains.discovery import DiscoveryDomainService
from server.domains.media_experience import MediaExperienceDomainService
from server.domains.preferences_qr import PreferencesAndQRService
from server.domains.query_builder import UnifiedQueryBuilder
from server.domains.search_stats_tier import SearchStatsTierService
from server.domains.smart_groups import SmartGroupService
from server.domains.task_logs import TaskLogService
from server.downloads.service import DownloadCenter
from server.ingest.local_copies import LocalCopyService
from server.ingest.pipeline import AutoIngestPipeline
from server.ingest.pool import SubscriptionPoolService
from server.ingest.drama_tracker import DramaTracker
from server.ingest.short_dramas import FeedRepair
from server.ingest.sniffer import ResourceSnifferService
from server.mcp.events import ClientEventHub
from server.mcp.server import AveraMCPServer
from server.media.housekeeping import HousekeepingService
from server.media.managed_paths import ManagedArtwork
from server.media.signing import MediaSigner
from server.media.media_optimizer import MediaSlimmerService
from server.media.streaming import CloudBlockCache
from server.media.thumbs import THUMB_ASSET_VERSION, ThumbnailPipeline
from server.media.vhash import PerceptualDedupService
from server.network.discovery import LanDiscoveryService
from server.plugins.manager import PluginManager
from server.plugins.site_rules import SiteRules
from server.providers.emby_jellyfin import EmbyJellyfinProvider
from server.providers.legacy_amane import LegacyAmaneProvider
from server.providers.local_dir import LocalDirProvider
from server.scraper.engine import ScraperEngine
from server.scraper.housekeeping import LibraryHousekeepingService
from server.scraper.mirrors import MirrorPoolManager
from server.scraper.organizer import FileOrganizerService
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.trailers import TrailerProxyService
from server.scraper.translator import MetadataTranslator
from server.scraper.triage import TriageInboxService


class _BackgroundScraper:
    """Keep source telemetry that the background jobs otherwise discard after each lookup."""

    def __init__(self, triage: TriageInboxService, category: str) -> None:
        self.triage = triage
        self.category = category

    def scrape_number(self, raw_number: str, **options: Any) -> dict[str, Any]:
        return self.triage.run_scrape_task(self.category, f"{self.category}_scrape", raw_number, **options)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.triage.engine, name)


class AppContext:
    def __init__(self, settings: AveraSettings) -> None:
        self.settings = settings
        self.settings.ensure_dirs()

        self.db = DatabaseManager(settings.db_dir, settings.backups_dir)
        self.schema_versions = self.db.init_and_migrate()
        from server.media.cloud_permissions import install
        install(self.db)
        # Only an explicit boolean preference overrides the configured default.
        with self.db.user_db() as conn:
            saved_trailers = conn.execute("SELECT value_json FROM app_settings WHERE key='trailers_enabled'").fetchone()
        if saved_trailers:
            try:
                enabled = json.loads(saved_trailers[0])
                if isinstance(enabled, bool):
                    settings.trailers_enabled = enabled
            except (ValueError, TypeError):
                pass

        self.auth = AuthService(self.db, cookie_secure=settings.cookie_secure)
        if settings.admin_password_init:
            self.auth.ensure_initial_admin(settings.admin_password_init)

        self.signer = MediaSigner(settings.signing_secret)
        self.path_mapper = PathMapper()
        self.managed_artwork = ManagedArtwork(self.db, settings.assets_dir)
        self.proxy_router = ProxyRouter(ProxyChannelsConfig())
        self.reload_path_mappings()
        self.reload_proxy_config()
        self.site_rules = SiteRules(self.db, self.proxy_router)
        self.proxy_router.site_rules = self.db.site_rules = self.site_rules

        self.thumbs = ThumbnailPipeline(settings.thumbs_dir, max_cache_mb=settings.thumb_cache_max_mb)
        self.play_cache = CloudBlockCache(settings.play_cache_dir, max_cache_mb=settings.play_cache_max_mb)
        self.housekeeping = HousekeepingService(
            self.db,
            self.thumbs,
            settings.assets_dir / "logs",
            play_cache=self.play_cache,
        )
        self.backup = BackupManager(self.db, settings.backups_dir, retention=settings.backup_retention)
        self.migration = LegacyMigrationEngine(self.db, settings.assets_dir, self.path_mapper)
        self.media_slimmer = MediaSlimmerService(
            self.db, settings.assets_dir, legacy_amane_dir=settings.legacy_amane_dir
        )

        self.local_provider = LocalDirProvider(self.db, sandbox_limit=settings.sandbox_limit)
        self.emby_provider = EmbyJellyfinProvider(self.db, self.proxy_router, self.path_mapper)
        self.legacy_provider = LegacyAmaneProvider(self.db, self.path_mapper, assets_dir=settings.assets_dir)

        # M2 Anti-Fragile Scraper, Triage Inbox, LLM Backfill Translator, Trailers, Quality Manager
        self.rule_packs = RulePackManager(self.db)
        self.llm = LLMCore(self.db, self.proxy_router)
        self.translator = MetadataTranslator(self.db, self.llm, proxy_router=self.proxy_router)
        self.scraper = ScraperEngine(
            self.db,
            self.rule_packs,
            self.proxy_router,
            assets_dir=settings.assets_dir,
            translator=self.translator,
        )
        self.task_logs = TaskLogService(self.db)
        self.triage = TriageInboxService(self.db, self.scraper, task_logs=self.task_logs)
        self.trailers = TrailerProxyService(self.db, self.proxy_router, enabled=settings.trailers_enabled)
        self.quality = QualityVersionManager(self.db, settings.assets_dir)

        # M3 Full-Scenario AI Experience, Library Caretaker, Subscription Pool, 6-Slot Plugins & Native MCP
        self.palettes = PaletteService(
            self.db,
            assets_dir=settings.assets_dir,
            local_resolver=self.resolve_local_media_path,
        )
        self.subtitles = SubtitlePlotService(self.db, self.llm, settings.subtitles_dir, proxy_router=self.proxy_router)
        self.shorts = ShortsWaveEngine(self.db, self.subtitles, self.palettes)
        self.vision = VisionIntelligenceService(
            self.db,
            self.palettes,
            proxy_router=self.proxy_router,
            assets_dir=settings.assets_dir,
            legacy_model_roots=tuple(Path(p) for p in (settings.legacy_amane_dir, settings.legacy_user_dir) if p),
            default_ml_base_url=settings.ml_base_url,
            default_ml_model=settings.ml_model,
            default_ml_api_key=settings.ml_api_key,
        )
        self.search_curate = SearchAndCurateService(self.db, self.palettes, self.vision, self.rule_packs)
        self.pool = SubscriptionPoolService(self.db)
        self.organizer = FileOrganizerService(self.db, settings.assets_dir)
        self.caretaker = CaretakerService(
            self.db,
            self.rule_packs,
            self.quality,
            self.translator,
            self.palettes,
            self.subtitles,
            self.vision,
            organizer=self.organizer,
            search_curate=self.search_curate,
            pool=self.pool,
        )
        self.sniffer = ResourceSnifferService(self.db, proxy_router=self.proxy_router)
        self.pool.sniffer = self.sniffer
        from server.domains.writing_activity import WritingActivity
        self.writing_activity = WritingActivity(self.db)
        self.subtitles.story_jobs.receipts = self.writing_activity
        self.drama_tracker = DramaTracker(self.db, self.proxy_router, assets_dir=settings.assets_dir, discovery_enabled=settings.discovery_enabled)
        self.feed_repair = FeedRepair()
        self.creator_visuals = CreatorVisualsService(self.db, settings.assets_dir, proxy_router=self.proxy_router, discovery_enabled=settings.discovery_enabled)
        self.plugins = PluginManager(
            self.db,
            settings.plugins_dir,
            examples_dir=REPO_ROOT / "plugins-examples",
            extra_examples_dir=REPO_ROOT / "plugins" / "examples",
            pool=self.pool,
            caretaker=self.caretaker,
            proxy_router=self.proxy_router,
            sniffer=self.sniffer,
            scraper=self.scraper,
            subtitles=self.subtitles,
            search_curate=self.search_curate,
        )
        self.plugins.creator_trends_ingestor = partial(
            ingest_creator_trends, self.db, llm=self.llm, visuals=self.creator_visuals,
        )
        self.caretaker.plugin_manager = self.plugins
        self.caretaker.creator_visuals = self.creator_visuals
        self.quality.plugin_manager = self.plugins
        self.pool.event_emitter = self.plugins.emit_event
        from server.domains.work_review import WorkReview
        self.pool.reviews = WorkReview(self)
        self.caretaker.event_emitter = self.plugins.emit_event
        self.plugins.reload_all()
        self.local_copies = LocalCopyService(self)
        self.plugins.local_copy_service = self.local_copies
        self.ingest_pipeline = AutoIngestPipeline(
            self.db,
            assets_dir=settings.assets_dir,
            local_provider=self.local_provider,
            scraper=_BackgroundScraper(self.triage, "ingest"),
            subtitles=self.subtitles,
            palettes=self.palettes,
            vision=self.vision,
            translator=self.translator,
            pool=self.pool,
            quality=self.quality,
            organizer=self.organizer,
            plugins=self.plugins,
        )
        from server.media.preview_frames import Previews
        self.previews = Previews(self)
        self.plugins.preview_changed = self.previews.refresh_registry
        self.previews.refresh_registry()
        self.vision.browse_priority = self.ingest_pipeline.browse_priority
        self.organizer.playback_active = self.ingest_pipeline.playback_active
        self.vision.yield_to_playback = self.ingest_pipeline.yield_to_playback
        self.caretaker.ingest_pipeline = self.ingest_pipeline
        self.mcp = AveraMCPServer(self)

        # M3.5 Unified Domain Services (canonical_key-centered, shared by /api/v1/* and /api/user/*)
        self.smart_groups = SmartGroupService(self.db)
        self.vision.hidden_gallery_items = lambda uid: self.smart_groups.get_hidden_item_ids(
            scope="catalog", user_id=uid)
        self.downloads = DownloadCenter(self.db, self.plugins, self.smart_groups,
                                        ingest_pipeline=self.ingest_pipeline,
                                        dispatch=settings.download_dispatch_enabled,
                                        upgrade_dispatch=settings.upgrade_dispatch_enabled)
        self.creators = CreatorHubService(self.db)
        self.perceptual_dedup = PerceptualDedupService(self.db, settings.assets_dir, quality_mgr=self.quality)
        self.ingest_pipeline.perceptual_dedup = self.perceptual_dedup
        self.query_builder = UnifiedQueryBuilder(self.db, smart_groups=self.smart_groups)
        self.discovery = DiscoveryDomainService(
            self.db,
            settings.assets_dir,
            self.query_builder,
            self.search_curate,
            self.vision,
            discovery_enabled=settings.discovery_enabled,
        )
        self.vision.assets_dir = settings.assets_dir
        self.vision.local_resolver = self.resolve_local_media_path
        from server.media.image_proxy import is_allowed_local_image
        self.vision.local_image_allowed = lambda path: is_allowed_local_image(path, self)
        self.vision.actor_photos = self.discovery.local_actor_photos
        self.discovery.warmup.is_playing = self.ingest_pipeline.playback_active
        self.creator_visuals.warmup = self.discovery.warmup
        self.media_exp = MediaExperienceDomainService(
            self.db,
            settings.assets_dir,
            self.vision,
            self.play_cache,
            local_resolver=self.resolve_local_media_path,
        )
        from server.domains.local_samples import LocalSamples
        self.local_samples = LocalSamples(self.media_exp)
        self.search_stats_tier = SearchStatsTierService(
            self.db,
            settings.assets_dir,
            settings.backups_dir,
            play_cache=self.play_cache,
        )
        self.search_stats_tier.query_builder = self.query_builder
        self.search_curate.query_builder = self.query_builder
        self.prefs_qr = PreferencesAndQRService(self.db, self.auth)
        self.lan_discovery = LanDiscoveryService(self.db, self.settings, self.auth)
        self.metadata_providers_cfg = MetadataProvidersConfigService(self.db)
        self.creator_packs = CreatorPackManager(
            self.db,
            self.creators,
            proxy_router=self.proxy_router,
        )
        self.creator_enrichment = AutoCreatorBootstrapService(
            self.db,
            self.creators,
            self.metadata_providers_cfg,
            settings.assets_dir,
            proxy_router=self.proxy_router,
            llm_core=self.llm,
        )
        self.creator_enrichment.rule_packs = self.rule_packs
        self.scraper.creator_enrichment = self.creator_enrichment
        from server.domains.jav_actor_enrichment import JavActorEnrichmentService

        self.jav_actor_enrichment = JavActorEnrichmentService(
            self.db,
            scraper=self.scraper,
            creator_enrichment=self.creator_enrichment,
            creator_packs=self.creator_packs,
            assets_dir=settings.assets_dir,
            proxy_router=self.proxy_router,
        )
        from server.domains.cn_influencer_engine import CnInfluencerEngine

        self.cn_influencer = CnInfluencerEngine(
            self.db,
            self.creators,
            creator_enrichment=self.creator_enrichment,
            llm_core=self.llm,
            assets_dir=settings.assets_dir,
        )
        self.events = ClientEventHub(self.db)
        self.lib_housekeeping = LibraryHousekeepingService(self.db)
        self.jvedio = JvedioImporter(self.db)
        self.mirrors = MirrorPoolManager(self.db, proxy_router=self.proxy_router)
        self.scraper.mirrors = self.mirrors

        # Wire unified zero-header bucket-signed public_image_url across all services (P0-3)
        for svc in (
            self.vision,
            self.subtitles,
            self.search_curate,
            self.shorts,
            self.query_builder,
            self.smart_groups,
            self.creators,
            self.perceptual_dedup,
            self.discovery,
            self.media_exp,
            self.search_stats_tier,
        ):
            setattr(svc, "image_url_fn", self.public_image_url)
        # Wire smart_groups privacy & anti-pollution hooks across search/stats/recs/shorts/ingest
        for svc in (self.search_stats_tier, self.search_curate, self.shorts, self.ingest_pipeline):
            setattr(svc, "smart_groups", self.smart_groups)
        # Wire scraper + signer + creator_enrichment into caretaker, search_curate & ingest_pipeline
        setattr(self.caretaker, "scraper", _BackgroundScraper(self.triage, "caretaker"))
        setattr(self.caretaker, "creator_enrichment", self.creator_enrichment)
        setattr(self.caretaker, "jav_actor_enrichment", self.jav_actor_enrichment)
        setattr(self.caretaker, "proxy_router", self.proxy_router)
        setattr(self.caretaker, "assets_dir", settings.assets_dir)
        setattr(self.caretaker, "path_mapper", self.path_mapper)
        setattr(self.caretaker, "media_exp", self.media_exp)
        setattr(self.search_curate, "scraper", self.scraper)
        setattr(self.search_curate, "proxy_router", self.proxy_router)
        setattr(self.search_curate, "mirrors", self.mirrors)
        self._home_snapshot_lock = threading.Lock()
        self._home_snapshot_cache: dict[tuple, tuple] = {}
        setattr(self.search_curate, "creator_enrichment", self.creator_enrichment)
        self.search_curate.creator_hub = self.creators
        self.search_curate.creator_sniffer = self.sniffer
        self.search_curate.plugin_manager = self.plugins
        setattr(self.ingest_pipeline, "creator_enrichment", self.creator_enrichment)
        setattr(self.ingest_pipeline, "media_exp", self.media_exp)
        from server.media.cloud_cover_drip import CloudCoverDripWorker

        self.cloud_cover_drip = CloudCoverDripWorker(
            self.db, self.media_exp, playback_active=self.ingest_pipeline.playback_active,
        )
        from server.media.cloud_reads import tick
        self.cloud_cover_drip.advanced_tick = lambda: tick(self)
        from server.scraper.cloud_wash import tick as wash_tick
        self.ingest_pipeline.cloud_wash_tick = lambda: wash_tick(self)
        setattr(self.shorts, "sign_media_fn", self.sign_media_urls)

    def reload_path_mappings(self) -> None:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT name, source_prefix, target_prefix, desktop_smb_prefix, priority "
                "FROM path_mappings ORDER BY priority ASC, id ASC"
            ).fetchall()
        rules = [
            PathMappingRule(
                name=r["name"],
                source_prefix=r["source_prefix"],
                target_prefix=r["target_prefix"],
                desktop_smb_prefix=r["desktop_smb_prefix"],
                priority=int(r["priority"]),
            )
            for r in rows
        ]
        self.path_mapper.set_rules(rules)

    def reload_proxy_config(self) -> None:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'proxy_channels'").fetchone()
        if not row:
            return
        try:
            data = json.loads(row["value_json"])
            self.proxy_router.cfg = ProxyChannelsConfig(
                local_bypass_hosts=data.get("local_bypass_hosts")
                or ["localhost", "127.0.0.1", "::1", ".local", ".lan"],
                scraper_proxy=str(data.get("scraper_proxy") or ""),
                site_proxies=dict(data.get("site_proxies") or {}),
                ai_proxy=str(data.get("ai_proxy") or ""),
            )
        except Exception:
            pass

    def save_proxy_config(self, cfg: ProxyChannelsConfig) -> None:
        self.proxy_router.cfg = cfg
        payload = {
            "local_bypass_hosts": cfg.local_bypass_hosts,
            "scraper_proxy": cfg.scraper_proxy,
            "site_proxies": cfg.site_proxies,
            "ai_proxy": cfg.ai_proxy,
        }
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('proxy_channels', ?, 1, ?)",
                (json.dumps(payload, ensure_ascii=False), utc_now_iso()),
            )

    def resolve_local_media_path(self, raw_path: str) -> Path:
        mapped = self.path_mapper.to_local(raw_path)
        if mapped == raw_path and raw_path and raw_path.endswith((".webp", ".jpg")):
            moved = self.managed_artwork.moved_copy(raw_path)
            if moved is not None:
                return moved
        return Path(mapped)

    def sign_media_urls(self, item_id: int, source_id: int | None = None) -> dict[str, Any]:
        v = THUMB_ASSET_VERSION
        out: dict[str, Any] = {
            "thumb_sm": self.signer.signed_image_url(f"/api/v1/media/thumb/{item_id}?tier=thumb_sm&v={v}"),
            "thumb_md": self.signer.signed_image_url(f"/api/v1/media/thumb/{item_id}?tier=thumb_md&v={v}"),
            "thumb_orig": self.signer.signed_image_url(f"/api/v1/media/thumb/{item_id}?tier=fanart&v={v}"),
        }
        if source_id is not None:
            out["play_direct"] = self.signer.signed_stream_url(f"/api/v1/media/play/{source_id}?mode=direct")
            out["play_remux"] = self.signer.signed_stream_url(f"/api/v1/media/play/{source_id}?mode=remux")
        return out

    def public_image_url(self, raw_ref: str | None) -> str:
        """Convert ANY local path, remote URL, or internal media path into a bucket-signed zero-header URL (P0-3)."""
        raw = (raw_ref or "").strip()
        if not raw:
            return ""
        if raw.startswith("/api/v1/pool/art/"):
            return raw  # Authentication is checked on each picture, never by shareable media signature.
        if "sig=" in raw and "exp=" in raw and raw.startswith("/"):
            return raw
        if raw.startswith(("/api/v1/", "/api/user/", "/img")):
            return self.signer.signed_image_url(raw)
        from server.media.image_proxy import b64url_encode

        if raw.startswith(("http://", "https://")):
            return self.signer.signed_image_url(f"/api/v1/media/proxy?b={b64url_encode(raw)}")
        # Local managed image path: never leak raw disk path in JSON/URL; encode & sign
        ver = THUMB_ASSET_VERSION
        eff_raw = raw
        try:
            p = self.resolve_local_media_path(raw)
            if p != Path(raw) and p.is_relative_to(self.settings.assets_dir):
                eff_raw = p.as_posix()
            if not p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                wp = p.with_suffix(".webp")
                if wp.is_file():
                    p = wp
                    eff_raw = str(wp).replace("\\", "/")
            if p.is_file():
                ver = int(p.stat().st_mtime) or THUMB_ASSET_VERSION
        except OSError:
            pass
        return self.signer.signed_image_url(f"/api/v1/media/asset?p={b64url_encode(eff_raw)}&v={ver}")

    def sign_trailer_urls(self, canonical_key: str, raw_urls: list[str]) -> list[str]:
        """Return bucket-signed trailer proxy URLs when trailers are enabled (P1-10)."""
        if not self.settings.trailers_enabled or not raw_urls:
            return []
        return [
            self.signer.signed_stream_url(f"/api/v1/media/trailer/{canonical_key}?i={idx}")
            for idx in range(len(raw_urls))
        ]

    def run_periodic_maintenance(
        self,
        *,
        now: dt.datetime | None = None,
        min_interval_hours: float = 24.0,
    ) -> dict[str, Any]:
        """Run daily scheduled SQLite hot backup + housekeeping cleanup automatically."""
        ref = now or dt.datetime.now(dt.timezone.utc)
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'periodic_maintenance'"
            ).fetchone()
        if row:
            try:
                prev = json.loads(row["value_json"] or "{}")
                last_s = str(prev.get("last_run_at") or "")
                if last_s:
                    last_dt = dt.datetime.fromisoformat(last_s.replace("Z", "+00:00"))
                    if (ref - last_dt).total_seconds() < min_interval_hours * 3600.0:
                        return {"ok": True, "skipped": True, "last_run_at": last_s}
            except Exception:
                pass

        backup_res = self.backup.create_hot_backup(kind="scheduled")
        house_res = self.housekeeping.run_all()
        self.local_copies.maintain()
        stamp = ref.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        summary = {
            "last_run_at": stamp,
            "backup_file": backup_res.get("filename", ""),
            "housekeeping": house_res,
        }
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('periodic_maintenance', ?, 0, ?)",
                (json.dumps(summary, ensure_ascii=False), stamp),
            )
        return {"ok": True, "skipped": False, **summary}
