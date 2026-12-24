"""LLM Metadata Backfill Translator inheriting legacy translate-backfill heuristics (DESIGN_DATA_SCRAPER.md §6)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Any, Callable

import httpx

from server.ai.idle import idle_stats, llm_gate
from server.cache import TTLCache
from server.media.classifier import catalog_content_type
from server.ai.llm_core import LLMCore, LLMFuseTrippedError
from server.config import ProxyRouter
from server.db.connection import DatabaseManager, utc_now_iso

KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u30ff\uff66-\uff9d]")
HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

DEFAULT_DETECT = {
    "title": {"min_kana": 4, "min_ratio": 0.08, "or_kana": 12},
    "plot": {"min_kana": 6, "min_ratio": 0.10, "or_kana": 30},
}

PRIMARY_PROMPTS = {
    "title": (
        "你是专业的影视元数据翻译。将用户提供的日文影片标题翻译为简体中文，"
        "翻译应简洁自然，保留专有名词与番号。只输出译文本身，不要解释、不要引号。"
    ),
    "plot": (
        "你是专业的影视元数据翻译。将用户提供的日文影片简介完整通顺地翻译为简体中文。"
        "只输出译文本身，不要解释、不要引号。"
    ),
}

SAKURA_RETRY_PROMPT = (
    "你是一个轻小说翻译模型，请流畅通顺地以中文叙事风格将日文翻译成简体中文，"
    "只输出最终中文译文，不要重复日文原文。"
)


def native_chinese(content_type: str) -> bool:
    from server.ai.subtitles import NATIVE_CN_TYPES

    return catalog_content_type(content_type) in NATIVE_CN_TYPES


def _display_label(row: Any) -> str:
    number = str(row["number"] or "").strip()
    if number and not number.upper().startswith("FP-"):
        return number
    return " ".join(str(row["title"] or "").split())[:24] or row["canonical_key"]


def kana_profile(text: str) -> tuple[int, float]:
    k = len(KANA_RE.findall(text or ""))
    h = len(HAN_RE.findall(text or ""))
    tot = k + h
    return k, (k / tot if tot else 0.0)


def needs_translation(text: str, field_type: str = "title") -> bool:
    """Accurate JP detection using kana density thresholds to avoid false-triggering on JP actor names."""
    if not text or not text.strip():
        return False
    cfg = DEFAULT_DETECT.get(field_type, DEFAULT_DETECT["title"])
    k, ratio = kana_profile(text)
    if k >= cfg["or_kana"]:
        return True
    return k >= cfg["min_kana"] and ratio >= cfg["min_ratio"]


def looks_untranslated(output: str, source: str) -> bool:
    """Anti-repetition & quality gate: rejects empty, echoed, or still-kana-heavy outputs."""
    out = (output or "").strip()
    if len(out) < 2 or out == (source or "").strip():
        return True
    k, ratio = kana_profile(out)
    return k >= 6 and ratio >= 0.15


def _free_translate_ja_to_zh(
    text: str, *, proxy_router: ProxyRouter | None = None, transport: httpx.BaseTransport | None = None,
) -> str:
    url = "https://translate.googleapis.com/translate_a/single"
    params = {"client": "gtx", "sl": "ja", "tl": "zh-CN", "dt": "t", "q": text[:2800]}
    try:
        proxy = None
        if proxy_router is not None:
            _, proxy = proxy_router.resolve(url, channel="scraper_proxy")
        with httpx.Client(
            timeout=6.0, transport=transport, proxy=proxy if transport is None else None,
            trust_env=proxy_router is None and transport is None,
        ) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
        out = "".join(part[0] for part in data[0] if part and part[0]).strip()
        if HAN_RE.search(out) and not looks_untranslated(out, text):
            return out
    except Exception:
        return ""
    return ""


class MetadataTranslator:
    def __init__(
        self, db: DatabaseManager, llm: LLMCore, *, proxy_router: ProxyRouter | None = None,
        free_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self._estimate_cache = TTLCache(60, 32)
        self.llm = llm
        self.proxy_router = proxy_router
        self._free_transport = free_transport
        self._batch_lock = threading.Lock()
        self.playback_active = lambda: False

    def _hash_src(self, text: str) -> str:
        return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

    def lookup_cache(self, text: str, field_type: str, target_lang: str = "zh-CN", prompt_ver: str = "v1") -> str | None:
        h = self._hash_src(text)
        with self.db.catalog_db() as conn:
            # P1-2: Compat lookup across both native 'v1' and migrated 'legacy_v1'
            row = conn.execute(
                "SELECT translated_text FROM translation_cache "
                "WHERE src_hash = ? AND target_lang = ? AND field_type = ? AND prompt_ver IN (?, 'v1', 'legacy_v1') "
                "ORDER BY CASE WHEN prompt_ver = ? THEN 0 WHEN prompt_ver = 'v1' THEN 1 ELSE 2 END LIMIT 1",
                (h, target_lang, field_type, prompt_ver, prompt_ver),
            ).fetchone()
        return str(row["translated_text"]) if row else None

    def save_cache(self, text: str, translated: str, field_type: str, provider: str, target_lang: str = "zh-CN", prompt_ver: str = "v1") -> None:
        h = self._hash_src(text)
        with self.db.catalog_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO translation_cache(src_hash, target_lang, field_type, prompt_ver, translated_text, provider, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (h, target_lang, field_type, prompt_ver, translated, provider, utc_now_iso()),
            )

    def translate_field(
        self,
        text: str,
        field_type: str = "title",
        *,
        ignore_window: bool = False,
        item_key: str = "",
        allow_free_fallback: bool = False,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        src = (text or "").strip()
        if not needs_translation(src, field_type):
            return {"ok": True, "status": "already_zh", "text": src, "cached": False}

        # The scraper and single-item entry point can call us without planning a batch.
        if item_key:
            with self.db.catalog_db() as conn:
                current = conn.execute("SELECT content_type FROM catalog_items WHERE canonical_key=?", (item_key,)).fetchone()
            if current and native_chinese(current[0]):
                return {"ok": False, "status": "native_cn", "text": src, "cached": False}

        cached = self.lookup_cache(src, field_type)
        if cached:
            return {"ok": True, "status": "cache_hit", "text": cached, "cached": True}

        failure = {"ok": False, "status": "unavailable", "text": src, "detail": "翻译服务暂不可用，已保留原文。"}
        if not allow_free_fallback or self.llm.is_configured("metadata_translate"):
            try:
                result = self._translate_with_llm(src, field_type, ignore_window, item_key, should_stop)
                if result["ok"] or not allow_free_fallback:
                    return result
                failure = result
            except LLMFuseTrippedError:
                if should_stop or not allow_free_fallback:
                    raise
            except Exception:
                if not allow_free_fallback:
                    raise

        if should_stop and should_stop():
            return failure
        if allow_free_fallback and (self.llm._transport is None or self._free_transport is not None):
            out = _free_translate_ja_to_zh(src, proxy_router=self.proxy_router, transport=self._free_transport)
            if out:
                self.save_cache(src, out, field_type, provider="gtx_free")
                return {"ok": True, "status": "translated_free", "text": out, "cached": False, "provider": "gtx_free"}
        return failure

    def _translate_with_llm(
        self, src: str, field_type: str, ignore_window: bool, item_key: str, should_stop=None,
    ) -> dict[str, Any]:
        # Attempt 1: Primary metadata prompt; Attempt 2 (on repetition/untranslated): Sakura fallback prompt
        prompts = [PRIMARY_PROMPTS.get(field_type, PRIMARY_PROMPTS["title"]), SAKURA_RETRY_PROMPT]
        last_out = ""
        for idx, sys_prompt in enumerate(prompts):
            if should_stop and should_stop():
                return {"ok": False, "status": "stopped", "text": src}
            res = self.llm.chat_complete(
                system_prompt=sys_prompt,
                user_prompt=src,
                task_type="metadata_translate",
                pool="backfill",
                max_tokens=1024,
                ignore_window=ignore_window,
                item_key=item_key,
            )
            last_out = res["text"]
            if HAN_RE.search(last_out) and not looks_untranslated(last_out, src):
                provider = res.get("model") or self.llm.cfg.model
                self.save_cache(src, last_out, field_type, provider=provider)
                return {
                    "ok": True,
                    "provider": provider,
                    "status": "translated" if idx == 0 else "translated_retry",
                    "text": last_out,
                    "cached": False,
                    "tok_in": res["tok_in"],
                    "tok_out": res["tok_out"],
                }

        return {
            "ok": False,
            "status": "quality_rejected",
            "text": src,
            "rejected_output": last_out,
            "detail": "两次翻译结果均未通过防复读与假名残留验收，已拒绝写入脏译文。",
        }

    def translate_item_now(self, item_id: int, *, task_logs: Any = None) -> dict[str, Any]:
        def load_item(conn):
            row = conn.execute(
                "SELECT canonical_key, title, original_title, plot, locked_fields_json, content_type FROM catalog_items WHERE id = ?",
                (item_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在或已移除。")
            return row

        with self.db.catalog_db() as conn:
            item = load_item(conn)
        ck = item["canonical_key"]
        locked = set(json.loads(item["locked_fields_json"] or "[]"))
        results = {}
        for field in ("title", "plot"):
            if not native_chinese(item["content_type"]) and field not in locked and needs_translation(item[field], field):
                results[field] = self.translate_field(
                    item[field], field, ignore_window=True, item_key=ck, allow_free_fallback=True,
                )

        # Don't hold a write lock across HTTP calls or overwrite edits made while waiting.
        translated_fields = []
        providers = []
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = load_item(conn)
            locked = set(json.loads(current["locked_fields_json"] or "[]"))
            values = dict(current)
            for field, result in results.items():
                if not result["ok"] or field in locked or current[field] != item[field]:
                    continue
                values[field] = result["text"]
                translated_fields.append(field)
                provider = result.get("provider") or "cache"
                if provider not in providers:
                    providers.append(provider)
            if translated_fields:
                if "title" in translated_fields and "original_title" not in locked and not values["original_title"]:
                    values["original_title"] = item["title"]
                conn.execute(
                    "UPDATE catalog_items SET title = ?, original_title = ?, plot = ?, updated_at = ? WHERE id = ?",
                    (values["title"], values["original_title"], values["plot"], utc_now_iso(), item_id),
                )
                conn.execute(
                    "UPDATE catalog_fts SET title = ?, plot = ? WHERE rowid = ?",
                    (values["title"], values["plot"], item_id),
                )

        if task_logs is not None:
            skipped = len(results) - len(translated_fields)
            summary = f"已翻译 {len(translated_fields)} 项" if results else "没有需要翻译的未锁定字段"
            if skipped:
                summary += f"，{skipped} 项未更新，已保留当前内容，可稍后重试"
            task_logs.record("scrape", "item_translate", ck, "warn" if skipped else "ok", summary, item_id=item_id)
        return {
            "ok": True, "item_id": item_id, "canonical_key": ck,
            "title": values["title"], "plot": values["plot"],
            "translated_fields": translated_fields, "providers": providers,
        }

    def get_translate_policy(self) -> dict[str, Any]:
        default = {"warm_mode": "new_only", "offpeak_only": False}
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT value_json FROM app_settings WHERE key = 'translate_policy_v1'"
                ).fetchone()
            if row and row["value_json"]:
                parsed = json.loads(row["value_json"])
                if isinstance(parsed, dict):
                    wm = str(parsed.get("warm_mode") or "new_only")
                    if wm not in ("on_demand", "new_only", "backfill"):
                        wm = "new_only"
                    return {"warm_mode": wm, "offpeak_only": bool(parsed.get("offpeak_only", False))}
        except Exception:
            pass
        return default

    def save_translate_policy(
        self,
        *,
        warm_mode: str | None = None,
        offpeak_only: bool | None = None,
    ) -> dict[str, Any]:
        cur = self.get_translate_policy()
        previous = cur["warm_mode"]
        if warm_mode is not None and warm_mode in ("on_demand", "new_only", "backfill"):
            cur["warm_mode"] = warm_mode
        if offpeak_only is not None:
            cur["offpeak_only"] = bool(offpeak_only)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, is_secret, updated_at) "
                "VALUES('translate_policy_v1', ?, 0, ?)",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        triggered = False
        if (previous != "backfill" and self.idle_gate(cur) == "ready"
                and not self.playback_active() and self.scan_candidates(limit=1)):
            result = self.start_translate_backfill(limit=10, ignore_window=not cur["offpeak_only"], automatic=True)
            triggered = result["ok"] and not result.get("already_running")
        return {"ok": True, **cur, "triggered": triggered}

    def idle_gate(self, policy: dict) -> str:
        # No implicit network fallback for unattended jobs.
        return llm_gate(self.llm, "metadata_translate", policy, free=self._free_transport is not None)

    def estimate_translate_backfill(self, limit: int = 30) -> dict[str, Any]:
        """Full-library untranslated count, coverage, cost estimate & sample candidates (0 LLM tokens)."""
        lim = max(1, min(200, int(limit or 30)))
        estimate = self._estimate_cache.get_or_create(
            (lim,), lambda: self._estimate_translate(lim),
            version=self.db.version("catalog_items", "catalog_sources", "watch_later", "translation_cache", "app_settings"),
        )

        return {**estimate, "idle_stats": idle_stats(self.db)}

    def _estimate_translate(self, lim: int) -> dict[str, Any]:
        from server.domains.queue_scope import auto_queue_eligible_keys

        eligible_keys = auto_queue_eligible_keys(self.db)
        candidates: list[dict[str, Any]] = []
        eligible_total = 0
        pending_total = 0
        pending_title = 0
        pending_plot = 0
        excluded_unowned = 0
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, canonical_key, title, plot, content_type, locked_fields_json FROM catalog_items ORDER BY id DESC"
            )
            for r in rows:
                if native_chinese(r["content_type"]):
                    continue
                if str(r["canonical_key"]) not in eligible_keys:
                    excluded_unowned += 1
                    continue
                t_txt = str(r["title"] or "").strip()
                p_txt = str(r["plot"] or "").strip()
                if not t_txt and not p_txt:
                    continue
                eligible_total += 1
                locked = set(json.loads(r["locked_fields_json"] or "[]"))
                need_fields = []
                if "title" not in locked and needs_translation(t_txt, "title"):
                    need_fields.append("title")
                    pending_title += 1
                if "plot" not in locked and needs_translation(p_txt, "plot"):
                    need_fields.append("plot")
                    pending_plot += 1
                if need_fields:
                    pending_total += 1
                    if len(candidates) < lim:
                        candidates.append({
                            "id": int(r["id"]),
                            "canonical_key": r["canonical_key"],
                            "title": r["title"],
                            "fields": need_fields,
                        })
        done_total = max(0, eligible_total - pending_total)
        batch_count = min(lim, pending_total)
        with self.db.catalog_db() as cconn:
            cache_entries = int(cconn.execute("SELECT COUNT(*) FROM translation_cache").fetchone()[0])
        return {
            "ok": True,
            "candidates": candidates,
            "total": pending_total,
            "eligible_total": eligible_total,
            "done_total": done_total,
            "pending_total": pending_total,
            "pending_title": pending_title,
            "pending_plot": pending_plot,
            "excluded_unowned": excluded_unowned,
            "cache_entries": cache_entries,
            "batch_count": batch_count,
            "est_tokens": batch_count * 450,
            "est_cny": round(batch_count * 0.0008, 3),
            "policy": self.get_translate_policy(),
        }

    def scan_candidates(self, limit: int = 50) -> list[dict[str, Any]]:
        """Plan mode: find untranslated owned/wanted items without spending a single LLM token."""
        from server.domains.queue_scope import auto_queue_eligible_keys

        eligible_keys = auto_queue_eligible_keys(self.db)
        out: list[dict[str, Any]] = []
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, canonical_key, title, plot, content_type, locked_fields_json FROM catalog_items ORDER BY id DESC"
            )
            for r in rows:
                if native_chinese(r["content_type"]) or str(r["canonical_key"]) not in eligible_keys:
                    continue
                locked = set(json.loads(r["locked_fields_json"] or "[]"))
                need_fields = []
                if "title" not in locked and needs_translation(r["title"], "title"):
                    need_fields.append("title")
                if "plot" not in locked and needs_translation(r["plot"], "plot"):
                    need_fields.append("plot")
                if need_fields:
                    out.append({
                        "id": int(r["id"]),
                        "canonical_key": r["canonical_key"],
                        "title": r["title"],
                        "fields": need_fields,
                    })
                    if len(out) >= limit:
                        break
        return out

    def backfill_batch(
        self, limit: int = 10, *, ignore_window: bool = False, should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if not self._batch_lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, "translated": 0, "cache_hits": 0, "details": []}
        try:
            return self._run_batch(self.scan_candidates(limit), ignore_window, should_stop,
                                   free=should_stop is not None and self._free_transport is not None)
        finally:
            self._batch_lock.release()

    def _run_batch(self, candidates, ignore_window, should_stop, *, free=False, progress=None, log=None):
        state = progress if progress is not None else {
            "done": 0, "translated": 0, "cache_hits": 0, "failed": 0, "stopped_reason": "",
        }
        details = []
        for cand in candidates:
            if should_stop and should_stop():
                state["stopped_reason"] = "已暂停剩余补译"
                break
            ck = cand["canonical_key"]
            with self.db.catalog_db() as conn:
                row = conn.execute(
                    "SELECT id,number,title,plot,canonical_key,content_type,locked_fields_json "
                    "FROM catalog_items WHERE canonical_key=?", (ck,),
                ).fetchone()
            if not row or native_chinese(row["content_type"]):
                continue
            label = _display_label(row)
            state["current_number"] = label
            locked = set(json.loads(row["locked_fields_json"] or "[]"))
            updated = 0
            for field in cand["fields"]:
                if field in locked:
                    continue
                if should_stop and should_stop():
                    state["stopped_reason"] = "已暂停剩余补译"
                    break
                try:
                    res = self.translate_field(row[field], field, ignore_window=ignore_window, item_key=ck,
                                               allow_free_fallback=free, should_stop=should_stop)
                except LLMFuseTrippedError as exc:
                    state["fuse_tripped"] = True
                    state["stopped_reason"] = str(exc)
                    if log:
                        log(f"{label} · 触发额度保护已暂停")
                    break
                except Exception as exc:
                    if should_stop is None:
                        raise
                    state["stopped_reason"] = f"补译中断（{type(exc).__name__}）"
                    state["failed"] += 1
                    break
                status = res.get("status", "failed")
                if res["ok"] and status in ("cache_hit", "translated", "translated_retry", "translated_free"):
                    # A human may have edited or locked the field during the network call.
                    with self.db.catalog_db() as conn:
                        changed = conn.execute(
                            f"UPDATE catalog_items SET {field}=?,updated_at=? WHERE id=? AND canonical_key=? "
                            f"AND {field}=? AND locked_fields_json=? AND content_type=?",
                            (res["text"], utc_now_iso(), row["id"], ck, row[field],
                             row["locked_fields_json"], row["content_type"]),
                        ).rowcount
                        if not changed:
                            continue
                        conn.execute("DELETE FROM catalog_fts WHERE rowid=?", (row["id"],))
                        conn.execute(
                            "INSERT INTO catalog_fts(rowid,canonical_key,number,title,plot,actors_text,tags_text,studio,series) "
                            "SELECT id,canonical_key,number,title,plot,"
                            "(SELECT group_concat(value,' ') FROM json_each(actors_json)),"
                            "(SELECT group_concat(value,' ') FROM json_each(tags_json)),studio,series "
                            "FROM catalog_items WHERE id=?", (row["id"],),
                        )
                    state["cache_hits" if res.get("cached") else "translated"] += 1
                    updated += 1
                else:
                    state["failed"] += 1
                details.append({"canonical_key": ck, "field": field, "status": status})
            if state["stopped_reason"]:
                break
            if log:
                log(f"{label} · 补译完成（{updated} 项）" if updated else f"{label} · 保留原文")
            state["done"] += 1
        return {"ok": not state["stopped_reason"], "candidates_found": len(candidates), "details": details,
                "fuse_tripped": state.get("fuse_tripped", False),
                **{k: state[k] for k in ("translated", "cache_hits", "failed", "stopped_reason")}}

    def get_translate_backfill_status(self) -> dict[str, Any]:
        st = getattr(self, "_trans_bf_state", None) or {
            "running": False,
            "total": 0,
            "done": 0,
            "translated": 0,
            "cache_hits": 0,
            "failed": 0,
            "current_number": "",
            "stopped_reason": "",
            "recent_log": [],
        }
        return {"ok": True, **st, "policy": self.get_translate_policy(), "idle_stats": idle_stats(self.db)}

    def stop_translate_backfill(self) -> dict[str, Any]:
        ev = getattr(self, "_trans_bf_stop", None)
        if ev is not None:
            ev.set()
        return {"ok": True, "stop_requested": True, **self.get_translate_backfill_status()}

    def start_translate_backfill(self, limit: int = 20, *, ignore_window: bool = True, automatic: bool = False) -> dict[str, Any]:
        import datetime as dt

        if not self._batch_lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, **self.get_translate_backfill_status()}
        try:
            candidates = self.scan_candidates(limit=max(1, min(200, int(limit or 20))))
        except Exception:
            self._batch_lock.release()
            raise
        self._trans_bf_stop = threading.Event()
        self._trans_bf_running = True
        self._trans_bf_state: dict[str, Any] = {
            "running": True,
            "total": len(candidates),
            "done": 0,
            "translated": 0,
            "cache_hits": 0,
            "failed": 0,
            "current_number": "",
            "stopped_reason": "",
            "recent_log": [],
            "started_at": utc_now_iso(),
        }

        def _append(line: str) -> None:
            ts = dt.datetime.now().strftime("%H:%M:%S")
            logs = self._trans_bf_state.setdefault("recent_log", [])
            logs.append(f"{ts} {line}")
            if len(logs) > 8:
                del logs[:-8]

        def stopped() -> bool:
            return self._trans_bf_stop.is_set() or (automatic and (
                self.playback_active() or self.idle_gate(self.get_translate_policy()) != "ready"
            ))

        def _run() -> None:
            try:
                self._run_batch(candidates, ignore_window, stopped, free=not automatic or self._free_transport is not None,
                                progress=self._trans_bf_state, log=_append)
            except Exception as exc:
                self._trans_bf_state["stopped_reason"] = f"补译中断（{type(exc).__name__}）"
            finally:
                try:
                    if (self._trans_bf_state["translated"] + self._trans_bf_state["cache_hits"] > 0
                            and not self._trans_bf_state.get("fuse_tripped")):
                        from server.ai.idle import clear_track_alert
                        clear_track_alert(self.db, ("translate",))
                finally:
                    self._trans_bf_running = False
                    self._trans_bf_state["running"] = False
                    self._trans_bf_state["current_number"] = ""
                    self._batch_lock.release()

        try:
            threading.Thread(target=_run, name="avera-translate-backfill", daemon=True).start()
        except Exception:
            self._trans_bf_running = self._trans_bf_state["running"] = False
            self._batch_lock.release()
            raise
        return {"ok": True, **self.get_translate_backfill_status()}
