"""M2 FastAPI router: Scraper, Rule Packs, Affix Learner, Triage Inbox, LLM Translator, Trailers, Quality Manager."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
import asyncio
import re

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from server.api.v1.router import get_ctx, require_admin, require_user
from server.auth import AuthPrincipal
from server.context import AppContext
from server.rbac import assert_can_use_ai, assert_item_allowed
from server.scraper.cropper import smart_crop_poster
from server.scraper.r18_offline import Busy as OfflineBusy
from server.scraper.rule_packs import RulePackValidationError, source_category


def _refresh_catalog(ctx: AppContext, keys: list[str]) -> None:
    for key in dict.fromkeys(filter(None, keys)):
        try:
            ctx.smart_groups.recompute_item_by_ck(key)
        except Exception:
            pass  # Group refresh must not mask a successful scrape.
    ctx._home_snapshot_cache.clear()


class OfflineChange(BaseModel):
    action: Literal["download", "cancel", "auto_on", "auto_off", "remove"]


class TrailerSetting(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool = Field(strict=True)


class ScrapeRequest(BaseModel):
    number: str
    file_path: str = ""
    library_key: str = ""
    use_cache: bool = True
    persist: bool = True
    only_sources: list[str] | None = None


class QuickAddRequest(BaseModel):
    number: str = ""
    numbers: list[str] = Field(default_factory=list)
    scrape_now: bool = True
    add_wanted: bool = False


class SelectedFields(BaseModel):
    model_config = {"extra": "forbid"}
    fields: list[str] = Field(min_length=1, max_length=14)
    preview_id: str = Field(default="", max_length=64)


class FieldPreviewRequest(SelectedFields):
    source: str = Field(default="", max_length=96)
    detail_url: str = Field(default="", max_length=512)


class ItemRescrapePayload(BaseModel):
    number: str = ""
    learn_affix: bool = True
    use_cache: bool = False


class AffixRulePayload(BaseModel):
    pattern: str = Field(min_length=2)
    kind: str = Field(default="prefix", pattern="^(prefix|suffix|contains)$")
    sample_filename: str = ""


class RulePackPayload(BaseModel):
    pack: dict[str, Any]


class ScraperSourcePatchPayload(BaseModel):
    enabled: bool | None = None
    domains: list[str] | None = None
    channel: str | None = None


class FieldPriorityPatchPayload(BaseModel):
    field_priority: dict[str, list[str]]


class TriageFixPayload(BaseModel):
    manual_number: str = Field(min_length=2)
    learn_affix: bool = True
    only_sources: list[str] | None = None


class TriageNonStdPayload(BaseModel):
    title: str = ""


class TriageBatchPayload(BaseModel):
    ids: list[int] = Field(default_factory=list)
    action: str = Field(pattern="^(ignore|non_standard|retry|purge_sidecars)$")


class TriageClusterResolvePayload(BaseModel):
    cluster_type: str = Field(..., pattern="^(prefix|folder)$")
    cluster_key: str = Field(..., min_length=1)
    action: str = Field(..., pattern="^(reclassify|learn_prefix_and_rescrape|ignore)$")
    content_type: str = ""
    set_dir_default: bool = False
    triage_ids: list[int] = Field(default_factory=list)


class SmartCropPayload(BaseModel):
    source_path: str


class LLMConfigPayload(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    temperature: float | None = None
    disable_thinking: bool | None = None
    daily_light_token_limit: int | None = None
    daily_backfill_token_limit: int | None = None
    daily_backfill_item_limit: int | None = None
    price_in_per_m: float | None = None
    price_out_per_m: float | None = None
    window_start_hour: int | None = None
    window_end_hour: int | None = None
    window_weekday_all: bool | None = None
    profiles: list[dict[str, Any]] | None = None
    default_profile_id: str | None = None
    task_routes: dict[str, str] | None = None


class LLMTestPayload(BaseModel):
    base_url: str = ""
    api_key: str = ""
    model: str = ""


LLM_PRESETS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方（推荐 · 国内直连）",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-flash"],
        "default_model": "deepseek-chat",
        "price_in_per_m": 0.27,
        "price_out_per_m": 1.10,
        "disable_thinking": True,
    },
    {
        "id": "ollama",
        "name": "本机 Ollama（本地免费模型）",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["sakura-14b:latest", "qwen2.5:14b", "qwen2.5:7b"],
        "default_model": "sakura-14b:latest",
        "price_in_per_m": 0.0,
        "price_out_per_m": 0.0,
        "disable_thinking": False,
    },
    {
        "id": "litellm",
        "name": "本机 / 局域网 LiteLLM（沿用旧版通道）",
        "base_url": "http://127.0.0.1:8000/v1",
        "models": ["ollama/sakura-14b-v3.8:latest", "sakura-14b"],
        "default_model": "ollama/sakura-14b-v3.8:latest",
        "price_in_per_m": 0.0,
        "price_out_per_m": 0.0,
        "disable_thinking": False,
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow（国内直连）",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-14B-Instruct"],
        "default_model": "deepseek-ai/DeepSeek-V3",
        "price_in_per_m": 0.28,
        "price_out_per_m": 1.12,
        "disable_thinking": True,
    },
    {
        "id": "openai",
        "name": "OpenAI 官方",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4.1-mini"],
        "default_model": "gpt-4o-mini",
        "price_in_per_m": 0.15,
        "price_out_per_m": 0.60,
        "disable_thinking": False,
    },
    {
        "id": "custom",
        "name": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "models": [],
        "default_model": "",
        "price_in_per_m": 0.0,
        "price_out_per_m": 0.0,
        "disable_thinking": True,
    },
]


class TranslateBackfillPayload(BaseModel):
    limit: int = Field(default=10, ge=1, le=200)
    ignore_window: bool = False


class TranslatePolicyPayload(BaseModel):
    warm_mode: str | None = None
    offpeak_only: bool | None = None


class RecyclePayload(BaseModel):
    source_id: int
    confirmed: bool = Field(False, strict=True)
    reason: str = "quality_upgrade"


class RecycleBatchPayload(BaseModel):
    source_ids: list[int] = Field(..., min_length=1, max_length=500)
    confirmed: bool = Field(False, strict=True)
    reason: str = "quality_upgrade"


class RemoveItemSourcePayload(BaseModel):
    mode: Literal["record_only", "recycle_file"] = "record_only"
    confirmed: bool = Field(False, strict=True)


def update_llm_config(ctx: AppContext, payload: LLMConfigPayload) -> dict[str, Any]:
    try:
        return ctx.llm.update_config(payload.model_dump(exclude_none=True)).masked_dict()
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="请检查模型 ID 是否唯一、温度和价格是否为数字。") from exc


def build_m2_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["v1-m2-scraper"])

    @router.get("/settings/trailers")
    def get_trailer_setting(admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return {"enabled": ctx.trailers.enabled}

    @router.put("/settings/trailers")
    def put_trailer_setting(payload: TrailerSetting, admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        from server.db.connection import utc_now_iso
        with ctx.db.user_db() as conn:
            conn.execute("INSERT INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,0,?) "
                         "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                         ("trailers_enabled", "true" if payload.enabled else "false", utc_now_iso()))
        ctx.settings.trailers_enabled = payload.enabled
        ctx.trailers.enabled = payload.enabled
        return {"enabled": payload.enabled}

    @router.post("/catalog/quick-add")
    async def quick_add(payload: QuickAddRequest, admin: AuthPrincipal = Depends(require_admin),
                        ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        from server.db.canonical import normalize_number
        from server.providers.base import upsert_catalog_item
        from server.ingest.work_index import unopened_revision

        numbers = []
        for part in re.split(r"[,，;；\s]+", " ".join([payload.number, *payload.numbers])):
            number = normalize_number(part)
            if number and re.search(r"[A-Z]", number) and re.search(r"\d", number) and number not in numbers:
                numbers.append(number)
        if not numbers or len(numbers) > 20:
            raise HTTPException(400, "请输入 1 至 20 个有效番号")
        items = []
        for number in numbers:
            with ctx.db.catalog_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT id, canonical_key, number, title, poster_path FROM catalog_items "
                                   "WHERE canonical_key=? OR upper(number)=? ORDER BY id LIMIT 1", (number, number)).fetchone()
                status = "existing" if row else "created"
                if not row:
                    iid = upsert_catalog_item(conn, canonical_key=number, number=number, title=number, content_type="jav")
                    row = conn.execute("SELECT id, canonical_key, number, title, poster_path FROM catalog_items WHERE id=?", (iid,)).fetchone()
                iid, key = int(row["id"]), str(row["canonical_key"])
                sparse = (not row["title"] or row["title"] == row["number"]) and not row["poster_path"]
            scraped, note, wanted = False, "", False
            if payload.scrape_now and sparse:
                try:
                    result = await asyncio.wait_for(asyncio.to_thread(ctx.scraper.scrape_number, key), timeout=20)
                    scraped = bool(result.get("ok"))
                    if not scraped:
                        note = str(result.get("reason_human") or result.get("error") or "未找到资料")
                except asyncio.TimeoutError:
                    note = "刮削仍在后台进行，请稍后刷新"
                except Exception:
                    note = "刮削暂不可用，请稍后重试"
            if payload.add_wanted:
                try:
                    with ctx.db.user_db() as conn:
                        existing = conn.execute("SELECT id, decision FROM subscription_pool_items WHERE user_id=? AND canonical_key=?", (admin.user_id, key)).fetchone()
                    if existing:
                        result = ctx.pool.decide(int(existing["id"]), "want", user_id=admin.user_id)
                    else:
                        result = ctx.pool.decide(0, "want", user_id=admin.user_id, library=(iid, key),
                                                 revision=unopened_revision(admin.user_id, iid, key))
                    wanted = bool(result.get("ok"))
                except Exception:
                    wanted = False
            with ctx.db.catalog_db() as conn:
                row = conn.execute("SELECT canonical_key, number, title, poster_path FROM catalog_items WHERE id=?", (iid,)).fetchone()
            items.append({"item_id": iid, "canonical_key": key, "number": str(row["number"] or number),
                          "title": str(row["title"] or number), "poster": str(row["poster_path"] or ""),
                          "status": status, "scraped": scraped, "scrape_note": note, "wanted": wanted})
            _refresh_catalog(ctx, [key])
        created = sum(item["status"] == "created" for item in items)
        return {"ok": True, "created": created, "existing": len(items) - created, "items": items}

    # --- Scraper Engine, Circuit Breaker & Hot-Reload Rule Packs ---

    @router.post("/scraper/run")
    def scraper_run(
        payload: ScrapeRequest,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        res = ctx.triage.run_scrape_task(
            "scrape", "manual_scrape", payload.number, engine=ctx.scraper,
            file_path=payload.file_path,
            library_key=payload.library_key,
            use_cache=payload.use_cache,
            persist=payload.persist,
            only_sources=payload.only_sources,
        )
        if res.get("ok") and payload.persist:
            _refresh_catalog(ctx, [res.get("canonical_key", "")])
        return res

    @router.get("/scraper/quality-check")
    def quality_check(after: int = Query(0, ge=0), admin: AuthPrincipal = Depends(require_admin),
                      ctx: AppContext = Depends(get_ctx)):
        from server.scraper.field_refresh import health
        return health(ctx, admin.user_id, after)

    @router.post("/items/{item_id}/scrape-preview")
    def preview_fields(item_id: int, payload: FieldPreviewRequest, admin: AuthPrincipal = Depends(require_admin),
                       ctx: AppContext = Depends(get_ctx)):
        from server.scraper.field_refresh import preview
        assert_item_allowed(ctx, admin, item_id=item_id)
        return preview(ctx, admin.user_id, item_id, payload.fields, payload.source, payload.detail_url)

    @router.post("/items/{item_id}/scrape-apply")
    def apply_fields(item_id: int, payload: SelectedFields, admin: AuthPrincipal = Depends(require_admin),
                     ctx: AppContext = Depends(get_ctx)):
        from server.scraper.field_refresh import commit
        assert_item_allowed(ctx, admin, item_id=item_id)
        result = commit(ctx, admin.user_id, item_id, payload.preview_id, payload.fields)
        _refresh_catalog(ctx, [result["canonical_key"]])
        return result

    @router.post("/items/{item_id}/rescrape")
    def rescrape_item(
        item_id: int,
        payload: ItemRescrapePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.triage.rescrape_item(
                item_id, payload.number, learn_affix=payload.learn_affix, use_cache=payload.use_cache,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if res.get("ok"):
            _refresh_catalog(ctx, [res["canonical_key"]])
        return res

    @router.post("/items/{item_id}/translate")
    def translate_item(
        item_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            result = ctx.translator.translate_item_now(item_id, task_logs=ctx.task_logs)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctx._home_snapshot_cache.clear()
        return result

    @router.post("/scraper/recompute/{canonical_key}")
    def scraper_recompute(
        canonical_key: str,
        persist: bool = Query(default=False),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.scraper.recompute_from_cache(canonical_key, persist=persist)

    def offline_status(ctx, admin, action=None, **options):
        if admin.auth_mode not in ("cookie", "bearer"):
            raise HTTPException(403, "请登录管理员账号后管理离线资料。")
        try:
            local = ctx.scraper.r18
            state = local.start(action, **options) if action else local.state()
            return {**state, "enabled": bool(ctx.rule_packs.active.get("sources", {}).get("r18dev", {}).get("enabled"))}
        except OfflineBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(409, "资料目录不可写，请检查空间和权限后重试。") from exc

    @router.get("/scraper/r18-offline")
    def r18_status(admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx)):
        return offline_status(ctx, admin)

    @router.post("/scraper/r18-offline")
    def r18_change(payload: OfflineChange, admin: AuthPrincipal = Depends(require_admin),
                   ctx: AppContext = Depends(get_ctx)):
        return offline_status(ctx, admin, payload.action)

    @router.post("/scraper/r18-offline/file")
    def r18_upload(file: UploadFile = File(...), admin: AuthPrincipal = Depends(require_admin),
                   ctx: AppContext = Depends(get_ctx)):
        return offline_status(ctx, admin, "download", upload=file.file, filename=file.filename or "")

    @router.get("/scraper/sources/health")
    def scraper_sources_health(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        src_map = ctx.rule_packs.active.get("sources") or {}
        snap = ctx.scraper.breaker.snapshot_all()
        health_by_source = {str(h.get("source_id") or ""): h for h in snap if h.get("source_id")}
        source_meta = [
            {
                "source_id": sid,
                "label": str(cfg.get("label") or sid),
                "category": source_category(sid),
                "tier": int(cfg.get("tier", 0)),
                "channel": str(cfg.get("channel") or "scraper_proxy"),
                "enabled": bool(cfg.get("enabled", True)),
                "pending_opt_in": bool(cfg.get("pending_opt_in") and not cfg.get("enabled")),
                "domains": list(cfg.get("domains") or []),
                "route_prefixes": list(cfg.get("route_prefixes") or []),
                "state": str((health_by_source.get(sid) or {}).get("state") or "healthy"),
                "consecutive_failures": int((health_by_source.get(sid) or {}).get("consecutive_failures") or 0),
                "cooldown_remaining_sec": int((health_by_source.get(sid) or {}).get("cooldown_remaining_sec") or 0),
                "last_error": str((health_by_source.get(sid) or {}).get("last_error") or ""),
                "suspect_changed": bool((health_by_source.get(sid) or {}).get("suspect_changed", False)),
                "is_plugin": False,
            }
            for sid, cfg in src_map.items()
        ]
        for sid, adapter in ctx.scraper._adapters.items():
            if sid in src_map or not getattr(adapter, "is_plugin", False):
                continue
            h = health_by_source.get(sid) or {}
            source_meta.append({
                "source_id": sid,
                "label": str(getattr(adapter, "label", "") or sid),
                "tier": int(getattr(adapter, "tier", 1)),
                "channel": "plugin",
                "category": "plugin",
                "enabled": True,
                "domains": [],
                "route_prefixes": [],
                "state": str(h.get("state") or "healthy"),
                "consecutive_failures": int(h.get("consecutive_failures") or 0),
                "cooldown_remaining_sec": int(h.get("cooldown_remaining_sec") or 0),
                "last_error": str(h.get("last_error") or ""),
                "suspect_changed": bool(h.get("suspect_changed", False)),
                "is_plugin": True,
            })
        for item in source_meta:
            h = health_by_source.get(item["source_id"], {})
            item["last_ok_at"] = h.get("last_ok_at") or ""
        coverage = []
        if _user.is_admin:
            with ctx.db.user_db() as c:
                coverage = [dict(site=s, actors=n, latest_date=latest or "", updated_at=updated or "")
                            for s, n, latest, updated in c.execute(
                                "SELECT site,COUNT(DISTINCT target),MAX(released),MAX(updated_at) "
                                "FROM radar_catalogue WHERE user_id=? GROUP BY site", (_user.user_id,))]
        return {
            "radar_coverage": coverage,
            "rule_pack_version": ctx.rule_packs.active.get("version", ""),
            "configured_sources": list(src_map.keys()),
            "sources_meta": source_meta,
            "health": snap,
            "health_by_source": health_by_source,
            "field_priority": dict(ctx.rule_packs.active.get("field_priority") or {}),
        }

    @router.post("/scraper/sources/enable-new")
    def enable_new_sources(_admin: AuthPrincipal = Depends(require_admin),
                           ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        import copy
        pack = copy.deepcopy(ctx.rule_packs.active)
        defaults = ctx.rule_packs._load_builtin()["sources"]
        changed = []
        for sid, entry in pack["sources"].items():
            if not (sid.startswith("official_") or sid == "javdatabase"):
                continue
            if not entry.get("pending_opt_in") or entry.get("enabled") or sid not in defaults:
                continue
            if entry.get("domains") != defaults[sid]["domains"]:
                continue
            entry.pop("pending_opt_in")
            entry["enabled"] = True
            changed.append(sid)
        if changed:
            try:
                ctx.rule_packs.hot_reload(pack)
            except RulePackValidationError as exc:
                raise HTTPException(400, "未能更新来源，已保留原设置") from exc
        return {"enabled": changed}

    @router.put("/scraper/sources/{source_id}")
    def scraper_source_update(
        source_id: str,
        payload: ScraperSourcePatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import copy

        pack = copy.deepcopy(ctx.rule_packs.active)
        sources = pack.get("sources") or {}
        if source_id not in sources:
            raise HTTPException(status_code=404, detail=f"未知刮削源：{source_id}")
        entry = dict(sources[source_id])
        entry.pop("pending_opt_in", None)
        if payload.enabled is not None:
            entry["enabled"] = bool(payload.enabled)
        if payload.domains is not None:
            clean_domains = [
                str(d).strip().rstrip("/")
                for d in payload.domains
                if str(d).strip().startswith(("http://", "https://"))
            ]
            entry["domains"] = clean_domains
        if payload.channel is not None and payload.channel.strip() in ("scraper_proxy", "site_proxy", "local_direct", "ai_proxy"):
            entry["channel"] = payload.channel.strip()
        sources[source_id] = entry
        pack["sources"] = sources
        try:
            res = ctx.rule_packs.hot_reload(pack)
        except RulePackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.domains is not None or payload.enabled:
            ctx.scraper.breaker.reset(source_id)
        return {"ok": True, "source_id": source_id, "source": entry, "rule_pack": res}

    @router.put("/scraper/field-priority")
    def scraper_field_priority_update(
        payload: FieldPriorityPatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import copy

        pack = copy.deepcopy(ctx.rule_packs.active)
        fp = dict(pack.get("field_priority") or {})
        for k, chain in payload.field_priority.items():
            clean = [str(s).strip() for s in (chain or []) if str(s).strip()]
            if clean:
                fp[str(k).strip()] = clean
        pack["field_priority"] = fp
        try:
            res = ctx.rule_packs.hot_reload(pack)
        except RulePackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "field_priority": fp, "rule_pack": res}

    @router.post("/scraper/sources/{source_id}/reset")
    def scraper_source_reset(
        source_id: str,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ctx.scraper.breaker.reset(source_id)
        return {"ok": True, "source_id": source_id, "state": "healthy"}

    @router.get("/scraper/rules")
    def scraper_rules_get(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {
            "active": ctx.rule_packs.active,
            "history": ctx.rule_packs.list_history(),
        }

    @router.post("/scraper/rules/reload")
    def scraper_rules_reload(
        payload: RulePackPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.rule_packs.hot_reload(payload.pack)
        except RulePackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/scraper/rules/rollback")
    def scraper_rules_rollback(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.rule_packs.rollback_previous()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/scraper/affixes")
    def scraper_affixes_list(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"items": ctx.scraper.affix.list_rules()}

    @router.post("/scraper/affixes")
    def scraper_affixes_add(
        payload: AffixRulePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            item = ctx.scraper.affix.add_rule(payload.pattern, payload.kind, payload.sample_filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "item": item}

    @router.post("/scraper/affixes/auto-discover")
    def scraper_affixes_discover(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.scraper.affix.auto_discover_affixes()

    @router.delete("/scraper/affixes/{rule_id}")
    def scraper_affixes_delete(
        rule_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": ctx.scraper.affix.delete_rule(rule_id)}

    @router.post("/scraper/crop-poster")
    def scraper_crop_poster(
        payload: SmartCropPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        src = ctx.resolve_local_media_path(payload.source_path)
        try:
            return smart_crop_poster(src, ctx.settings.assets_dir / "posters")
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/tasks/logs")
    def task_logs(
        category: str = "all", status: str = "all", q: str = "", limit: int = Query(80, ge=1, le=1000),
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.task_logs.list_logs(category=category, status=status, q=q, limit=limit)

    @router.delete("/tasks/logs")
    def clear_task_logs(
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.task_logs.clear_logs()

    @router.post("/triage/reconcile")
    def triage_reconcile(
        _admin: AuthPrincipal = Depends(require_admin), ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        res = ctx.triage.reconcile_resolved_triage()
        _refresh_catalog(ctx, [pair["to"] for pair in res["pairs"]])
        return res

    # --- Triage Inbox (Actionable Fix Quadruple) ---

    @router.get("/triage/inbox")
    def triage_list(
        status: str = Query(default="open"),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.triage.list_items(status=status)
        return {"items": items, "total": len(items)}

    @router.get("/triage/clusters")
    def triage_clusters(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Smart pattern clusters (ad prefixes & parent folders) for 1-click batch triage."""
        return ctx.triage.list_clusters()

    @router.post("/triage/cluster-resolve")
    def triage_cluster_resolve(
        payload: TriageClusterResolvePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """1-click batch resolve a triage cluster (reclassify, learn prefix + rescrape, or ignore)."""
        try:
            res = ctx.triage.resolve_cluster(
                cluster_type=payload.cluster_type,
                cluster_key=payload.cluster_key,
                action=payload.action,
                content_type=payload.content_type,
                set_dir_default=payload.set_dir_default,
                triage_ids=payload.triage_ids,
            )
            if res.get("ok"):
                _refresh_catalog(ctx, res.get("resolved_canonical_keys", []))
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/triage/batch")
    def triage_batch(
        payload: TriageBatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Batch triage actions: ignore, non_standard, retry, or purge_sidecars."""
        try:
            res = ctx.triage.batch_action(payload.ids, payload.action)
            if res.get("ok"):
                _refresh_catalog(ctx, res.get("resolved_canonical_keys", []))
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/triage/{triage_id}/fix")
    def triage_fix(
        triage_id: int,
        payload: TriageFixPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.triage.fix_with_number(
                triage_id,
                payload.manual_number,
                learn_affix=payload.learn_affix,
                only_sources=payload.only_sources,
            )
            if res.get("ok"):
                _refresh_catalog(ctx, [res["scrape_result"].get("canonical_key", "")])
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/triage/{triage_id}/non-standard")
    def triage_non_standard(
        triage_id: int,
        payload: TriageNonStdPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.triage.mark_non_standard(triage_id, custom_title=payload.title)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/triage/{triage_id}/diagnostics")
    def triage_diagnostics(
        triage_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.triage.get_sanitized_bundle(triage_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Unified LLM Core (7 Fuses) & Metadata Backfill Translator ---

    @router.get("/llm/config")
    def llm_config_get(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"config": ctx.llm.cfg.masked_dict(), "presets": LLM_PRESETS}

    @router.post("/llm/test")
    def llm_config_test(
        payload: LLMTestPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        import time
        import httpx

        from server.ai.llm_core import endpoint_key

        cfg = ctx.llm.cfg
        base = (payload.base_url or cfg.base_url).strip().rstrip("/")
        key = endpoint_key(base, payload.api_key, cfg.base_url, cfg.api_key)
        if not base:
            return {"ok": False, "error": "请先选择服务商预设或填写模型接口地址。"}
        url = f"{base}/models"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        _ch, proxy = ctx.proxy_router.resolve(url, channel="ai_proxy")
        kwargs: dict[str, Any] = {"timeout": 8.0, "trust_env": False}
        if ctx.llm._transport is not None:
            kwargs["transport"] = ctx.llm._transport
        elif proxy:
            kwargs["proxy"] = proxy
        t0 = time.perf_counter()
        try:
            with httpx.Client(**kwargs) as client:
                resp = client.get(url, headers=headers)
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code in (401, 403):
                return {"ok": False, "latency_ms": latency_ms, "error": f"密钥校验未通过（HTTP {resp.status_code}）"}
            return {
                "ok": resp.status_code < 500,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "used_proxy": bool(proxy),
            }
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            return {"ok": False, "latency_ms": latency_ms, "error": "无法连接该接口，请检查地址、网络或代理。"}

    @router.put("/llm/config")
    def llm_config_put(
        payload: LLMConfigPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, "config": update_llm_config(ctx, payload)}

    @router.get("/llm/usage")
    def llm_usage_get(
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.llm.usage_summary()

    @router.post("/llm/pause")
    def llm_pause_toggle(
        paused: bool = Query(default=True),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ctx.llm.set_paused(paused)
        return {"ok": True, "paused": ctx.llm.cfg.paused}

    @router.post("/llm/reset-breaker")
    def llm_reset_breaker(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ctx.llm.reset_breaker()
        return {"ok": True, "circuit_tripped": False}

    @router.post("/llm/resume-idle")
    def llm_resume_idle(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        from server.ai.idle import clear_track_alert, idle_stats

        ctx.llm.reset_breaker()
        if ctx.llm.cfg.paused:
            ctx.llm.set_paused(False)
        clear_track_alert(ctx.db)
        res = (ctx.caretaker.trigger_idle_ai_backfill_now() if ctx.caretaker else
               {"triggered": False, "busy": False, "idle_stats": idle_stats(ctx.db)})
        return {"ok": True, "paused": ctx.llm.cfg.paused, "circuit_tripped": False, **res}

    @router.get("/translate/plan")
    def translate_plan(
        limit: int = Query(default=30, ge=1, le=200),
        _user: AuthPrincipal = Depends(require_user),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.translator.estimate_translate_backfill(limit=limit)

    @router.get("/translate/policy")
    def translate_policy_get(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return {"ok": True, **ctx.translator.get_translate_policy()}

    @router.put("/translate/policy")
    def translate_policy_put(
        payload: TranslatePolicyPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.translator.save_translate_policy(
            warm_mode=payload.warm_mode,
            offpeak_only=payload.offpeak_only,
        )

    @router.post("/translate/backfill")
    def translate_backfill(
        payload: TranslateBackfillPayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_use_ai(ctx, principal)
        return ctx.translator.backfill_batch(limit=payload.limit, ignore_window=payload.ignore_window)

    @router.post("/translate/backfill/start")
    def translate_backfill_start(
        payload: TranslateBackfillPayload,
        principal: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        assert_can_use_ai(ctx, principal)
        return ctx.translator.start_translate_backfill(limit=payload.limit, ignore_window=payload.ignore_window)

    @router.post("/translate/backfill/stop")
    def translate_backfill_stop(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.translator.stop_translate_backfill()

    @router.get("/translate/backfill/status")
    def translate_backfill_status(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.translator.get_translate_backfill_status()

    # --- Trailer On-Demand Streaming Proxy (Hidden by default via trailers.enabled=false) ---

    @router.get("/media/trailer/{canonical_key}")
    @router.head("/media/trailer/{canonical_key}", include_in_schema=False)
    def stream_trailer(
        canonical_key: str,
        request: Request,
        i: int = Query(default=0, ge=0),
        exp: int = Query(default=0),
        sig: str = Query(default=""),
        ct: str = Query(default=""),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        res_path = f"/api/v1/media/trailer/{canonical_key}?i={i}"
        principal = None
        if exp > 0 and sig and ctx.signer.verify(res_path, exp, sig):
            principal = None
        elif ct:
            from server.rbac import resolve_cast_principal
            principal = resolve_cast_principal(ctx, ct)
            if principal is None:
                raise HTTPException(status_code=403, detail="Cast token invalid or revoked")
        else:
            principal = ctx.auth.authenticate_request(request, enforce_csrf=False)
        if principal is not None:
            assert_item_allowed(ctx, principal, canonical_key=canonical_key)
        return ctx.trailers.stream_trailer(canonical_key, i, request)

    # --- Smart Quality Upgrade & Recoverable Recycle Bin ---

    @router.get("/quality/redundant")
    def quality_redundant(
        include_protected: bool = Query(default=False),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return ctx.quality.scan_redundant_versions(include_plugin_protected=include_protected)

    @router.get("/quality/redundant/export")
    def quality_redundant_export(
        source_ids: str = Query(default="", description="Optional comma-separated source_ids filter"),
        library_key: str = Query(default=""),
        wash_reason: str = Query(default=""),
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> Response:
        parsed_ids: set[int] | None = None
        if source_ids.strip():
            parsed_ids = {int(x) for x in source_ids.split(",") if x.strip().isdigit()}
        txt = ctx.quality.export_redundant_text(
            source_ids=parsed_ids,
            library_key=library_key,
            wash_reason=wash_reason,
        )
        return Response(
            content=txt.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="avera-redundant-cleanup.txt"'},
        )

    @router.post("/items/{item_id}/sources/{source_id}/remove")
    def remove_item_source(
        item_id: int,
        source_id: int,
        payload: RemoveItemSourcePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            res = ctx.quality.remove_item_source(
                item_id, source_id, mode=payload.mode, confirmed=payload.confirmed
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="存储不可用，请核对文件与挂载状态。") from exc
        if res.get("removed"):
            from server.ingest.inventory import heal_item_offline_sources
            ctx.query_builder.invalidate_catalog()
            heal_item_offline_sources(ctx, item_id)
            _refresh_catalog(ctx, [str(res.get("canonical_key") or "")])
            ctx._home_snapshot_cache.clear()
        return res

    @router.post("/quality/recycle")
    def quality_recycle(
        payload: RecyclePayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.quality.move_to_recycle_bin(
                payload.source_id, confirmed=payload.confirmed, reason=payload.reason
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="移入未完成，请核对目录和挂载状态。") from exc

    @router.post("/quality/recycle-batch")
    def quality_recycle_batch(
        payload: RecycleBatchPayload,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.quality.move_batch_to_recycle_bin(
                payload.source_ids, confirmed=payload.confirmed, reason=payload.reason
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/quality/recycle-bin")
    def quality_recycle_list(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        items = ctx.quality.list_recycle_bin()
        return {"items": items, "total": len(items)}

    @router.post("/quality/recycle-bin/{recycle_id}/restore")
    def quality_recycle_restore(
        recycle_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.quality.restore_from_recycle_bin(recycle_id)
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail="还原未完成，请核对原位置及回收站。") from exc

    @router.delete("/quality/recycle-bin/{recycle_id}")
    def quality_recycle_purge_one(
        recycle_id: int,
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.quality.purge_recycle_bin(recycle_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/quality/recycle-bin/purge")
    def quality_recycle_purge_all(
        _admin: AuthPrincipal = Depends(require_admin),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        try:
            return ctx.quality.purge_recycle_bin(None)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return router
