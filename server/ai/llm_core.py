"""Unified LLM Core with 7 Hard Fuses, Dual-Pool Daily Budgets, Time Window & Cost Ledger.

Shared across M2 metadata translation and M3 plot splitting / story novelization / search routing
(DESIGN_AI_EXPERIENCE.md §1 & DESIGN_DATA_SCRAPER.md §6).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from server.config import ProxyRouter, mask_secret
from server.db.connection import DatabaseManager, utc_now_iso

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
MAX_INPUT_TOKENS_HARD = 25_000
MAX_OUTPUT_TOKENS_HARD = 4096


class LLMFuseTrippedError(RuntimeError):
    """Raised when one of the 7 hard LLM safety fuses blocks execution."""


class LLMInputTooLargeError(LLMFuseTrippedError):
    """A single request exceeds the input limit, not a global breaker."""


class LLMRefusalError(RuntimeError):
    """A completed request with a provider-declared refusal, not an empty draft."""


def _request_phase(task: str) -> str:
    return {"story_plan": "小说大纲", "story": "小说正文"}.get(normalize_task_slot(task), "模型请求")


# Response text can contain a copy of the input or even a credential. Only
# return allowlisted categories and actions to readers and the usage ledger.
_REJECTION_HINTS = {
    "context": "输入或预留的输出超出模型长度限制。请检查模型的上下文上限。",
    "model": "当前模型不可用。请在 AI 模型设置里刷新列表，核对所选模型和访问权限。",
    "quota": "服务商提示额度不足。请先核对该模型的可用额度。",
    "policy": "服务商的内容策略拒绝了这次请求。可以继续查看原有资料。",
    "account": "服务商拒绝了当前账号的访问。请在 AI 模型设置里检查连接和权限。",
    "tokens": "服务商不接受这次输出长度参数。请核对所选模型的输出限制。",
    "temperature": "服务商不接受当前温度设置。请在 AI 模型设置里核对该模型的温度。",
    "messages": "服务商不接受这次消息的角色或格式。请检查模型是否支持带系统消息的对话。",
    "format": "服务商未能解析这次请求。请核对接口是否兼容对话模型。",
    "empty": "服务商没有返回可用内容。请检查该模型的服务状态。",
    "parameter": "服务商不接受这次请求中的参数。请在 AI 模型设置里测试当前配置。",
    "upstream": "服务商暂时没有可用的模型线路。请稍后再试。",
    "unknown": "服务商拒绝了这次请求，具体原因未能确认。请稍后再试或检查模型连接。",
}


def _rejection(resp: httpx.Response) -> tuple[str, str]:
    """Classify locally, returning (safe category, explicitly unsupported switch)."""
    if len(resp.content) > 64 * 1024:
        return "unknown", ""
    try:
        obj = resp.json()
    except (ValueError, RecursionError):
        obj = resp.text[:512]
    if isinstance(obj, list):
        obj = obj[0] if obj else {}
    if isinstance(obj, dict):
        obj = obj.get("error") or obj.get("detail") or obj
    if isinstance(obj, list):
        obj = obj[0] if obj else {}
    fields = obj if isinstance(obj, dict) else {"message": obj}
    # Prefer a service's structured reason over prose. Its message can
    # quote a different field, a user excerpt, or a suggested workaround.
    code = fields.get("code") or fields.get("type")
    if isinstance(code, str):
        kind = {
            "content_policy_violation": "policy", "content_filter": "policy",
            "context_length_exceeded": "context", "empty_response": "empty",
            "insufficient_quota": "quota", "insufficient_balance": "quota",
            "model_not_found": "model", "model_not_available": "model",
            "model_not_allowed": "account", "invalid_api_key": "account",
            "all_fallbacks_failed": "upstream", "no_fallback_available": "upstream",
            "fallback_blocked_for_cache_consistency": "upstream",
            "invalid_json": "format", "invalid_json_schema": "format",
            "unsupported_input_modality": "messages",
        }.get(code.lower())
        if kind:
            return kind, ""
    param = fields.get("param")
    param = param.lower().strip() if isinstance(param, str) else ""
    if not param and isinstance(fields.get("loc"), list):
        parts = [v for v in fields["loc"] if isinstance(v, str) and v != "body"]
        param = parts[0].lower() if parts else ""
    parts = [str(fields[k])[:512] for k in ("code", "type", "status", "param", "message", "msg")
             if isinstance(fields.get(k), str)]
    msg = " ".join(parts).lower()
    # Treat a policy or billing refusal as final even if the message also
    # mentions a thinking model. Retrying that request cannot fix it.
    for kind, pattern in (
        ("policy", r"content[_ ](?:policy|filter)|safety[_ ](?:filter|policy)|moderation[_ ](?:blocked|error)|内容审核|敏感内容"),
        ("quota", r"insufficient[_ ](?:quota|balance|credit)|quota[_ ]exceeded|out of credits|余额不足|额度不足"),
        ("account", r"invalid[_ ]api[_ ]key|permission[_ ]denied|unauthori[sz]ed|access[_ ]denied|无权访问"),
        ("context", r"context[_ ]length|context window|prompt too long|too many input tokens|maximum context|上下文.{0,10}(超|长)"),
        ("upstream", r"no (?:available |eligible |healthy )?(?:providers?|endpoints?)|upstream[_ ]unavailable|无可用渠道"),
        ("model", r"model[_ ]not[_ ]found|(?:invalid|unknown|unsupported)[_ ]model|model.{0,90}(?:does not exist|not found|not available)|模型不存在"),
    ):
        if re.search(pattern, msg):
            return kind, ""
    unsupported = re.search(
        r"unknown[_ ](?:field|argument|parameter)|unrecognized|extra[_ ](?:inputs|fields|forbidden)|"
        r"not (?:supported|allowed|permitted|recognized)|does not support|unsupported|unexpected (?:keyword|field)|不支持|未知字段",
        msg,
    )
    if param:
        if param.startswith(("messages.", "messages[")) or param in ("role", "messages"):
            return "messages", ""
        if param in ("max_tokens", "max_output_tokens", "max_completion_tokens"):
            return "tokens", ""
        if param == "temperature":
            return "temperature", ""
        if param == "model":
            return "model", ""
        if unsupported and param in ("thinking", "reasoning_effort"):
            return "parameter", param
        return "parameter", ""
    # Free text must actually name the unsupported field. It is common for
    # an unrelated parameter to be rejected *while thinking is enabled*.
    message = fields.get("message") or fields.get("msg")
    if unsupported and isinstance(message, str) and len(message) <= 160:
        phrase = message.lower().strip().strip(".!。").translate(str.maketrans("", "", "'`\""))
        match = re.fullmatch(
            r"(?:unknown|unrecognized|unsupported|unexpected) (?:field|parameter|argument)[: ]+"
            r"(thinking|reasoning_effort)", phrase,
        ) or re.fullmatch(
            r"(?:the )?(?:parameter |field )?(thinking|reasoning_effort) (?:is )?not supported"
            r"(?: (?:for|by|with) this model)?", phrase,
        )
        if match:
            return "parameter", match.group(1)
    if re.search(r"\bmessages?(?:\[\d+\])?\.role\b", msg):
        return "messages", ""
    if "temperature" in msg:
        return "temperature", ""
    if re.search(r"\bmax_(?:completion_|output_)?tokens\b", msg):
        return "tokens", ""
    if unsupported or re.search(r"missing_required_parameter|invalid[_ ](?:parameter|argument)|参数错误", msg):
        return "parameter", ""
    return "unknown", ""


LLM_TASK_SLOTS = {
    "search": "语义搜片与意图理解",
    "translate": "标题简介补译与字幕精译",
    "plot_split": "剧情章节拆解与桥段打标",
    "story": "视觉小说 · 正文",
    "story_plan": "视觉小说 · 人物与大纲",
    "creator_norm": "创作者别名归一与噪声清洗",
    "vision": "剧照视觉理解（预留 · 当前走本机视觉模型）",
}
_TASK_ALIASES = {
    "smart_search": "search", "query_expand": "search",
    "translate_meta": "translate", "metadata_translate": "translate",
    "translate_subtitle": "translate", "subtitle_translate": "translate",
    "chapters": "plot_split", "analyze_chapters": "plot_split", "plot_split_backfill": "plot_split",
    "story_mode": "story", "story_script": "story", "story_novel": "story",
    "creator_normalize": "creator_norm", "still_tag": "vision", "vlm": "vision",
}


def normalize_task_slot(task_type: str) -> str:
    key = (task_type or "").strip().lower()
    return _TASK_ALIASES.get(key, key if key in LLM_TASK_SLOTS else "")


@dataclass
class LLMProfile:
    id: str = ""
    name: str = ""
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    model: str = ""
    temperature: float = 0.2
    disable_thinking: bool = True
    price_in_per_m: float = 0.27
    price_out_per_m: float = 1.10
    supports_vision: bool = False


def _provided_key(value: Any) -> str:
    key = str(value or "").strip()
    return "" if any(marker in key for marker in ("***", "...", "…", "•••")) else key


def _same_endpoint(left: str, right: str) -> bool:
    """Match the HTTP destination including any case-sensitive API path."""
    def endpoint(base):
        url = httpx.URL(str(base or "").strip().rstrip("/"))
        default = {"http": 80, "https": 443}.get(url.scheme)
        if not default or not url.host:
            raise ValueError("Missing HTTP endpoint")
        return url.copy_with(port=None) if url.port == default else url

    if left == right:
        return True
    try:
        return endpoint(left) == endpoint(right)
    except (ValueError, httpx.InvalidURL):
        return False


def endpoint_key(base, supplied, saved_base, saved_key):
    key = _provided_key(supplied)
    if key or not _same_endpoint(base, saved_base):
        return key
    return _provided_key(saved_key)


def _profile(data: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    fields = LLMProfile.__dataclass_fields__
    values = {k: v for src in (previous or {}, data) for k, v in src.items() if k in fields and v is not None}
    saved = previous or {}
    values["api_key"] = endpoint_key(values.get("base_url"), data.get("api_key"),
                                     saved.get("base_url"), saved.get("api_key"))
    for k in ("id", "name", "base_url", "api_key", "model"):
        values[k] = str(values.get(k) or "").strip()
    return asdict(LLMProfile(**values))


def _masked_profile(data: dict[str, Any]) -> dict[str, Any]:
    public = _profile(data)
    secret = public.pop("api_key")
    return {**public, "has_api_key": bool(secret), "api_key_masked": mask_secret(secret)}


def _valid_profile(p: dict[str, Any]) -> bool:
    try:
        url = urlsplit(p["base_url"])
        local = url.hostname in {"localhost", "127.0.0.1", "::1", "ollama", "host.docker.internal"} or url.port == 11434
        return bool(url.scheme in {"http", "https"} and url.hostname and p["model"] and (p["api_key"] or local))
    except ValueError:
        return False


def resolve_profile_for_task(cfg: LLMConfig, task_type: str) -> dict[str, Any]:
    slot = normalize_task_slot(task_type)
    if slot == "story_plan":
        # In particular, a user's choice of a local writer must not leak an
        # outline to a different global default. Fail closed on a broken override.
        target = cfg.task_routes.get(slot)
        if not target:
            return resolve_profile_for_task(cfg, "story")
        for item in cfg.profiles:
            if item.get("id") == target and _valid_profile(_profile(item)):
                return _profile(item)
        return {"base_url": "", "model": ""}
    for pid in (cfg.task_routes.get(slot) if slot else None, cfg.default_profile_id):
        if pid:
            for data in cfg.profiles:
                if data.get("id") == pid:
                    profile = _profile(data)
                    if _valid_profile(profile):
                        return profile
    # Legacy top-level endpoints may be unauthenticated, including on private networks.
    return {k: getattr(cfg, k) for k in LLMProfile.__dataclass_fields__ if hasattr(cfg, k)}


@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    model: str = "deepseek-chat"
    temperature: float = 0.2
    timeout_sec: float = 60.0
    disable_thinking: bool = True
    # Dual-pool daily token ceilings (Fuse #1)
    daily_light_token_limit: int = 100_000
    daily_backfill_token_limit: int = 200_000
    daily_backfill_item_limit: int = 20
    # Pricing per 1M tokens (USD) for transparent ledger
    price_in_per_m: float = 0.27
    price_out_per_m: float = 1.10
    # Optional running time window (e.g. 0-8 for overnight local Ollama; 0-0 = all day)
    window_start_hour: int = 0
    window_end_hour: int = 0
    window_weekday_all: bool = False
    paused: bool = False
    profiles: list[dict[str, Any]] = field(default_factory=list, repr=False)
    default_profile_id: str = ""
    task_routes: dict[str, str] = field(default_factory=dict)

    def masked_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "api_key_masked": mask_secret(self.api_key),
            "has_api_key": bool(self.api_key.strip()),
            "model": self.model,
            "temperature": self.temperature,
            "disable_thinking": self.disable_thinking,
            "daily_light_token_limit": self.daily_light_token_limit,
            "daily_backfill_token_limit": self.daily_backfill_token_limit,
            "daily_backfill_item_limit": self.daily_backfill_item_limit,
            "price_in_per_m": self.price_in_per_m,
            "price_out_per_m": self.price_out_per_m,
            "window_start_hour": self.window_start_hour,
            "window_end_hour": self.window_end_hour,
            "window_weekday_all": self.window_weekday_all,
            "paused": self.paused,
            "profiles": [_masked_profile(p) for p in self.profiles],
            "default_profile_id": self.default_profile_id,
            "task_routes": dict(self.task_routes),
            "task_slots": [{"key": k, "label": v} for k, v in LLM_TASK_SLOTS.items()],
        }


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    # Conservative estimate for CJK + ASCII mixed text
    return max(1, int(len(text) * 0.65))


def _response_tokens(usage, est_in: int, text: str) -> tuple[int, int]:
    """Keep reported zeroes. Some compatible endpoints only supply a total."""
    def count(field):
        value = usage.get(field) if isinstance(usage, dict) else None
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            return None
        try:
            tokens = int(value)
        except (TypeError, ValueError):
            return None
        return tokens if tokens >= 0 else None

    tok_in, tok_out = count("prompt_tokens"), count("completion_tokens")
    total = count("total_tokens")
    if tok_in is None:
        tok_in = est_in
        if total is not None:
            if tok_out is None:
                tok_in = min(est_in, total)
            elif total >= tok_out:
                tok_in = total - tok_out
    if tok_out is None:
        tok_out = total - tok_in if total is not None and total >= tok_in else estimate_tokens(text)
    return tok_in, tok_out


def in_time_window(cfg: LLMConfig, now: dt.datetime | None = None) -> bool:
    cur = now or dt.datetime.now()
    if cfg.window_start_hour == cfg.window_end_hour:
        return True
    if cfg.window_weekday_all and cur.weekday() < 5:
        return True
    h = cur.hour
    if cfg.window_start_hour < cfg.window_end_hour:
        return cfg.window_start_hour <= h < cfg.window_end_hour
    return h >= cfg.window_start_hour or h < cfg.window_end_hour


_LEGACY_BACKFILL = ("metadata_translate", "translate_meta", "plot_split", "plot_split_backfill",
                    "chapters", "analyze_chapters", "creator_norm", "creator_normalize")


class LLMCore:
    """Enforces all 7 hard fuses around every OpenAI-compatible chat completion call."""

    def __init__(
        self,
        db: DatabaseManager,
        proxy_router: ProxyRouter,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.proxy_router = proxy_router
        self._transport = transport
        # Fuse #6: strict serial concurrency = 1
        self._serial_lock = threading.Lock()
        self._consecutive_errors = 0
        self._circuit_tripped = False
        self._trip_reason = ""
        self._no_thinking_endpoints: set[tuple[str, str]] = set()
        self.cfg = self._load_config()

    def _load_config(self) -> LLMConfig:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_config'").fetchone()
        if not row:
            return LLMConfig()
        try:
            d = json.loads(row["value_json"])
            d["api_key"] = _provided_key(d.get("api_key"))
            return LLMConfig(**{k: v for k, v in d.items() if k in LLMConfig.__dataclass_fields__})
        except Exception:
            return LLMConfig()

    def is_configured(self, task_type: str = "") -> bool:
        p = resolve_profile_for_task(self.cfg, task_type)
        return bool(p["base_url"].strip() and p["model"].strip())

    def available_tasks(self) -> dict[str, bool]:
        """Read-only capability check. Do not probe providers or expose configuration."""
        slots = ("translate", "plot_split", "story", "search")
        ready = {slot: False for slot in (*slots, "backfill")}
        if self.cfg.paused or self._circuit_tripped:
            return ready
        for slot in slots:
            ready[slot] = self.is_configured(slot)
        if any(ready.values()):
            for pool, tasks in (("backfill", ("translate", "plot_split")), ("light", ("story", "search"))):
                usage = self.today_usage(pool)
                if usage["tok_total"] >= usage["token_limit"] or (
                    pool == "backfill" and usage["items_count"] >= self.cfg.daily_backfill_item_limit
                ):
                    for task in tasks:
                        ready[task] = False
            ready["backfill"] = in_time_window(self.cfg) and (ready["translate"] or ready["plot_split"])
        return ready

    def update_config(self, patch: dict[str, Any]) -> LLMConfig:
        current = self.cfg
        values = asdict(current)
        values.update({k: v for k, v in patch.items() if k in values and v is not None})
        values["base_url"] = values["base_url"].strip()
        values["api_key"] = endpoint_key(values["base_url"], patch.get("api_key"), current.base_url, current.api_key)
        return self.save_config(LLMConfig(**values))

    def save_config(self, cfg: LLMConfig | dict[str, Any]) -> LLMConfig:
        if isinstance(cfg, dict):
            return self.update_config(cfg)
        previous = {p["id"]: p for p in self.cfg.profiles if p.get("id")}
        profiles = []
        ids = set()
        for data in cfg.profiles:
            pid = str(data.get("id") or "").strip()
            if not pid or pid in ids:
                raise ValueError("每个模型配置需要唯一且非空的 ID。")
            ids.add(pid)
            profile = _profile(data, previous.get(pid))
            for key in ("temperature", "price_in_per_m", "price_out_per_m"):
                profile[key] = float(profile[key])
                if not math.isfinite(profile[key]) or profile[key] < 0:
                    raise ValueError("温度和价格必须为非负数。")
            profiles.append(profile)
        cfg.profiles = profiles
        payload = {k: getattr(cfg, k) for k in LLMConfig.__dataclass_fields__}
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('llm_config', ?, 1, ?)",
                (json.dumps(payload, ensure_ascii=False), utc_now_iso()),
            )
        self.cfg = cfg
        # A saved profile can switch a proxy or service account even when
        # the visible endpoint and model are unchanged.
        self._no_thinking_endpoints.clear()
        if not cfg.paused:
            from server.ai.idle import clear_track_alert
            clear_track_alert(self.db)
        return cfg

    def list_profiles(self) -> list[dict[str, Any]]:
        """List saved LLM provider profiles (with masked API keys, P0-9)."""
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_profiles'").fetchone()
        raw = json.loads(row["value_json"] or "{}") if row else {}
        out: list[dict[str, Any]] = []
        for name, p in sorted(raw.items()):
            if not isinstance(p, dict):
                continue
            secret = _provided_key(p.get("api_key"))
            out.append({
                "name": name,
                "base_url": str(p.get("base_url") or ""),
                "model": str(p.get("model") or ""),
                "api_key_masked": mask_secret(secret),
                "has_api_key": bool(secret),
                "disable_thinking": bool(p.get("disable_thinking", True)),
                "active": (
                    _same_endpoint(p.get("base_url", ""), self.cfg.base_url)
                    and str(p.get("model") or "") == self.cfg.model
                ),
            })
        return out

    def save_profile(self, name: str, profile: dict[str, Any], *, activate: bool = False) -> dict[str, Any]:
        key = (name or "").strip()[:64]
        if not key:
            raise ValueError("Profile 名称不能为空")
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_profiles'").fetchone()
            raw = json.loads(row["value_json"] or "{}") if row else {}
            prev = raw.get(key) if isinstance(raw.get(key), dict) else {}
            merged = dict(prev)
            for fk in LLMConfig.__dataclass_fields__:
                if fk in ("profiles", "default_profile_id", "task_routes"):
                    continue
                if fk in profile and profile[fk] is not None:
                    merged[fk] = profile[fk]
            if "base_url" not in merged and _provided_key(profile.get("api_key")):
                merged["base_url"] = self.cfg.base_url
            merged["api_key"] = endpoint_key(merged.get("base_url"), profile.get("api_key"),
                                              prev.get("base_url"), prev.get("api_key"))
            raw[key] = merged
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('llm_profiles', ?, 1, ?)",
                (json.dumps(raw, ensure_ascii=False), utc_now_iso()),
            )
        if activate:
            self.activate_profile(key)
        return {"ok": True, "name": key, "items": self.list_profiles()}

    def activate_profile(self, name: str) -> dict[str, Any]:
        key = (name or "").strip()
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_profiles'").fetchone()
        raw = json.loads(row["value_json"] or "{}") if row else {}
        prof = raw.get(key)
        if not isinstance(prof, dict):
            raise FileNotFoundError(f"未找到名为 {key} 的 LLM Profile")
        # Legacy model-only snapshots do not establish a destination for a secret.
        if not prof.get("base_url"):
            prof.pop("api_key", None)
        self.update_config(prof)
        self.reset_breaker()
        return {"ok": True, "active": key, "items": self.list_profiles()}

    def delete_profile(self, name: str) -> dict[str, Any]:
        key = (name or "").strip()
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_profiles'").fetchone()
            raw = json.loads(row["value_json"] or "{}") if row else {}
            existed = key in raw
            raw.pop(key, None)
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('llm_profiles', ?, 1, ?)",
                (json.dumps(raw, ensure_ascii=False), utc_now_iso()),
            )
        return {"ok": True, "deleted": existed, "items": self.list_profiles()}

    def reset_breaker(self) -> None:
        self._no_thinking_endpoints.clear()
        self._consecutive_errors = 0
        self._circuit_tripped = False
        self._trip_reason = ""
        from server.ai.idle import clear_track_alert
        clear_track_alert(self.db)

    def set_paused(self, paused: bool) -> None:
        self.cfg.paused = paused
        self.save_config(self.cfg)

    def today_usage(self, pool: str = "backfill") -> dict[str, Any]:
        today_prefix = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        return self._daily_ledger(pool, today_prefix)[0]

    def _daily_ledger(self, pool, today_prefix):
        # Old entries (and normal routes) keep their historical task classification.
        # A cross-pool call has an explicit prefix and keeps the original task name.
        task_filter = f"""(CASE WHEN note GLOB 'pool:backfill|*' THEN 'backfill'
                           WHEN note GLOB 'pool:light|*' THEN 'light'
                           WHEN task_type IN {_LEGACY_BACKFILL} THEN 'backfill'
                           ELSE 'light' END) = ?"""
        with self.db.user_db() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS calls, COALESCE(SUM(tok_in),0) AS tok_in, "
                f"COALESCE(SUM(tok_out),0) AS tok_out, COALESCE(SUM(cost),0) AS cost "
                f"FROM llm_usage_log WHERE created_at LIKE ? AND {task_filter}",
                (f"{today_prefix}%", pool),
            ).fetchone()
            ok_rows = conn.execute(
                f"SELECT id, note FROM llm_usage_log WHERE created_at LIKE ? AND {task_filter} AND status = 'ok'",
                (f"{today_prefix}%", pool),
            ).fetchall()
        # P1-3: Count distinct canonical_key items (falling back to unique ok calls when untagged)
        distinct_items: set[str] = set()
        for r in ok_rows:
            note = str(r["note"] or "")
            if note.startswith("pool:"):
                note = note.partition("|")[2]
            if note.startswith("ck:"):
                distinct_items.add(note.split("|", 1)[0])
            else:
                distinct_items.add(f"call:{r['id']}")
        tok_total = int(row["tok_in"]) + int(row["tok_out"])
        cost = round(float(row["cost"]), 6)
        limit = self.cfg.daily_backfill_token_limit if pool == "backfill" else self.cfg.daily_light_token_limit
        return {
            "pool": pool,
            "calls": int(row["calls"]),
            "items_count": len(distinct_items),
            "item_limit": self.cfg.daily_backfill_item_limit if pool == "backfill" else 0,
            "tok_in": int(row["tok_in"]),
            "tok_out": int(row["tok_out"]),
            "tok_total": tok_total,
            "tokens": tok_total,
            "token_limit": limit,
            "cost_usd": cost,
            "cost": cost,
        }, distinct_items

    def usage_summary(self) -> dict[str, Any]:
        with self.db.user_db() as conn:
            rows = conn.execute(
                "SELECT task_type, COUNT(*) AS calls, COALESCE(SUM(tok_in),0) AS tok_in, "
                "COALESCE(SUM(tok_out),0) AS tok_out, COALESCE(SUM(cost),0) AS cost "
                "FROM llm_usage_log GROUP BY task_type ORDER BY task_type"
            ).fetchall()
        return {
            "paused": self.cfg.paused,
            "circuit_tripped": self._circuit_tripped,
            "trip_reason": self._trip_reason,
            "in_time_window": in_time_window(self.cfg),
            "today_light_pool": self.today_usage("light"),
            "today_backfill_pool": self.today_usage("backfill"),
            "by_task_type": [dict(r) for r in rows],
        }

    def today_user_cost_usd(self, user_id: int) -> float:
        today_prefix = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost), 0) AS cost FROM llm_usage_log WHERE user_id = ? AND created_at LIKE ?",
                (int(user_id), f"{today_prefix}%"),
            ).fetchone()
        return round(float(row["cost"] or 0.0), 6) if row else 0.0

    def _log_usage(
        self, task_type: str, tok_in: int, tok_out: int, status: str, note: str = "", *, user_id: int = 1,
        profile: dict[str, Any] | None = None, pool: str | None = None,
    ) -> float:
        if pool and pool != ("backfill" if task_type in _LEGACY_BACKFILL else "light"):
            note = f"pool:{pool}|{note}"
        profile = profile or resolve_profile_for_task(self.cfg, task_type)
        cost = (tok_in * profile["price_in_per_m"] + tok_out * profile["price_out_per_m"]) / 1_000_000
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO llm_usage_log(user_id, task_type, model, tok_in, tok_out, cost, status, note, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (int(user_id), task_type, profile["model"], tok_in, tok_out, round(cost, 6), status, note[:200], utc_now_iso()),
            )
        return cost

    def _post_chat(self, profile: dict[str, Any], body: dict[str, Any], timeout: float) -> httpx.Response:
        base = profile["base_url"].rstrip("/")
        signature = (base, profile["model"])
        base_low = base.lower()
        # Only inject DeepSeek/Volcengine-style `thinking` toggle on endpoints that support it;
        # Google Gemini / OpenAI / OpenRouter reject unknown `thinking` keys.
        skip_thinking = any(
            host in base_low
            for host in ("generativelanguage.googleapis.com", "api.openai.com", "openrouter.ai", "api.anthropic.com")
        )
        if profile["disable_thinking"] and signature not in self._no_thinking_endpoints:
            if "generativelanguage.googleapis.com" in base_low:
                body["reasoning_effort"] = "none"
            elif not skip_thinking:
                body["thinking"] = {"type": "disabled"}
        url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if profile["api_key"].strip():
            headers["Authorization"] = f"Bearer {profile['api_key'].strip()}"
        _, proxy = self.proxy_router.resolve(url, channel="ai_proxy")
        kwargs: dict[str, Any] = {"timeout": timeout, "trust_env": False}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy
        with httpx.Client(**kwargs) as client:
            def send(payload):
                if self.cfg.paused:
                    raise LLMFuseTrippedError("LLM 调度已处于紧急暂停状态，请在设置中恢复后再运行。")
                return client.post(url, headers=headers, json=payload)

            resp = send(body)
            if resp.status_code == 400 and ("thinking" in body or "reasoning_effort" in body):
                _, switch = _rejection(resp)
                if switch and switch in body:
                    # Keep the compatibility retry only for a rejected optional
                    # field. Don't resend unrelated requests or cache a guess.
                    fallback = {k: v for k, v in body.items() if k != switch}
                    resp = send(fallback)
                    if resp.is_success:
                        self._no_thinking_endpoints.add(signature)
            return resp

    def _post_chat_bounded(self, profile: dict[str, Any], body: dict[str, Any], timeout: float) -> httpx.Response:
        """A cancellable wall-clock deadline for short interactive drafts; no retry."""
        url = profile["base_url"].rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if profile["api_key"].strip():
            headers["Authorization"] = "Bearer " + profile["api_key"].strip()
        _, proxy = self.proxy_router.resolve(url, channel="ai_proxy")
        kwargs: dict[str, Any] = {"timeout": timeout, "trust_env": False}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy

        async def send():
            async with httpx.AsyncClient(**kwargs) as client:
                return await asyncio.wait_for(client.post(url, headers=headers, json=body), timeout=timeout)
        try:
            return asyncio.run(send())
        except TimeoutError as exc:
            raise httpx.TimeoutException("模型请求超时") from exc

    @staticmethod
    def _extract_error_detail(resp: httpx.Response, secret: str) -> str:
        msg = ""
        try:
            data = resp.json()
            if isinstance(data, list) and data and isinstance(data[0], dict):
                data = data[0]
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    msg = str(err.get("message") or err.get("status") or "").strip()
                elif isinstance(err, str):
                    msg = err.strip()
                elif isinstance(data.get("message"), str):
                    msg = data["message"].strip()
        except Exception:
            msg = ""
        if msg and secret:
            msg = msg.replace(secret, "***")
        return msg[:180]

    def _probe_available_models(self, profile: dict[str, Any], *, limit: int = 40) -> tuple[list[str], str]:
        base = profile["base_url"].rstrip("/")
        url = f"{base}/models"
        secret = profile["api_key"].strip()
        headers = {"Authorization": f"Bearer {secret}"} if secret else {}
        _, proxy = self.proxy_router.resolve(url, channel="ai_proxy")
        kwargs: dict[str, Any] = {"timeout": 8.0, "trust_env": False}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy
        try:
            with httpx.Client(**kwargs) as client:
                r = client.get(url, headers=headers)
            if not r.is_success:
                detail = self._extract_error_detail(r, secret)
                return [], f"HTTP {r.status_code}" + (f"：{detail}" if detail else "")
            body = r.json()
            rows = body.get("data") if isinstance(body, dict) else (body if isinstance(body, list) else [])
            raw_ids: list[str] = []
            seen: set[str] = set()
            skip_kw = ("embedding", "embed-", "imagen", "veo-", "tts", "audio", "whisper", "moderation", "aqa", "bison", "gecko", "lyria", "robotics")
            for row in rows or []:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                mid = str(row["id"]).strip().removeprefix("models/")
                low = mid.lower()
                if not mid or mid in seen or any(sk in low for sk in skip_kw):
                    continue
                seen.add(mid)
                raw_ids.append(mid)

            def _rank(m: str) -> tuple[int, float, str]:
                low = m.lower()
                is_latest = 0 if low.endswith("-latest") else 1
                ver_m = re.search(r"(?:gemini|gpt|deepseek|claude|qwen)[^\d]*(\d+(?:\.\d+)?)", low)
                ver = float(ver_m.group(1)) if ver_m else 0.0
                # Higher version first, then -latest aliases, then non-preview/exp before preview
                preview_pen = 1 if any(k in low for k in ("preview", "exp", "001")) else 0
                return (preview_pen if is_latest else 0, -ver, m)

            raw_ids.sort(key=_rank)
            return raw_ids[:limit], ""
        except Exception:
            return [], "无法连接模型列表接口，请检查网络或代理。"

    def _probe_profile(self, profile_id: str, draft: dict[str, Any] | None) -> dict[str, Any]:
        """Use one configuration snapshot for both destination and credential."""
        cfg = self.cfg
        draft = draft or {}
        pid = profile_id or draft.get("id")
        saved = None
        if pid:
            saved = next((p for p in cfg.profiles if p.get("id") == pid), None)
        elif not draft:
            saved = resolve_profile_for_task(cfg, "")
        elif draft.get("base_url") and _same_endpoint(draft["base_url"], cfg.base_url):
            # The global editor tests the top-level account, even when a different
            # task profile is the default for background work.
            saved = {"base_url": cfg.base_url, "model": cfg.model, "api_key": cfg.api_key}
        return _profile(draft, saved)

    def list_models(self, profile_id: str = "", draft: dict[str, Any] | None = None) -> dict[str, Any]:
        """Fetch live chat-capable model IDs from `{base_url}/models` for the given profile or draft."""
        profile = self._probe_profile(profile_id, draft)
        if not profile["base_url"].strip():
            return {"ok": False, "models": [], "error": "请先选择服务商或填写接口地址。"}
        models, err = self._probe_available_models(profile, limit=50)
        return {"ok": bool(models) and not err, "models": models, "error": err}

    def test_profile(self, profile_id: str = "", draft: dict[str, Any] | None = None) -> dict[str, Any]:
        """Test the requested endpoint only. A draft must never change saved routes or the breaker."""
        profile = self._probe_profile(profile_id, draft)
        result: dict[str, Any] = {"ok": False, "model": profile["model"], "latency_ms": 0, "error": "", "available_models": []}
        if not _valid_profile(profile):
            return {**result, "error": "请检查模型配置、接口地址和密钥。"}
        body = {"model": profile["model"], "temperature": profile["temperature"], "max_tokens": 8,
                "messages": [{"role": "user", "content": "Reply OK"}]}
        start = time.perf_counter()
        try:
            with self._serial_lock:
                response = self._post_chat(profile, body, 10.0)
            if not response.is_success:
                detail = self._extract_error_detail(response, profile["api_key"].strip())
                hint = ""
                if response.status_code in (400, 404):
                    avail, _ = self._probe_available_models(profile, limit=40)
                    result["available_models"] = avail
                    if avail:
                        hint = f"（已自动拉取可用模型，如：{', '.join(avail[:4])}，请直接在上方下拉框选择）"
                if detail:
                    result["error"] = f"模型测试失败（HTTP {response.status_code}：{detail}）{hint}"
                else:
                    result["error"] = f"模型测试失败（HTTP {response.status_code}），请检查模型名、服务地址或权限。{hint}"
            elif isinstance(response.json()["choices"][0]["message"], dict):
                result["ok"] = True
            else:
                result["error"] = "模型未返回消息，请检查接口兼容性。"
        except LLMFuseTrippedError as exc:
            result["error"] = str(exc)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, httpx.InvalidURL):
            result["error"] = "无法获取模型回复，请检查网络、代理和接口格式。"
        result["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
        return result

    @contextmanager
    def _chat_slot(self, *, interactive_search: bool):
        # A search already has local results. Never queue it behind a long
        # backfill or cancel that work to make room.
        if not self._serial_lock.acquire(blocking=not interactive_search):
            raise LLMFuseTrippedError("模型正在处理其他内容，先保留本地匹配。")
        try:
            yield
        finally:
            self._serial_lock.release()

    def chat_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task_type: str = "metadata_translate",
        pool: str = "backfill",
        max_tokens: int = 1024,
        ignore_window: bool = False,
        item_key: str = "",
        user_id: int = 1,
        deadline_sec: float | None = None,
    ) -> dict[str, Any]:
        if pool not in ("backfill", "light"):
            raise ValueError("无效的模型额度池。")
        # Fuse #7: emergency pause
        if self.cfg.paused:
            raise LLMFuseTrippedError("LLM 调度已处于紧急暂停状态，请在设置中恢复后再运行。")
        # Fuse #3: circuit breaker already tripped
        if self._circuit_tripped:
            raise LLMFuseTrippedError(f"LLM 熔断器已触发停机：{self._trip_reason}")
        profile = resolve_profile_for_task(self.cfg, task_type)
        if task_type == "story_plan" and not profile["base_url"]:
            raise LLMFuseTrippedError("大纲模型不可用，请在模型设置中检查方案，或让大纲跟随正文。")
        if not profile["base_url"].strip():
            raise LLMFuseTrippedError("尚未配置 LLM 接口地址（base_url）。")
        if not profile["model"].strip():
            raise LLMFuseTrippedError("请在设置中填写模型名称。")
        if not ignore_window and not in_time_window(self.cfg):
            raise LLMFuseTrippedError(
                f"当前不在允许运行时间窗（{self.cfg.window_start_hour:02d}:00-{self.cfg.window_end_hour:02d}:00）内。"
            )

        # Fuse #5: hard input token limit
        est_in = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        if est_in > MAX_INPUT_TOKENS_HARD:
            raise LLMInputTooLargeError(f"输入预估 {est_in} tokens 超过单次硬上限 {MAX_INPUT_TOKENS_HARD}，已跳过。")

        # Limit the output and request reasoning-off when supported. A generic
        # 400 is never sufficient evidence to change that setting or retry.
        capped_max = min(max(64, int(max_tokens)), MAX_OUTPUT_TOKENS_HARD)
        body: dict[str, Any] = {
            "model": profile["model"],
            "temperature": profile["temperature"],
            "max_tokens": capped_max,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        # Fuse #6: strict serial concurrency = 1
        search = task_type == "smart_search"
        with self._chat_slot(interactive_search=search or deadline_sec is not None):
            if self.cfg.paused:
                raise LLMFuseTrippedError("LLM 调度已处于紧急暂停状态，请在设置中恢复后再运行。")
            if self._circuit_tripped:
                raise LLMFuseTrippedError(f"LLM 熔断器已触发停机：{self._trip_reason}")
            # Fuse #1: dual-pool daily budget ceiling (count deduplicated canonical_key items!)
            today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            usage, counted = self._daily_ledger(pool, today)
            if usage["tok_total"] >= usage["token_limit"]:
                raise LLMFuseTrippedError(
                    f"今日 {pool} 池额度已触顶（{usage['tok_total']}/{usage['token_limit']} tokens），自动挂起保护。"
                )
            remaining = usage["token_limit"] - usage["tok_total"]
            if est_in >= remaining:
                raise LLMFuseTrippedError("今日剩余 token 额度不足以发起请求。")
            body["max_tokens"] = min(body["max_tokens"], remaining - est_in)
            if pool == "backfill" and usage["items_count"] >= self.cfg.daily_backfill_item_limit:
                if not item_key or f"ck:{item_key}" not in counted:
                    raise LLMFuseTrippedError(
                        f"今日批量回填影片数已达上限（{usage['items_count']}/{self.cfg.daily_backfill_item_limit}），自动挂起。"
                    )

            try:
                if deadline_sec is not None:
                    resp = self._post_chat_bounded(profile, body, max(.1, min(float(deadline_sec), 6.0, self.cfg.timeout_sec)))
                else:
                    resp = self._post_chat(profile, body, min(9.5, self.cfg.timeout_sec) if search else self.cfg.timeout_sec)
            except httpx.HTTPError as exc:
                self._handle_transient_error(task_type, est_in, "network error", user_id=user_id, profile=profile, pool=pool)
                raise LLMFuseTrippedError("模型请求未能完成，请检查服务连接或代理后重试。") from exc

            # Fuse #3: 401/402/403 -> immediate global trip on strike 1 (0 retries!)
            if resp.status_code in (401, 402, 403):
                self._circuit_tripped = True
                self._trip_reason = f"鉴权或余额异常 HTTP {resp.status_code}，已立即全局停机（0 重试）"
                self._log_usage(task_type, est_in, 0, f"http_{resp.status_code}", self._trip_reason, user_id=user_id, profile=profile, pool=pool)
                raise LLMFuseTrippedError(self._trip_reason)

            if resp.status_code in (400, 422):
                category, _ = _rejection(resp)
                code = f"HTTP {resp.status_code}"
                phase = _request_phase(task_type)
                self._handle_transient_error(task_type, est_in, f"{code} {category}", user_id=user_id, profile=profile, pool=pool)
                hint = _REJECTION_HINTS[category]
                if self._circuit_tripped:
                    hint += " 连续异常后已暂停，请在 AI 模型设置里检查后恢复。"
                raise LLMFuseTrippedError(f"{phase}未完成（{code}）。{hint}")
            if resp.status_code >= 400:
                self._handle_transient_error(task_type, est_in, f"HTTP {resp.status_code}", user_id=user_id, profile=profile, pool=pool)
                raise LLMFuseTrippedError(f"LLM 返回错误 HTTP {resp.status_code}")

            try:
                data = resp.json()
                choice = data["choices"][0]
                finish = str(choice.get("finish_reason") or "").lower()
                blocked = finish in {"content_filter", "safety", "prohibited_content", "recitation", "blocklist"}
                refusal = (choice.get("message") or {}).get("refusal") if not blocked else None
                if refusal is True or (isinstance(refusal, str) and refusal.strip()):
                    blocked, finish = True, "refusal"
                raw_text = "" if blocked else str(choice["message"]["content"] or "")
            except Exception as exc:
                self._handle_transient_error(task_type, est_in, "malformed response", user_id=user_id, profile=profile, pool=pool)
                raise LLMFuseTrippedError("模型返回格式异常，请在 AI 模型设置里核对接口兼容性。") from exc

            clean_text = THINK_TAG_RE.sub("", raw_text).strip()
            tok_in, tok_out = _response_tokens(data.get("usage"), est_in, clean_text)
            if blocked:
                self._log_usage(task_type, tok_in, tok_out, "error", finish, user_id=user_id, profile=profile, pool=pool)
                reason = ("模型明确拒绝了这次请求，未说明可确认的原因。" if finish == "refusal"
                          else "服务商返回了内容安全策略拦截标记。")
                raise LLMRefusalError(f"{_request_phase(task_type)}未完成。{reason}可以继续查看原有资料。")

            self._consecutive_errors = 0
            note_tag = f"ck:{item_key}" if item_key else ""
            cost = self._log_usage(task_type, tok_in, tok_out, "ok", note_tag, user_id=user_id, profile=profile, pool=pool)
            return {
                "text": clean_text,
                **({"truncated": finish in {"length", "max_tokens", "max_output_tokens"},
                    "normal_stop": finish in {"stop", "end_turn"}}
                   if task_type == "story_novel" else {}),
                "tok_in": tok_in,
                "tok_out": tok_out,
                "cost_usd": cost,
                "model": profile["model"],
            }

    def _handle_transient_error(
        self, task_type: str, est_in: int, reason: str, *, user_id: int, profile: dict[str, Any], pool: str,
    ) -> None:
        self._consecutive_errors += 1
        if self._consecutive_errors >= 3:
            self._circuit_tripped = True
            self._trip_reason = f"连续 3 次异常触发三振熔断：{reason}"
        self._log_usage(task_type, est_in, 0, "error", reason, user_id=user_id, profile=profile, pool=pool)
