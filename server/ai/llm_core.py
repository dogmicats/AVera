"""Unified LLM Core with 7 Hard Fuses, Dual-Pool Daily Budgets, Time Window & Cost Ledger.

Shared across M2 metadata translation and M3 plot splitting / story novelization / search routing
(DESIGN_AI_EXPERIENCE.md §1 & DESIGN_DATA_SCRAPER.md §6).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any

import httpx

from server.config import ProxyRouter, mask_secret
from server.db.connection import DatabaseManager, utc_now_iso

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
MAX_INPUT_TOKENS_HARD = 25_000
MAX_OUTPUT_TOKENS_HARD = 2048


class LLMFuseTrippedError(RuntimeError):
    """Raised when one of the 7 hard LLM safety fuses blocks execution."""


@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = ""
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
        }


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    # Conservative estimate for CJK + ASCII mixed text
    return max(1, int(len(text) * 0.65))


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
        self.cfg = self._load_config()

    def _load_config(self) -> LLMConfig:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key = 'llm_config'").fetchone()
        if not row:
            return LLMConfig()
        try:
            d = json.loads(row["value_json"])
            return LLMConfig(**{k: v for k, v in d.items() if k in LLMConfig.__dataclass_fields__})
        except Exception:
            return LLMConfig()

    def save_config(self, cfg: LLMConfig) -> LLMConfig:
        self.cfg = cfg
        payload = {k: getattr(cfg, k) for k in LLMConfig.__dataclass_fields__}
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('llm_config', ?, 1, ?)",
                (json.dumps(payload, ensure_ascii=False), utc_now_iso()),
            )
        return cfg

    def reset_breaker(self) -> None:
        self._consecutive_errors = 0
        self._circuit_tripped = False
        self._trip_reason = ""

    def set_paused(self, paused: bool) -> None:
        self.cfg.paused = paused
        self.save_config(self.cfg)

    def today_usage(self, pool: str = "backfill") -> dict[str, Any]:
        today_prefix = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        task_filter = (
            "task_type IN ('metadata_translate', 'plot_split', 'plot_split_backfill')"
            if pool == "backfill"
            else "task_type NOT IN ('metadata_translate', 'plot_split', 'plot_split_backfill')"
        )
        with self.db.user_db() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS calls, COALESCE(SUM(tok_in),0) AS tok_in, "
                f"COALESCE(SUM(tok_out),0) AS tok_out, COALESCE(SUM(cost),0) AS cost "
                f"FROM llm_usage_log WHERE created_at LIKE ? AND {task_filter}",
                (f"{today_prefix}%",),
            ).fetchone()
        tok_total = int(row["tok_in"]) + int(row["tok_out"])
        limit = self.cfg.daily_backfill_token_limit if pool == "backfill" else self.cfg.daily_light_token_limit
        return {
            "pool": pool,
            "calls": int(row["calls"]),
            "tok_in": int(row["tok_in"]),
            "tok_out": int(row["tok_out"]),
            "tok_total": tok_total,
            "token_limit": limit,
            "cost_usd": round(float(row["cost"]), 6),
        }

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

    def _log_usage(self, task_type: str, tok_in: int, tok_out: int, status: str, note: str = "") -> float:
        cost = (tok_in / 1_000_000.0) * self.cfg.price_in_per_m + (tok_out / 1_000_000.0) * self.cfg.price_out_per_m
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO llm_usage_log(task_type, model, tok_in, tok_out, cost, status, note, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (task_type, self.cfg.model, tok_in, tok_out, round(cost, 6), status, note[:200], utc_now_iso()),
            )
        return cost

    def chat_complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        task_type: str = "metadata_translate",
        pool: str = "backfill",
        max_tokens: int = 1024,
        ignore_window: bool = False,
    ) -> dict[str, Any]:
        # Fuse #7: emergency pause
        if self.cfg.paused:
            raise LLMFuseTrippedError("LLM 调度已处于紧急暂停状态，请在设置中恢复后再运行。")
        # Fuse #3: circuit breaker already tripped
        if self._circuit_tripped:
            raise LLMFuseTrippedError(f"LLM 熔断器已触发停机：{self._trip_reason}")
        if not self.cfg.base_url.strip():
            raise LLMFuseTrippedError("尚未配置 LLM 接口地址（base_url）。")
        if not ignore_window and not in_time_window(self.cfg):
            raise LLMFuseTrippedError(
                f"当前不在允许运行时间窗（{self.cfg.window_start_hour:02d}:00-{self.cfg.window_end_hour:02d}:00）内。"
            )

        # Fuse #5: hard input token limit
        est_in = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        if est_in > MAX_INPUT_TOKENS_HARD:
            raise LLMFuseTrippedError(f"输入预估 {est_in} tokens 超过单次硬上限 {MAX_INPUT_TOKENS_HARD}，已跳过。")

        # Fuse #1: dual-pool daily budget ceiling
        usage = self.today_usage(pool)
        if usage["tok_total"] >= usage["token_limit"]:
            raise LLMFuseTrippedError(
                f"今日 {pool} 池额度已触顶（{usage['tok_total']}/{usage['token_limit']} tokens），自动挂起保护。"
            )
        if pool == "backfill" and usage["calls"] >= self.cfg.daily_backfill_item_limit:
            raise LLMFuseTrippedError(
                f"今日批量回填次数已达上限（{usage['calls']}/{self.cfg.daily_backfill_item_limit}），自动挂起。"
            )

        # Fuse #2: cap max_tokens <= 2048 & disable reasoning thinking
        capped_max = min(max(64, int(max_tokens)), MAX_OUTPUT_TOKENS_HARD)
        body: dict[str, Any] = {
            "model": self.cfg.model,
            "temperature": self.cfg.temperature,
            "max_tokens": capped_max,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.cfg.disable_thinking:
            body["thinking"] = {"type": "disabled"}

        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.cfg.api_key.strip():
            headers["Authorization"] = f"Bearer {self.cfg.api_key.strip()}"

        _ch, proxy = self.proxy_router.resolve(url, channel="ai_proxy")
        client_kwargs: dict[str, Any] = {"timeout": self.cfg.timeout_sec}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        elif proxy:
            client_kwargs["proxy"] = proxy

        # Fuse #6: strict serial concurrency = 1
        with self._serial_lock:
            try:
                with httpx.Client(**client_kwargs) as client:
                    resp = client.post(url, headers=headers, json=body)
            except httpx.HTTPError as exc:
                self._handle_transient_error(task_type, est_in, f"Network error: {exc}")
                raise LLMFuseTrippedError(f"LLM 请求网络异常：{exc}") from exc

            # Fuse #3: 401/402/403 -> immediate global trip on strike 1 (0 retries!)
            if resp.status_code in (401, 402, 403):
                self._circuit_tripped = True
                self._trip_reason = f"鉴权或余额异常 HTTP {resp.status_code}，已立即全局停机（0 重试）"
                self._log_usage(task_type, est_in, 0, f"http_{resp.status_code}", self._trip_reason)
                raise LLMFuseTrippedError(self._trip_reason)

            if resp.status_code >= 400:
                self._handle_transient_error(task_type, est_in, f"HTTP {resp.status_code}")
                raise LLMFuseTrippedError(f"LLM 返回错误 HTTP {resp.status_code}")

            try:
                data = resp.json()
                raw_text = str(data["choices"][0]["message"]["content"] or "")
            except Exception as exc:
                self._handle_transient_error(task_type, est_in, f"Malformed JSON: {exc}")
                raise LLMFuseTrippedError(f"LLM 响应格式异常：{exc}") from exc

            clean_text = THINK_TAG_RE.sub("", raw_text).strip()
            u = data.get("usage") or {}
            tok_in = int(u.get("prompt_tokens") or est_in)
            tok_out = int(u.get("completion_tokens") or estimate_tokens(clean_text))
            self._consecutive_errors = 0
            cost = self._log_usage(task_type, tok_in, tok_out, "ok")
            return {
                "text": clean_text,
                "tok_in": tok_in,
                "tok_out": tok_out,
                "cost_usd": cost,
            }

    def _handle_transient_error(self, task_type: str, est_in: int, reason: str) -> None:
        self._consecutive_errors += 1
        if self._consecutive_errors >= 3:
            self._circuit_tripped = True
            self._trip_reason = f"连续 3 次异常触发三振熔断：{reason}"
        self._log_usage(task_type, est_in, 0, "error", reason)
