"""Six-Slot Plugin Engine with Manifest Validation, Fault Isolation & Hot Reload (DESIGN_CARETAKER_ECOSYSTEM.md §5)."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import importlib.util
import secrets
import threading
import io
import json
import re
import sys
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

from server.db.connection import DatabaseManager, utc_now_iso
from server.plugins import purposes, candidates
from server.downloads import action_scope, action_user, plugin_methods
from server.media.classifier import (
    clear_all_custom_content_types,
    register_custom_content_type,
    unregister_plugin_content_types,
)

VALID_SLOTS = ("sources", "scrapers", "enrichers", "actions", "automations", "themes_widgets")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
# These examples were shipped in older builds. A restored registry may still
# refer to them. Installing a copy under /plugins is always an explicit choice.
_COMPAT_EXAMPLES = frozenset({"favorite_ingest", "ok_rating", "custom_category_asmr"})
_OPTIONAL_EXAMPLES = frozenset({"caretaker_notify", "creator_trends_feed", "local_cloud_archive", "local_delete"})
_JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{1,62}$")
_BUILTIN_JOB_IDS = {
    "subtitle_backfill",
    "metadata_enrich",
    "cover_polish",
    "actor_dedupe",
    "quality_scan",
    "ai_warmup",
    "creator_trends_refresh",
    "file_organizer",
}


class PluginManifestError(ValueError):
    """Raised when a plugin manifest fails schema validation."""


def validate_plugin_manifest(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PluginManifestError("manifest.json 必须是 JSON 对象")
    pid = str(data.get("id") or "").strip()
    if not _SLUG_RE.match(pid):
        raise PluginManifestError(f"非法插件 ID：{pid!r}（仅允许小写字母、数字、连字符或下划线）")
    name = str(data.get("name") or "").strip()
    if not name:
        raise PluginManifestError("manifest.json 缺少插件名称 name")
    slot = str(data.get("slot") or "").strip()
    if slot not in VALID_SLOTS:
        raise PluginManifestError(f"不支持的插槽类型 {slot!r}，必须为 {VALID_SLOTS}")
    version = str(data.get("version") or "0.1.0").strip()
    entry = str(data.get("entry") or "plugin.py").strip()
    if ".." in Path(entry).parts or entry.startswith(("/", "\\")) or ":" in entry or Path(entry).is_absolute():
        raise PluginManifestError(f"非法入口路径：{entry!r}")
    try:
        review = candidates.declaration(data)
    except ValueError as exc:
        raise PluginManifestError(str(exc)) from exc
    return {
        **({"review": review} if review else {}),
        "id": pid,
        "name": name,
        "version": version,
        "slot": slot,
        "description": str(data.get("description") or ""),
        "author": str(data.get("author") or ""),
        "entry": entry,
        "config_schema": data.get("config_schema") if isinstance(data.get("config_schema"), dict) else {},
        "actions": [a for a in data["actions"] if isinstance(a, dict)] if isinstance(data.get("actions"), list) else [],
        "purposes": purposes.normalized(data.get("purposes")),
        "hooks": data.get("hooks") if isinstance(data.get("hooks"), list) else [],
        **({"download_adapter": True} if data.get("download_adapter") is True else {}),
        "default_enabled": bool(data.get("default_enabled", True)),
    }


def _installation_change(method):
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self._installation_lock:
            return method(self, *args, **kwargs)
    return run


def _revision(row) -> str:
    identity = [row[k] for k in ("plugin_id", "version", "source_type", "enabled", "status", "updated_at")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


class PluginManager:
    """Scans `/plugins` (and optional examples), loads plugins in strict fault boundaries, and hot-reloads cleanly."""

    def __init__(
        self,
        db: DatabaseManager,
        plugins_dir: Path,
        *,
        examples_dir: Path | None = None,
        extra_examples_dir: Path | None = None,
        pool: Any | None = None,
        caretaker: Any | None = None,
        proxy_router: Any | None = None,
        sniffer: Any | None = None,
        scraper: Any | None = None,
        subtitles: Any | None = None,
        search_curate: Any | None = None,
    ) -> None:
        self.db = db
        self.plugins_dir = Path(plugins_dir)
        self._installation_lock = threading.RLock()
        self.examples_dir = Path(examples_dir) if examples_dir else None
        self.extra_examples_dir = extra_examples_dir
        self.pool = pool
        self.caretaker = caretaker
        self.proxy_router = proxy_router
        self.sniffer = sniffer
        self.scraper = scraper
        self.subtitles = subtitles
        self.search_curate = search_curate
        self._loaded_modules: dict[str, Any] = {}
        self._review_pages: dict[str, dict[str, Any]] = {}
        self._action_handlers: dict[str, dict[str, Any]] = {}
        self._download_providers: dict[str, dict[str, Any]] = {}
        self._upgrade_targets: dict[tuple[int, str, str], Any] = {}
        self._review_metadata: dict[str, dict[int, Any]] = {}
        self._review_history: dict[str, dict[int, Any]] = {}
        self._upgrade_center = None
        self._creator_trend_providers: dict[str, Any] = {}
        self._media_exports: dict[str, dict[str, Any]] = {}
        self._mounted_exports: dict[str, dict[tuple[str, int], Any]] = {}
        from server.ingest.mounted_exports import read_grants
        self.mounted_root_grants = read_grants()
        self._mounted_roots: dict[str, dict[Any, Any]] = {}
        self._preview_sources: dict[str, dict[tuple[int, str], Any]] = {}
        self.preview_changed = None
        self.creator_trends_ingestor: Any = None
        self._event_hooks: dict[str, list[tuple[str, Any]]] = {}
        self._schedule_handlers: dict[str, dict[str, Any]] = {}
        self._wash_filters: list[tuple[str, Any]] = []
        self._plugin_scraper_sources: dict[str, set[str]] = {}
        self._plugin_subtitle_providers: dict[str, set[str]] = {}
        self._plugin_radar_sources: dict[str, set[str]] = {}
        self._plugin_sniffer_sources: dict[str, set[str]] = {}

    def _make_http_client(
        self,
        channel: str = "scraper_proxy",
        *,
        target_url: str = "",
        timeout: float = 15.0,
        headers: dict[str, str] | None = None,
    ) -> httpx.Client:
        kw: dict[str, Any] = {
            "timeout": max(1.0, min(120.0, float(timeout or 15.0))),
            "follow_redirects": True,
            "headers": {"User-Agent": "AVera-Plugin/1.0", **(headers or {})},
        }
        if self.proxy_router is not None:
            _eff_ch, px = self.proxy_router.resolve(target_url or "https://example.com", channel=channel)
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return httpx.Client(**kw)

    def _host_api(self, plugin_id: str, config: dict[str, Any], *, plugin_name: str = "", version: str = "",
                  declarations: list[dict] | None = None,
                  registrations: set[str] | None = None, code_digest: str = "", bundled_receiver: bool = False,
                  has_review: bool = False) -> SimpleNamespace:
        labels = registrations if registrations is not None else set()

        def ingest_creator_trends(items: list[dict], *, source_name: str = "",
                                  distill_with_llm: bool = False) -> dict:
            if self.creator_trends_ingestor is None:
                raise RuntimeError("热榜同步服务未连接，请重新加载插件")
            return self.creator_trends_ingestor(
                items, source_name=source_name or plugin_name or plugin_id, source_kind="plugin",
                source_plugin=plugin_id, distill_with_llm=distill_with_llm,
            )

        def register_media_export(library_key: str, open_export: Any, *, url_prefix: str) -> None:
            """Explicitly grant full-file exports for one paired source, never for every link.

            Registration is local. open_export runs only in a user-requested transfer and
            returns a context manager with a finite byte iterator and expected size or hash.
            """
            from server.ingest.copy_files import ExportProvider
            from hashlib import sha256
            lib = str(library_key or "").strip()
            rev = sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
            provider = ExportProvider(plugin_id, rev, str(url_prefix), open_export)
            if not lib or not callable(open_export) or not provider.valid():
                raise ValueError("本地保存需要指定媒体库、授权范围和完整媒体读取方法。")
            self._media_exports.setdefault(plugin_id, {})[lib] = provider
            labels.add("transfer")

        def _register_review(registry, lookup, owner: int) -> None:
            if type(owner) is not int or owner < 1 or not callable(lookup) or not version:
                raise ValueError("请指定资料来源及所属账号。")
            owners = registry.setdefault(plugin_id, {})
            if owner in owners:
                raise ValueError("同一来源的同一能力不能重复注册。")
            owners[owner] = lookup

        def register_review_metadata(lookup, *, owner: int) -> None:
            """Exact-key local metadata. This capability cannot approve a candidate."""
            _register_review(self._review_metadata, lookup, owner)

        def register_review_history(lookup, *, owner: int) -> None:
            """Read prior choices separately from metadata and execution permissions."""
            _register_review(self._review_history, lookup, owner)

        def register_bounded_preview(library_key: str, reader: Any, **options) -> None:
            from server.media.preview_sources import register
            service = register(plugin_id, version, code_digest, library_key, reader, **options)
            group = self._preview_sources.setdefault(plugin_id, {})
            key = (service.owner, library_key)
            if key in group:
                raise ValueError("同一账号的同一片库不能重复提供预览。")
            group[key] = service
            labels.add("media")

        def register_mounted_export(library_key: str, open_export: Any, *, owner: int) -> None:
            from server.ingest.copy_files import stamp
            from server.ingest.mounted_exports import MountedExport
            if (type(owner) is not int or owner < 1 or not isinstance(library_key, str)
                    or not library_key.strip() or not callable(open_export) or not version):
                raise ValueError("网盘取回需要指定本人、媒体库和已发布版本的取回方法。")
            key = (library_key, owner)
            routes = self._mounted_exports.setdefault(plugin_id, {})
            if key in routes:
                raise ValueError("同一账号的同一来源不可重复注册。")
            routes[key] = MountedExport(plugin_id, stamp(plugin_id, version, config, key), owner, open_export)
            labels.add("transfer")

        def register_mounted_root(root: str, open_export: Any, *, owner: int, revision: str) -> None:
            from server.ingest.copy_files import stamp
            from server.ingest.mounted_exports import MountedExport, RootGrant
            grant = RootGrant(root, owner, plugin_id, revision, code_digest)
            routes = self._mounted_roots.setdefault(plugin_id, {})
            if not callable(open_export) or not version or grant in routes:
                raise ValueError("请核对取回服务的版本和来源，不能重复注册。")
            routes[grant] = MountedExport(plugin_id, stamp(version, code_digest, root, owner, revision),
                                          owner, open_export, root)
            labels.add("transfer")

        def register_creator_trend_provider(fn: Any) -> None:
            if not callable(fn):
                raise ValueError("热榜插件需要提供可调用的获取方法")
            labels.update(("discover", "media"))
            self._creator_trend_providers[plugin_id] = {
                "fn": fn, "ingest": ingest_creator_trends, "name": plugin_name or plugin_id,
                "source_name": config.get("source_name") or plugin_name or plugin_id,
                "distill": config.get("distill_with_llm") is True,
            }

        declared_upgrades = {}

        def register_upgrade_target(mark, verify, *, owner, refresh=None, batch_routes=False):
            from server.downloads.upgrades import Target, key_for
            from server.ingest.copy_files import stamp

            key = key_for(owner, plugin_id, mark)
            if not version or not code_digest or not callable(verify) or (refresh is not None and not callable(refresh)):
                raise ValueError("版本更新需要已安装的插件和核对方法。")
            if key in self._upgrade_targets:
                raise ValueError("同一账号不可重复登记该目标版本。")
            if type(batch_routes) is not bool or (batch_routes and refresh is None):
                raise ValueError("批次选择需要已授权的刷新入口。")
            rev = stamp(key, version, config, code_digest)
            declared_upgrades[key] = self._upgrade_targets[key] = Target(owner, mark, rev, verify, refresh, batch_routes)
            labels.add("transfer")

        def upgrade_route(conn, payload, *, target_mark):
            if self._upgrade_center is None:
                raise PermissionError
            key = (payload.get("user_id"), plugin_id, target_mark)
            return self._upgrade_center.resolve(conn, payload, plugin_id=plugin_id, mark=target_mark,
                                                registration=declared_upgrades.get(key))

        def confirm_upgrade_route(payload):
            from server.downloads.upgrades import confirmed
            if type(payload) is not dict:
                return False
            key = (payload.get("user_id"), plugin_id, payload.get("target_mark"))
            return confirmed(declared_upgrades.get(key), payload)

        def enqueue_upgrade(conn, payload, *, target_mark):
            if self._upgrade_center is None:
                raise PermissionError("版本更新尚未就绪。")
            key = (payload.get("user_id"), plugin_id, target_mark)
            return self._upgrade_center.enqueue(conn, payload, plugin_id=plugin_id, mark=target_mark,
                                                registration=declared_upgrades.get(key))

        def register_download_provider(provider_id: str, handler: Any, *, authorization: str = "qr",
                                       drivers=(), instructions="", protocols=("magnet", "ed2k"),
                                       supports_cancel: bool = False, cancel_scope: str = "",
                                       queue_scope: str = "", queue_stage: str = "", rotation: bool = False) -> None:
            # Boolean-only legacy hooks do not identify which remote layer would be stopped.
            if (type(rotation) is not bool or rotation and not (supports_cancel and cancel_scope == queue_stage == "intermediate")
                    or type(supports_cancel) is not bool or cancel_scope not in ("", "intermediate", "cloud")
                    or (cancel_scope and not supports_cancel) or not isinstance(queue_scope, str)
                    or (queue_scope and not _SLUG_RE.fullmatch(queue_scope))
                    or queue_stage not in ("", "intermediate", "cloud")
                    or bool(queue_scope) != bool(queue_stage)):
                raise ValueError("请注明可核对的执行队列及可取消的具体任务层级。")
            if (not isinstance(protocols, (list, tuple)) or not protocols
                    or not all(p in ("magnet", "ed2k") for p in protocols)):
                raise ValueError("请声明支持的链接类型。")
            # An external plugin can never solicit credentials through the host.
            if authorization == "account":
                if not bundled_receiver or provider_id != plugin_id:
                    raise PermissionError("仅随应用提供的受信接收器支持账号连接。")
                if not (1 <= len(drivers) <= 20 and all(isinstance(s, str) and 0 < len(s) <= 40 for s in drivers)):
                    raise ValueError("请检查云盘驱动列表。")
            elif authorization not in ("qr", "external"):
                raise ValueError("请选择扫码或在外部完成授权。")
            if not isinstance(provider_id, str) or not _SLUG_RE.fullmatch(provider_id) or not callable(handler):
                raise ValueError("下载服务需要有效标识和处理函数。")
            if provider_id in self._download_providers or provider_id in ("bridge", "pending"):
                raise ValueError("该下载服务名称已被占用。")
            from server.ingest.copy_files import stamp
            self._download_providers[provider_id] = {
                "revision": stamp(plugin_id, provider_id, version, config, code_digest, authorization),
                "plugin_id": plugin_id, "name": plugin_name or provider_id, "handler": handler,
                "authorization": authorization, "protocols": tuple(dict.fromkeys(protocols)),
                "supports_cancel": bool(supports_cancel),
                "cancel_scope": cancel_scope, "queue_scope": queue_scope, "queue_stage": queue_stage, "rotation": rotation,
                **({"drivers": list(drivers), "instructions": str(instructions)[:300]} if authorization == "account" else {}),
            }

        def register_save_action(action_id, fn):
            if not any(isinstance(s, dict) and s.get("id") == action_id and s.get("requires_admin") is True
                       for s in declarations or []):
                raise PermissionError("本地保存只接受已声明的管理员操作。")
            register_action(action_id, fn)
            self._action_handlers[f"{plugin_id}:{action_id}"]["local_save"] = True

        def register_action(action_id: str, fn: Any) -> None:
            spec = next((entry for entry in declarations or [] if isinstance(entry, dict)
                         and entry.get("id") == action_id), {})
            mount = spec.get("placement") or spec.get("mount")
            self._action_handlers[f"{plugin_id}:{action_id}"] = {
                "plugin_id": plugin_id,
                "action_id": action_id,
                "fn": fn,
                "requires_admin": bool(spec.get("requires_admin")),
                "review_only": has_review and action_id in candidates.ACTIONS,
                "version": version,
                "delivery": spec.get("delivery") is True or mount in ("pool", "pool_batch", "wanted"),
                "mount": mount,
            }

        def on_event(event_name: str, fn: Any) -> None:
            self._event_hooks.setdefault(event_name, []).append((plugin_id, fn))
            labels.add("automation")

        def ingest_pool(
            items: list[dict[str, Any]],
            *,
            channel: str = "",
            blocked_keywords: list[str] | None = None,
            user_id: int = 1,
            subscribed: bool | None = None,
            historical: bool = False,
        ) -> dict[str, Any]:
            if self.pool is None:
                raise RuntimeError("SubscriptionPoolService 未挂载到 PluginManager")
            user_id = action_user(user_id)
            eff_channel = (channel or "").strip() or f"custom:{plugin_id}"
            entries = list(items or [])
            return self.pool.ingest_items(
                entries,
                source_channel=eff_channel,
                from_plugin=True,
                index_links=True,
                historical=historical,
                subscribed=subscribed,
                origin_label=plugin_name or "",
                blocked_keywords=blocked_keywords,
                user_id=user_id,
            )

        authorized_sources: dict[str, Any] = {}

        def sync_work_source(job_id: str) -> dict[str, Any]:
            """A plugin's original 'check now' button shares the normal lock and owner."""
            source = authorized_sources.get(job_id)
            if (not source or action_user(None) != source.owner or self.caretaker is None
                    or self._schedule_handlers.get(job_id, {}).get("work_source") is not source):
                raise PermissionError("请从本人已订阅的来源同步。")
            from server.ingest.source_health import may_manage
            if not may_manage(self.db, self, source.owner, job_id):
                raise PermissionError("来源已改变，请核对订阅设置。")
            result = self.caretaker.run_job(job_id)
            return {k: result[k] for k in ("ok", "summary", "affected") if k in result}

        def register_schedule(
            job_id: str,
            fn: Any,
            *,
            sla_minutes: int = 1440,
            schedule_mode: str = "night_only",
            name: str = "",
            description: str = "",
            fix_hint: str = "",
            work_source: dict | None = None,
        ) -> dict[str, Any]:
            jid = (job_id or "").strip().lower()
            if not _JOB_ID_RE.match(jid):
                raise ValueError(f"非法定时任务 ID：{job_id!r}")
            if jid in _BUILTIN_JOB_IDS:
                raise ValueError(f"定时任务 ID {jid!r} 与内置管家任务冲突，请改用插件专属前缀")
            mode = (schedule_mode or "night_only").strip().lower()
            if mode not in ("immediate", "night_only", "manual"):
                mode = "night_only"
            sla = max(5, min(43200, int(sla_minutes or 1440)))
            entry = {
                "plugin_id": plugin_id,
                "job_id": jid,
                "fn": fn,
                "sla_minutes": sla,
                "schedule_mode": mode,
                "name": (name or f"插件[{plugin_id}] · {jid}")[:80],
                "description": (description or f"由插件 {plugin_id} 注册的定时任务")[:240],
                "fix_hint": (fix_hint or f"检查插件 {plugin_id} 配置或在管家面板重试。")[:200],
            }
            existing = self._schedule_handlers.get(jid)
            if existing and (work_source is not None or existing.get("work_source")):
                raise ValueError("该任务已绑定其他来源。")
            if work_source is not None:
                from server.ingest.source_snapshot import declaration
                entry["work_source"] = declaration(plugin_id, jid, version, code_digest, config, work_source)
                authorized_sources[jid] = entry["work_source"]
            self._schedule_handlers[jid] = entry
            if self.caretaker is not None:
                self.caretaker.register_plugin_job(
                    job_id=jid,
                    plugin_id=plugin_id,
                    name=entry["name"],
                    description=entry["description"],
                    sla_minutes=sla,
                    schedule_mode=mode,
                    fix_hint=entry["fix_hint"],
                )
            labels.add("automation")
            return {"ok": True, "job_id": jid, "schedule_mode": mode, "sla_minutes": sla}

        def get_http_client(
            channel: str = "scraper_proxy",
            *,
            target_url: str = "",
            timeout: float = 15.0,
            headers: dict[str, str] | None = None,
        ) -> httpx.Client:
            return self._make_http_client(channel=channel, target_url=target_url, timeout=timeout, headers=headers)

        def get_resources(canonical_key: str, *, limit: int = 20) -> list[dict[str, Any]]:
            if self.sniffer is None:
                return []
            return self.sniffer.list_resources(canonical_key, user_id=action_user(), limit=max(1, min(100, int(limit or 20))))

        def register_content_type(spec: dict[str, Any]) -> dict[str, Any]:
            """Register a custom content_type category (dynamically visible in Classifier, Onboarding Picker & Filters)."""
            registered = register_custom_content_type(spec, plugin_id=plugin_id)
            labels.add("organize")
            return registered

        def register_wash_filter(fn: Any) -> None:
            """Register a wash-engine filter callback `(groups) -> set[str] | dict[str, str]` to protect/exclude groups."""
            if callable(fn):
                self._wash_filters.append((plugin_id, fn))
                labels.add("organize")

        def get_config(key: str | None = None, default: Any = None) -> Any:
            """Read the latest persisted plugin config_json from user.db without requiring reload."""
            cfg_dict = dict(config)
            with self.db.user_db() as uconn:
                r = uconn.execute(
                    "SELECT config_json FROM plugin_registry WHERE plugin_id = ?",
                    (plugin_id,),
                ).fetchone()
            if r:
                try:
                    loaded = json.loads(r["config_json"] or "{}")
                    if isinstance(loaded, dict):
                        cfg_dict = loaded
                except Exception:
                    pass
            if key is None:
                return cfg_dict
            return cfg_dict.get(key, default)

        def fetch_rss_items(
            url: str,
            *,
            number_regex: str = "",
            timeout: float = 15.0,
            channel: str = "direct",
        ) -> list[dict[str, Any]]:
            """Generic RSS 2.0 / Atom XML feed reader for external subscription-source plugins."""
            import html as html_lib
            import xml.etree.ElementTree as ET
            from server.db.canonical import extract_version_tags, normalize_number
            from server.ingest.pool import extract_all_numbers

            target = (url or "").strip()
            if not target.startswith(("http://", "https://")):
                raise ValueError("订阅源地址必须以 http:// 或 https:// 开头")
            with self._make_http_client(channel=channel, target_url=target, timeout=timeout) as cl:
                resp = cl.get(target)
                resp.raise_for_status()
                upstream_health = (resp.headers.get("X-LTX-Health") or resp.headers.get("X-Feed-Health") or "").strip().lower()
                if upstream_health == "verification_required":
                    raise RuntimeError("上游源站浏览器验证已过期，请在本机运行续期工具后重试")
                raw_xml = resp.text

            root = ET.fromstring(raw_xml.encode("utf-8", errors="ignore"))
            num_re = re.compile(number_regex, re.I) if (number_regex or "").strip() else None
            mag_re = re.compile(r"magnet:\?xt=urn:btih:[A-Za-z0-9]+[^\s\"'<>]*", re.I)
            ed2k_re = re.compile(r"ed2k://\|file\|[^|\"'<>\r\n]+\|\d+\|[A-Fa-f0-9]{32}\|/?", re.I)
            img_ext_re = re.compile(r"^https?://[^\s\"'<>]+\.(?:jpe?g|png|webp)(?:\?[^\s\"'<>]*)?$", re.I)
            size_gb_re = re.compile(r"(?:大小|体积)[：:]\s*(\d+(?:\.\d+)?)\s*GB", re.I)

            def _txt(el: Any, *tags: str) -> str:
                for tg in tags:
                    child = el.find(tg)
                    if child is not None and (child.text or "").strip():
                        return child.text.strip()
                    for sub in el:
                        if sub.tag.endswith(f"}}{tg}") and (sub.text or "").strip():
                            return sub.text.strip()
                return ""

            nodes = list(root.findall(".//item"))
            if not nodes:
                nodes = [el for el in root.iter() if el.tag.endswith("}entry") or el.tag == "entry"]

            items_out: list[dict[str, Any]] = []
            for el in nodes:
                title = _txt(el, "title")
                desc = _txt(el, "description", "summary", "content", "encoded")
                encoded = _txt(el, "encoded")
                link = _txt(el, "link")
                category = _txt(el, "category")
                enclosures: list[str] = []
                cover_url = ""
                enc_bytes = 0
                for sub in el:
                    tag_local = sub.tag.split("}")[-1]
                    if not link and tag_local == "link" and sub.attrib.get("href"):
                        link = str(sub.attrib.get("href") or "").strip()
                    elif tag_local in ("enclosure", "thumbnail", "content") and sub.attrib.get("url"):
                        u = str(sub.attrib.get("url") or "").strip()
                        mime = str(sub.attrib.get("type") or "").strip().lower()
                        if not cover_url and (mime.startswith("image/") or img_ext_re.match(u)):
                            cover_url = u
                        else:
                            enclosures.append(u)
                        if not enc_bytes and sub.attrib.get("length"):
                            try:
                                val = int(sub.attrib["length"])
                                if val >= 50 * 1024 * 1024:
                                    enc_bytes = val
                            except (TypeError, ValueError):
                                pass
                guid = _txt(el, "guid", "id") or link or title
                pub = _txt(el, "pubDate", "published", "updated")
                clean_desc = html_lib.unescape(desc or encoded or "")
                hay = html_lib.unescape(f"{title} {desc} {encoded} {link} {' '.join(enclosures)}")
                matched_num = ""
                if num_re is not None:
                    m = num_re.search(hay)
                    if m:
                        matched_num = normalize_number(m.group(1) if m.groups() else m.group(0))
                if not matched_num and category:
                    c_nums = extract_all_numbers(category)
                    if len(c_nums) == 1:
                        matched_num = c_nums[0]
                if not matched_num:
                    t_nums = extract_all_numbers(title)
                    if t_nums:
                        matched_num = t_nums[0]
                if not matched_num:
                    matched_num = normalize_number(title)
                    if matched_num and not re.search(r"(?:\d{1,3}[A-Z]{2,7}|[A-Z]{2,6})-\d{2,5}|FC2-PPV-\d{5,8}|HEYZO-\d{3,5}", matched_num):
                        matched_num = ""
                links_found = list(dict.fromkeys([*mag_re.findall(hay), *ed2k_re.findall(hay)]))

                # Parse optional structured discovery metadata from description lines
                actors: list[str] = []
                studio = ""
                release_date = ""
                explicit_tags: list[str] = []
                file_size = enc_bytes
                for raw_line in clean_desc.splitlines():
                    line = raw_line.strip()
                    if line.startswith(("女优：", "女优:", "演员：", "演员:")):
                        raw_act = line.split("：", 1)[-1] if "：" in line else line.split(":", 1)[-1]
                        actors = [a.strip() for a in re.split(r"[/,、，]", raw_act) if a.strip()][:16]
                    elif line.startswith(("片商：", "片商:", "厂商：", "厂商:")):
                        studio = (line.split("：", 1)[-1] if "：" in line else line.split(":", 1)[-1]).strip()[:120]
                    elif line.startswith(("发行日：", "发行日:", "日期：", "日期:")):
                        dm = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", line)
                        if dm:
                            release_date = dm.group(1)
                    elif line.startswith(("版本：", "版本:")):
                        raw_vt = line.split("：", 1)[-1] if "：" in line else line.split(":", 1)[-1]
                        explicit_tags.extend(t.strip() for t in re.split(r"[/,、，\s]+", raw_vt) if t.strip())
                if not file_size:
                    sm = size_gb_re.search(clean_desc)
                    if sm:
                        try:
                            file_size = int(float(sm.group(1)) * (1024 ** 3))
                        except (TypeError, ValueError):
                            file_size = 0
                vtags = list(dict.fromkeys([*explicit_tags, *extract_version_tags(f"{title} {clean_desc}")]))[:16]

                clean_title = title
                if matched_num and clean_title.upper().startswith(matched_num.upper() + " "):
                    stripped = clean_title[len(matched_num):].strip()
                    if stripped:
                        clean_title = stripped

                row_out: dict[str, Any] = {
                    "title": clean_title,
                    "description": desc,
                    "link": link,
                    "guid": guid,
                    "pub_date": pub,
                    "number": matched_num,
                    "links": links_found,
                }
                if cover_url:
                    row_out["cover"] = cover_url
                if actors:
                    row_out["actors"] = actors
                if studio:
                    row_out["studio"] = studio
                if release_date:
                    row_out["release_date"] = release_date
                if file_size > 0:
                    row_out["file_size"] = file_size
                if vtags:
                    row_out["version_tags"] = vtags
                items_out.append(row_out)
            return items_out

        def query_catalog_status(canonical_keys: list[str]) -> dict[str, dict[str, Any]]:
            """Check catalog & playable-source ownership status for a batch of canonical keys."""
            from server.db.canonical import normalize_number

            from server.domains.smart_groups import SmartGroupService
            from server.downloads.editions import source_marks
            from server.ingest.inventory import inventory_scope, source_condition

            uid = action_user()
            allowed = inventory_scope(self.db, uid)
            visible, args = source_condition(allowed)
            hidden = SmartGroupService(self.db).get_hidden_item_ids(user_id=uid)
            norm_map = {normalize_number(k): k for k in canonical_keys if str(k or "").strip()}
            keys = [k for k in norm_map if k]
            if not keys:
                return {}
            out: dict[str, dict[str, Any]] = {
                k: {"exists": False, "has_file": False, "source_count": 0, "version_tags": [],
                    "is_cracked": False, "is_uncensored": False, "is_ltx": False, "is_leaked": False,
                    "is_standard_crack": False, "editions": [], "item_id": 0, "title": ""}
                for k in keys
            }
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(keys))
                item_rows = cconn.execute(
                    f"SELECT id, canonical_key, title FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(keys),
                ).fetchall()
                permitted = None if allowed is None else {r[0] for r in cconn.execute(
                    "SELECT DISTINCT item_id FROM catalog_sources WHERE item_id IN (SELECT value FROM json_each(?)) "
                    "AND library_key IN (SELECT value FROM json_each(?))",
                    (json.dumps([r["id"] for r in item_rows]), json.dumps(sorted(allowed))),
                )}
                item_rows = [r for r in item_rows if r["id"] not in hidden and (permitted is None or r["id"] in permitted)]
                id_to_ck = {int(r["id"]): str(r["canonical_key"]) for r in item_rows}
                for r in item_rows:
                    ck = str(r["canonical_key"])
                    out[ck].update({"exists": True, "item_id": int(r["id"]), "title": str(r["title"] or "")})
                if id_to_ck:
                    ph2 = ",".join("?" * len(id_to_ck))
                    for sr in cconn.execute(
                        "SELECT item_id,version_tags_json,file_path,is_online,provider,has_external_sub,media_info_json "
                        f"FROM catalog_sources cs WHERE item_id IN ({ph2}) AND " + visible +
                        " AND lower(file_path) NOT GLOB '*.part' AND lower(file_path) NOT GLOB '*.tmp' "
                        "AND lower(file_path) NOT GLOB '*.downloading'",
                        (*id_to_ck, *args),
                    ).fetchall():
                        ck = id_to_ck[int(sr["item_id"])]
                        ent = out[ck]
                        ent["source_count"] += 1
                        if int(sr["is_online"] or 0) == 1:
                            ent["has_file"] = True
                        try:
                            marks = set(source_marks(sr))
                            labels = json.loads(sr["version_tags_json"] or "[]")
                        except (TypeError, ValueError):
                            marks, labels = set(), []
                        # Keep legacy summary flags for readers. New consumers use
                        # editions to avoid joining badges from unrelated copies.
                        ent["version_tags"] = sorted(set(ent["version_tags"]) | set(labels))
                        ent["editions"].append(dict(marks=sorted(marks), online=bool(sr["is_online"])))
                        ent["is_ltx"] |= "LTX" in marks
                        ent["is_leaked"] |= "流出" in marks
                        ent["is_standard_crack"] |= "破解" in marks
                        ent["is_cracked"] |= bool(marks & {"破解", "LTX"})
                        ent["is_uncensored"] |= bool(marks & {"无码", "流出"})
            return out

        def register_scraper_source(
            source_id: str,
            fetch_fn: Any,
            *,
            label: str = "",
            tier: int = 1,
            applies_to: Any = None,
        ) -> None:
            sid = str(source_id or "").strip()
            if not _SLUG_RE.fullmatch(sid) or not callable(fetch_fn):
                raise ValueError("刮削来源需要有效的 source_id（小写字母/数字/连字符）与 fetch_fn")
            if self.scraper is None:
                return
            existing = self.scraper._adapters.get(sid)
            if existing is not None and not getattr(existing, "is_plugin", False):
                raise ValueError(f"不能覆盖内置刮削来源：{sid}")
            from server.scraper.adapters import BaseScraperAdapter, ScrapedRawRecord

            class _PluginScraperAdapter(BaseScraperAdapter):
                is_plugin = True

                def __init__(self_ad) -> None:
                    super().__init__(self.scraper.rules, self.scraper.proxy_router)
                    self_ad.source_id = sid
                    self_ad.tier = max(0, min(2, int(tier)))
                    self_ad.label = str(label or plugin_name or sid).strip()
                    self_ad.plugin_id = plugin_id

                def source_config(self_ad) -> dict[str, Any]:
                    return {"enabled": True, "tier": self_ad.tier, "channel": "plugin", "label": self_ad.label}

                def is_enabled(self_ad) -> bool:
                    return True

                def applies_to(self_ad, canonical_key: str) -> bool:
                    if callable(applies_to):
                        return bool(applies_to(canonical_key))
                    return True

                def fetch(self_ad, canonical_key: str) -> ScrapedRawRecord | None:
                    res = fetch_fn(canonical_key)
                    if res is None:
                        return None
                    if isinstance(res, ScrapedRawRecord):
                        if not res.source_id:
                            res.source_id = sid
                        if not res.canonical_key:
                            res.canonical_key = canonical_key
                        return res
                    if isinstance(res, dict):
                        if not any(res.values()):
                            return None
                        payload = dict(res)
                        payload["source_id"] = sid
                        payload.setdefault("canonical_key", canonical_key)
                        payload.setdefault("number", canonical_key)
                        # Public plugin samples also use cover_url and stills.
                        # Preserve native fields and let the normal scraper vet URLs.
                        cover = payload.get("cover_url")
                        if not payload.get("poster_url") and isinstance(cover, str):
                            if cover.strip().startswith(("http://", "https://")):
                                payload["poster_url"] = cover.strip()
                        stills = payload.get("stills")
                        if not payload.get("extrafanart") and isinstance(stills, list):
                            payload["extrafanart"] = list(dict.fromkeys(
                                url.strip() for url in stills
                                if isinstance(url, str) and url.strip().startswith(("http://", "https://"))
                            ))
                        return ScrapedRawRecord.from_dict(payload)
                    return None

            self.scraper.register_adapter(_PluginScraperAdapter())
            self._plugin_scraper_sources.setdefault(plugin_id, set()).add(sid)

        def register_subtitle_provider(
            provider_id: str,
            search_fn: Any,
            download_fn: Any,
            *,
            name: str = "",
            note: str = "",
            daily_quota: bool = False,
        ) -> None:
            pid_sub = str(provider_id or "").strip()
            if not _SLUG_RE.fullmatch(pid_sub) or not callable(search_fn) or not callable(download_fn):
                raise ValueError("字幕来源需要有效的 provider_id、search_fn 与 download_fn")
            if self.subtitles is None:
                return
            existing = self.subtitles.providers.get(pid_sub)
            if existing is not None and not getattr(existing, "is_plugin", False):
                raise ValueError(f"不能覆盖内置字幕来源：{pid_sub}")
            from server.ai.subtitle_providers import SubtitleCandidate, SubtitleProvider

            class _PluginSubtitleProvider(SubtitleProvider):
                is_plugin = True

                def __init__(self_sub) -> None:
                    super().__init__(proxy_router=self.proxy_router)
                    self_sub.provider_id = pid_sub
                    self_sub.display_name = str(name or plugin_name or pid_sub).strip()
                    self_sub.note = str(note or "由已启用插件提供").strip()
                    self_sub.daily_quota = bool(daily_quota)
                    self_sub.plugin_id = plugin_id

                def search(self_sub, query: str) -> list[SubtitleCandidate]:
                    raw = search_fn(query) or []
                    out_cands: list[SubtitleCandidate] = []
                    for entry in raw:
                        if isinstance(entry, SubtitleCandidate):
                            out_cands.append(entry)
                        elif isinstance(entry, dict):
                            ref_obj = entry.get("ref_payload")
                            if not isinstance(ref_obj, dict):
                                ref_obj = {"ref": entry.get("ref") or entry.get("url") or entry.get("id") or ""}
                            out_cands.append(
                                SubtitleCandidate(
                                    provider=pid_sub,
                                    name=str(entry.get("name") or query).strip(),
                                    lang=str(entry.get("lang") or "中文").strip(),
                                    ext=str(entry.get("ext") or "srt").strip().lstrip("."),
                                    note=str(entry.get("note") or "").strip(),
                                    site_duration=float(entry.get("site_duration") or 0.0),
                                    ref_payload=ref_obj,
                                )
                            )
                    return out_cands

                def download(self_sub, ref_payload: dict[str, Any]) -> bytes:
                    data = download_fn(dict(ref_payload or {}))
                    if isinstance(data, str):
                        return data.encode("utf-8")
                    if isinstance(data, (bytes, bytearray)):
                        return bytes(data)
                    raise ValueError("插件字幕下载必须返回 bytes 或文本")

            self.subtitles.providers.register(_PluginSubtitleProvider())
            self._plugin_subtitle_providers.setdefault(plugin_id, set()).add(pid_sub)

        def register_radar_source(source_id: str, fetch_actor_fn: Any, *, name: str = "") -> None:
            sid = str(source_id or "").strip()
            if not _SLUG_RE.fullmatch(sid) or not callable(fetch_actor_fn):
                raise ValueError("追更来源需要有效的 source_id 与 fetch_actor_fn")
            if self.search_curate is None:
                return
            self.search_curate.register_plugin_radar_source(sid, fetch_actor_fn, name=name or plugin_name or sid)
            self._plugin_radar_sources.setdefault(plugin_id, set()).add(sid)

        def register_sniffer_source(source_id: str, sniff_fn: Any, *, name: str = "") -> None:
            sid = str(source_id or "").strip()
            if not _SLUG_RE.fullmatch(sid) or not callable(sniff_fn):
                raise ValueError("资源嗅探来源需要有效的 source_id 与 sniff_fn")
            if sid in ("javdb", "javbus", "sukebei", "bt4g"):
                raise ValueError(f"不能覆盖内置嗅探来源：{sid}")
            if self.sniffer is None:
                return
            self.sniffer.register_plugin_sniffer(sid, sniff_fn, name=name or plugin_name or sid)
            self._plugin_sniffer_sources.setdefault(plugin_id, set()).add(sid)

        return SimpleNamespace(
            plugin_id=plugin_id,
            config=dict(config),
            db=self.db,
            now_iso=utc_now_iso,
            get_config=get_config,
            fetch_rss_items=fetch_rss_items,
            query_catalog_status=query_catalog_status,
            register_action=register_action,
            register_save_action=register_save_action,
            register_download_provider=register_download_provider,
            register_upgrade_target=register_upgrade_target,
            enqueue_upgrade=enqueue_upgrade,
            upgrade_route=upgrade_route,
            confirm_upgrade_route=confirm_upgrade_route,
            **plugin_methods(plugin_id, lookup=lambda name: self._download_providers.get(name, {})),
            register_creator_trend_provider=register_creator_trend_provider,
            register_media_export=register_media_export,
            register_mounted_export=register_mounted_export,
            register_mounted_root=register_mounted_root,
            register_bounded_preview=register_bounded_preview,
            register_review_metadata=register_review_metadata,
            register_review_history=register_review_history,
            ingest_creator_trends=ingest_creator_trends,
            http_client=get_http_client,
            on_event=on_event,
            ingest_pool=ingest_pool,
            register_schedule=register_schedule,
            sync_work_source=sync_work_source,
            get_http_client=get_http_client,
            get_resources=get_resources,
            register_content_type=register_content_type,
            register_wash_filter=register_wash_filter,
            register_scraper_source=register_scraper_source,
            register_subtitle_provider=register_subtitle_provider,
            register_radar_source=register_radar_source,
            register_sniffer_source=register_sniffer_source,
        )

    @staticmethod
    def _is_bundled_receiver(pid, folder, entry):
        base = Path(__file__).resolve().parent / "available" / pid
        return bool(_SLUG_RE.fullmatch(pid) and Path(folder).absolute() == base and
                    Path(entry).resolve() == base / "plugin.py" and
                    (base / "manifest.json").resolve() == base / "manifest.json")

    @staticmethod
    def available_receivers(c):
        # Return installed, disabled adapters only. Do not enumerate external
        # plugin names, optional packages that were removed, paths or configs.
        options = []
        for row in c.execute(
                "SELECT plugin_id,source_path,manifest_json FROM plugin_registry "
                "WHERE source_type='builtin_example' AND status='disabled' AND enabled=0 "
                "AND json_valid(manifest_json) AND json_extract(manifest_json,'$.download_adapter')=1"):
            manifest = json.loads(row["manifest_json"])
            pid, directory = row["plugin_id"], Path(row["source_path"])
            if directory.absolute() == Path(__file__).resolve().parent / "available" / pid:
                options.append(dict(id=pid, name=manifest["name"], description=manifest["description"]))
        return options

    @_installation_change
    def enable_receiver(self, pid):
        with self.db.user_db() as c:
            if not any(d["id"] == pid for d in self.available_receivers(c)):
                raise PermissionError
        # Re-check the actual installation before enabling. A separately
        # installed extension with a matching identifier is not a substitute.
        for kind, folder in self._discover_dirs():
            if folder.name != pid:
                continue
            if kind != "builtin_example" or not self._is_bundled_receiver(pid, folder, folder / "plugin.py"):
                raise PermissionError
            manifest = validate_plugin_manifest(json.loads((folder / "manifest.json").read_text("utf-8")))
            if manifest["id"] != pid or not manifest.get("download_adapter") or manifest["entry"] != "plugin.py":
                raise PermissionError
            self.update_plugin(pid, enabled=True)
            if self._download_providers.get(pid, {}).get("authorization") != "account":
                raise ValueError("接收插件未能正常启用。")
            return {"ok": True}
        raise PermissionError

    def _discover_dirs(self) -> list[tuple[str, Path]]:
        dirs: list[tuple[str, Path]] = []
        seen_ids: set[str] = set()
        for src_type, root in (("local", self.plugins_dir), ("builtin_example", self.examples_dir),
                               ("builtin_example", self.extra_examples_dir),
                               ("builtin_example", Path(__file__).parent / "available")):
            if not root or not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if child.is_dir() and (child / "manifest.json").is_file():
                    if child.name not in seen_ids:
                        seen_ids.add(child.name)
                        dirs.append((src_type, child))
        return dirs

    @_installation_change
    def reload_all(self) -> dict[str, Any]:
        """Scan plugin directories, validate manifests, load enabled plugins with full fault isolation."""
        self._loaded_modules.clear()
        self._action_handlers.clear()
        self._review_pages.clear()
        self._download_providers.clear()
        self._upgrade_targets.clear()
        self._review_metadata.clear()
        self._review_history.clear()
        self._creator_trend_providers.clear()
        self._media_exports.clear()
        self._mounted_exports.clear()
        self._mounted_roots.clear()
        self._preview_sources.clear()
        self._event_hooks.clear()
        self._schedule_handlers.clear()
        self._wash_filters.clear()
        self._clear_plugin_sources()
        clear_all_custom_content_types()

        now = utc_now_iso()
        loaded_n = 0
        failed_n = 0
        disabled_n = 0

        with self.db.user_db() as uconn:
            existing_rows = {
                r["plugin_id"]: dict(r)
                for r in uconn.execute("SELECT plugin_id, enabled, config_json, manifest_json, source_type, status FROM plugin_registry").fetchall()
            }

        # IMPORTANT: Do NOT hold an outer user.db write transaction while running plugin setup_fn(),
        # otherwise plugins calling api.register_schedule() (which writes to caretaker_jobs in user.db)
        # would self-deadlock on SQLite with "database is locked".
        pending_error_writes: list[tuple[Any, ...]] = []
        pending_registry_writes: list[tuple[Any, ...]] = []

        for src_type, pdir in self._discover_dirs():
            manifest_file = pdir / "manifest.json"
            raw_id = pdir.name
            is_example = src_type == "builtin_example" and pdir.parent == self.examples_dir
            if is_example and raw_id in _COMPAT_EXAMPLES:
                # A Docker image can be started with either an empty or a pre-existing volume.
                # Never replace a missing third-party plugin with a namesake from the image.
                if existing_rows.get(raw_id, {}).get("source_type") != "builtin_example":
                    continue
            try:
                raw_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                manifest = validate_plugin_manifest(raw_data)
            except Exception as exc:
                if existing_rows.get(raw_id, {}).get("status") == "removed":
                    continue
                failed_n += 1
                pending_error_writes.append((raw_id, raw_id, src_type, str(pdir), str(exc), now))
                continue

            pid = manifest["id"]
            ex = existing_rows.get(pid)
            if ex and ex["status"] == "removed":
                continue
            # Old signed manifests must stay byte-identical for upgrades. Scope
            # first-install defaults to our packages, never to user-supplied plugins.
            if is_example and pid == raw_id and pid in _OPTIONAL_EXAMPLES:
                manifest["default_enabled"] = False
            enabled = bool(ex["enabled"]) if ex is not None else bool(manifest.get("default_enabled", True))
            cfg = json.loads(ex["config_json"] or "{}") if ex is not None else {}
            if is_example and pid == raw_id == "local_cloud_archive" and ex is None:
                # A folder name alone is not a user instruction. Explicitly
                # preserve the old fallback for upgrades whose saved config is {}.
                cfg["archive_library_keywords"] = ""

            status = "disabled"
            last_error = ""
            if not enabled:
                disabled_n += 1
            else:
                raw_entry = pdir / manifest["entry"]
                entry_file = raw_entry.resolve()
                mod_name = f"avera_plugin_{pid.replace('-', '_')}"
                try:
                    if raw_entry.is_symlink() or pdir.resolve() not in entry_file.parents:
                        raise PermissionError(f"入口路径越界或为符号链接：{manifest['entry']}")
                    if not entry_file.is_file():
                        raise FileNotFoundError(f"入口文件不存在：{manifest['entry']}")
                    spec = importlib.util.spec_from_file_location(mod_name, str(entry_file))
                    if spec is None or spec.loader is None:
                        raise RuntimeError("无法创建插件模块加载器")
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = mod
                    spec.loader.exec_module(mod)
                    setup_fn = getattr(mod, "setup", None) or getattr(mod, "install", None)
                    labels: set[str] = set()
                    if callable(setup_fn):
                        setup_fn(self._host_api(pid, cfg, plugin_name=manifest["name"], version=manifest["version"],
                                                declarations=manifest["actions"], registrations=labels,
                                                has_review="review" in manifest,
                                                code_digest=hashlib.sha256(entry_file.read_bytes()).hexdigest(),
                                                bundled_receiver=bool(manifest.get("download_adapter")
                                                    and self._is_bundled_receiver(pid, pdir, entry_file))))
                    if labels:
                        manifest["_registered_purposes"] = sorted(labels)
                    if manifest.get("review"):
                        candidates.bind(self, manifest)
                    self._loaded_modules[pid] = mod
                    status = "loaded"
                    loaded_n += 1
                except Exception as exc:
                    self._detach(pid)
                    sys.modules.pop(mod_name, None)
                    status = "error"
                    last_error = f"{type(exc).__name__}: {exc}"
                    failed_n += 1

            if status != "loaded" and ex and ex["source_type"] == src_type:
                purposes.remember_registration(manifest, json.loads(ex["manifest_json"] or "{}"))
            pending_registry_writes.append(
                (
                    pid,
                    manifest["name"],
                    manifest["version"],
                    manifest["slot"],
                    1 if enabled else 0,
                    src_type,
                    str(pdir),
                    json.dumps(manifest, ensure_ascii=False),
                    json.dumps(cfg, ensure_ascii=False),
                    status,
                    last_error,
                    now,
                )
            )

        with self.db.user_db() as uconn:
            for row_err in pending_error_writes:
                uconn.execute(
                    "INSERT INTO plugin_registry(plugin_id, name, version, slot, enabled, source_type, source_path, manifest_json, config_json, status, last_error, updated_at) "
                    "VALUES(?, ?, '0.0.0', 'actions', 0, ?, ?, '{}', '{}', 'error', ?, ?) "
                    "ON CONFLICT(plugin_id) DO UPDATE SET status='error', last_error=excluded.last_error, updated_at=excluded.updated_at",
                    row_err,
                )
            for row_reg in pending_registry_writes:
                uconn.execute(
                    "INSERT INTO plugin_registry(plugin_id, name, version, slot, enabled, source_type, source_path, manifest_json, config_json, status, last_error, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(plugin_id) DO UPDATE SET name=excluded.name, version=excluded.version, slot=excluded.slot, "
                    "source_type=excluded.source_type, source_path=excluded.source_path, manifest_json=excluded.manifest_json, "
                    "status=excluded.status, last_error=excluded.last_error, updated_at=excluded.updated_at",
                    row_reg,
                )

        if self.preview_changed:
            self.preview_changed()
        return {
            "ok": True,
            "loaded": loaded_n,
            "disabled": disabled_n,
            "failed": failed_n,
            "registered_actions": sorted(self._action_handlers.keys()),
            "registered_schedules": sorted(self._schedule_handlers.keys()),
        }

    def review_metadata(self, uid, keys):
        return self._review_project(self._review_metadata, uid, keys)

    def review_history(self, uid, keys):
        return self._review_project(self._review_history, uid, keys)

    def _review_project(self, registry, uid, keys):
        """Read only the caller's candidates and never share provider data between users."""
        if not keys or type(uid) is not int or uid < 1 or not registry:
            return {}
        result = {}
        requested = sorted({k for k in keys if isinstance(k, str) and 0 < len(k) <= 180})
        with self._installation_lock:
            for pid, owners in tuple(registry.items()):
                if uid not in owners or pid not in self._loaded_modules:
                    continue
                for start in range(0, len(requested), 512):
                    page = requested[start:start + 512]
                    try:
                        data = owners[uid](page.copy())
                        if type(data) is dict:
                            for key in page:
                                if type(data.get(key)) is dict:
                                    result.setdefault(key, []).append(data[key])
                    except Exception:
                        # No untrusted text or user history in diagnostic logs.
                        continue
        return result

    def active_preview_sources(self):
        with self._installation_lock:
            return tuple(source for pid, by_key in self._preview_sources.items()
                         if pid in self._loaded_modules for source in by_key.values())

    def bounded_previews(self, owner, library):
        if type(owner) is not int:
            return ()
        key = (owner, library)
        with self._installation_lock:
            return tuple(by_key[key] for pid, by_key in self._preview_sources.items()
                         if pid in self._loaded_modules and key in by_key)

    def mounted_root_provider(self, grant):
        if grant.plugin_id in self._loaded_modules and grant in (self.mounted_root_grants or ()):
            return self._mounted_roots.get(grant.plugin_id, {}).get(grant)
        return None

    def mounted_export_provider(self, library_key: str, plugin_id: str, owner: int):
        if plugin_id not in self._loaded_modules or type(owner) is not int:
            return None
        return self._mounted_exports.get(plugin_id, {}).get((library_key, owner))

    def media_export_provider(self, library_key: str, link: str):
        """Resolve only one enabled declaration. Browsing never runs a plugin or probes media."""
        matches = [by_lib[library_key] for pid, by_lib in self._media_exports.copy().items()
                   if pid in self._loaded_modules and library_key in by_lib and by_lib[library_key].covers(link)]
        return matches[0] if len(matches) == 1 else None

    def list_creator_trend_providers(self) -> list[dict]:
        return [{"plugin_id": pid, "name": provider["name"]}
                for pid, provider in sorted(self._creator_trend_providers.copy().items())]

    def run_creator_trend_providers(self, *, limit: int = 30) -> dict:
        reports = []
        limit = max(1, int(limit))
        for pid, provider in self._creator_trend_providers.copy().items():
            try:
                items = provider["fn"](limit=limit)
                if not isinstance(items, list):
                    raise ValueError("榜单必须为列表")
                if self._creator_trend_providers.get(pid) is not provider:
                    continue  # disabled or reloaded during a remote fetch
                stats = provider["ingest"](items[:limit], source_name=provider["source_name"],
                                           distill_with_llm=provider["distill"])
                report = {"plugin_id": pid, **stats, "count": stats.get("ingested", 0)}
                if not stats.get("ok"):
                    report["error"] = "榜单资料无效，请检查来源字段后重新同步"
            except Exception as exc:
                # Plugin exceptions can contain signed feed URLs or authorization headers.
                report = {"plugin_id": pid, "ok": False, "count": 0,
                          "error": f"该来源同步失败，请检查插件配置和网络后重试（{type(exc).__name__}）"}
            reports.append(report)
        return {"ok": all(r["ok"] for r in reports), "plugins_run": len(reports),
                "ingested": sum(r["count"] for r in reports), "source_reports": reports}

    def list_schedules(self) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in entry.items() if k not in ("fn", "work_source")}
            for entry in self._schedule_handlers.values()
        ]

    def download_providers(self) -> dict[str, dict[str, Any]]:
        # Ordinary plugin actions cannot call these handlers.
        with self._installation_lock:
            return {k: dict(v) for k, v in self._download_providers.items()}

    def has_schedule(self, job_id: str) -> bool:
        return job_id in self._schedule_handlers

    def run_schedule(self, job_id: str, *, stop_event=None) -> dict[str, Any]:
        entry = self._schedule_handlers.get(job_id)
        if not entry:
            raise FileNotFoundError(f"插件定时任务 {job_id} 未注册或未加载")
        if entry.get("work_source"):
            from server.ingest.source_sync import run_schedule
            return run_schedule(self, entry, stop=stop_event)
        res = entry["fn"]()
        if isinstance(res, dict):
            return res
        return {"ok": True, "summary": str(res or f"插件任务 {job_id} 执行完成"), "affected": 0}

    def sandbox_test_plugin(
        self,
        plugin_dir: Path,
        *,
        action_id: str = "",
        action_payload: dict[str, Any] | None = None,
        schedule_job_id: str = "",
        config_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate manifest, import plugin in an isolated sandbox & optionally dry-run an action/schedule callback."""
        pdir = Path(plugin_dir).resolve()
        manifest_file = pdir / "manifest.json"
        if not manifest_file.is_file():
            return {"ok": False, "stage": "manifest", "error": f"未找到 manifest.json：{manifest_file}"}
        try:
            raw_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            manifest = validate_plugin_manifest(raw_data)
        except Exception as exc:
            return {"ok": False, "stage": "manifest", "error": f"{type(exc).__name__}: {exc}"}

        entry_file = (pdir / manifest["entry"]).resolve()
        if pdir not in entry_file.parents and entry_file != pdir:
            return {"ok": False, "stage": "entry", "error": "入口路径越出插件目录"}
        if not entry_file.is_file():
            return {"ok": False, "stage": "entry", "error": f"入口文件不存在：{manifest['entry']}"}

        pid = manifest["id"]
        sandbox_actions: dict[str, Any] = {}
        sandbox_hooks: dict[str, list[Any]] = {}
        sandbox_schedules: dict[str, dict[str, Any]] = {}
        sandbox_ingest_calls: list[dict[str, Any]] = []

        def _sb_register_action(aid: str, fn: Any) -> None:
            sandbox_actions[aid] = fn

        def _sb_on_event(ev: str, fn: Any) -> None:
            sandbox_hooks.setdefault(ev, []).append(fn)

        def _sb_register_schedule(
            jid: str,
            fn: Any,
            *,
            sla_minutes: int = 1440,
            schedule_mode: str = "night_only",
            name: str = "",
            description: str = "",
            fix_hint: str = "",
            work_source: dict | None = None,
        ) -> dict[str, Any]:
            j = (jid or "").strip().lower()
            if not _JOB_ID_RE.match(j) or j in _BUILTIN_JOB_IDS:
                raise ValueError(f"非法或冲突的定时任务 ID：{jid!r}")
            if work_source is not None:
                from server.ingest.source_snapshot import declaration
                declaration(pid, j, manifest["version"], "", {}, work_source)
            sandbox_schedules[j] = {
                "job_id": j,
                "fn": fn,
                "sla_minutes": int(sla_minutes or 1440),
                "schedule_mode": schedule_mode,
                "name": name or j,
            }
            return {"ok": True, "sandbox": True, "job_id": j}

        def _sb_ingest_pool(
            items: list[dict[str, Any]],
            *,
            channel: str = "",
            blocked_keywords: list[str] | None = None,
            user_id: int = 1,
            subscribed: bool | None = None,
            historical: bool = False,
        ) -> dict[str, Any]:
            eff_ch = (channel or "").strip() or f"custom:{pid}"
            rec = {"channel": eff_ch, "count": len(list(items or [])), "items_preview": list(items or [])[:5]}
            sandbox_ingest_calls.append(rec)
            return {
                "ok": True,
                "sandbox_dry_run": True,
                "source_channel": eff_ch,
                "inserted_new": len(list(items or [])),
                "auto_pushed": 0,
            }

        def _sb_get_resources(canonical_key: str, *, limit: int = 20) -> list[dict[str, Any]]:
            if self.sniffer is None:
                return []
            return self.sniffer.list_resources(canonical_key, user_id=action_user(), limit=max(1, min(100, limit)))

        sb_cfg = dict(config_override or {})
        host_proto = self._host_api(pid, sb_cfg)
        sb_api = SimpleNamespace(
            plugin_id=pid,
            config=sb_cfg,
            db=None,
            now_iso=utc_now_iso,
            get_config=lambda key=None, default=None: (dict(sb_cfg) if key is None else sb_cfg.get(key, default)),
            fetch_rss_items=host_proto.fetch_rss_items,
            query_catalog_status=host_proto.query_catalog_status,
            register_action=_sb_register_action,
            register_save_action=_sb_register_action,
            register_download_provider=lambda provider_id, handler, *, authorization="qr", protocols=None: None,
            register_upgrade_target=lambda mark, verify, *, owner, refresh=None, batch_routes=False: None,
            upgrade_route=lambda *args, **kw: {"ok": True, "sandbox": True},
            confirm_upgrade_route=lambda *args, **kw: {"ok": True, "sandbox": True},
            enqueue_upgrade=lambda *args, **kw: {"ok": True, "sandbox": True},
            **plugin_methods(pid),
            register_creator_trend_provider=lambda fn: None,
            register_media_export=lambda *args, **kw: None,
            register_mounted_export=lambda *args, **kw: None,
            register_mounted_root=lambda *args, **kw: None,
            register_bounded_preview=lambda *args, **kw: None,
            register_review_metadata=lambda *args, **kw: None,
            register_review_history=lambda *args, **kw: None,
            ingest_creator_trends=lambda items, **kw: {"ok": True, "sandbox": True, "ingested": 0},
            http_client=host_proto.http_client,
            on_event=_sb_on_event,
            ingest_pool=_sb_ingest_pool,
            register_schedule=_sb_register_schedule,
            sync_work_source=lambda *_a, **_kw: {"ok": False, "summary": "预览不会更新真实订阅。"},
            get_http_client=lambda channel="scraper_proxy", **kw: self._make_http_client(channel=channel, **kw),
            get_resources=_sb_get_resources,
            register_content_type=lambda spec: {"ok": True, "sandbox": True, "spec": spec},
            register_wash_filter=lambda _fn: None,
        )

        mod_name = f"avera_plugin_sandbox_{pid.replace('-', '_')}_{uuid.uuid4().hex[:8]}"
        buf = io.StringIO()
        callback_output: Any = None
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(entry_file))
            if spec is None or spec.loader is None:
                raise RuntimeError("无法创建沙盒模块加载器")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            setup_fn = getattr(mod, "setup", None) or getattr(mod, "install", None)
            if callable(setup_fn):
                setup_fn(sb_api)
            if action_id:
                fn = sandbox_actions.get(action_id)
                if not callable(fn):
                    raise KeyError(f"插件未注册动作 {action_id!r}（已注册：{sorted(sandbox_actions.keys())}）")
                callback_output = fn(dict(action_payload or {}))
            elif schedule_job_id:
                s_entry = sandbox_schedules.get(schedule_job_id.strip().lower())
                if not s_entry or not callable(s_entry.get("fn")):
                    raise KeyError(
                        f"插件未注册定时任务 {schedule_job_id!r}（已注册：{sorted(sandbox_schedules.keys())}）"
                    )
                callback_output = s_entry["fn"]()
            return {
                "ok": True,
                "plugin_id": pid,
                "manifest": manifest,
                "registered_actions": sorted(sandbox_actions.keys()),
                "registered_events": sorted(sandbox_hooks.keys()),
                "registered_schedules": sorted(sandbox_schedules.keys()),
                "sandbox_ingest_calls": sandbox_ingest_calls,
                "callback_output": callback_output,
                "stdout": buf.getvalue()[:4000],
            }
        except Exception as exc:
            return {
                "ok": False,
                "plugin_id": pid,
                "stage": "runtime",
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc()[-4000:],
                "stdout": buf.getvalue()[:4000],
            }
        finally:
            sys.modules.pop(mod_name, None)

    @staticmethod
    def _normalize_config_schema(raw: Any) -> dict[str, Any]:
        """Accept both JSON Schema `{properties: {...}}` and shorthand flat `{field: {...}}` dicts."""
        if not isinstance(raw, dict) or not raw:
            return {"type": "object", "properties": {}}
        props = raw.get("properties")
        if isinstance(props, dict):
            return raw
        flat_props = {k: v for k, v in raw.items() if isinstance(v, dict)}
        if flat_props:
            return {"type": "object", "properties": flat_props}
        return {"type": "object", "properties": {}}

    def _detach(self, pid: str) -> None:
        # Do not run setup() for other plugins just to unload this one. Hooks
        # already executing can finish, but future lookups must not find them.
        unregister_plugin_content_types(pid)
        self._review_pages.pop(pid, None)
        module = self._loaded_modules.pop(pid, None)
        if module and sys.modules.get(module.__name__) is module:
            sys.modules.pop(module.__name__, None)
        self._creator_trend_providers.pop(pid, None)
        self._download_providers = {k: v for k, v in self._download_providers.items() if v["plugin_id"] != pid}
        self._media_exports.pop(pid, None)
        self._mounted_exports.pop(pid, None)
        self._mounted_roots.pop(pid, None)
        self._preview_sources.pop(pid, None)
        self._review_metadata.pop(pid, None)
        self._review_history.pop(pid, None)
        for key in tuple(self._upgrade_targets):
            if key[1] == pid:
                self._upgrade_targets.pop(key, None)
        self._action_handlers = {k: v for k, v in self._action_handlers.items() if not k.startswith(pid + ":")}
        self._schedule_handlers = {k: v for k, v in self._schedule_handlers.items() if v["plugin_id"] != pid}
        self._wash_filters = [p for p in self._wash_filters if p[0] != pid]
        self._event_hooks = {name: [p for p in entries if p[0] != pid]
                             for name, entries in self._event_hooks.items()}
        self._clear_plugin_sources(pid)

    def _clear_plugin_sources(self, pid: str | None = None) -> None:
        pids = [pid] if pid is not None else list(
            set(self._plugin_scraper_sources)
            | set(self._plugin_subtitle_providers)
            | set(self._plugin_radar_sources)
            | set(self._plugin_sniffer_sources)
        )
        for p in pids:
            for sid in self._plugin_scraper_sources.pop(p, ()):
                if self.scraper is not None:
                    self.scraper.unregister_adapter(sid)
            for sid in self._plugin_subtitle_providers.pop(p, ()):
                if self.subtitles is not None:
                    self.subtitles.providers.unregister(sid)
            for sid in self._plugin_radar_sources.pop(p, ()):
                if self.search_curate is not None:
                    self.search_curate.unregister_plugin_radar_source(sid)
            for sid in self._plugin_sniffer_sources.pop(p, ()):
                if self.sniffer is not None:
                    self.sniffer.unregister_plugin_sniffer(sid)

    def removed_plugins(self):
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT plugin_id,name,version,source_type,enabled,status,updated_at FROM plugin_registry "
                "WHERE status='removed' ORDER BY updated_at DESC,plugin_id"
            ).fetchall()
        return [{"id": r["plugin_id"], "name": r["name"], "version": r["version"],
                 "source_type": r["source_type"], "revision": _revision(r)} for r in rows]

    def _original_package_exists(self, row) -> bool:
        # Only rediscover in the configured roots. A registry path must never
        # initiate file deletion, or redirect a restore to a different manifest.
        for origin, folder in self._discover_dirs():
            if origin != row["source_type"] or str(folder) != row["source_path"]:
                continue
            try:
                manifest = validate_plugin_manifest(json.loads((folder / "manifest.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return False
            return manifest["id"] == row["plugin_id"]
        return False

    @_installation_change
    def change_installation(self, plugin_id: str, revision: str, *, restore: bool) -> dict:
        # Keep configuration separate from availability. External folders may
        # be read-only or shared. Neither the package nor media is ours to erase.
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT plugin_id,version,source_type,source_path,enabled,status,updated_at "
                               "FROM plugin_registry WHERE plugin_id=?", (plugin_id,)).fetchone()
            if not row:
                raise FileNotFoundError("插件已不在列表，请刷新。")
            if (row["status"] == "removed") != restore or not secrets.compare_digest(_revision(row), revision):
                raise PluginManifestError("插件状态已经变化，请刷新列表后重新确认。")
            if restore and not self._original_package_exists(row):
                raise PluginManifestError("原插件已移走或资料不完整。请先放回原插件，再尝试恢复。")
            conn.execute("UPDATE plugin_registry SET enabled=0,status=?,last_error='',updated_at=? "
                         "WHERE plugin_id=?", ("disabled" if restore else "removed", utc_now_iso(), plugin_id))
        if not restore:
            self._detach(plugin_id)
            if self.preview_changed:
                self.preview_changed()
        return {"ok": True, "id": plugin_id, "restored": restore}

    def list_plugins(self, *, for_admin: bool = False) -> list[dict[str, Any]]:
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT r.*, s.value_json AS override_json FROM plugin_registry r "
                "LEFT JOIN app_settings s ON s.key = ? || r.plugin_id "
                "WHERE r.status!='removed' ORDER BY r.slot, r.plugin_id",
                (purposes.SETTING,),
            ).fetchall()
        sched_by_pid: dict[str, list[dict[str, Any]]] = {}
        for sc in self.list_schedules():
            sched_by_pid.setdefault(str(sc.get("plugin_id") or ""), []).append(sc)
        out = []
        for r in rows:
            d = dict(r)
            pid = str(d["plugin_id"])
            d["id"] = pid
            if for_admin:
                d["removal_revision"] = _revision(r)
            d["enabled"] = bool(d["enabled"])
            manifest = json.loads(d.pop("manifest_json", "{}") or "{}")
            cfg = json.loads(d.pop("config_json", "{}") or "{}")
            norm_schema = self._normalize_config_schema(manifest.get("config_schema"))
            props = norm_schema.get("properties") or {}
            safe_cfg: dict[str, Any] = {}
            for k, v in cfg.items():
                if isinstance(props.get(k), dict) and props[k].get("format") == "password" and str(v):
                    safe_cfg[k] = ""
                    safe_cfg[f"_has_{k}"] = True
                else:
                    safe_cfg[k] = v
            d["description"] = str(manifest.get("description") or "")
            d["author"] = str(manifest.get("author") or "")
            d["actions"] = list(manifest.get("actions") or [])
            if manifest.get("review"):
                # List commands require the session, generation and row checks of
                # the dedicated route. Do not advertise them as callable buttons.
                d["actions"] = [a for a in d["actions"] if a.get("id") not in candidates.ACTIONS]
            d["hooks"] = list(manifest.get("hooks") or [])
            d["config_schema"] = norm_schema
            d["schedules"] = sched_by_pid.get(pid, [])
            d["auto_purposes"] = purposes.infer(manifest, d["source_type"])
            d["purpose_override"] = purposes.override(d.pop("override_json"))
            d["purposes"] = d["purpose_override"] or d["auto_purposes"]
            d["manifest"] = manifest
            d["config"] = safe_cfg
            out.append(d)
        return out

    @_installation_change
    def set_purposes(self, plugin_id: str, values: list[str]) -> dict[str, Any]:
        """Classifying is independent of configuration and never reloads plugin code."""
        if any(v not in purposes.OPTIONS for v in values):
            raise PluginManifestError("分类选项有变化，请刷新后重新选择。")
        selected = purposes.normalized(values)
        key = purposes.SETTING + plugin_id
        with self.db.user_db() as conn:
            if not conn.execute("SELECT 1 FROM plugin_registry WHERE plugin_id=? AND status!='removed'", (plugin_id,)).fetchone():
                raise FileNotFoundError("插件已不在列表中，请刷新后再试。")
            if selected:
                conn.execute(
                    "INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,0,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                    (key, json.dumps(selected), utc_now_iso()),
                )
            else:
                conn.execute("DELETE FROM app_settings WHERE key=?", (key,))
        return {"ok": True, "purpose_override": selected}

    @_installation_change
    def update_plugin(
        self,
        plugin_id: str,
        *,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        updates: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if config is not None:
            with self.db.user_db() as uconn:
                ex = uconn.execute(
                    "SELECT manifest_json, config_json FROM plugin_registry WHERE plugin_id = ? AND status!='removed'",
                    (plugin_id,),
                ).fetchone()
            merged_cfg = json.loads(ex["config_json"] or "{}") if ex else {}
            manifest = json.loads(ex["manifest_json"] or "{}") if ex else {}
            props = self._normalize_config_schema(manifest.get("config_schema")).get("properties") or {}
            for k, v in config.items():
                if k.startswith("_has_"):
                    continue
                if isinstance(props.get(k), dict) and props[k].get("format") == "password" and str(v or "") == "":
                    # Keep existing write-only secret when left blank
                    continue
                merged_cfg[k] = v
            if plugin_id == "download_bridge":
                from server.plugins.available.download_bridge.plugin import valid_config
                if not valid_config(merged_cfg):
                    raise PluginManifestError("请填写你控制的接收脚本地址。外网用 HTTPS，不要附带账号、参数或签名。")
            if plugin_id == "owned_http_export":
                from server.ingest.copy_files import ExportProvider
                prefix = merged_cfg.get("export_prefix", "")
                library = merged_cfg.get("library", "")
                if (set(merged_cfg) - {"library", "allow_export", "export_prefix"}
                        or not isinstance(library, str) or "://" in library
                        or not isinstance(prefix, str) or prefix and not ExportProvider.valid_prefix(prefix)):
                    raise PluginManifestError(
                        "请填写库名称及以 / 结尾的目录网址，不要粘贴带有账号、参数或签名的播放地址。"
                    )
            updates.append("config_json = ?")
            params.append(json.dumps(merged_cfg, ensure_ascii=False))
        if not updates:
            return {"ok": True, "plugin_id": plugin_id}
        updates.append("updated_at = ?")
        params.extend([utc_now_iso(), plugin_id])
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"UPDATE plugin_registry SET {', '.join(updates)} WHERE plugin_id = ? AND status!='removed'", tuple(params))
            if cur.rowcount == 0:
                raise FileNotFoundError(f"插件 {plugin_id} 不存在")
        rel = self.reload_all()
        return {"ok": True, "plugin_id": plugin_id, "reload": rel}

    def invoke_action(self, plugin_id: str, action_id: str, payload: dict[str, Any], *,
                      is_admin: bool = False, expected_version: str | None = None) -> dict[str, Any]:
        key = f"{plugin_id}:{action_id}"
        entry = self._action_handlers.get(key)
        if not entry:
            raise FileNotFoundError(f"插件动作 {key} 未加载或不存在")
        if entry.get("review_only"):
            raise PermissionError("请从本人订阅池打开该清单。")
        # Verify the concrete callback, even if a hot reload replaced its manifest.
        if entry.get("requires_admin") and is_admin is not True:
            raise PermissionError("仅管理员可执行此操作。")
        if expected_version is not None and entry.get("version") != expected_version:
            raise ValueError("插件版本已经变化，请回到原页面重新打开。")
        try:
            with action_scope(plugin_id, payload.get("user_id")):
                if entry.get("local_save"):
                    from server.ingest.copy_queue import actor_handoff
                    service = getattr(self, "local_copy_service", None)
                    owner = action_user(None)
                    if service is None or is_admin is not True or not owner:
                        raise PermissionError("请由当前管理员打开本地保存。")
                    service._authorise(owner)
                    selected = payload.get("item_ids")
                    permitted = (frozenset(str(x) for x in selected)
                                 if payload.get("mode") == "execute" and isinstance(selected, list) else frozenset())
                    current = True
                    def save(**kw):
                        nonlocal current
                        if not current or action_user(None) != owner:
                            raise PermissionError("操作已过期。")
                        if kw.get("batch_id") is None:
                            if not permitted or frozenset(map(str, kw.get("source_ids", ()))) != permitted:
                                raise PermissionError("请先明确选择需要保存的版本。")
                        return actor_handoff(service, owner, **kw)
                    try:
                        res = entry["fn"](payload, save)
                    finally:
                        current = False
                else:
                    res = entry["fn"](payload)
            # Only a host-registered handoff has controls in the local save queue.
            management = {"local_save": True} if entry.get("local_save") else {}
            # Detail-page buttons read a short text response, while the admin
            # console uses the full nested result. Never promote paths or payloads.
            if isinstance(res, dict) and isinstance(res.get("summary"), str):
                management["summary"] = res["summary"][:160]
            return {"ok": True, "plugin_id": plugin_id, "action_id": action_id, "result": res, **management}
        except Exception as exc:
            return {"ok": False, "plugin_id": plugin_id, "action_id": action_id, "error": f"{type(exc).__name__}: {exc}"}

    def emit_event(self, event_name: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Dispatch lifecycle event (`on_ingest`/`on_scrape_done`/`on_favorite`/`on_wanted`/`on_watch_done`) safely."""
        results: list[dict[str, Any]] = []
        for pid, fn in self._event_hooks.get(event_name, []):
            try:
                out = fn(payload)
                results.append({"plugin_id": pid, "ok": True, "result": out})
            except Exception as exc:
                results.append({"plugin_id": pid, "ok": False, "error": str(exc)})
        return results

    def apply_wash_filters(
        self, groups: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Run fault-isolated wash-engine filters registered by enabled plugins.

        Each callback returns a `set[str]` of canonical_keys or a `dict[str, str]` mapping
        `canonical_key -> human_reason`. Protected groups are separated cleanly.
        """
        if not self._wash_filters or not groups:
            return groups, []
        protected_map: dict[str, dict[str, str]] = {}
        for pid, fn in self._wash_filters:
            try:
                res = fn(groups)
            except Exception:
                continue
            if isinstance(res, dict):
                for ck, reason in res.items():
                    key = str(ck or "").strip()
                    if key and key not in protected_map:
                        protected_map[key] = {
                            "canonical_key": key,
                            "plugin_id": pid,
                            "reason": str(reason or "由插件自动豁免"),
                        }
            elif isinstance(res, (set, list, tuple)):
                for ck in res:
                    key = str(ck or "").strip()
                    if key and key not in protected_map:
                        protected_map[key] = {
                            "canonical_key": key,
                            "plugin_id": pid,
                            "reason": "由插件自动豁免",
                        }
        if not protected_map:
            return groups, []
        kept: list[dict[str, Any]] = []
        protected: list[dict[str, Any]] = []
        for g in groups:
            ck = str(g.get("canonical_key") or "")
            if ck in protected_map:
                info = protected_map[ck]
                protected.append({**g, "protected_by_plugin": info["plugin_id"], "protected_reason": info["reason"]})
            else:
                kept.append(g)
        return kept, protected

    def capabilities_summary(self, plugins: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if plugins is None:
            plugins = self.list_plugins()
        loaded = [p for p in plugins if p["status"] == "loaded"]
        actions = []
        for p in loaded:
            for a in (p["manifest"].get("actions") or []):
                if not isinstance(a, dict):
                    continue
                # The work menu has only a work key. It cannot target a single
                # file or collect confirmation. Keep the admin/API action intact.
                if (p.get("source_type") == "builtin_example" and p["plugin_id"] == "local_delete"
                        and a.get("id") == "delete_source" and a.get("placement") == "detail"):
                    continue
                handler = self._action_handlers.get(f"{p['plugin_id']}:{a.get('id')}")
                if (handler and handler.get("review_only")) or (p["plugin_id"] == "download_bridge" and not handler):
                    continue
                actions.append({**a, "plugin_id": p["plugin_id"], "delivery": bool(handler and handler.get("delivery"))})
        return {
            "slots": list(VALID_SLOTS),
            "loaded_count": len(loaded),
            "total_count": len(plugins),
            "actions": actions,
        }
