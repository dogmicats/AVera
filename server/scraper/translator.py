"""LLM Metadata Backfill Translator inheriting legacy translate-backfill heuristics (DESIGN_DATA_SCRAPER.md §6)."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from server.ai.llm_core import LLMCore, LLMFuseTrippedError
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


class MetadataTranslator:
    def __init__(self, db: DatabaseManager, llm: LLMCore) -> None:
        self.db = db
        self.llm = llm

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
    ) -> dict[str, Any]:
        src = (text or "").strip()
        if not needs_translation(src, field_type):
            return {"ok": True, "status": "already_zh", "text": src, "cached": False}

        cached = self.lookup_cache(src, field_type)
        if cached:
            return {"ok": True, "status": "cache_hit", "text": cached, "cached": True}

        # Attempt 1: Primary metadata prompt; Attempt 2 (on repetition/untranslated): Sakura fallback prompt
        prompts = [PRIMARY_PROMPTS.get(field_type, PRIMARY_PROMPTS["title"]), SAKURA_RETRY_PROMPT]
        last_out = ""
        for idx, sys_prompt in enumerate(prompts):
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
            if not looks_untranslated(last_out, src):
                self.save_cache(src, last_out, field_type, provider=res.get("model") or self.llm.cfg.model)
                return {
                    "ok": True,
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

    def scan_candidates(self, limit: int = 50) -> list[dict[str, Any]]:
        """Plan mode: find untranslated items without spending a single LLM token."""
        out: list[dict[str, Any]] = []
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT id, canonical_key, title, plot, locked_fields_json FROM catalog_items ORDER BY id DESC"
            ).fetchall()
        for r in rows:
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

    def backfill_batch(self, limit: int = 10, *, ignore_window: bool = False) -> dict[str, Any]:
        candidates = self.scan_candidates(limit=limit)
        translated_n = 0
        cache_hits = 0
        failed_n = 0
        stopped_reason = ""
        details: list[dict[str, Any]] = []

        for cand in candidates:
            ck = cand["canonical_key"]
            with self.db.catalog_db() as conn:
                row = conn.execute("SELECT id, title, plot FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()
            if not row:
                continue
            for f in cand["fields"]:
                try:
                    res = self.translate_field(row[f], f, ignore_window=ignore_window, item_key=ck)
                except LLMFuseTrippedError as exc:
                    stopped_reason = str(exc)
                    break
                if res["ok"] and res["status"] in ("cache_hit", "translated", "translated_retry"):
                    with self.db.catalog_db() as conn:
                        conn.execute(
                            f"UPDATE catalog_items SET {f} = ?, updated_at = ? WHERE id = ?",
                            (res["text"], utc_now_iso(), row["id"]),
                        )
                        cur_item = conn.execute(
                            "SELECT canonical_key, number, title, plot, actors_json, tags_json, studio, series "
                            "FROM catalog_items WHERE id = ?",
                            (row["id"],),
                        ).fetchone()
                        if cur_item:
                            conn.execute("DELETE FROM catalog_fts WHERE rowid = ?", (row["id"],))
                            conn.execute(
                                "INSERT INTO catalog_fts(rowid, canonical_key, number, title, plot, actors_text, tags_text, studio, series) "
                                "VALUES(?,?,?,?,?,?,?,?,?)",
                                (
                                    row["id"],
                                    cur_item["canonical_key"],
                                    cur_item["number"],
                                    cur_item["title"],
                                    cur_item["plot"],
                                    " ".join(json.loads(cur_item["actors_json"] or "[]")),
                                    " ".join(json.loads(cur_item["tags_json"] or "[]")),
                                    cur_item["studio"],
                                    cur_item["series"],
                                ),
                            )
                    if res.get("cached"):
                        cache_hits += 1
                    else:
                        translated_n += 1
                    details.append({"canonical_key": ck, "field": f, "status": res["status"]})
                else:
                    failed_n += 1
                    details.append({"canonical_key": ck, "field": f, "status": res.get("status", "failed")})
            if stopped_reason:
                break

        return {
            "ok": not stopped_reason,
            "candidates_found": len(candidates),
            "translated": translated_n,
            "cache_hits": cache_hits,
            "failed": failed_n,
            "stopped_reason": stopped_reason,
            "details": details,
        }
