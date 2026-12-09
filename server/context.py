"""Application runtime context wiring all AVera services together cleanly."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.ai.llm_core import LLMCore
from server.auth import AuthService
from server.config import (
    AveraSettings,
    PathMapper,
    PathMappingRule,
    ProxyChannelsConfig,
    ProxyRouter,
)
from server.db.backup import BackupManager
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.migrate_v3 import LegacyMigrationEngine
from server.media.housekeeping import HousekeepingService
from server.media.signing import MediaSigner
from server.media.thumbs import THUMB_ASSET_VERSION, ThumbnailPipeline
from server.providers.emby_jellyfin import EmbyJellyfinProvider
from server.providers.legacy_amane import LegacyAmaneProvider
from server.providers.local_dir import LocalDirProvider
from server.scraper.engine import ScraperEngine
from server.scraper.quality import QualityVersionManager
from server.scraper.rule_packs import RulePackManager
from server.scraper.trailers import TrailerProxyService
from server.scraper.translator import MetadataTranslator
from server.scraper.triage import TriageInboxService


class AppContext:
    def __init__(self, settings: AveraSettings) -> None:
        self.settings = settings
        self.settings.ensure_dirs()

        self.db = DatabaseManager(settings.db_dir, settings.backups_dir)
        self.schema_versions = self.db.init_and_migrate()

        self.auth = AuthService(self.db, cookie_secure=settings.cookie_secure)
        if settings.admin_password_init:
            self.auth.ensure_initial_admin(settings.admin_password_init)

        self.signer = MediaSigner(settings.signing_secret)
        self.path_mapper = PathMapper()
        self.proxy_router = ProxyRouter(ProxyChannelsConfig())
        self.reload_path_mappings()
        self.reload_proxy_config()

        self.thumbs = ThumbnailPipeline(settings.thumbs_dir, max_cache_mb=settings.thumb_cache_max_mb)
        self.housekeeping = HousekeepingService(self.db, self.thumbs, settings.assets_dir / "logs")
        self.backup = BackupManager(self.db, settings.backups_dir, retention=settings.backup_retention)
        self.migration = LegacyMigrationEngine(self.db, settings.assets_dir, self.path_mapper)

        self.local_provider = LocalDirProvider(self.db, sandbox_limit=settings.sandbox_limit)
        self.emby_provider = EmbyJellyfinProvider(self.db, self.proxy_router, self.path_mapper)
        self.legacy_provider = LegacyAmaneProvider(self.db, self.path_mapper)

        # M2 Anti-Fragile Scraper, Triage Inbox, LLM Backfill Translator, Trailers, Quality Manager
        self.rule_packs = RulePackManager(self.db)
        self.scraper = ScraperEngine(
            self.db,
            self.rule_packs,
            self.proxy_router,
            assets_dir=settings.assets_dir,
        )
        self.triage = TriageInboxService(self.db, self.scraper)
        self.llm = LLMCore(self.db, self.proxy_router)
        self.translator = MetadataTranslator(self.db, self.llm)
        self.trailers = TrailerProxyService(self.db, self.proxy_router, enabled=settings.trailers_enabled)
        self.quality = QualityVersionManager(self.db, settings.assets_dir)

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
        return Path(mapped)

    def sign_media_urls(self, item_id: int, source_id: int | None = None) -> dict[str, Any]:
        v = THUMB_ASSET_VERSION
        out: dict[str, Any] = {
            "thumb_sm": self.signer.signed_url(f"/api/v1/media/thumb/{item_id}?tier=thumb_sm&v={v}"),
            "thumb_md": self.signer.signed_url(f"/api/v1/media/thumb/{item_id}?tier=thumb_md&v={v}"),
            "thumb_orig": self.signer.signed_url(f"/api/v1/media/thumb/{item_id}?tier=orig&v={v}"),
        }
        if source_id is not None:
            out["play_direct"] = self.signer.signed_url(f"/api/v1/media/play/{source_id}?mode=direct")
            out["play_remux"] = self.signer.signed_url(f"/api/v1/media/play/{source_id}?mode=remux")
        return out
