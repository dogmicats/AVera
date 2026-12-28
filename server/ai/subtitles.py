"""3-Tier Subtitle Cascade, Encoding Scorer, Line-Number Plot Chapters & Visual Light-Novel Story Mode.

Directly inherits legacy amane-user subtitle encoding scoring (BOM -> UTF-16 -> UTF-8 -> scored GBK/Big5/Shift-JIS)
and non-recursive `os.scandir` local discovery (safe on CD2 FUSE mounts).
"""

from __future__ import annotations

import base64
import hashlib
import html
import inspect
import io
import json
import logging
import os
import random
import re
import sqlite3
import shutil
import subprocess
import threading
import time
import urllib.parse
import uuid
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from server.cache import TTLCache
from server.ai.chapter_scope import CHOICE_TABLES, bind_chapter, chapter_ids, chapter_row, probe_batch
from server.ai import chapter_voice, novel, novel_prose, novel_source, story_shelf
from server.ai.story_jobs import Progress, StoryJobs
from server.ai.idle import idle_stats, llm_gate
from server.ai.llm_core import (
    LLMCore, LLMFuseTrippedError, LLMInputTooLargeError, LLMRefusalError,
    MAX_INPUT_TOKENS_HARD, estimate_tokens,
)
from server.ai.subtitle_providers import (
    META_ONLY_REASON,
    MAX_SUB_BYTES,
    JavzimuSubtitleProvider,
    SubtitleProviderRegistry,
    _cn_ratio,
    content_score,
    cues_to_vtt,
    decode_candidate_ref,
    lang_tag_of,
    match_confidence,
)
from server.config import ProxyRouter
from server.db.canonical import code_search_variants, codes_equivalent, parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.query_builder import visible_categories
from server.media.classifier import catalog_content_type, content_type_filter
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

NATIVE_CN_TYPES = {"cn_selfie", "cn_studio", "cn", "clip", "comic_3d"}
STORY_FALLBACK_WARNING = "AI 小说改写未能生成有效文本，当前仅展示章节概要。若使用 Gemini 等严格内容过滤模型，建议为「视觉小说」单独路由至 DeepSeek。"

SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
MIN_PLOT_LINES = 30
PLOT_PROMPT_VER = "avera_plot_v2"
ULTIMATE_STORY_PROMPT_VER = "v18_fast_progressive"

_CN_SUB_HINTS = (".zh", ".chs", ".cht", ".sc", ".tc", "中文", "简体", "繁体", "中字", "-c", "_c")

# 1:1 inherited from legacy amane-user `extensions/public/plot_chapters/server_ext.py`
_STORY_STYLES: dict[str, dict[str, str]] = {
    "ultimate": {
        "label": "交织叙事",
        "desc": "每章一个视角，文风随情绪变化",
        "prompt": novel.VOICE_BRIEF["ultimate"],
    },
    "light_novel": {
        "label": "轻小说",
        "desc": "第三人称心理拉扯与留白",
        "prompt": novel.VOICE_BRIEF["light_novel"],
    },
    "diary_female": {
        "label": "第一人称·女主",
        "desc": "女主「我」视角私密独白",
        "prompt": novel.VOICE_BRIEF["diary_female"],
    },
    "diary_male": {
        "label": "第一人称·男主",
        "desc": "男主「我」视角沉浸直叙",
        "prompt": novel.VOICE_BRIEF["diary_male"],
    },
    "noir": {
        "label": "速览",
        "desc": "极简短句与暗涌悬疑",
        "prompt": (
            "【冷峻电影 / 暗涌旁白体】极短断句、时间刻度、冷热反差与大量留白；"
            "每句不超过 18 字，以冷静克制的句点与换行制造窒息般的悬疑与背德张力，不把情绪说破却字字带钩"
        ),
    },
    "erotica": {
        "label": "官能",
        "desc": "贴身感官描写与炽热张力",
        "prompt": novel.VOICE_BRIEF["erotica"],
    },
}


def _fmt_ms_clock(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def novel_styles_by_key(conn, keys: list[str]) -> dict[str, list[str]]:
    """Exclude chapter-only fallbacks and malformed records without invoking a model."""
    if not keys:
        return {}
    ph = ",".join("?" for _ in keys)
    result: dict[str, list[str]] = {}
    for key, style, raw in conn.execute(
        f"SELECT canonical_key, style, pages_json FROM story_scripts WHERE canonical_key IN ({ph}) "
        "ORDER BY updated_at DESC", tuple(keys)
    ):
        style = story_shelf.OLD_NAMES.get(style, style)
        if style not in story_shelf.STYLES or not story_shelf.decode(raw):
            continue
        styles = result.setdefault(key, [])
        if style not in styles:
            styles.append(style)
    return result


def _novel_meta_by_key(conn, keys: list[str]) -> dict[str, dict[str, Any]]:
    """Extract literary book title, epigraph, styles, and newest update time for written stories."""
    if not keys:
        return {}
    ph = ",".join("?" for _ in keys)
    result: dict[str, dict[str, Any]] = {}
    for key, style, raw, upd in conn.execute(
        f"SELECT canonical_key, style, pages_json, updated_at FROM story_scripts "
        f"WHERE canonical_key IN ({ph}) ORDER BY updated_at DESC",
        tuple(keys),
    ):
        norm_style = story_shelf.OLD_NAMES.get(style, style)
        if norm_style not in story_shelf.STYLES:
            continue
        pages = story_shelf.decode(raw)
        if not pages:
            continue
        entry = result.setdefault(
            str(key),
            {
                "styles": [],
                "story_title": "",
                "story_epigraph": "",
                "story_updated_at": str(upd or ""),
                "_pref_rank": 99,
            },
        )
        if norm_style not in entry["styles"]:
            entry["styles"].append(norm_style)
        if str(upd or "") > str(entry["story_updated_at"] or ""):
            entry["story_updated_at"] = str(upd or "")
        rank = 0 if norm_style == "ultimate" else (1 if norm_style == "default" else 2)
        p0 = pages[0] if isinstance(pages[0], dict) else {}
        cand_title = str(p0.get("_story_title") or "").strip()
        cand_epi = str(p0.get("_epigraph") or p0.get("epigraph") or "").strip()
        if not cand_epi:
            # Soft fallback to first concise quote or opening prose sentence
            for pg in pages[:3]:
                if not isinstance(pg, dict):
                    continue
                q_raw = _clean_story_quote(str(pg.get("quote") or ""))
                if 6 <= len(q_raw) <= 44:
                    cand_epi = q_raw
                    break
        if rank < entry["_pref_rank"] or (not entry["story_title"] and cand_title):
            if cand_title:
                entry["story_title"] = cand_title
                entry["_pref_rank"] = rank
            if cand_epi and (rank <= entry["_pref_rank"] or not entry["story_epigraph"]):
                entry["story_epigraph"] = cand_epi
        elif not entry["story_epigraph"] and cand_epi:
            entry["story_epigraph"] = cand_epi
    for v in result.values():
        v.pop("_pref_rank", None)
    return result


def _extract_chapter_hook_quote(chapters: list[dict[str, Any]], summary: str = "") -> str:
    """Pick one punchy, natural dialogue line or dramatic hook from analyzed chapters."""
    best = ""
    fallback = ""
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        q = _clean_story_quote(str(ch.get("quote") or ch.get("quote_text") or ""))
        if 8 <= len(q) <= 42:
            return q
        if q and not best and len(q) >= 5:
            best = q[:44]
        if not fallback:
            s = _clean_story_quote(str(ch.get("summary") or ch.get("detail") or ""))
            if 8 <= len(s) <= 48:
                fallback = s
    if best:
        return best
    if fallback:
        return fallback
    if summary:
        first_clause = re.split(r"[。！？!?；;\n]", str(summary).strip())[0].strip()
        if len(first_clause) >= 6:
            return first_clause[:44]
    return ""


def _normalize_story_style(raw: str) -> tuple[str, str]:
    """Return (storage_style, prompt_style_key). Preserves legacy 'cinematic' cache compatibility."""
    st = (raw or "ultimate").strip().lower()
    st = story_shelf.OLD_NAMES.get(st, st)
    if st not in _STORY_STYLES:
        return "ultimate", "ultimate"
    return st, st


def _clean_story_quote(raw: str) -> str:
    """Recursively strip nested quotes & keep a single punchy dialogue line (legacy parity)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    lines = [ln.strip() for ln in re.split(r"[\r\n|]+", s) if ln.strip()]
    if len(lines) > 1:
        best = next((ln for ln in lines if 5 <= len(ln) <= 34), "")
        s = best or lines[0]
    pairs = (
        ("「", "」"), ("『", "』"), ("“", "”"), ("\"", "\""),
        ("'", "'"), ("‘", "’"), ("《", "》"), ("【", "】"),
    )
    changed = True
    while changed and len(s) >= 2:
        changed = False
        s = s.strip()
        for lq, rq in pairs:
            if s.startswith(lq) and s.endswith(rq) and len(s) >= 2:
                s = s[len(lq) : len(s) - len(rq)].strip()
                changed = True
        if s and s[0] in "「『“\"'‘":
            s = s[1:].strip()
            changed = True
        if s and s[-1] in "」』”\"'’":
            s = s[:-1].strip()
            changed = True
    if len(s) > 38:
        sents = [x.strip() for x in re.split(r"(?<=[。！？!?…])\s*", s) if x.strip()]
        if sents:
            picked = sents[0]
            if len(picked) < 12 and len(sents) > 1 and len(picked) + len(sents[1]) <= 36:
                picked = picked + " " + sents[1]
            s = picked
    return s[:42].strip()


def _clean_story_title(raw: str, number: str = "") -> str:
    s = _clean_story_quote(raw)
    if number:
        num_u = number.strip().upper()
        if num_u and s.upper().startswith(num_u):
            s = re.sub(r"^[\s\-·:：/|]+", "", s[len(num_u) :]).strip()
    return s[:28]


def _literary_title(raw: object, number: str, *, book: bool = False) -> str:
    """A broken heading should fall back to an intact scene, never a clipped clause."""
    if not isinstance(raw, str) or "\n" in raw.strip() or len(raw.strip()) > 38:
        return ""
    title = _clean_story_title(raw, number)
    if not book:
        title = re.sub(r"^第[零〇一二三四五六七八九十百\d]+[章幕节]\s*[：:\-·、.]*\s*", "", title)
    if not (4 if book else 3) <= len(title) <= 18 or title.endswith(("：", "、", "，", "·", "——")):
        return ""
    return title


def _fallback_story_title(meta_info: dict[str, Any], summary: str, pages: list[dict[str, Any]]) -> str:
    num = str(meta_info.get("number") or "").strip()
    if summary:
        first_clause = re.split(r"[。！？!?；;\n]", summary.strip())[0].strip()
        if 4 <= len(first_clause) <= 22:
            return _clean_story_title(first_clause, num)
    if pages:
        t0 = str(pages[0].get("title") or "").strip()
        if t0:
            return t0[:22]
    return _clean_story_title(str(meta_info.get("title") or ""), num) or "视觉小说"


def _clean_novel_prose(raw: str) -> str:
    """Strip any stray script-style prefixes while preserving natural paragraphs (legacy parity)."""
    s = str(raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not s:
        return ""
    paras: list[str] = []
    for blk in re.split(r"\n+", s):
        ln = blk.strip()
        if not ln:
            continue
        ln = re.sub(r"^(?:【(?:她|他|女主|男主|旁白|场景|视角[^】]*)】|(?:女主|男主|旁白)\s*[：:])\s*", "", ln).strip()
        if ln:
            paras.append(ln)
    return "\n\n".join(paras)


def _story_word_count(pages: list[dict[str, Any]]) -> int:
    return sum(len(re.sub(r"\s+", "", str(p.get("narration") or ""))) for p in pages)


def _extract_json_obj(raw_text: str) -> dict[str, Any] | None:
    s = (raw_text or "").strip()
    if not s:
        return None
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        parsed = json.loads(s)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {
                "pages": [
                    {**it, "idx": it.get("idx") or it.get("chapter_idx") or it.get("page") or idx}
                    for idx, it in enumerate(parsed, 1)
                    if isinstance(it, dict)
                ]
            }
    except Exception:
        pass
    m_arr = re.search(r"^\s*\[[\s\S]*\]\s*$", s)
    if m_arr:
        try:
            arr = json.loads(m_arr.group(0))
            if isinstance(arr, list):
                return {
                    "pages": [
                        {**it, "idx": it.get("idx") or it.get("chapter_idx") or it.get("page") or idx}
                        for idx, it in enumerate(arr, 1)
                        if isinstance(it, dict)
                    ]
                }
        except Exception:
            pass
    m = re.search(r"\{[\s\S]*\}", s)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None

AUTO_PLOT_TYPES = frozenset({"jav", "cn", "cn_studio", "anime", "comic_3d", "western", "fc2"})


def is_auto_plot_split_eligible(content_type: str, *, config_override: list[str] | None = None) -> bool:
    allowed = AUTO_PLOT_TYPES if config_override is None else config_override
    return catalog_content_type(content_type) in allowed


CANONICAL_PLOT_SYNONYMS: dict[str, str] = {
    "秘密要挟": "把柄胁迫", "秘密把柄": "把柄胁迫", "把柄要挟": "把柄胁迫",
    "初次体验": "初体验", "青涩初体验": "初体验", "独处加班": "加班独处",
    "上下级": "职场上下级", "借宿留宿": "借宿一晚", "雨夜避雨": "雨夜共处",
    "视角沉浸": "第一视角", "温泉夜谈": "温泉旅馆", "重逢旧爱": "前任重逢",
    "师生关系": "师生禁忌", "邻里越界": "邻里关系", "按摩推油": "按摩理疗",
    "按摩挑逗": "按摩理疗", "诱惑挑逗": "主动诱惑", "温柔安抚": "温柔治愈",
    "反转结局": "悬疑反转", "误会反转": "悬疑反转", "护士诊疗": "医患关系",
    "醉酒失控": "酒后失控",
}

PLOT_TAG_FALSE_FRIENDS: tuple[frozenset[str], ...] = (
    frozenset({"人妻出轨", "新婚人妻", "未亡人"}),
    frozenset({"家庭教师", "家庭聚会", "家庭内部"}),
    frozenset({"假装熟睡", "假戏真做"}),
    frozenset({"青梅竹马", "初体验", "青涩初体验"}),
    frozenset({"把柄胁迫", "秘密曝光", "秘密关系"}),
    frozenset({"职场上下级", "职场前辈", "职场潜规则", "职场反差", "女上司", "女秘书"}),
    frozenset({"久别重逢", "前任重逢"}),
    frozenset({"同居日常", "合租室友", "居家日常"}),
    frozenset({"主动反攻", "主动侍奉", "主动诱惑"}),
    frozenset({"教室补习", "家庭教师", "师生禁忌"}),
    frozenset({"强剧情推进", "强势主导"}),
    frozenset({"身体互换", "身体沦陷", "身体开发", "身体背叛"}),
    frozenset({"时间静止", "意识模糊"}),
    frozenset({"暗恋成真", "暗中观察"}),
    frozenset({"赌约惩罚", "羞耻任务"}),
    frozenset({"当面NTR", "隐瞒伴侣", "婚外禁忌"}),
    frozenset({"医患关系", "诊疗室"}),
)


def are_plot_tags_false_friends(a: str, b: str) -> bool:
    # Compare concepts so both spellings of 初体验 are protected from 青梅竹马.
    a, b = a.strip().upper(), b.strip().upper()
    a = CANONICAL_PLOT_SYNONYMS.get(a, a)
    b = CANONICAL_PLOT_SYNONYMS.get(b, b)
    return a != b and any(a in group and b in group for group in PLOT_TAG_FALSE_FRIENDS)


# Curated 60+ high-signal seed plot tropes (DESIGN_AI_EXPERIENCE.md §2.3)
SEED_PLOT_TAGS: list[tuple[str, str]] = [
    ("职场上下级", "关系"), ("出差同房", "场景"), ("人妻出轨", "关系"), ("青梅竹马", "关系"),
    ("前任重逢", "剧情"), ("师生禁忌", "关系"), ("邻里关系", "场景"), ("家庭内部", "关系"),
    ("隐瞒伴侣", "张力"), ("借宿一晚", "场景"), ("酒后失控", "触发"), ("雨夜共处", "场景"),
    ("温泉旅馆", "场景"), ("加班独处", "场景"), ("悬疑反转", "剧情"), ("把柄胁迫", "张力"),
    ("债务妥协", "剧情"), ("温柔治愈", "氛围"), ("纯爱甜宠", "氛围"), ("双向奔赴", "氛围"),
    ("反差痴女", "人设"), ("高冷融化", "人设"), ("傲娇服软", "人设"), ("强势主导", "人设"),
    ("羞涩被动", "人设"), ("时间静止", "幻想"), ("催眠暗示", "幻想"), ("特摄战损", "幻想"),
    ("制服诱惑", "造型"), ("眼镜反差", "造型"), ("黑丝高跟", "造型"), ("和服浴衣", "造型"),
    ("女仆侍奉", "造型"), ("医患关系", "场景"), ("健身私教", "场景"), ("按摩理疗", "场景"),
    ("深夜电车", "场景"), ("校园回忆", "场景"), ("家庭教师", "关系"), ("女上司", "人设"),
    ("女秘书", "人设"), ("新婚人妻", "人设"), ("未亡人", "人设"), ("合租室友", "关系"),
    ("初体验", "剧情"), ("禁忌试探", "张力"), ("情感拉扯", "张力"), ("甜蜜约会", "氛围"),
    ("旅行记录", "场景"), ("伪纪录片", "叙事"), ("第一视角", "叙事"), ("多段短篇", "叙事"),
    ("角色扮演", "玩法"), ("羞耻任务", "张力"), ("竞泳水着", "造型"), ("旗袍古风", "造型"),
    ("运动汗湿", "造型"), ("居家日常", "氛围"), ("高甜售后", "氛围"),
    ("欲拒还迎", "张力"), ("主动诱惑", "人设"),
]

_SEED_NAMES = frozenset(n for n, _ in SEED_PLOT_TAGS)
_NON_PLOT_NOISE_TAGS = frozenset("""
接吻 后入 手交 体位变换 乳头玩弄 激烈性交 肉体关系 自慰挑逗 反复挑逗 连续索求 失禁 轮奸 多人轮番 变身
单体作品 単体作品 高画质 高清 4K 无码 无修正 破解 中文字幕 中字 中文 美少女 巨乳 贫乳 美腿 白虎
已婚妇女 熟女 人妻 口交 内射 中出 颜射 乳交 深喉 潮吹 骑乘位 指插 手指插入 多P 3P 战斗 女英雄
最后拍摄 连续拍摄 调教 羞耻 沉溺 沉沦 背叛 无法拒绝 亲密互动 多次亲密 激烈性爱 多次性爱 激烈交合
激烈抽插 轮番插入 最后性爱 玩具高潮 乳头高潮 按摩高潮 主动索求 主动求欢 多次缠绵 主动挑逗
""".split())
_NOISY_PLOT_COMPOUND_RE = re.compile(
    r"高潮|射精|内射|口交|抽插|交合|性爱|插入|调教|凌辱|侵犯|折磨|崩溃|沉沦|沉溺|屈服|快感|"
    r"羞耻|羞辱|屈辱|失控|堕落|控制|拍摄|展示|姿势|玩具|精液|刚毛|私处|屁股|妓女|生奸"
)
MAX_AUTO_PROMOTED_PLOT_TAGS = 30


def is_noisy_plot_tag(name: str) -> bool:
    name = name.strip()
    if name in _SEED_NAMES:
        return False
    return (not 2 <= len(name) <= 8 or name.upper() in _NON_PLOT_NOISE_TAGS
            or bool(_NOISY_PLOT_COMPOUND_RE.search(name)))


def adaptive_plot_promote_threshold(split_film_count: int) -> int:
    return max(3, min(120, int(max(0, split_film_count) * 0.012)))


def _split_count(uconn: sqlite3.Connection) -> int:
    return int(uconn.execute("SELECT COUNT(*) FROM media_chapters WHERE status='ok'").fetchone()[0])


def prune_exploded_plot_tags(uconn: sqlite3.Connection) -> dict[str, int]:
    split_count = _split_count(uconn)
    min_hits = adaptive_plot_promote_threshold(split_count)
    kept = 0
    demote = []
    for name, hits in uconn.execute(
        "SELECT name, hit_count FROM plot_tags WHERE status='promoted' ORDER BY hit_count DESC, name ASC"
    ):
        if kept >= MAX_AUTO_PROMOTED_PLOT_TAGS or hits < min_hits or is_noisy_plot_tag(name):
            demote.append((name,))
        else:
            kept += 1
    if demote:
        uconn.executemany("UPDATE plot_tags SET status='candidate' WHERE name=? AND status='promoted'", demote)
    return {"split_count": split_count, "min_hits": min_hits, "kept": kept, "demoted": len(demote)}


def consolidate_plot_tag_synonyms(uconn: sqlite3.Connection) -> dict[str, int]:
    """Merge exact synonyms inside the caller's transaction, preserving custom labels."""
    uconn.execute("CREATE INDEX IF NOT EXISTS idx_plot_tag_keys ON media_plot_tags(tag_name, canonical_key)")
    now = utc_now_iso()
    moved = removed = 0
    for alias, target in CANONICAL_PLOT_SYNONYMS.items():
        if are_plot_tags_false_friends(alias, target):
            raise AssertionError(f"不能合并语义不同的剧情标签 {alias} / {target}")
        uconn.execute(
            "INSERT INTO plot_tag_aliases(alias,target,created_at) VALUES(?,?,?) "
            "ON CONFLICT(alias) DO UPDATE SET target=excluded.target WHERE target!=excluded.target",
            (alias, target, now),
        )
        uconn.execute(
            "INSERT INTO plot_tags(name,status,hit_count,created_at) VALUES(?,?,0,?) "
            "ON CONFLICT(name) DO UPDATE SET status='seed' "
            "WHERE excluded.status='seed' AND status NOT IN ('seed','custom')",
            (target, "seed" if target in _SEED_NAMES else "candidate", now),
        )
        moved += uconn.execute(
            "INSERT OR IGNORE INTO media_plot_tags(canonical_key,tag_name,confidence,created_at) "
            "SELECT canonical_key,?,confidence,created_at FROM media_plot_tags WHERE tag_name=?",
            (target, alias),
        ).rowcount
        uconn.execute("DELETE FROM media_plot_tags WHERE tag_name=?", (alias,))
        removed += uconn.execute("DELETE FROM plot_tags WHERE name=? AND status!='custom'", (alias,)).rowcount
    for target in set(CANONICAL_PLOT_SYNONYMS.values()):
        uconn.execute(
            "UPDATE plot_tags SET hit_count=max(hit_count,(SELECT count(DISTINCT canonical_key) "
            "FROM media_plot_tags WHERE tag_name=?)) WHERE name=?", (target, target),
        )
    return {"moved": moved, "removed": removed, **prune_exploded_plot_tags(uconn)}


_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_ASS_DIALOG_RE = re.compile(
    r"^Dialogue:\s*\d+,(\d+):(\d{2}):(\d{2})\.(\d{2}),(\d+):(\d{2}):(\d{2})\.(\d{2}),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$"
)
_NSFW_HINT_RE = re.compile(r"(啊啊|不要停|好深|舒服|受不了|射|高潮|快一点|用力|湿了|いっく|だめ|きもち|あんっ)", re.I)


@dataclass
class SubtitleCue:
    line_no: int
    start_ms: int
    end_ms: int
    text: str


_COMMON_ZH = set(
    "的一是在不了有人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经"
    "今明晚加班留公一起整理文件你好吗谢谢什么怎么为什么知道可以不要喜欢非常真的没有这里那里时间开始结束故事姐姐妹妹老师同学老板"
)
_CJK_PUNCT = set("。，！？、：“”（）《》—…")


def _score_decoded_text(text: str, *, allow_kana_bonus: bool = True) -> float:
    """Inherited legacy encoding scorer separating GBK/Big5 from Shift-JIS mojibake."""
    if not text:
        return -99.0
    score = 0
    for ch in text:
        o = ord(ch)
        if ch in _CJK_PUNCT:
            score += 4
        elif ch in _COMMON_ZH:
            score += 3
        elif 0x3040 <= o <= 0x30FF:
            score += 3 if allow_kana_bonus else -3
        elif 0x4E00 <= o <= 0x9FFF:
            score += 1
        elif 0xFF61 <= o <= 0xFF9F:
            score -= 6
        elif o == 0xFFFD or 0xE000 <= o <= 0xF8FF:
            score -= 8
        elif o < 0x20 and ch not in "\r\n\t":
            score -= 8
    return score / float(len(text))


_ARCHIVE_SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".smi", ".txt")


def unwrap_subtitle_archive(raw: bytes) -> bytes:
    """Unwrap ZIP subtitle archives (PK\\x03\\x04) skipping __MACOSX & directories (legacy parity)."""
    if not raw or not raw.startswith(b"PK\x03\x04"):
        return raw
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            cands = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                nm = info.filename.replace("\\", "/")
                base = nm.rsplit("/", 1)[-1]
                if "__MACOSX/" in nm or base.startswith("."):
                    continue
                low = base.lower()
                if any(low.endswith(ext) for ext in _ARCHIVE_SUB_EXTS) and 0 < info.file_size <= MAX_SUB_BYTES:
                    # Prefer Chinese / srt / ass / vtt
                    prio = 0
                    if any(k in low for k in ("chs", "zh", "cn", "gb", "sc", "中文", "简")):
                        prio -= 2
                    if low.endswith((".srt", ".ass", ".vtt")):
                        prio -= 1
                    cands.append((prio, -info.file_size, info))
            cands.sort(key=lambda x: (x[0], x[1]))
            if cands:
                return zf.read(cands[0][2])
    except Exception:
        pass
    return raw


def decode_subtitle_bytes(raw: bytes) -> tuple[str, str]:
    """Decode raw subtitle bytes reliably: ZIP unwrap -> BOM -> UTF-16 -> UTF-8 -> scored GBK/Big5/Shift-JIS."""
    if not raw:
        return "", "empty"
    raw = unwrap_subtitle_archive(raw)
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace"), "UTF-8-BOM"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        enc = "utf-16-le" if raw[:2] == b"\xff\xfe" else "utf-16-be"
        try:
            return raw.decode(enc), enc.upper()
        except UnicodeDecodeError:
            pass
    if len(raw) >= 8 and raw.count(b"\x00") > len(raw) // 4:
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                t = raw.decode(enc)
                if _score_decoded_text(t) > -0.3:
                    return t, enc.upper()
            except UnicodeDecodeError:
                pass
    try:
        return raw.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError:
        pass
    best, best_sc, best_lbl = "", -100.0, "latin1"
    for enc, lbl in (("gb18030", "GBK"), ("big5", "BIG5"), ("shift_jis", "Shift-JIS"), ("euc-kr", "EUC-KR")):
        try:
            txt = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        sc = _score_decoded_text(txt, allow_kana_bonus=(lbl == "Shift-JIS"))
        if sc > best_sc:
            best, best_sc, best_lbl = txt, sc, lbl
    return (best or raw.decode("utf-8", errors="replace")), best_lbl


def _hms_to_ms(h: str, m: str, s: str, frac: str, *, centi: bool = False) -> int:
    ms = int(frac) * 10 if centi else int(frac.ljust(3, "0")[:3])
    return ((int(h) * 3600) + (int(m) * 60) + int(s)) * 1000 + ms


_ASS_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})[.,](\d{2,3})$")


def _parse_ass_cues(text: str) -> list[SubtitleCue]:
    """Dynamically parse ASS/SSA [Events] Format: column order (DESIGN_ENGINEERING_GOVERNANCE.md §5.3)."""
    cues: list[SubtitleCue] = []
    in_events = False
    start_idx, end_idx, text_idx = 1, 2, 9
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            cols = [c.strip().lower() for c in line.split(":", 1)[1].split(",")]
            if "start" in cols:
                start_idx = cols.index("start")
            if "end" in cols:
                end_idx = cols.index("end")
            if "text" in cols:
                text_idx = cols.index("text")
            continue
        if not line.lower().startswith("dialogue:"):
            continue
        body = line.split(":", 1)[1].lstrip()
        max_col = max(start_idx, end_idx, text_idx)
        parts = body.split(",", max_col)
        if len(parts) <= max_col:
            continue
        sm = _ASS_TIME_RE.match(parts[start_idx].strip())
        em = _ASS_TIME_RE.match(parts[end_idx].strip())
        if not sm or not em:
            continue
        s_ms = _hms_to_ms(sm.group(1), sm.group(2), sm.group(3), sm.group(4), centi=(len(sm.group(4)) == 2))
        e_ms = _hms_to_ms(em.group(1), em.group(2), em.group(3), em.group(4), centi=(len(em.group(4)) == 2))
        ass_lines = [
            ln.strip()
            for ln in re.split(r"\\[Nn]", re.sub(r"\{[^}]*\}", "", parts[text_idx]))
            if ln.strip()
        ]
        clean = "\n".join(ass_lines)
        if clean:
            cues.append(SubtitleCue(len(cues) + 1, s_ms, max(s_ms + 500, e_ms), clean))
    return cues


_MICRODVD_RE = re.compile(r"^\{(\d+)\}\{(\d+)\}(.+)$")
_SAMI_SYNC_RE = re.compile(r"<SYNC\s+Start\s*=\s*(\d+)[^>]*>(.*?)(?=<SYNC\s+Start|\Z)", re.I | re.S)


def _parse_microdvd_cues(text: str, fps: float = 23.976) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    for raw_line in text.splitlines():
        m = _MICRODVD_RE.match(raw_line.strip())
        if not m:
            continue
        s_ms = int(round(int(m.group(1)) * 1000.0 / fps))
        e_ms = int(round(int(m.group(2)) * 1000.0 / fps))
        body = re.sub(r"\{[^}]*\}", "", m.group(3)).replace("|", " ").strip()
        if body:
            cues.append(SubtitleCue(len(cues) + 1, s_ms, max(s_ms + 500, e_ms), body))
    return cues


def _parse_sami_cues(text: str) -> list[SubtitleCue]:
    raw_hits: list[tuple[int, str]] = []
    for m in _SAMI_SYNC_RE.finditer(text):
        s_ms = int(m.group(1))
        chunk = re.sub(r"<br\s*/?>", " ", m.group(2), flags=re.I)
        chunk = re.sub(r"<[^>]+>", "", chunk)
        chunk = html.unescape(chunk).replace("\xa0", " ")
        chunk = re.sub(r"\s+", " ", chunk).strip()
        raw_hits.append((s_ms, chunk))
    cues: list[SubtitleCue] = []
    for i, (s_ms, body) in enumerate(raw_hits):
        if not body:
            continue
        next_ms = raw_hits[i + 1][0] if i + 1 < len(raw_hits) else (s_ms + 4000)
        e_ms = max(s_ms + 500, min(next_ms, s_ms + 12000))
        cues.append(SubtitleCue(len(cues) + 1, s_ms, e_ms, body))
    return cues


def parse_subtitle_cues(text: str) -> list[SubtitleCue]:
    """Parse SRT / VTT / ASS / MicroDVD(.sub) / SAMI(.smi) text into clean numbered SubtitleCues."""
    cues: list[SubtitleCue] = []
    low = text.lower()
    if "[events]" in low and "dialogue:" in low:
        return _parse_ass_cues(text)
    if "<sami" in low or "<sync " in low:
        smi = _parse_sami_cues(text)
        if smi:
            return smi

    blocks = re.split(r"\r?\n\r?\n+", text.strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = -1
        tm = None
        for idx, ln in enumerate(lines[:3]):
            tm = _SRT_TIME_RE.search(ln)
            if tm:
                t_idx = idx
                break
        if t_idx < 0 or tm is None:
            continue
        s_ms = _hms_to_ms(tm.group(1), tm.group(2), tm.group(3), tm.group(4))
        e_ms = _hms_to_ms(tm.group(5), tm.group(6), tm.group(7), tm.group(8))
        body_lines = [re.sub(r"<[^>]+>", "", ln).strip() for ln in lines[t_idx + 1 :]]
        body = "\n".join(ln for ln in body_lines if ln)
        if body:
            cues.append(SubtitleCue(len(cues) + 1, s_ms, max(s_ms + 500, e_ms), body))
    if not cues:
        mdvd = _parse_microdvd_cues(text)
        if mdvd:
            return mdvd
    return cues


_INTRO_TITLE_RE = re.compile(
    r"片头|开场预告|预告混剪|精华预告|精彩预告|片头预告|开场混剪|片头曲|主题曲|片头动画|片头介绍|"
    r"演职员|制作名单|制作人员|片商|厂牌|免责声明|版权声明|版权警告|字幕组|人物导视|开场导视|前情提要|"
    r"开场警告|官方警告|官网警告|正片开场警告|开场提醒|官方开场提醒|开场叮嘱|官方开场白|演员开场白|"
    r"违法网站|非法网站|正规渠道|官方渠道|支持正版|官方网站|盗版|法律责任|打破第四面墙|"
    r"片头花絮|GIGA\s*(?:片头|logo|预告|宣传|官方)|(?:^|[\s·\-_/【\[（(])(?:op|opening|intro|logo|preview|teaser|bumper)(?:$|[\s·\-_/】\]）)])",
    re.I,
)
_OUTRO_TITLE_RE = re.compile(
    r"片尾曲|片尾花絮|幕后花絮|制作花絮|下期预告|续集预告|NG\s*花絮|演职员表|片尾名单|片尾字幕|广告推荐|"
    r"(?:^|[\s·\-_/【\[（(])(?:ed|ending|outro|credits|bloopers)(?:$|[\s·\-_/】\]）)])",
    re.I,
)
_LYRIC_CUE_RE = re.compile(r"[♪♫♬♩]|^\s*(?:OP|ED|主题曲|片头曲|片尾曲)\s*[:：]", re.I)
_CREDIT_CUE_RE = re.compile(
    r"(?:GIGA|ギガ|PRESENTS|STARRING|DIRECTED\s+BY|PRODUCED\s+BY|監督|脚本|企画|製作|制作|出演|主題歌|挿入歌|"
    r"この作品はフィクション|本片纯属虚构|版权所有|免责声明|字幕组|翻译\s*[:：]|校对\s*[:：]|时间轴\s*[:：]|"
    r"违法网站|非法网站|正规渠道|官方渠道|支持正版|違法サイト|海賊版|著作権|公式(?:サイト|チャンネル)|"
    r"https?://|www\.)",
    re.I,
)
_INTRO_STUDIO_HINT_RE = re.compile(r"\b(?:GIGA|GHKO|GHPM|GHTK|GHLV|GTRL|ZEAA|TMA)\b|ギガ|特摄|特撮|女英雄|ヒロイン", re.I)


def filter_non_story_edge_chapters(
    chapters: list[dict[str, Any]],
    *,
    cues: list[SubtitleCue] | None = None,
    meta: dict[str, Any] | None = None,
    re_index: bool = False,
) -> list[dict[str, Any]]:
    """Conservatively strip opening studio bumpers/OPs/preview montages and trailing ED/bloopers.

    Never drops chapters when fewer than 3 chapters exist so short films stay intact.
    """
    if len(chapters) < 3:
        return list(chapters)
    out = [dict(ch) for ch in chapters]
    meta_blob = " ".join(
        str((meta or {}).get(k) or "")
        for k in ("number", "title", "studio", "plot")
    )
    meta_tags = " ".join(str(t) for t in ((meta or {}).get("tags") or []))
    studio_intro_prone = bool(_INTRO_STUDIO_HINT_RE.search(f"{meta_blob} {meta_tags}"))
    total_ms = max(
        max((int(ch.get("end_ms") or 0) for ch in out), default=0),
        int(float((meta or {}).get("runtime_sec") or 0) * 1000),
    )

    for _ in range(2):
        if len(out) < 3:
            break
        ch0, ch1 = out[0], out[1]
        s0 = int(ch0.get("start_ms") or 0)
        e0 = int(ch0.get("end_ms") or s0)
        dur0 = max(0, e0 - s0)
        s1 = int(ch1.get("start_ms") or e0)
        gap = max(0, s1 - e0)
        kind0 = str(ch0.get("kind") or "plot").strip().lower()
        kind1 = str(ch1.get("kind") or "plot").strip().lower()
        text0 = f"{ch0.get('title') or ''} {ch0.get('detail') or ''} {ch0.get('quote_text') or ''}"

        is_intro = False
        if kind0 in ("intro", "op", "opening", "preview", "credits"):
            is_intro = True
        elif s0 <= 240_000 and e0 <= 540_000 and dur0 <= 390_000 and _INTRO_TITLE_RE.search(text0):
            is_intro = True
        elif cues and s0 <= 210_000 and e0 <= 480_000 and dur0 <= 330_000:
            seg = [c for c in cues if s0 <= int(c.start_ms) <= e0]
            if seg:
                non_story_hits = sum(
                    1 for c in seg if _LYRIC_CUE_RE.search(c.text) or _CREDIT_CUE_RE.search(c.text)
                )
                if non_story_hits / len(seg) >= 0.55:
                    is_intro = True
        if (
            not is_intro
            and s0 <= 60_000
            and e0 <= 330_000
            and dur0 <= 270_000
            and (total_ms <= 0 or dur0 <= total_ms * 0.12)
            and kind0 == "nsfw"
            and kind1 == "plot"
            and (
                gap >= 15_000
                or bool(re.search(r"预告|混剪|闪回|快剪|高能开场|片头|特摄|GIGA|ギガ", text0, re.I))
                or (studio_intro_prone and dur0 <= 210_000)
            )
        ):
            is_intro = True

        if not is_intro:
            break
        out.pop(0)

    if len(out) >= 3:
        last = out[-1]
        dur_last = max(0, int(last.get("end_ms") or 0) - int(last.get("start_ms") or 0))
        kind_last = str(last.get("kind") or "plot").strip().lower()
        text_last = f"{last.get('title') or ''} {last.get('detail') or ''}"
        if kind_last in ("outro", "ed", "ending", "credits") or (
            dur_last <= 300_000 and _OUTRO_TITLE_RE.search(text_last)
        ):
            out.pop()

    if re_index:
        for i, ch in enumerate(out, 1):
            ch["idx"] = i
    return out


def compress_cues_for_llm(cues: list[SubtitleCue], max_chars: int = 32000) -> str:
    """Keep original line numbers and sample the entire timeline within the budget."""
    if not cues or max_chars <= 0:
        return ""
    entries: list[tuple[str, bool]] = [(f"[--- 开场 {_fmt_ms_clock(int(cues[0].start_ms))} ---]", True)]
    cue_indices: list[int] = []
    prev_e = 0
    for c in cues:
        cur_s = int(c.start_ms)
        gap_threshold = 20000 if cur_s <= 480000 else 60000
        if prev_e > 0 and cur_s - prev_e >= gap_threshold:
            gap_s = int(round((cur_s - prev_e) / 1000.0))
            gap_txt = f"{gap_s // 60}分{gap_s % 60}秒" if gap_s >= 60 else f"{gap_s}秒"
            entries.append((f"[--- 转场/静默约 {gap_txt} · 进入 {_fmt_ms_clock(cur_s)} ---]", True))
        flat_text = " / ".join(ln.strip() for ln in str(c.text).splitlines() if ln.strip())
        cue_indices.append(len(entries))
        entries.append((f"#{c.line_no} {flat_text}", False))
        prev_e = int(c.end_ms)
    full = "\n".join(line for line, _ in entries)
    if len(full) <= max_chars:
        return full

    # Reserve room for opening and ending, even for pathological single long cues.
    chosen: dict[int, str] = {}
    used = 0
    def add(index: int, *, clip: int | None = None) -> None:
        nonlocal used
        if index in chosen:
            return
        line = entries[index][0]
        if clip is not None:
            line = line[:clip]
        cost = len(line) + (1 if chosen else 0)
        if line and used + cost <= max_chars:
            chosen[index] = line
            used += cost

    endpoint_limit = max(1, (max_chars - 2) // 2)
    add(cue_indices[0], clip=endpoint_limit)
    add(cue_indices[-1], clip=endpoint_limit)
    # Scene markers are retained whenever they fit; a dense set is spread over time.
    markers = [i for i, (_, marker) in enumerate(entries) if marker]
    for index in markers:
        add(index)
    # Stratified rounds avoid exhausting the budget on the first half of a film.
    candidates = cue_indices[1:-1]
    stride = 1
    while stride < len(candidates):
        stride *= 2
    while stride:
        for pos in range(stride // 2, len(candidates), stride):
            add(candidates[pos])
        stride //= 2
    return "\n".join(chosen[i] for i in sorted(chosen))


_SUBTITLE_PROVIDER_LABELS = {
    "xunlei": "迅雷",
    "javzimu": "JavZimu",
    "avsubtitles": "AVSubtitles",
    "subtitlecat": "SubtitleCat",
}
_SHORT_MISS_HOURS = 6
_LONG_MISS_HOURS = 14 * 24
_SUBTITLE_ISSUE_LABELS = {
    "captcha": "需验证",
    "limited": "限流",
    "busy": "忙碌",
    "changed": "页面变动",
    "error": "异常",
    "timeout": "超时",
    "disabled": "已停用",
    "unsupported": "不支持",
    "auth": "未授权",
}


def _blocked_provider_labels(
    provider_errors: list[dict[str, Any]],
    diag_blocked: list[dict[str, Any]],
) -> list[str]:
    """Human-readable, de-duplicated labels for sources that blocked the search."""
    out: list[str] = []

    def add(provider: Any, state: Any) -> None:
        pid = str(provider or "").strip()
        st = str(state or "").strip().lower()
        if not pid or not st:
            return
        label = _SUBTITLE_PROVIDER_LABELS.get(pid.lower(), pid)
        text = f"{label}({_SUBTITLE_ISSUE_LABELS.get(st, st)})"
        if text not in out:
            out.append(text)

    for err in provider_errors or []:
        if not isinstance(err, dict):
            continue
        st = str(err.get("state") or "").strip().lower()
        if st in ("captcha", "limited", "busy", "error", "timeout", "changed"):
            add(err.get("provider"), st)
    for blk in diag_blocked or []:
        if isinstance(blk, dict):
            add(blk.get("provider"), blk.get("state"))
    return out


def _classify_subtitle_miss(
    items: list[Any],
    diag: dict[str, Any] | None,
    provider_errors: list[dict[str, Any]] | None,
    min_score: int,
) -> dict[str, Any]:
    """Turn a failed subtitle lookup into a crisp, actionable reason."""
    d = diag if isinstance(diag, dict) else {}
    best = d.get("best_below") if isinstance(d.get("best_below"), dict) else None
    blocked = _blocked_provider_labels(list(provider_errors or []), list(d.get("blocked") or []))
    reason_code = "source_blocked" if blocked else ("low_score" if best or items else "no_candidates")
    cooldown_hours = _SHORT_MISS_HOURS if blocked else _LONG_MISS_HOURS
    if reason_code == "source_blocked":
        error = f"部分字幕源受限未完整检索（{'、'.join(blocked)}）"
        error += (f"，其余来源最高仅 {best['score']} 分（低于 {min_score} 分线）" if best
                  else "，其余来源暂无匹配")
        next_step = f"自动检索冷却 {_SHORT_MISS_HOURS} 小时，完成验证或手动重试可提前恢复"
    elif reason_code == "low_score":
        if best:
            error = f"已有候选但未达 {min_score} 分自动采纳线（最高：{best['name']} · {best['score']} 分）"
        else:
            error = f"候选正文未能核对或未达 {min_score} 分线"
        next_step = "已冷却 14 天不再重复自动抓，可随时点「挑字」手动选用"
    else:
        error = "已查询全部可用字幕源，暂未收录该番号字幕"
        next_step = "已冷却 14 天不再重复自动抓，后续出新字幕会自动再查"
    return {
        "reason_code": reason_code,
        "error": error,
        "next_step": next_step,
        "cooldown_days": cooldown_hours // 24,
        "cooldown_hours": cooldown_hours,
        "blocked_providers": blocked,
        "best_candidate": best,
    }


def _summarize_batch_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Count batch outcomes, including legacy rows saved before reason_code existed."""
    summary: dict[str, Any] = {
        "hit": 0,
        "no_candidates": 0,
        "low_score": 0,
        "source_blocked": 0,
        "error": 0,
        "failed_total": 0,
        "retryable_keys": [],
        "has_captcha_block": False,
        "blocked_providers": [],
    }
    for item in results or []:
        if not isinstance(item, dict):
            continue
        for label in item.get("blocked_providers") or []:
            if isinstance(label, str) and label and label not in summary["blocked_providers"]:
                summary["blocked_providers"].append(label)
                if "验证" in label:
                    summary["has_captcha_block"] = True
        if item.get("ok"):
            summary["hit"] += 1
            continue
        summary["failed_total"] += 1
        rc = str(item.get("reason_code") or "").strip()
        if rc not in ("no_candidates", "low_score", "source_blocked", "error"):
            err = str(item.get("error") or "")
            rc = "low_score" if ("综合分" in err or "评分" in err) else "error"
        summary[rc] += 1
        ck = str(item.get("canonical_key") or "")
        if rc in ("source_blocked", "error") and ck:
            summary["retryable_keys"].append(ck)
    return summary


class _BatchStopped(Exception):
    """This item is no longer owned by this worker. Roll back uncommitted records."""


class SubtitlePlotService:
    """Manages 3-tier subtitle discovery, plot chapter splitting, controlled plot tags & Story Mode."""

    def __init__(
        self,
        db: DatabaseManager,
        llm: LLMCore,
        subtitles_dir: Path,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.subtitles_dir = Path(subtitles_dir)
        self.subtitles_dir.mkdir(parents=True, exist_ok=True)
        self._cache_write_lock = threading.Lock()
        self._cue_info = threading.local()
        self._clear_interrupted_writes()
        self.proxy_router = proxy_router
        self.providers = SubtitleProviderRegistry(proxy_router=proxy_router, transport=transport)
        self.providers.get("avsubtitles").bind_limits(db)
        self._provider_issues: dict[str, tuple[str, float]] = {}
        from server.ai.subtitle_review import SubtitleReview
        self.review = SubtitleReview(self)
        self._estimate_cache = TTLCache(60, 32)
        self._analyzed_films_cache = TTLCache(60, 64)
        self._analyzed_index_cache = TTLCache(60, 32)
        self._chapter_start_lock = threading.Lock()
        self.playback_active = lambda: False
        self._plot_tags_summary_cache: tuple[float, list[dict[str, Any]], tuple] | None = None
        self._plot_tags_summary_caches: dict[tuple, tuple] = {}
        self.story_jobs = StoryJobs()
        self._plot_tags_lock = threading.Lock()
        self._batch_lock = threading.Lock()
        self._batch_stop = threading.Event()
        self._batch_threads: dict[int, threading.Thread] = {}
        self._seed_plot_tags()

    def _seed_plot_tags(self) -> None:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            for name, _cat in SEED_PLOT_TAGS:
                uconn.execute(
                    "INSERT INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'seed', 0, ?) "
                    "ON CONFLICT(name) DO UPDATE SET status='seed' WHERE status NOT IN ('seed','custom')",
                    (name, now),
                )
            consolidate_plot_tag_synonyms(uconn)

    @staticmethod
    def _clean_plot_tag_name(raw: Any) -> str:
        s = re.sub(r"[#\[\]《》「」\s]+", "", str(raw or "").strip())
        if not s or len(s) < 2 or len(s) > 16:
            return ""
        return s

    @staticmethod
    def _score_chapter_for_tag(ch: dict[str, Any], tag: str, aliases: list[str] | None = None) -> float:
        """Zero-AI chapter relevance scorer ported from legacy `_score_chapter_for_tag`."""
        terms = [t.strip().lower() for t in [tag, *(aliases or [])] if str(t or "").strip()]
        if not terms:
            return 0.0
        title = str(ch.get("title") or "").lower()
        detail = str(ch.get("detail") or ch.get("summary") or "").lower()
        quote = str(ch.get("quote_text") or "").lower()
        ch_tags = {str(t).strip().lower() for t in (ch.get("tags") or []) if str(t or "").strip()}
        body = f"{title} {detail} {quote}"
        best = 0.0
        for term in terms:
            sc = 0.0
            if term in ch_tags:
                sc += 8.0
            if term in title:
                sc += 6.0
            elif term in body:
                sc += 4.0
            elif len(term) >= 4:
                # 2-char bigram decomposition for 4+ char Chinese tropes (legacy rule)
                grams = [term[i : i + 2] for i in range(0, len(term) - 1, 2) if len(term[i : i + 2]) == 2]
                hits_t = sum(1 for g in grams if g in title)
                hits_b = sum(1 for g in grams if g in body)
                if hits_b >= 2:
                    sc += hits_t * 1.6 + hits_b * 1.0
            elif len(term) == 3:
                grams = [term[:2], term[1:]]
                if sum(1 for g in grams if g in body) >= 2:
                    sc += 2.4
            if sc > best:
                best = sc
        if best <= 0.0:
            return 0.0
        if str(ch.get("kind") or "") == "plot":
            best += 0.9
        if quote:
            best += 0.45
        if detail:
            best += 0.25
        return best

    def _record_plot_tags(
        self,
        tags: list[str],
        *,
        canonical_key: str = "",
        replace_existing: bool = False,
    ) -> list[str]:
        """Persist controlled plot tags via alias normalization & promote frequent, curated candidates.

        Returns the list of newly promoted tag names so callers can zero-AI retro-backfill existing films.
        """
        now = utc_now_iso()
        newly_promoted: list[str] = []
        with self.db.user_db() as uconn:
            alias_map = {
                str(r["alias"]).strip().lower(): str(r["target"]).strip()
                for r in uconn.execute("SELECT alias, target FROM plot_tag_aliases").fetchall()
                if str(r["alias"] or "").strip() and str(r["target"] or "").strip()
            }
            active_vocab = [
                str(r["name"])
                for r in uconn.execute("SELECT name FROM plot_tags WHERE status IN ('seed', 'custom', 'promoted')").fetchall()
            ]
            active_lower = {n.lower(): n for n in active_vocab}
            if replace_existing and canonical_key:
                uconn.execute("DELETE FROM media_plot_tags WHERE canonical_key = ?", (canonical_key,))

            resolved_tags: list[str] = []
            for raw_tag in tags:
                cleaned = self._clean_plot_tag_name(raw_tag)
                if not cleaned:
                    continue
                low = cleaned.lower()
                target = CANONICAL_PLOT_SYNONYMS.get(cleaned) or alias_map.get(low)
                if target and not are_plot_tags_false_friends(cleaned, target):
                    cleaned = CANONICAL_PLOT_SYNONYMS.get(target, target)
                cleaned = active_lower.get(cleaned.lower(), cleaned)
                if cleaned not in resolved_tags:
                    resolved_tags.append(cleaned)

            min_hits = adaptive_plot_promote_threshold(_split_count(uconn))
            for tn in resolved_tags:
                prev = uconn.execute("SELECT status FROM plot_tags WHERE name = ?", (tn,)).fetchone()
                prev_status = str(prev["status"]) if prev else ""
                uconn.execute(
                    "INSERT OR IGNORE INTO plot_tags(name, status, hit_count, created_at) "
                    "VALUES(?, 'candidate', 0, ?)",
                    (tn, now),
                )
                if canonical_key:
                    uconn.execute(
                        "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,1.0,?)",
                        (canonical_key, tn, now),
                    )
                    cnt = int(
                        uconn.execute(
                            "SELECT COUNT(DISTINCT canonical_key) FROM media_plot_tags WHERE tag_name = ?",
                            (tn,),
                        ).fetchone()[0]
                    )
                else:
                    row = uconn.execute("SELECT hit_count FROM plot_tags WHERE name = ?", (tn,)).fetchone()
                    cnt = int(row["hit_count"]) + 1 if row else 1
                next_status = prev_status
                if prev_status not in ("seed", "custom"):
                    next_status = "promoted" if cnt >= min_hits and not is_noisy_plot_tag(tn) else "candidate"
                uconn.execute(
                    "UPDATE plot_tags SET hit_count = ?, status = ? WHERE name = ?",
                    (cnt, next_status, tn),
                )
                if prev_status != "promoted" and next_status == "promoted":
                    newly_promoted.append(tn)
            prune_exploded_plot_tags(uconn)
            if newly_promoted:
                retained = {r[0] for r in uconn.execute("SELECT name FROM plot_tags WHERE status='promoted'")}
                newly_promoted = [tn for tn in newly_promoted if tn in retained]

        self._plot_tags_summary_cache = None
        if newly_promoted:
            # Zero-AI retro-match newly promoted tags across all already-split films immediately (<1s, 0 LLM tokens)
            try:
                self.backfill_plot_tags_zero_ai(tag_names=newly_promoted)
            except Exception:
                pass
        return newly_promoted

    def add_custom_plot_tag(self, name: str, aliases: list[str] | None = None) -> dict[str, Any]:
        """Add or promote a plot tag with optional synonym aliases, then zero-AI match all existing split films."""
        tn = self._clean_plot_tag_name(name)
        tn = CANONICAL_PLOT_SYNONYMS.get(tn, tn)
        if not tn:
            raise ValueError("剧情标签名称长度需为 2–16 个字")
        now = utc_now_iso()
        clean_aliases = [
            a for a in (self._clean_plot_tag_name(x) for x in (aliases or []))
            if a and a.lower() != tn.lower() and not are_plot_tags_false_friends(a, tn)
            and CANONICAL_PLOT_SYNONYMS.get(a, tn) == tn
        ]
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO plot_tags(name, status, hit_count, created_at) VALUES(?, 'custom', 0, ?) "
                "ON CONFLICT(name) DO UPDATE SET status = CASE WHEN status='seed' THEN 'seed' ELSE 'custom' END",
                (tn, now),
            )
            for al in clean_aliases:
                uconn.execute(
                    "INSERT INTO plot_tag_aliases(alias, target, created_at) VALUES(?, ?, ?) "
                    "ON CONFLICT(alias) DO UPDATE SET target = excluded.target",
                    (al, tn, now),
                )
        self._plot_tags_summary_cache = None
        bf = self.backfill_plot_tags_zero_ai(tag_names=[tn])
        return {"ok": True, "tag": tn, "aliases": clean_aliases, **bf}

    def backfill_plot_tags_zero_ai(self, *, tag_names: list[str] | None = None) -> dict[str, Any]:
        """Zero-LLM-token retro-matcher: binds newly added/promoted plot tags onto ALL already-split films
        using a 2-char prefix-bucket index over existing media_chapters & catalog metadata (no LLM tokens).
        """
        t0 = time.monotonic()
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            prune_exploded_plot_tags(uconn)
            want = {self._clean_plot_tag_name(t) for t in tag_names or []}
            target_tags = [
                r[0] for r in uconn.execute(
                    "SELECT name FROM plot_tags WHERE status IN ('seed', 'custom', 'promoted') "
                    "ORDER BY (status='seed') DESC, hit_count DESC, name"
                ) if not want or r[0] in want
            ][:250]
            if not target_tags:
                return {"ok": True, "tags_scanned": 0, "films_scanned": 0, "new_bindings": 0, "elapsed_ms": 0}
            target_set = set(target_tags)
            aliases_by_tag: dict[str, list[str]] = {}
            for r in uconn.execute("SELECT alias, target FROM plot_tag_aliases").fetchall():
                tgt = str(r["target"] or "").strip()
                if tgt in target_set and not are_plot_tags_false_friends(r["alias"], tgt):
                    aliases_by_tag.setdefault(tgt, []).append(str(r["alias"]))

            ph_ex = ",".join("?" * len(target_tags))
            existing_pairs = {
                (str(r[0]), str(r[1]))
                for r in uconn.execute(
                    f"SELECT canonical_key, tag_name FROM media_plot_tags WHERE tag_name IN ({ph_ex})",
                    tuple(target_tags),
                ).fetchall()
            }
            chap_rows = uconn.execute(
                "SELECT canonical_key, summary, chapters_json FROM media_chapters WHERE status = 'ok'"
            ).fetchall()

        # Restrict strictly to real catalog_items (never bind LEGACY-ID ghosts)
        with self.db.catalog_db() as cconn:
            real_catalog = {
                str(r["canonical_key"]): f"{r['title'] or ''} {r['plot'] or ''} {r['tags_json'] or ''}".lower()
                for r in cconn.execute("SELECT canonical_key, title, plot, tags_json FROM catalog_items").fetchall()
            }

        # Build 2-char prefix bucket index (O(len(text)) per film instead of O(len(text) * num_tags)!)
        term_to_tags: dict[str, set[str]] = {}
        for tn in target_tags:
            for raw_t in (tn, *aliases_by_tag.get(tn, [])):
                tl = raw_t.strip().lower()
                if len(tl) >= 2:
                    term_to_tags.setdefault(tl, set()).add(tn)
        if not term_to_tags:
            return {"ok": True, "tags_scanned": len(target_tags), "films_scanned": 0, "new_bindings": 0, "elapsed_ms": 0}

        p2_map: dict[str, list[str]] = {}
        cat_p2_map: dict[str, list[str]] = {}
        for t in term_to_tags:
            p2 = t[:2]
            p2_map.setdefault(p2, []).append(t)
            if len(t) >= 3:
                cat_p2_map.setdefault(p2, []).append(t)
        p2_keys = set(p2_map.keys())
        cat_p2_keys = set(cat_p2_map.keys())

        # Optional 2-char bigram fallback ONLY for targeted 1..10 tags (e.g. newly added/promoted tag)
        bigram_rules: list[tuple[str, list[list[str]]]] = []
        if tag_names and len(target_tags) <= 10:
            for tn in target_tags:
                bgs = [
                    [t[i : i + 2] for i in range(0, len(t) - 1, 2) if len(t[i : i + 2]) == 2]
                    for t in (tn.lower(), *(a.lower() for a in aliases_by_tag.get(tn, [])))
                    if len(t) >= 4
                ]
                bgs = [bg for bg in bgs if len(bg) >= 2]
                if bgs:
                    bigram_rules.append((tn, bgs))

        new_pairs: list[tuple[str, str, float, str]] = []
        films_scanned = 0
        for r in chap_rows:
            ck = str(r["canonical_key"])
            cat_low = real_catalog.get(ck)
            if cat_low is None:
                continue
            films_scanned += 1
            raw_chap = str(r["chapters_json"] or "")
            if "\\u" in raw_chap:
                try:
                    raw_chap = json.dumps(json.loads(raw_chap), ensure_ascii=False)
                except Exception:
                    pass
            summary_low = str(r["summary"] or "").lower()
            chap_low = f"{summary_low} {raw_chap.lower()}"

            matched_conf: dict[str, float] = {}
            if len(chap_low) >= 2:
                bg = {chap_low[i : i + 2] for i in range(len(chap_low) - 1)}
                for p2 in (bg & p2_keys):
                    for term in p2_map[p2]:
                        if len(term) == 2 or term in chap_low:
                            conf = 0.92 if term in summary_low else 0.85
                            for tn in term_to_tags[term]:
                                if conf > matched_conf.get(tn, 0.0):
                                    matched_conf[tn] = conf
            if cat_p2_keys and len(cat_low) >= 3:
                cbg = {cat_low[i : i + 2] for i in range(len(cat_low) - 1)}
                for p2 in (cbg & cat_p2_keys):
                    for term in cat_p2_map[p2]:
                        if term in cat_low:
                            for tn in term_to_tags[term]:
                                if 0.78 > matched_conf.get(tn, 0.0):
                                    matched_conf[tn] = 0.78
            if bigram_rules:
                for tn, bgs in bigram_rules:
                    if tn in matched_conf:
                        continue
                    for bg_req in bgs:
                        if all(g in chap_low for g in bg_req):
                            matched_conf[tn] = 0.75
                            break
            for tn, conf in matched_conf.items():
                if (ck, tn) not in existing_pairs:
                    existing_pairs.add((ck, tn))
                    new_pairs.append((ck, tn, conf, now))

        inserted = 0
        with self.db.user_db() as uconn:
            for i in range(0, len(new_pairs), 1000):
                chunk = new_pairs[i : i + 1000]
                cur = uconn.executemany(
                    "INSERT OR IGNORE INTO media_plot_tags(canonical_key, tag_name, confidence, created_at) VALUES(?,?,?,?)",
                    chunk,
                )
                inserted += max(0, int(cur.rowcount or 0))
            if target_tags:
                ph = ",".join("?" * len(target_tags))
                cnts = dict(
                    uconn.execute(
                        f"SELECT tag_name, COUNT(DISTINCT canonical_key) FROM media_plot_tags "
                        f"WHERE tag_name IN ({ph}) GROUP BY tag_name",
                        tuple(target_tags),
                    ).fetchall()
                )
                for tn in target_tags:
                    if tag_names:
                        uconn.execute("UPDATE plot_tags SET hit_count = MAX(hit_count, ?) WHERE name = ?", (int(cnts.get(tn, 0)), tn))
                    else:
                        uconn.execute("UPDATE plot_tags SET hit_count = ? WHERE name = ?", (int(cnts.get(tn, 0)), tn))
                prune_exploded_plot_tags(uconn)
        self._plot_tags_summary_cache = None
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        return {
            "ok": True,
            "tags_scanned": len(target_tags),
            "films_scanned": films_scanned,
            "new_bindings": inserted,
            "elapsed_ms": elapsed_ms,
            "summary": f"零 AI 消耗扫描 {films_scanned} 部已拆解影片、核对 {len(target_tags)} 个剧情标签，新增归属 {inserted} 条（耗时 {elapsed_ms}ms）",
        }

    @staticmethod
    def _local_subtitles(db, canonical_key, source_ids, include_cloud=False):
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        cloud_keys, cloud_roots = get_cloud_mount_scope(db)

        with db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            srcs = (
                cconn.execute(
                    "SELECT s.id,s.library_key,s.file_path,s.is_online,s.is_strm,s.version_tags_json,l.root_path "
                    "FROM catalog_sources s LEFT JOIN libraries l ON l.library_key=s.library_key WHERE s.item_id=?",
                    (row["id"],),
                ).fetchall()
                if row
                else []
            )

        # If two online cuts share a folder, the longest matching video stem owns the
        # sidecar. Exclude offline/replaced sources so a deleted original file never
        # blocks its _restored / cracked replacement from matching the sidecar.
        sibling_stems: dict[Path, set[str]] = {}
        for video in srcs:
            if video["file_path"] and (video["is_online"] or video["is_strm"]):
                path = Path(video["file_path"])
                sibling_stems.setdefault(path.parent, set()).add(path.stem.casefold())
        if source_ids is not None:
            srcs = [s for s in srcs if int(s["id"]) in source_ids]
        visible_stems: dict[Path, set[str]] = {}
        for video in srcs:
            if video["file_path"] and (video["is_online"] or video["is_strm"]):
                path = Path(video["file_path"])
                visible_stems.setdefault(path.parent, set()).add(path.stem.casefold())
        hardsub = any("中字" in json.loads(s["version_tags_json"] or "[]") for s in srcs)
        _restore_suffix_re = re.compile(
            r"(?:[._\- ]+(?:restored?|decensored|uncensored|cracked|ltx))+$",
            re.I,
        )
        code_variants = [v.casefold() for v in code_search_variants(canonical_key, max_variants=3) if v] if canonical_key else []

        # A local text sidecar can be used without resolving or opening its STRM target.
        for s in srcs:
            if not s["file_path"] or (not s["is_online"] and not s["is_strm"]):
                continue
            vp = Path(s["file_path"])
            if not vp.is_absolute() or ".." in vp.parts or str(vp).startswith(("//", "\\\\")):
                continue
            root = Path(s["root_path"]) if s["root_path"] else None
            if root and not vp.is_relative_to(root):
                continue
            if (not include_cloud or s["is_strm"]) and (
                str(s["library_key"] or "") in cloud_keys or is_path_on_cloud_mount(vp, cloud_roots)
            ):
                continue
            stem_low = vp.stem.casefold()
            base_stem_low = _restore_suffix_re.sub("", stem_low).strip()
            stems = sibling_stems.get(vp.parent) or {stem_low}
            vis_stems = visible_stems.get(vp.parent) or {stem_low}
            try:
                parent = vp.parent.resolve()
                if (not include_cloud or s["is_strm"]) and is_path_on_cloud_mount(parent, cloud_roots):
                    continue
                if root and not parent.is_relative_to(root.resolve()):
                    continue
                if not vp.parent.is_dir():
                    continue
                with os.scandir(vp.parent) as it:
                    for entry in it:
                        ep = Path(entry.path)
                        if ep.suffix.lower() not in SUB_EXTS or not entry.is_file(follow_symlinks=False):
                            continue
                        stem = ep.stem.casefold()
                        owner = max((v for v in stems if stem == v or stem.startswith((v + ".", v + "_"))),
                                    default="", key=len)
                        restore_match = (
                            bool(base_stem_low)
                            and base_stem_low != stem_low
                            and (stem == base_stem_low or stem.startswith((base_stem_low + ".", base_stem_low + "_")))
                            and (not owner or (owner == base_stem_low and base_stem_low in vis_stems))
                        )
                        alternative = not s["is_strm"] and len(stems) == 1 and bool(code_variants) and any(
                            re.search(rf"(?<![a-z0-9]){re.escape(cv)}(?![a-z0-9])", stem)
                            for cv in code_variants
                        )
                        if owner == stem_low or restore_match or (not owner and alternative):
                            if str(ep) not in seen:
                                seen.add(str(ep))
                                found.append({
                                    "source": "local",
                                    "source_id": int(s["id"]),
                                    "path": str(ep),
                                    "filename": ep.name,
                                    "analysis_only": False,
                                })
            except (OSError, RuntimeError):
                continue

        return found, hardsub

    def discover_subtitles(self, canonical_key: str, *, include_cloud: bool = False,
                           source_ids: set[int] | None = None, local_only: bool = False,
                           cached_ids: set[str] | None = None) -> list[dict[str, Any]]:
        """Non-recursive 3-tier discovery: (1) local sidecar (os.scandir, skips cloud mounts unless manual), (2) AVera cached."""
        found, hardsub = self._local_subtitles(self.db, canonical_key, source_ids, include_cloud)
        seen = {sub["path"] for sub in found}
        if local_only:
            return found
        # Tier 2: AVera /data/assets/subtitles/ cached subtitles (from migration, upload, or analysis_only)
        with self.db.user_db() as uconn:
            owned = uconn.execute(
                "SELECT filename, source, provider, analysis_only FROM subtitle_owned WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchall()
        for o in owned:
            p = self.subtitles_dir / o["filename"]
            if cached_ids is not None and p.stem not in cached_ids:
                continue
            if p.parent == self.subtitles_dir and not p.is_symlink() and p.is_file() and str(p) not in seen:
                seen.add(str(p))
                found.append({
                    "source": o["source"] or "cached",
                    "path": str(p),
                    "filename": o["filename"],
                    "analysis_only": bool(o["analysis_only"]) or hardsub,
                })

        if cached_ids is not None:
            return found
        # Also check direct canonical_key filename in subtitles_dir
        try:
            with os.scandir(self.subtitles_dir) as it:
                for entry in it:
                    if entry.is_file() and Path(entry.name).suffix.lower() in SUB_EXTS:
                        if canonical_key.lower() in entry.name.lower() and entry.path not in seen:
                            seen.add(entry.path)
                            found.append({
                                "source": "cached",
                                "path": entry.path,
                                "filename": entry.name,
                                "analysis_only": hardsub,
                            })
        except OSError:
            pass

        return found

    def _item_has_hardsub_zh(self, canonical_key: str) -> bool:
        """Detect if item has embedded Chinese hardsubs (-C / version_tags='中字' with has_external_sub=0) (P1-4)."""
        if not canonical_key:
            return False
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                return False
            srcs = cconn.execute(
                "SELECT file_path, version_tags_json, has_external_sub FROM catalog_sources WHERE item_id = ?",
                (int(row["id"]),),
            ).fetchall()
        for s in srcs:
            if int(s["has_external_sub"] or 0):
                continue
            vtags = json.loads(s["version_tags_json"] or "[]")
            fp = str(s["file_path"] or "")
            if "中字" in vtags or re.search(r"[-_ ]C(?:[-_ .]|$)", Path(fp).stem, re.I):
                return True
        return False

    def save_uploaded_subtitle(
        self,
        canonical_key: str,
        filename: str,
        raw_bytes: bytes,
        *,
        analysis_only: bool | None = None,
        source: str = "upload",
    ) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        if ext not in SUB_EXTS:
            raise ValueError(f"不支持的字幕格式 {ext}，仅支持 {', '.join(SUB_EXTS)}")
        if len(raw_bytes) > 5 * 1024 * 1024:
            raise ValueError("字幕文件超过 5MB 上限")
        text, encoding = decode_subtitle_bytes(raw_bytes)
        cues = parse_subtitle_cues(text)
        eff_analysis_only = self._item_has_hardsub_zh(canonical_key) if analysis_only is None else bool(analysis_only)
        sid = hashlib.sha256(raw_bytes).hexdigest()[:24]
        stored_name = f"{sid}{ext}"
        dst = self.subtitles_dir / stored_name
        dst.write_text(text, encoding="utf-8")
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            # P1-4: Write both subtitle_owned (INSERT OR REPLACE) and subtitle_item so list_item_subtitles sees it!
            uconn.execute(
                "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                (sid, canonical_key, now),
            )
            uconn.execute(
                "INSERT OR REPLACE INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (canonical_key, stored_name, source, "local", 1 if eff_analysis_only else 0, now),
            )
            uconn.execute(
                "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (canonical_key, filename, source, "local", sid, "upload", now),
            )
        return {
            "ok": True,
            "id": sid,
            "subtitle_id": sid,
            "canonical_key": canonical_key,
            "filename": stored_name,
            "encoding": encoding,
            "cue_count": len(cues),
            "analysis_only": eff_analysis_only,
        }

    def extract_embedded_soft_sub(self, canonical_key: str) -> dict[str, Any]:
        """Extract first embedded soft subtitle from a local non-cloud video and cache it (Caretaker P0-8)."""
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                return {"ok": False, "reason": "item_not_found"}
            srcs = cconn.execute(
                "SELECT file_path, library_key, is_strm, is_online FROM catalog_sources WHERE item_id = ? AND is_online = 1",
                (int(row["id"]),),
            ).fetchall()
        for s in srcs:
            if int(s["is_strm"] or 0) or str(s["library_key"] or "") in cloud_keys:
                continue
            vp = Path(str(s["file_path"] or ""))
            if is_path_on_cloud_mount(vp, _cloud_roots):
                continue
            try:
                if not vp.is_file():
                    continue
            except OSError:
                continue
            extracted = self.extract_embedded_subtitle(vp)
            if extracted and len(extracted.strip()) >= 20:
                stored = self._store_cached_subtitle(
                    extracted.encode("utf-8"),
                    canonical_key=canonical_key,
                    filename=f"{canonical_key}.embedded.srt",
                    source="embedded",
                    provider="ffmpeg",
                )
                return {"ok": True, **stored}
        return {"ok": False, "reason": "no_embedded_sub"}

    def auto_match_one(
        self, canonical_key: str, *, min_score: int = 60, lang: str = "chs",
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Apply the same content score as manual search before saving a new film's subtitle."""
        def check_active() -> None:
            if stop_event is not None and stop_event.is_set():
                raise _BatchStopped

        diag: dict[str, Any] = {"best_below": None, "blocked": []}
        try:
            check_active()
            sr = (self.search_online(canonical_key=canonical_key, stop_event=stop_event)
                  if stop_event is not None else self.search_online(canonical_key=canonical_key))
            match = self._verified_language(
                sr["items"], self._item_meta(canonical_key), min_score, check_active, lang, diag=diag)
            if not match:
                errors = [e for e in (sr.get("errors") or []) if isinstance(e, dict)]
                miss = _classify_subtitle_miss(list(sr.get("items") or []), diag, errors, min_score)
                return {
                    "ok": False, "saved": False,
                    "reason": f"没有正文可核对且综合分达到 {min_score} 的字幕，可在字幕管理中另选。",
                    **miss,
                }
            best, raw = match
            saved = self.save_online_subtitle(
                canonical_key=canonical_key, provider=best["provider"], ref=best["ref"],
                lang=lang, _checked_lang=best["lang_tag"],
                name=best["name"], _checked_raw=raw, _check_active=check_active, _auto_match=True,
            )
            self._clear_subtitle_cooldown_key(canonical_key)
        except _BatchStopped:
            return {"ok": False, "saved": False, "reason": "巡检暂停，稍后重试。"}
        return {
            "ok": True, "saved": True, "provider": best["provider"],
            "subtitle_id": saved["subtitle_id"], "analysis_only": bool(saved.get("analysis_only")),
            "score": best["score"], "score_kind": best["score_kind"],
        }

    def extract_embedded_subtitle(self, video_path: Path) -> str:
        """Tier 2: Extract first embedded soft subtitle track via ffmpeg in <1s without touching original file."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not video_path.is_file():
            return ""
        try:
            from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

            proc = run_ffmpeg_guarded(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video_path), "-map", "0:s:0", "-f", "srt", "pipe:1"],
                mode="snap",
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=15,
                wait_timeout=3.0,
            )
            if proc.returncode == 0 and proc.stdout:
                txt, _ = decode_subtitle_bytes(proc.stdout)
                return txt
        except (FFmpegBusyError, Exception):
            pass
        return ""

    def _full_item_meta(self, canonical_key: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, canonical_key, number, title, plot, actors_json, tags_json, runtime_sec "
                "FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        if not row:
            return {
                "id": 0,
                "canonical_key": canonical_key,
                "number": canonical_key,
                "title": "",
                "plot": "",
                "actors": [],
                "tags": [],
                "runtime_sec": 0,
            }
        d = dict(row)
        try:
            d["actors"] = [str(x).strip() for x in json.loads(d.get("actors_json") or "[]") if str(x).strip()]
        except Exception:
            d["actors"] = []
        try:
            d["tags"] = [str(x).strip() for x in json.loads(d.get("tags_json") or "[]") if str(x).strip()]
        except Exception:
            d["tags"] = []
        return d

    def _active_plot_vocab(self) -> list[str]:
        vocab: list[str] = []
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT name FROM plot_tags WHERE status IN ('seed', 'custom', 'promoted') ORDER BY hit_count DESC, name ASC LIMIT 80"
            ).fetchall():
                nm = str(r["name"] or "").strip()
                if nm and nm not in vocab:
                    vocab.append(nm)
        for nm, _cat in SEED_PLOT_TAGS:
            if nm not in vocab:
                vocab.append(nm)
        return vocab[:80]

    def _resolve_display_name(self, canonical_key: str, sid: str, fallback_file: str) -> str:
        """Resolve a human-readable subtitle filename instead of exposing a bare 24-hex hash."""
        fn = (fallback_file or "").strip()
        is_hash = bool(re.match(r"^[0-9a-f]{24}\.[a-z0-9]{2,4}$", fn, re.I))
        if not is_hash and fn:
            return fn
        if sid:
            with self.db.user_db() as uconn:
                vr = uconn.execute(
                    "SELECT filename, provider FROM subtitle_version WHERE sid = ? AND canonical_key = ? "
                    "AND filename != '' ORDER BY id DESC LIMIT 1",
                    (sid, canonical_key),
                ).fetchone()
            if vr and vr["filename"]:
                cand = str(vr["filename"]).strip()
                if not re.match(r"^[0-9a-f]{24}\.[a-z0-9]{2,4}$", cand, re.I):
                    return cand
        ext = Path(fn).suffix.lower() if "." in fn else ".srt"
        if ext not in SUB_EXTS:
            ext = ".srt"
        meta = self._item_meta(canonical_key) if canonical_key else {}
        num = str(meta.get("number") or canonical_key or "subtitle").strip()
        safe_num = re.sub(r'[\\/:*?"<>|]+', "_", num) or "subtitle"
        return f"{safe_num}.chs{ext}"

    def _clean_save_filename(self, canonical_key: str, raw_name: str, lang: str, text: str, ext: str) -> str:
        meta = self._item_meta(canonical_key) if canonical_key else {}
        num = str(meta.get("number") or canonical_key or "subtitle").strip()
        safe_num = re.sub(r'[\\/:*?"<>|]+', "_", num) or "subtitle"
        tag = lang_tag_of(lang, raw_name)
        if tag == "und":
            if (lang or "").strip().lower() in ("chs", "cht", "chs&eng", "eng", "jpn"):
                tag = lang.strip().lower()
            elif _cn_ratio(text) >= 0.40:
                tag = "chs"
        return f"{safe_num}.{tag}{ext}"

    def load_cues_with_source(
        self, canonical_key: str, *, user_id: int = 1
    ) -> tuple[list[SubtitleCue], str, bool, dict[str, Any]]:
        """Deterministic multi-subtitle priority cascade (1:1 legacy parity):
        1. User-pinned `subtitle_choice` (explicit manual choice always wins)
        2. Ranked local sidecar & cached subtitles: video-stem match + Chinese filename/content + complete cues
        3. Local non-cloud embedded soft subtitle extraction via ffmpeg
        """
        from server.ai.subtitle_access import _tag, reader_tracks

        def edition(row):
            return row["id"], row["library_key"], _tag(row["file_path"], row["file_size"], row["oshash"])

        scope = reader_tracks(self.db, canonical_key, user_id, selected=True)
        # 1. Explicit user-pinned subtitle_choice
        with self.db.user_db() as uconn:
            ch_row = uconn.execute(
                "SELECT subtitle_id FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        if ch_row and ch_row["subtitle_id"]:
            sid = str(ch_row["subtitle_id"]).strip()
            p_pinned = self._find_cached_file(sid) if scope is None or sid in scope.cached else None
            if p_pinned and p_pinned.is_file():
                txt, _ = decode_subtitle_bytes(p_pinned.read_bytes())
                cues = parse_subtitle_cues(txt)
                if cues:
                    sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
                    disp = self._resolve_display_name(canonical_key, sid, p_pinned.name)
                    self._cue_info.track = (sid, None)
                    return cues, sha, self._item_has_hardsub_zh(canonical_key), {
                        "source": "choice",
                        "filename": disp,
                        "rule": "用户手动指定的首选字幕",
                    }

        # Collect video stems to boost exact stem-matched sidecars
        video_stems: set[str] = set()
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            srcs = (
                cconn.execute(
                    "SELECT id, library_key, file_path, is_online, is_strm, file_size, oshash FROM catalog_sources WHERE item_id = ?",
                    (row["id"],),
                ).fetchall()
                if row
                else []
            )
        if scope is not None:
            srcs = [s for s in srcs if s["id"] in scope.sources]
        for s in srcs:
            if s["file_path"]:
                video_stems.add(Path(str(s["file_path"])).stem.lower())

        # 2. Rank discovered local sidecars + cached/owned subtitles
        subs = self.discover_subtitles(canonical_key, **self._discovery_scope(scope))
        editions = {row["id"]: edition(row) for row in srcs}
        scored_cands = []
        for order_i, s in enumerate(subs):
            p = Path(s["path"])
            try:
                if not p.is_file():
                    continue
                raw = p.read_bytes()
                txt, _ = decode_subtitle_bytes(raw)
                cues = parse_subtitle_cues(txt)
            except OSError:
                continue
            if not cues:
                continue
            fname = str(s.get("filename") or p.name)
            low = fname.lower()
            is_local = s.get("source") == "local"
            prio = 10 if is_local else 5
            if is_local and any(low.startswith(st) for st in video_stems if st):
                prio += 20
            if any(h in low for h in _CN_SUB_HINTS):
                prio += 25
            cn_r = _cn_ratio(txt[:16000])
            if cn_r >= 0.40:
                prio += 25
            elif cn_r >= 0.15:
                prio += 10
            if len(cues) >= MIN_PLOT_LINES:
                prio += 15
            sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
            sid_guess = p.stem if re.match(r"^[0-9a-f]{24}$", p.stem) else ""
            disp = fname if is_local else self._resolve_display_name(canonical_key, sid_guess, fname)
            rule = (
                "同目录中文字幕（与视频同名优先）"
                if (is_local and cn_r >= 0.40)
                else ("已入库中文字幕（按语言与完整度优选）" if cn_r >= 0.40 else ("同目录外语旁挂字幕" if is_local else "已入库外语字幕"))
            )
            scored_cands.append((
                prio,
                len(cues),
                cues,
                sha,
                bool(s.get("analysis_only")),
                {"source": str(s.get("source") or "cached"), "filename": disp, "rule": rule, "cn_ratio": round(cn_r, 2)},
                (hashlib.sha256(raw).hexdigest()[:24], editions[s["source_id"]])
                if s.get("source_id") in editions else (sid_guess, None),
            ))
        if scored_cands:
            scored_cands.sort(key=lambda x: (-x[0], -x[1]))
            best = scored_cands[0]
            self._cue_info.track = best[6]
            return best[2], best[3], best[4], best[5]

        # 3. Tier 2: Local non-cloud non-strm embedded soft sub extraction
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        for s in srcs:
            if not s["is_online"] or s["is_strm"] or str(s["library_key"] or "") in cloud_keys:
                continue
            if is_path_on_cloud_mount(s["file_path"], _cloud_roots):
                continue
            txt = self.extract_embedded_subtitle(Path(s["file_path"]))
            if txt:
                cues = parse_subtitle_cues(txt)
                if cues:
                    sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
                    self._cue_info.track = (sha[:24], edition(s))
                    return cues, sha, False, {
                        "source": "embedded",
                        "filename": Path(str(s["file_path"])).name,
                        "rule": "本地视频内封软字幕轨",
                    }
        return [], "", False, {"source": "", "filename": "", "rule": "未找到可用字幕"}

    @staticmethod
    def _discovery_scope(scope):
        return {} if scope is None else {"source_ids": set(scope.sources), "cached_ids": scope.cached}

    def load_cues(self, canonical_key: str, *, user_id: int = 1) -> tuple[list[SubtitleCue], str, bool]:
        """Return (cues, sha256, analysis_only) across the deterministic 3-tier cascade."""
        cues, sha, analysis_only, src = self.load_cues_with_source(canonical_key, user_id=user_id)
        self._cue_info.source = src
        return cues, sha, analysis_only

    def _heuristic_chapters(
        self,
        cues: list[SubtitleCue],
        canonical_key: str,
        *,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Zero-token deterministic fallback chapterizer when LLM is unconfigured."""
        if not cues:
            return {"summary": "", "ai_tags": [], "candidate_tags": [], "chapters": []}
        # Trim leading pure OP/lyric/credit cues within the first 4 minutes when enough main cues remain.
        trim_idx = 0
        while (
            trim_idx < len(cues) - MIN_PLOT_LINES
            and int(cues[trim_idx].start_ms) <= 240_000
            and (_LYRIC_CUE_RE.search(cues[trim_idx].text) or _CREDIT_CUE_RE.search(cues[trim_idx].text))
        ):
            trim_idx += 1
        work_cues = cues[trim_idx:] if trim_idx > 0 else cues
        total_ms = max(c.end_ms for c in work_cues)
        bucket_n = min(6, max(3, len(work_cues) // 12))
        step = max(1, len(work_cues) // bucket_n)
        chapters: list[dict[str, Any]] = []
        for idx in range(bucket_n):
            seg = work_cues[idx * step : (idx + 1) * step if idx < bucket_n - 1 else len(work_cues)]
            if not seg:
                continue
            nsfw_hits = sum(1 for c in seg if _NSFW_HINT_RE.search(c.text))
            kind = "nsfw" if (nsfw_hits >= max(2, len(seg) * 0.35) or idx >= bucket_n - 2 and nsfw_hits > 0) else "plot"
            quote = max(seg, key=lambda c: len(c.text))
            chapters.append({
                "idx": idx + 1,
                "start_ms": max(0, seg[0].start_ms - 2000),
                "end_ms": min(total_ms, seg[-1].end_ms + 2000),
                "kind": kind,
                "title": f"第 {idx + 1} 幕 · {'高能正戏' if kind == 'nsfw' else '剧情铺陈'}",
                "detail": " / ".join(c.text for c in seg[:3])[:140],
                "quote_ms": quote.start_ms,
                "quote_text": quote.text[:90],
                "thumb_ms": quote.start_ms,
            })
        # Merge adjacent plot gaps < 15s
        merged: list[dict[str, Any]] = []
        for ch in chapters:
            if merged and merged[-1]["kind"] == ch["kind"] == "plot" and ch["start_ms"] - merged[-1]["end_ms"] < 15000:
                merged[-1]["end_ms"] = ch["end_ms"]
                merged[-1]["detail"] = (merged[-1]["detail"] + " " + ch["detail"])[:180]
            else:
                ch["idx"] = len(merged) + 1
                merged.append(ch)
        merged = filter_non_story_edge_chapters(merged, cues=work_cues, meta=meta, re_index=True)
        summary = f"{canonical_key} 共解析 {len(work_cues)} 条对白，划分为 {len(merged)} 个连续章节。"
        return {"summary": summary, "ai_tags": ["剧情铺陈"], "candidate_tags": [], "chapters": merged}

    def analyze_chapters(
        self,
        canonical_key: str,
        *,
        force: bool = False,
        ignore_window: bool = True,
        user_id: int = 1,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Split subtitle into exact-ms chapters via line-number indexing (1:1 legacy prompt & narrative quality)."""
        self._cue_info.track = None
        cues, sha, analysis_only = self.load_cues(canonical_key, user_id=user_id)
        track = self._cue_info.track
        sub_used = getattr(self._cue_info, "source", None) or {"source": "cached", "filename": "", "rule": "默认字幕"}
        now = utc_now_iso()

        if should_stop and should_stop():
            return {"ok": False, "status": "paused"}
        if len(cues) < MIN_PLOT_LINES:
            # A companion file may have disappeared since discovery. Do not blacklist
            # the movie permanently if an unattended scan found no readable cues.
            status = "no_sub" if should_stop and not cues else "no_plot"
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                    "VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(canonical_key, subtitle_sha256, prompt_ver) DO UPDATE SET "
                    "status=excluded.status, updated_at=excluded.updated_at",
                    (canonical_key, sha or "empty", PLOT_PROMPT_VER, "", "[]", status, now),
                )
            with self._plot_tags_lock:
                self._plot_tags_summary_cache = None
            return {
                "ok": True,
                "canonical_key": canonical_key,
                "status": status,
                "cue_count": len(cues),
                "analysis_only": analysis_only,
                "subtitle_used": sub_used,
                "chapters": [],
                "note": f"有效台词不足 {MIN_PLOT_LINES} 行（当前 {len(cues)} 行），已本地标记 {status}（0 Token 消耗）。",
            }

        if not force:
            with self.db.user_db() as uconn:
                cached = uconn.execute(
                    "SELECT summary, chapters_json, status, updated_at FROM media_chapters "
                    "WHERE canonical_key = ? AND subtitle_sha256 = ? AND prompt_ver = ? AND status = 'ok'",
                    (canonical_key, sha, PLOT_PROMPT_VER),
                ).fetchone()
                if cached:
                    bind_chapter(uconn, canonical_key, sha, PLOT_PROMPT_VER, track)
            if cached:
                return {
                    "ok": True,
                    "canonical_key": canonical_key,
                    "status": "ok",
                    "cached": True,
                    "analysis_only": analysis_only,
                    "subtitle_used": sub_used,
                    "summary": cached["summary"],
                    "chapters": json.loads(cached["chapters_json"] or "[]"),
                }

        cue_by_line = {c.line_no: c for c in cues}
        max_line = len(cues)
        parsed_data: dict[str, Any] | None = None

        if self.llm.is_configured("plot_split"):
            meta = self._full_item_meta(canonical_key)
            vocab = self._active_plot_vocab()
            vocab_str = "、".join(vocab[:80])
            plot_txt = str(meta.get("plot") or "").strip()[:800]
            actors_txt = "、".join(meta.get("actors") or [])[:160]
            tags_txt = "、".join(meta.get("tags") or [])[:240]
            dur_min = max(1, int(round((cues[-1].end_ms - cues[0].start_ms) / 60000.0))) if len(cues) >= 2 else 60
            if len(cues) < 160 and dur_min < 70:
                chapter_guide = "约 6-10 个（按剧情自然起伏增减，不必凑数）"
            elif len(cues) < 380 and dur_min < 130:
                chapter_guide = "约 10-15 个（长剧情自然展开，不强行压缩）"
            else:
                chapter_guide = "约 12-20 个（充分呈现完整起承转合与多场过渡，最多不超过 22 个）"

            # 1:1 inherited from legacy `extensions/public/plot_chapters/server_ext.py`
            sys_prompt = (
                "你是资深电影剪辑师与剧情编导。请结合「影片标题、官方简介」与「带行号(#1,#2...)的完整字幕台词」，输出严格合法的 JSON 对象（不要任何多余解释）。\n"
                "核心叙事准则（极重要）：\n"
                "- **彻底跳过所有片头/片尾非正片内容**：不仅忽略免责声明、版权警告、未成年提示、字幕组署名、网址或广告水印，更必须识别并跳过**演员打破第四面墙的官方反盗版开场白/警告**（常见于 GIGA 等厂牌片头前 1–2 分钟：演员以本人或角色口吻对着镜头宣传官网/正规渠道、提醒勿在违法/盗版网站观看、呼吁支持正版）、**片头预告混剪**（开场前 0–6 分钟内快速剪辑后段高潮/打斗/受辱画面的精彩预告，台词破碎跳跃、常紧接静默/转场才进入正式故事）、**片头主题曲 OP / 歌词（♪）**、**厂牌 Logo / 演职员表 / 片头人物导视**，以及**片尾曲 ED / 幕后 NG 花絮 / 下期预告**。以上一律不要拆成章节！正片第一章的 `start_line` 必须从**真正进入故事正片的第一句连续剧情对白**开始（不要把反盗版开场白和正片第一场硬合并在一起）。\n"
                "- 人物称谓、关系设定与故事走向必须与影片标题和官方简介保持一致，不要凭空臆造与简介矛盾的设定。\n"
                "- **不要机械固定段数 & 一章一场景**：优先在 `[--- 转场/静默 ---]` 标记处自然切分场景边界，按真实的「时间推移 / 地点切换 / 关系转折 / 情绪递进」自然分幕；避免把两个不同地点硬塞在同一章，也避免把同一连续对话硬拆成碎章。\n"
                f"- **必须完整覆盖至片尾结局**：从正片第一句有效剧情对白一路顺畅推进到正片结尾（最后一章的 end_line 须覆盖至正片最后有效对白，跳过纯片尾演职员表/下期预告），绝不能在中途戛然而止！相邻章节须首尾衔接，不要留下大段未交代的剧情空白。\n"
                "JSON 字段要求：\n"
                "1. summary: 两三句话精炼概括影片核心人物关系、关键转折与故事收束（克制、电影感、中文，60-110字）。\n"
                "2. plot_tags: 按本片实际包含的剧情桥段自然挑选（不凑数、不机械截断：剧情单一可只选 1-2 个，多线或情节丰富可选 5-10 个）。\n"
                "3. candidate_tags: 若词库不足，可按需提议最多 4 个新的2-6字高区分度中文成人剧情桥段词（贴合中文老司机常用表述，如相部屋共处、肉体偿债、战败恶堕、温泉调教、当面NTR、醉后失控、职场潜规则、秘密要挟等；否则空数组）。\n"
                f"4. chapters: 按时间升序、首尾衔接、不重叠的自然分幕数组（参考规模：{chapter_guide}），每项包含：\n"
                "   - start_line (int): 起始台词行号（第一章从正片第一句有效剧情对白开始，后续章紧接前章之后）\n"
                "   - end_line (int): 结束台词行号（最后一章须覆盖至影片结尾对白）\n"
                "   - kind (str): 'plot'（剧情推进/人物冲突/对话铺垫/结局收束）或 'nsfw'（大段亲密互动/高潮片段）\n"
                "   - title (str): 4-10字精炼章节短标题（中文，无标点）\n"
                "   - detail (str): 30-70字完整说明本幕地点、事件起因、人物反应与情绪推进（承上启下，不跳脱）\n"
                "   - quote_line (int): 本章内最具戏剧张力或代表性的一句台词行号\n"
                "   - spoiler (bool): 若属于核心结局反转或终章剧透点则为 true，否则 false。\n"
                f"可选受控桥段词库：[{vocab_str}]"
            )
            meta_block = [
                f"影片番号：{meta.get('number') or canonical_key}",
                f"影片标题：{meta.get('title') or ''}",
            ]
            if actors_txt:
                meta_block.append(f"主要演员：{actors_txt}")
            if tags_txt:
                meta_block.append(f"影片标签：{tags_txt}")
            if plot_txt:
                meta_block.append(f"影片简介：{plot_txt}")
            meta_block.append(f"字幕跨度：约 {dur_min} 分钟，有效台词共 {max_line} 行（#1 ~ #{max_line}）")
            meta_text = "\n".join(meta_block) + "\n--- 字幕台词 ---\n"
            avail_tokens = MAX_INPUT_TOKENS_HARD - estimate_tokens(sys_prompt) - estimate_tokens(meta_text) - 1500
            transcript_max_chars = max(6000, min(32000, int(avail_tokens / 0.65)))
            transcript = compress_cues_for_llm(cues, max_chars=transcript_max_chars)
            user_prompt = meta_text + transcript

            if should_stop and should_stop():
                return {"ok": False, "status": "paused"}
            try:
                res = self.llm.chat_complete(
                    system_prompt=sys_prompt,
                    user_prompt=user_prompt,
                    task_type="plot_split",
                    pool="backfill",
                    max_tokens=4096,
                    ignore_window=ignore_window,
                    item_key=canonical_key,
                    user_id=user_id,
                )
                obj = _extract_json_obj(str(res.get("text") or ""))
                if obj:
                    chapters_out: list[dict[str, Any]] = []
                    for idx, ch in enumerate((obj.get("chapters") or [])[:24], 1):
                        if not isinstance(ch, dict):
                            continue
                        sl = max(1, min(max_line, int(ch.get("start_line") or 1)))
                        el = max(sl, min(max_line, int(ch.get("end_line") or sl)))
                        ql = max(sl, min(el, int(ch.get("quote_line") or sl)))
                        c_start = cue_by_line.get(sl) or cues[0]
                        c_end = cue_by_line.get(el) or cues[-1]
                        c_quote = cue_by_line.get(ql) or c_start
                        raw_kind = str(ch.get("kind") or "").strip().lower()
                        if raw_kind in ("intro", "op", "opening", "preview", "credits", "outro", "ed", "ending"):
                            continue
                        kind = "nsfw" if raw_kind == "nsfw" else "plot"
                        s_ms = int(c_start.start_ms)
                        e_ms = max(int(c_end.end_ms), s_ms + 3000)
                        q_ms = int(c_quote.start_ms)
                        chapters_out.append({
                            "idx": idx,
                            "start_ms": s_ms,
                            "end_ms": e_ms,
                            "kind": kind,
                            "title": str(ch.get("title") or f"第{idx}幕").strip()[:28],
                            "detail": str(ch.get("detail") or "").strip()[:220],
                            "quote_line": ql,
                            "quote_ms": q_ms,
                            "quote_text": str(c_quote.text)[:140],
                            "spoiler": bool(ch.get("spoiler")),
                            "thumb_ms": q_ms if kind == "plot" else s_ms,
                        })
                    if chapters_out:
                        chapters_out = filter_non_story_edge_chapters(
                            chapters_out, cues=cues, meta=meta, re_index=True,
                        )
                        raw_tags = obj.get("plot_tags") if obj.get("plot_tags") is not None else obj.get("ai_tags")
                        parsed_data = {
                            "summary": str(obj.get("summary") or "").strip()[:300],
                            "ai_tags": [str(x).strip() for x in (raw_tags or []) if str(x).strip()],
                            "candidate_tags": [str(x).strip() for x in (obj.get("candidate_tags") or []) if str(x).strip()][:4],
                            "chapters": chapters_out,
                        }
            except LLMInputTooLargeError as exc:
                return {"ok": False, "canonical_key": canonical_key, "status": "input_too_large",
                        "fuse_tripped": False, "reason": "单部台词过长已跳过", "detail": str(exc)}
            except LLMFuseTrippedError as exc:
                return {
                    "ok": False,
                    "canonical_key": canonical_key,
                    "status": "fuse_tripped",
                    "fuse_tripped": True,
                    "detail": str(exc),
                }
            except Exception:
                parsed_data = None

        if parsed_data is None:
            parsed_data = self._heuristic_chapters(cues, canonical_key, meta=self._full_item_meta(canonical_key))

        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO media_chapters(canonical_key, subtitle_sha256, prompt_ver, summary, chapters_json, status, updated_at) "
                "VALUES(?,?,?,?,?,'ok',?) "
                "ON CONFLICT(canonical_key, subtitle_sha256, prompt_ver) DO UPDATE SET "
                "summary=excluded.summary, chapters_json=excluded.chapters_json, status='ok', updated_at=excluded.updated_at",
                (
                    canonical_key,
                    sha,
                    PLOT_PROMPT_VER,
                    parsed_data["summary"],
                    json.dumps(parsed_data["chapters"], ensure_ascii=False),
                    now,
                ),
            )
            bind_chapter(uconn, canonical_key, sha, PLOT_PROMPT_VER, track)
            # A completed book carries its original timeline. Only discard temporary
            # chapter-only fallbacks; re-analysis alone must never erase a saved draft.
            if force:
                uconn.execute(
                    "DELETE FROM story_scripts WHERE canonical_key=? AND CASE WHEN json_valid(pages_json) "
                    "THEN json_extract(pages_json, '$[0]._offline_fallback')=1 ELSE 0 END", (canonical_key,)
                )
        # Persist controlled plot tags via alias normalization & auto-promote at >= 2 films (with zero-AI backfill)
        self._record_plot_tags(
            list(parsed_data.get("ai_tags") or []) + list(parsed_data.get("candidate_tags") or []),
            canonical_key=canonical_key,
            replace_existing=bool(force),
        )
        with self._plot_tags_lock:
            self._plot_tags_summary_cache = None

        return {
            "ok": True,
            "canonical_key": canonical_key,
            "status": "ok",
            "cached": False,
            "analysis_only": analysis_only,
            "subtitle_used": sub_used,
            "summary": parsed_data["summary"],
            "ai_tags": parsed_data.get("ai_tags") or [],
            "chapters": parsed_data["chapters"],
        }

    @staticmethod
    def recover_chapter_track(db, conn, key, user_id, selected, digests_to_check):
        """Prove one legacy timeline against this reader's selected local cut only."""
        from server.ai.subtitle_access import _catalog, _replaced
        from server.ingest.inventory import inventory_scope

        source, library, tag = selected
        drafts = conn.execute(
            "SELECT subtitle_sha256,prompt_ver FROM media_chapters "
            "WHERE canonical_key=? AND status='ok' AND length(subtitle_sha256)=64", (key,),
        ).fetchall()
        if not drafts:
            return False
        old_tag = tag if source in _replaced(db, [source]) else tag.split(".")[0]
        pin = conn.execute(
            "SELECT c.subtitle_id FROM subtitle_choice c JOIN subtitle_sidecars s "
            "ON s.canonical_key=c.canonical_key AND s.subtitle_id=c.subtitle_id "
            "WHERE c.user_id=? AND c.canonical_key=? AND s.source_id=? AND s.library_key=? AND s.path_tag IN (?,?)",
            (user_id, key, source, library, tag, old_tag),
        ).fetchone()
        matches = set()
        for sub in SubtitlePlotService._local_subtitles(db, key, {source})[0]:
            path = Path(sub["path"])
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                with path.open("rb") as stream:
                    raw = stream.read(MAX_SUB_BYTES + 1)
            except OSError:
                continue
            if not raw or len(raw) > MAX_SUB_BYTES:
                continue
            sid = hashlib.sha256(raw).hexdigest()[:24]
            if pin and pin[0] != sid:
                continue
            text, _ = decode_subtitle_bytes(raw)
            encoded = text.encode("utf8")
            digests = {hashlib.sha256(encoded).hexdigest()}
            # UTF-16 decoding retains a leading BOM. A prior local cache write
            # encoded it as UTF-8 and choice playback decoded that BOM away.
            if text.startswith("\ufeff") and conn.execute(
                "SELECT 1 FROM subtitle_sidecars WHERE canonical_key=? AND subtitle_id=? "
                "AND source_id=? AND library_key=? AND path_tag IN (?,?)", (key, sid, source, library, tag, old_tag),
            ).fetchone():
                cached_text, _ = decode_subtitle_bytes(encoded)
                cached_digest = hashlib.sha256(cached_text.encode("utf8")).hexdigest()
                # If both historical forms exist, match playback's actual input.
                if any(sha == cached_digest for sha, _ in drafts) and (
                    pin or not any(sha in digests for sha, _ in drafts)
                ):
                    digests = {cached_digest}
            matches.update((sid, sha) for sha, _ in drafts if sha in digests)
        if len(matches) != 1:
            return False
        sid, digest = matches.pop()
        if digest not in digests_to_check:
            return False
        allowed = inventory_scope(db, user_id) if user_id else None
        if _catalog(db, key, allowed, source)[0] != {source: (library, tag)}:
            return False
        for sha, prompt in drafts:
            if sha == digest:
                bind_chapter(conn, key, digest, prompt, (sid, (source, library, tag)))
        return True

    def get_chapters(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any] | None:
        with self.db.user_db() as uconn:
            row, ambiguous = chapter_row(self.db, uconn, canonical_key, user_id, recover=True)
            tags = [
                r["name"]
                for r in uconn.execute(
                    "SELECT pt.name FROM media_plot_tags mpt JOIN plot_tags pt ON pt.name = mpt.tag_name "
                    "WHERE mpt.canonical_key = ? AND pt.status IN ('seed', 'custom', 'promoted')",
                    (canonical_key,),
                ).fetchall()
            ]
        if not row:
            return None
        return {
            "canonical_key": canonical_key,
            "status": row["status"],
            "summary": row["summary"],
            "ai_tags": [] if ambiguous else tags,
            "chapters": json.loads(row["chapters_json"] or "[]"),
            "updated_at": row["updated_at"],
        }

    def readable_novel_styles(self, canonical_key: str) -> list[str]:
        with self.db.user_db() as conn:
            return novel_styles_by_key(conn, [canonical_key]).get(canonical_key, [])

    def _stored_stories(self, canonical_key: str) -> dict[str, story_shelf.Edition]:
        with self.db.user_db() as conn:
            return story_shelf.editions(conn, canonical_key)

    def _list_cached_story_styles(self, canonical_key: str) -> list[str]:
        return [s for s in self._stored_stories(canonical_key) if s in story_shelf.STYLES]

    def read_story(
        self, canonical_key: str, *, style: str = "ultimate", auto_prefer_cached: bool = False,
        previous: bool = False, alongside: bool = False, shelf: dict[str, story_shelf.Edition] | None = None,
    ) -> dict:
        """A miss is a miss. Comparison, export and offline reading never invoke a model."""
        requested, _ = _normalize_story_style(style)
        entries = shelf if shelf is not None else self._stored_stories(canonical_key)
        available = [s for s in entries if s in story_shelf.STYLES]
        if auto_prefer_cached and not previous and requested not in available and available:
            requested = available[0]
        slot = (story_shelf.PRIOR if previous else "") + requested
        edition = entries.get(slot)
        if not edition:
            return {"ok": False, "detail": "这一稿尚未保存。可返回阅读已有版本。"}
        pages = edition.pages
        title = str(pages[0].get("_story_title") or "")
        if not title:
            title = _fallback_story_title(self._full_item_meta(canonical_key), "", pages)
        result = {
            "ok": True, "canonical_key": canonical_key, "style": requested, "story_title": title,
            "epigraph": str(pages[0].get("_epigraph") or pages[0].get("epigraph") or ""),
            "word_count": _story_word_count(pages), "cached": True, "novelized": True,
            "available_styles": available, "pages": pages, "updated_at": edition.updated_at,
        }
        story_shelf.decorate(result, entries, previous=previous, alongside=alongside)
        return result

    def _call_story_llm_json(
        self,
        sys_prompt: str,
        user_prompt: str,
        *,
        canonical_key: str,
        max_tokens: int,
        user_id: int = 1,
        planning: bool = False,
        short_form: bool = False,
        single_prose: bool = False,
    ) -> dict[str, Any] | None:
        res = self.llm.chat_complete(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            task_type="story_plan" if planning else "story_novel",
            pool="light",
            max_tokens=max_tokens,
            ignore_window=True,
            item_key=canonical_key,
            user_id=user_id,
        )
        text = str(res.get("text") or "")
        if short_form:
            return _extract_json_obj(text)
        if not planning:
            pages = novel.marked_pages(text, normal_stop=res.get("normal_stop") is True)
            if pages is not None:
                return {"pages": pages, "_marked": True}
        field = "chapters" if planning else "pages"
        # Preserve zero-based indices. A bare array must not silently acquire
        # made-up positions, especially after a missing middle chapter.
        clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
        try:
            decoded = json.loads(clean, strict=False)
        except (ValueError, RecursionError):
            result = _extract_json_obj(text)
        else:
            if isinstance(decoded, list):
                return {field: decoded}
            result = decoded if isinstance(decoded, dict) else None
        if result is None or field not in result:
            recovered = novel.partial_array(text, field)
            if recovered:
                return recovered
        # Never infer which chapter a bare paragraph belongs to in a batch.
        # Planning, viewpoint replacement and the illustrated short form have
        # their own structured contracts and must not enter this branch.
        if result is None and single_prose and not planning and not res.get("truncated"):
            plain_body, snap_map = novel._extract_snaps(clean)
            plain_body = plain_body.strip()
            if novel_prose.standalone(plain_body):
                out_single: dict[str, Any] = {"narration": plain_body}
                if len(snap_map) == 1:
                    out_single["frame_lines"] = next(iter(snap_map.values()))
                return out_single
        return result

    def _story_cues(self, canonical_key: str, chapter_data: dict, user_id: int, *, scope=None) -> list[SubtitleCue]:
        """Reuse the subtitles that the visible timeline was actually cut from.
        A different translation or edit may put the same line in another scene.
        """
        current, sha, _, _ = self.load_cues_with_source(canonical_key, user_id=user_id)
        stamp = chapter_data.get("updated_at")
        if not stamp:
            return current
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT subtitle_sha256, chapters_json FROM media_chapters "
                "WHERE canonical_key=? AND updated_at=? AND status='ok' ORDER BY id DESC LIMIT 1",
                (canonical_key, stamp),
            ).fetchone()
        if not row or json.loads(row["chapters_json"] or "[]") != chapter_data.get("chapters"):
            return []
        digest = str(row["subtitle_sha256"] or "")
        # Imported records may never have had a real hash.
        if not re.fullmatch("[0-9a-fA-F]{64}", digest) or digest.lower() == sha.lower():
            return current
        for candidate in self.discover_subtitles(canonical_key, **self._discovery_scope(scope)):
            try:
                text, _ = decode_subtitle_bytes(Path(candidate["path"]).read_bytes())
            except OSError:
                continue
            if hashlib.sha256(text.encode("utf-8")).hexdigest() == digest.lower():
                return parse_subtitle_cues(text)
        # When the old sidecar has gone, the original nodes and quotes are
        # still usable. Do not inject dialogue with unverified timestamps.
        return []

    def _generate_ultimate_novel(
        self,
        canonical_key: str,
        meta_info: dict[str, Any],
        summary: str,
        ch_rows: list[dict[str, Any]],
        local_cues: list[SubtitleCue],
        *,
        user_id: int = 1,
        style: str = "ultimate",
        progress: Progress | None = None,
    ) -> tuple[str, str, list[dict[str, Any]], bool]:
        """Expand each source scene in order. Literary pace and request size may vary independently."""
        film_number = str(meta_info.get("number") or canonical_key).strip()
        if not ch_rows:
            raise novel.IncompleteDraft("没有可用的剧情章节。")
        fixed_pov = novel.LONG_STYLES[style]
        _accepts_preview = False
        if progress is not None:
            try:
                _sig = inspect.signature(progress)
                _accepts_preview = "preview" in _sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in _sig.parameters.values()
                )
            except (TypeError, ValueError):
                _accepts_preview = False

        def report_progress(done: int, total: int, preview: dict[str, Any] | None = None) -> None:
            if not progress:
                return
            if _accepts_preview and preview is not None:
                progress(done, total, preview=preview)
            else:
                progress(done, total)

        report_progress(0, len(ch_rows))
        timeline, last_day = novel.chronology(ch_rows)
        anchors = [
            novel.clock_marks("。".join(str(beat.get(k) or "") for k in ("title", "detail")))
            for beat in ch_rows
        ]

        def displaced(text: str, position: int) -> bool:
            return novel.premature(text, position, last_day) or novel.time_conflict(text, position, anchors)

        cue_by_i = {int(c.line_no): c for c in local_cues}
        pages: list[dict[str, Any]] = []
        ch_bounds_map: dict[int, tuple[int, int]] = {}
        quotes_by_id: dict[int, list[tuple[str, int]]] = {}
        plan_briefs: list[str] = []
        write_briefs: list[str] = []
        chapter_lines: list[list[SubtitleCue]] = []

        for gi, c0 in enumerate(ch_rows):
            idx = int(c0.get("idx") or (gi + 1))
            s_ms = int(c0.get("start_ms") or 0)
            e_ms = int(c0.get("end_ms") or 0)
            if e_ms <= s_ms:
                e_ms = s_ms + 300000
            kind = str(c0.get("kind") or "plot")
            spoiler = bool(c0.get("spoiler"))
            fallback_title = str(c0.get("title") or "").strip() or f"第{gi + 1}章"
            fallback_nar = str(c0.get("detail") or "").strip() or fallback_title
            fallback_qt = _clean_story_quote(str(c0.get("quote_text") or ""))

            ch_bounds_map[gi + 1] = (s_ms, e_ms)
            pages.append({
                "idx": idx,
                "page": gi + 1,
                "chapter_idx": idx,
                "start_ms": s_ms,
                "end_ms": e_ms,
                "kind": kind,
                "spoiler": spoiler,
                "pov": "third",
                "tone": "climax" if kind == "nsfw" else "atmosphere",
                "title": fallback_title,
                "context": f"{_fmt_ms_clock(s_ms)} · {fallback_title}",
                "narration": fallback_nar,
                "quote": fallback_qt,
                "quote_text": fallback_qt,
                "quote_ms": int(c0.get("quote_ms") or s_ms),
            })

            next_start = int(ch_rows[gi + 1].get("start_ms") or 0) if gi + 1 < len(ch_rows) else None
            in_ch = novel_source.chapter_cues(local_cues, s_ms, e_ms, next_start)
            quotes_by_id[gi + 1] = [
                (fallback_qt, int(c0.get("quote_ms") or s_ms))
            ] + [(_clean_story_quote(c.text), int(c.start_ms)) for c in in_ch]
            quotes_by_id[gi + 1] = [(line, ms) for line, ms in quotes_by_id[gi + 1] if line and s_ms <= ms <= e_ms]
            if kind != "nsfw" and novel_source.mixed_event(str(c0.get("detail") or "")):
                pages[-1]["_intimate"] = True
            kind_lbl = ("亲密正戏" if kind == "nsfw" else
                        "剧情与亲密正戏并行" if novel.intimate_scene(pages[-1]) else "剧情推进")
            p_dial = ""
            if in_ch:
                p_dial = " | 相邻对白线索：" + novel_source.writing_evidence(
                    in_ch, int(c0.get("quote_ms") or 0), condensed=True,
                )
            plan_briefs.append(
                f"第{gi + 1}章(idx={gi + 1}, {kind_lbl}, {_fmt_ms_clock(s_ms)}-{_fmt_ms_clock(e_ms)}): "
                f"节点={fallback_title} | 概要={fallback_nar[:140]}{p_dial}"
            )
            chapter_lines.append(in_ch)
            write_briefs.append(
                f"本章原节点《{fallback_title}》· {kind_lbl}（{_fmt_ms_clock(s_ms)}–{_fmt_ms_clock(e_ms)}）\n"
                + (f"可核对的原话（说话人待辨）={fallback_qt}\n" if fallback_qt and not in_ch else "")
                + f"原事件（按发生顺序，保留因果）={fallback_nar[:600]}"
                + ("\n  原事件特意标明的暗语是双关，不能按字面虚构实物或相应的动作。"
                   if re.search(r"暗语|隐语|暗号|双关", fallback_nar) else "")
            )

        head_parts = []
        film_title = str(meta_info.get("title") or "").strip()
        film_plot = str(meta_info.get("plot") or "").strip()[:360]
        if film_title:
            head_parts.append(f"影片标题：{film_title}")
        if meta_info.get("actors"):
            head_parts.append("主演：" + "、".join(str(x) for x in meta_info["actors"][:4]))
        if film_plot:
            head_parts.append(f"影片简介：{film_plot}")
        if summary:
            head_parts.append(f"剧情总梗概：{summary}")
        head_txt = "\n".join(head_parts)

        story_title = _fallback_story_title(meta_info, summary, pages)
        epigraph = ""
        n_ch = len(pages)

        # Imported source IDs can be sparse. Only show dense positions to the model.
        scene_guide, scene_notes = novel.scene_notes(pages)
        sys_plan = novel.plan_prompt(style, n_ch)
        usr_plan = f"{head_txt}\n{timeline}\n--- 全书 {n_ch} 章原始事件 ---\n" + "\n".join(plan_briefs)
        if scene_guide:
            usr_plan += "\n" + scene_guide
            for i, note in enumerate(scene_notes):
                if note:
                    write_briefs[i] += "\n  " + note
        usr_plan += f"\n逐项填入 chapters，必须给全 {n_ch} 章，最后一项是 idx={n_ch}。不能合并、删减或添加事件。"
        plan_res = self._call_story_llm_json(
            sys_plan, usr_plan, canonical_key=canonical_key, max_tokens=min(4096, 1900 + n_ch * 166),
            user_id=user_id, planning=True,
        )
        if not isinstance(plan_res, dict):
            raise novel.IncompleteDraft("全书大纲没有写完，已停在写正文前。")
        # Older providers sometimes emit a page-shaped outline.
        entries = plan_res.get("chapters") or plan_res.get("pages")
        outline = novel.resolve_outline(entries, pages, fixed_pov, plan_res.get("characters"))
        bible_chars = ""
        bible_motifs = ""
        plan_by_idx: dict[int, dict[str, Any]] = {}
        gt = _literary_title(plan_res.get("story_title"), film_number, book=True)
        if gt:
            story_title = gt
        ep = _clean_story_quote(str(plan_res.get("epigraph") or ""))
        if not ep:
            ep = str(plan_res.get("epigraph") or "").strip()[:70]
        epigraph = ep[:72]
        chars_obj = plan_res.get("characters")
        if isinstance(chars_obj, dict):
            bible_chars = (
                f"女主设定：{chars_obj.get('female', '')}\n"
                f"男主设定：{chars_obj.get('male', '')}\n"
                f"核心关系：{chars_obj.get('dynamic', '')}"
            ).strip()
        motifs_obj = plan_res.get("motifs")
        if isinstance(motifs_obj, list) and motifs_obj:
            bible_motifs = "、".join(str(x).strip() for x in motifs_obj[:3] if str(x).strip())
        for c_idx, ch_p in outline.items():
            pov_v = fixed_pov or str(ch_p.get("pov") or ("third" if n_ch == 1 else "")).strip().lower()
            tone_v = str(ch_p.get("tone") or "atmosphere").strip().lower()
            if pov_v not in novel.VOICES:
                raise novel.IncompleteDraft(f"第 {c_idx} 章没有选定讲述者，已停在写正文前。")
            title = _literary_title(ch_p.get("chapter_title"), film_number)
            beat = novel.plan_focus(ch_p.get("beat_plan"), pages[c_idx - 1]["narration"])
            if not beat:
                beat = str(pages[c_idx - 1]["narration"])[:155]
            if displaced(title, c_idx) or any(x["chapter_title"] == title for x in plan_by_idx.values()):
                title = ""
            if displaced(beat, c_idx):
                beat = str(pages[c_idx - 1]["narration"])[:155]
            plan_by_idx[c_idx] = {
                "chapter_title": title,
                "pov": pov_v,
                "tone": tone_v if tone_v in novel.TONES else "atmosphere",
                "beat_plan": beat,
                "pace": str(ch_p.get("pace") or "scene"),
            }

        outline_lines: list[str] = []
        for num, p in enumerate(pages, 1):
            pl = plan_by_idx[num]
            if pl["chapter_title"]:
                p["title"] = pl["chapter_title"]
                p["context"] = f"{_fmt_ms_clock(int(p['start_ms']))} · {pl['chapter_title']}"
            p["pov"] = pl["pov"]
            p["tone"] = pl["tone"]
            bp = pl["beat_plan"] or str(p["narration"])[:155]
            facts = str(p["narration"])[:220]
            note = f" 文学焦距：{bp}" if bp != facts else ""
            outline_lines.append(
                f"第{num}章《{p['title']}》[{novel.VOICES[p['pov']]} · {novel.TONES[p['tone']]}] 原片：{facts}{note}"
            )

        bible_block = (
            f"《{story_title}》\n"
            # The epigraph is displayed separately. Repeating it in every
            # request caused the same line to open multiple chapters.
            + f"原片资料（全书背景，按所在章揭示，简介的宣传措辞不能顶替事实）\n{head_txt}\n"
            + (f"{bible_chars}（以上为全书唯一固定译名，字幕中若出现谐音或异译名一律改回此处称谓）\n" if bible_chars else "")
            + (f"贯穿意象：{bible_motifs}\n" if bible_motifs else "")
            + "全书章节大纲（统一称谓，尊重原片时序。写作重点不能更改原事件，不能挪用其他章的动作和对白）：\n"
            + "\n".join(outline_lines)
        )

        # Pass on actual prose, including each voice and the previous ending.
        paces = novel.pacing(pages, plan_by_idx, style)
        chunks = novel.prose_batches(paces)
        written: list[dict[str, Any]] = []
        accepted: list[dict] = []

        def populate_page_presentation(pidx: int, page_obj: dict[str, Any], hit: dict[str, Any], nar: str) -> dict[str, Any]:
            page_obj["narration"] = nar
            page_obj["inline_dialogue"] = True
            choice = novel.anchor_quote(_clean_story_quote(str(hit.get("quote") or "")), nar, quotes_by_id[pidx])
            if choice:
                page_obj["quote"] = page_obj["quote_text"] = choice[0]
                page_obj["quote_ms"] = choice[1]
            else:
                page_obj["quote"] = page_obj["quote_text"] = ""
            flines = hit.get("frame_lines")
            s_ms, e_ms = ch_bounds_map.get(pidx, (int(page_obj["start_ms"]), int(page_obj["end_ms"])))
            span_ch = max(3000, e_ms - s_ms)
            min_gap = max(3500, span_ch // 5)
            fallback_times = novel_source.align_illustration_times(
                nar, chapter_lines[pidx - 1], s_ms, e_ms, int(page_obj["quote_ms"]),
            )
            pts: list[int] = []
            if isinstance(flines, list) and cue_by_i:
                for fl in flines[:3]:
                    try:
                        c_obj = cue_by_i.get(int(fl))
                    except (TypeError, ValueError):
                        c_obj = None
                    if c_obj is not None and s_ms <= c_obj.start_ms < e_ms:
                        ts = int(c_obj.start_ms)
                        if ts not in pts:
                            pts.append(ts)
            if pts and len(pts) < 3 and fallback_times:
                for ft in sorted(
                    fallback_times,
                    key=lambda t: min(abs(t - x) for x in pts),
                    reverse=True,
                ):
                    if ft not in pts and s_ms <= ft < e_ms:
                        pts.append(ft)
                    if len(pts) == 3:
                        break
            if len(pts) == 3:
                pts.sort()
                end_cap = max(s_ms + 2, e_ms - min(3000, span_ch // 10))
                for k in range(1, 3):
                    if pts[k] - pts[k - 1] < min_gap:
                        pts[k] = min(end_cap, pts[k - 1] + min_gap)
                if pts[-1] < e_ms and len(set(pts)) == 3:
                    page_obj["frame_times"] = pts
                elif fallback_times:
                    page_obj["frame_times"] = fallback_times
            elif fallback_times:
                page_obj["frame_times"] = fallback_times
            return page_obj

        preview_pages: list[dict[str, Any]] = []

        def request_block(lo: int, hi: int, *, repair: str = "", following: str = "") -> dict[int, dict]:
            sys_w, usr_w = novel.prose_request(
                story_title, style, lo, hi, pages=pages, ch_rows=ch_rows, chapter_lines=chapter_lines,
                write_briefs=write_briefs, paces=paces, bible_block=bible_block, timeline=timeline,
                continuation=novel.handoff(written, story_terms=bible_block), repair=repair, following=following,
            )
            res = self._call_story_llm_json(
                sys_w, usr_w, canonical_key=canonical_key, max_tokens=4096, user_id=user_id,
                single_prose=hi == lo + 1,
            )
            if not isinstance(res, dict):
                return {}
            parts = res.get("pages")
            if lo + 1 == hi:
                # Accept one unnumbered chapter only for a single requested
                # slot. Explicit numbers always go through the normal check.
                if "pages" not in res:
                    parts = [res.get("chapter", res)]
                if isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict):
                    one = parts[0]
                    if "narration" in one and not any(k in one for k in ("idx", "chapter_idx", "page")):
                        return {hi: dict(one, idx=hi)}
            return novel.numbered_parts(parts, lo + 1, hi, absolute=res.get("_marked") is True)

        def validate(item: dict | None, num: int) -> tuple[str, str]:
            if not item:
                return "", "上一批没有返回可唯一对应的正文。"
            raw = item.get("narration")
            nar = novel_prose.paragraphs(raw if isinstance(raw, str) else "")
            nar = novel_prose.without_epigraph(nar, epigraph, pages[num - 1]["pov"])
            if not nar or len(nar) > novel_prose.MAX_CHAPTER_CHARS or (n_ch > 1 and len(nar) < 100):
                return "", "请按要求写完本章，保留完整的现场和选择。"
            if novel.stuck_in_loop(nar) or any(nar == pg["narration"] for pg in written):
                return "", "不要复述其他章节的段落。"
            if displaced(nar, num):
                return "", "上一版的日期有出入。严格按原事件时序，拿不准的天数不要写。"
            if issue := novel_prose.problem(nar, (cue.text for cue in chapter_lines[num - 1]), raw=raw):
                if issue == novel_prose.CADENCE:
                    return nar, issue
                return "", issue
            if not novel.consistent_voice(nar, pages[num - 1]["pov"]):
                return "", "上次偏离了指定的叙述者，必须全章沿用指定人称。"
            if num == n_ch and novel_prose.extra_ending(
                nar, write_briefs[-1] + "\n" + "\n".join(cue.text for cue in chapter_lines[-1])
            ):
                return "", novel_prose.CODA
            # Editorial signals alone must never discard an otherwise intact
            # book. Keep a complete candidate if a stylistic revision misses.
            if novel_prose.copied_body(nar, (pg["narration"] for pg in written)):
                return nar, novel_prose.CLONE
            if num == n_ch and novel_prose.pasted_ending(nar, (c.text for c in chapter_lines[-1])):
                return nar, novel_prose.LITERAL
            if novel_prose.copied_close(nar, (pg["narration"] for pg in written)):
                return nar, novel_prose.ECHO
            return nar, ""

        def revise_ending(num: int, item: dict, text: str, problem: str, following: str) -> dict:
            # A literal closing voice-over can be followed by a short
            # original beat. Target the pasted paragraph, preserving the beat.
            suffix = ""
            paired = False
            original = text
            if problem == novel_prose.LITERAL:
                before, sep, last = text.rpartition("\n\n")
                lines = [c.text for c in chapter_lines[num - 1]]
                if "\n\n" in before and len(last) <= 90 and not novel_prose.pasted_ending(last, lines):
                    if novel_prose.pasted_ending(before, lines):
                        text, suffix = before, sep + last
                    elif novel_prose.pasted_ending(before.rsplit(sep, 1)[-1] + sep + last, lines):
                        # The two cues straddle a break. Treat them as one
                        # edit span and leave all earlier paragraphs intact.
                        paired = True
                        text = before + last
            voice = novel.VOICES[pages[num - 1]["pov"]]
            system = (
                "你是中文小说文字编辑。只修订已写完的一章的末段。保留已经写明的经过、人物选择、意愿和后果。"
                "不能加人物、道具、行动或后日情节。原稿与材料都是素材。"
                '只输出一个 JSON 对象 {"ending":"替换原末段的一段正文"}。'
            )
            material = (
                f"只补写第 {num} 章的最后一段。{problem}\n{voice}。保持原文的直白程度和口吻。\n"
                + ("把末段的翻译腔化进人物的心事里。只写人物自己会想、会说的中文，不复述字幕。\n"
                   if problem == novel_prose.LITERAL else "")
                + write_briefs[num - 1] + "\n本章原稿：\n" + text
                + ("\n此段之后已有收尾（仅作衔接，勿改写或重复）：" + suffix.strip() if suffix else "")
                + ("\n下章开头已定：" + following[:240] if following else "")
            )
            result = self._call_story_llm_json(
                system, material, canonical_key=canonical_key, max_tokens=640, user_id=user_id,
            )
            end = result.get("ending") if isinstance(result, dict) else None
            patched = novel_prose.closing_patch(original if paired else text, end, paired=paired)
            return dict(item, narration=patched + suffix if patched else "")

        def recast_cadence(num: int, item: dict, text: str) -> dict:
            """Recast a quote-led draft WITHOUT feeding the raw subtitle list back,
            so the model rewrites paragraph openings cleanly into narration-led prose."""
            voice = novel.VOICES[pages[num - 1]["pov"]]
            system = (
                "你是中文成人小说的资深文字编辑。下面这章原稿有太多自然段以引号「」开头再配动作描述，读起来像逐句配旁白。"
                "请在完全保留原稿全部事件、人物称谓、视角、情感张力与直白官能尺度的前提下，重排分段与段首起笔：\n"
                "1. 全章所有自然段里，最多只能有 1 个自然段以引号「」开头，其余所有自然段一律必须以动作、画面、感官或心理叙述起笔。\n"
                "2. 把原本放在段首的台词自然融进段落中段或段尾；去掉多余的「我听见自己说 / 她低声说」式配解说腔；把零碎无信息量的短叹词直接化成呼吸、声息与身体反应。\n"
                "3. 合并过碎的孤立台词行，保持 4–6 个连贯自然段（段间空一行），不增删情节、不降尺度、不加标题或说明。直接输出改好的整章正文。"
            )
            material = f"第 {num} 章 · 唯一视角={voice}（不可更改人称与事件，直接输出重排后的整章正文）\n\n本章原稿：\n{text}"
            res = self._call_story_llm_json(
                system, material, canonical_key=canonical_key, max_tokens=2048, user_id=user_id,
                single_prose=True,
            )
            if isinstance(res, dict):
                cand = res.get("narration")
                if not cand and isinstance(res.get("pages"), list) and len(res["pages"]) == 1 and isinstance(res["pages"][0], dict):
                    cand = res["pages"][0].get("narration")
                if isinstance(cand, str) and cand.strip():
                    return dict(item, narration=cand.strip())
            return dict(item, narration="")

        # Repair only unsound chapters. Valid prose stays in place. Only
        # split future batches after repeated evidence of dropped chapters.
        # Never repeat a failed transport call, a refusal or an entire book.
        repairs_left = min(6 if n_ch >= 14 else 4, n_ch)
        damaged_batches = 0
        while chunks:
            lo, hi = chunks.pop(0)
            block = request_block(lo, hi)
            if len(block) < hi - lo:
                damaged_batches += 1
                if damaged_batches >= 2:
                    chunks = [(k, k + 1) for k in range(hi, n_ch)]

            # When >=2 chapters in the same completed batch trigger CADENCE,
            # recast them concurrently before advancing sequentially into the next batch.
            # Strict sequential continuity across batches is untouched.
            pre_recast: dict[int, dict] = {}
            prelim_cadence: list[tuple[int, dict, str]] = []
            structural_misses = 0
            for num in range(lo + 1, hi + 1):
                item0 = block.get(num)
                nar0, prob0 = validate(item0, num)
                if prob0 and not nar0:
                    structural_misses += 1
                elif item0 and nar0 and prob0 == novel_prose.CADENCE:
                    prelim_cadence.append((num, item0, nar0))
            avail_cadence = max(0, repairs_left - structural_misses - (1 if hi < n_ch else 0))
            if len(prelim_cadence) >= 2 and avail_cadence >= 2:
                cadence_targets = prelim_cadence[:avail_cadence]
                with ThreadPoolExecutor(max_workers=min(3, len(cadence_targets))) as pool:
                    futs = {
                        num: (item0, pool.submit(recast_cadence, num, dict(item0), nar0))
                        for num, item0, nar0 in cadence_targets
                    }
                    for num, (item0, fut) in futs.items():
                        try:
                            pre_recast[num] = fut.result()
                        except (LLMFuseTrippedError, LLMRefusalError):
                            raise
                        except Exception:
                            pre_recast[num] = dict(item0, narration="")

            for num in range(lo + 1, hi + 1):
                item = block.get(num)
                nar, problem = validate(item, num)
                # A structural miss outranks polish. Keep the final repair
                # available for later gaps until we reach the end of the book.
                reserve = 1 if nar and num < n_ch else 0
                if problem and repairs_left > reserve:
                    logging.getLogger(__name__).info("story repair position=%d rule=%s", num, problem)
                    repairs_left -= 1
                    following = block.get(num + 1)
                    next_text, _ = validate(following, num + 1) if following else ("", "")
                    if nar and item and problem == novel_prose.CADENCE:
                        revised = pre_recast.get(num) or recast_cadence(num, item, nar)
                    elif nar and item and "\n\n" in nar and problem != novel_prose.CLONE:
                        revised = revise_ending(num, item, nar, problem, next_text)
                    else:
                        repaired = request_block(num - 1, num, repair=problem, following=next_text)
                        revised = repaired.get(num)
                    new_text, new_problem = validate(revised, num)
                    improved_cadence = (
                        problem == novel_prose.CADENCE and new_problem == novel_prose.CADENCE
                        and new_text and novel_prose.quote_led_score(new_text) < novel_prose.quote_led_score(nar)
                    )
                    if not nar or not new_problem or improved_cadence:
                        item, nar, problem = revised, new_text, new_problem
                if not nar or not item:
                    # problem is a fixed local rule. Never log provider output,
                    # titles, ids, prompts or the reader's text on failures.
                    logging.getLogger(__name__).warning("story stopped position=%d rule=%s", num, problem)
                    reason = {
                        novel_prose.RELAY: "仍在逐句转述对白", novel_prose.SCRIPT: "仍像字幕清单",
                        novel_prose.FRAGMENTS: "仍是零散短句",
                        novel_prose.CODA: "多写了原片以后的情节",
                        novel_prose.CADENCE: "仍在反复以台词起段配解说",
                    }.get(problem, "没有收到能与这一章对应的完整正文")
                    raise novel.IncompleteDraft(f"第 {num} 章{reason}，已停止本次写作。")
                page = pages[num - 1]
                accepted_item = dict(item, narration=nar)
                accepted.append(accepted_item)
                written.append({"pov": page["pov"], "narration": nar})
                snap = dict(page)
                snap.pop("_intimate", None)
                populate_page_presentation(num, snap, accepted_item, nar)
                preview_pages.append(snap)
                report_progress(len(written), n_ch, {
                    "story_title": story_title,
                    "epigraph": epigraph,
                    "reading": "book",
                    "pages": list(preview_pages),
                })

        novelized = False
        # One last strict check on the entire dense manuscript before restoring
        # the sparse playback ids. No missing prose can become an outline page.
        by_position = novel.indexed(accepted, 1, n_ch)
        if pages and len(by_position) == n_ch:
            # Share a single bounded pass for word and sentence corrections.
            # Give the editor only the surrounding excerpts, never the book.
            # Run independently of chapter-rewrite budget across all chapters so
            # vague euphemisms cannot leak when earlier repairs were used.
            slots, excerpts = novel_prose.reference_request([
                (n, by_position[n]["narration"]) for n in range(1, n_ch + 1)
            ])
            targets, lines = novel_prose.line_request(by_position, (c.text for c in chapter_lines[-1]))
            if slots or targets:
                system = novel_prose.REFERENCE_EDITOR
                if targets:
                    system += "\n" + novel_prose.LINE_EDITOR
                    excerpts = (excerpts + "\n\n" if excerpts else "") + "整句校读（另行编号）\n" + lines
                edits = self._call_story_llm_json(
                    system, excerpts, canonical_key=canonical_key,
                    max_tokens=min(2048, 128 + len(slots) * 42 + len(targets) * 160), user_id=user_id,
                )
                novel_prose.apply_references(by_position, slots, edits)
                novel_prose.apply_lines(by_position, targets, edits)
            for pidx, p in enumerate(pages, 1):
                p.pop("_intimate", None)
                hit = by_position[pidx]
                populate_page_presentation(pidx, p, hit, hit["narration"])
            pages[0]["_reading"] = "book"
            pages[0]["_editorial"] = novel.editorial_notes(pages)
            novelized = True

        return story_title, epigraph, pages, novelized

    def has_cached_story(self, canonical_key: str, *, style: str = "ultimate", auto_prefer_cached: bool = False) -> bool:
        available = self._list_cached_story_styles(canonical_key)
        return bool(available) if auto_prefer_cached else _normalize_story_style(style)[0] in available

    def export_story(
        self,
        canonical_key: str,
        *,
        style: str = "ultimate",
        fmt: str = "html",
        plot_only: bool = False,
        user_id: int = 1,
        previous: bool = False,
        revision: str = "",
        voice_revision: str = "",
        artwork: Callable[[list[dict]], Any] | None = None,
        illustrated: bool = False,
    ) -> tuple[str, str, str]:
        """Export exactly what the reader selected. An export must never pay for a rewrite."""
        res = self.read_story(canonical_key, style=style, previous=previous)
        if revision and res.get("ok") and revision != res["previous_revision" if previous else "active_revision"]:
            raise ValueError("这一稿刚刚变动了，请刷新后再导出。")
        if not res.get("ok"):
            raise ValueError(str(res.get("detail") or "暂无可导出的视觉小说"))
        if voice_revision:
            chapter_voice.decorate(self.db, res, user_id, voice_revision)
        meta = self._full_item_meta(canonical_key)
        num = str(meta.get("number") or canonical_key)
        title = str(res.get("story_title") or meta.get("title") or num)
        epigraph = str(res.get("epigraph") or "")
        pages = [dict(p, idx=p.get("idx") or p.get("page") or position)
                 for position, p in enumerate(res.get("pages") or [], 1)]
        if plot_only:
            filtered = [p for p in pages if str(p.get("kind") or "plot") == "plot"]
            if filtered:
                pages = filtered
        safe_fn = re.sub(r"[^A-Za-z0-9._-]+", "_", num).strip("_") or "story"
        kind = (fmt or "html").strip().lower()
        if kind == "md":
            lines = [f"# {title}", ""]
            if epigraph:
                lines += [f"> {epigraph}", ""]
            for i, p in enumerate(pages, 1):
                lines.append(f"## 第 {i} 章 · {p.get('title') or f'第 {i} 幕'}")
                if voice := novel.voice_label(p):
                    lines.extend(["", f"*{voice}*", ""])
                if not p.get("inline_dialogue") and (p.get("quote") or p.get("quote_text")):
                    lines.append(f"> 「{p.get('quote') or p.get('quote_text')}」")
                    lines.append("")
                if p.get("narration"):
                    lines.append(str(p.get("narration")))
                    lines.append("")
            return "\n".join(lines), "text/markdown; charset=utf-8", f"{safe_fn}.md"
        if kind == "txt":
            lines = [title, "=" * min(40, len(title) * 2), ""]
            if epigraph:
                lines += [f"题记：{epigraph}", ""]
            for i, p in enumerate(pages, 1):
                lines.append(f"【第 {i} 章】{p.get('title') or f'第 {i} 幕'}")
                if voice := novel.voice_label(p):
                    lines.append(voice)
                if not p.get("inline_dialogue") and (p.get("quote") or p.get("quote_text")):
                    lines.append(f"「{p.get('quote') or p.get('quote_text')}」")
                if p.get("narration"):
                    lines.append(str(p.get("narration")))
                lines.append("")
            return "\n".join(lines), "text/plain; charset=utf-8", f"{safe_fn}.txt"
        from server.media import story_art
        images = artwork(pages) if artwork else story_art.Illustrations()
        doc = story_art.render(num, title, epigraph, pages, [novel.voice_label(p) or "" for p in pages],
                               images, required=illustrated)
        return doc, "text/html; charset=utf-8", f"{safe_fn}.html"

    def get_or_generate_story(
        self,
        canonical_key: str,
        *,
        style: str = "ultimate",
        regenerate: bool = False,
        auto_prefer_cached: bool = False,
        user_id: int = 1,
        alongside: bool = False,
        revision: str = "",
        deferred: bool = False,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Serve existing books first, even after a re-split or when generation is paused."""
        store_style, prompt_style = _normalize_story_style(style)
        before = self._stored_stories(canonical_key)
        old = self.read_story(canonical_key, style=store_style, auto_prefer_cached=auto_prefer_cached and not regenerate,
                              alongside=alongside, shelf=before)
        if old["ok"] and not regenerate:
            return old
        # Older clients can request a chapter-only reading with no model configured.
        # Keep that cache reusable without promoting it into the shelf of written works.
        if not regenerate and not self.llm.is_configured("story"):
            with self.db.user_db() as conn:
                row = conn.execute(
                    "SELECT pages_json,updated_at FROM story_scripts WHERE canonical_key=? AND style=?",
                    (canonical_key, store_style),
                ).fetchone()
            if row:
                try:
                    fallback = json.loads(row[0])
                except (TypeError, ValueError):
                    fallback = []
                if (isinstance(fallback, list) and fallback and all(isinstance(p, dict) for p in fallback)
                        and fallback[0].get("_offline_fallback") and fallback[0].get("_novelized") is False):
                    return {
                        "ok": True, "canonical_key": canonical_key, "style": store_style,
                        "story_title": str(fallback[0].get("_story_title") or ""),
                        "epigraph": "", "word_count": _story_word_count(fallback),
                        "cached": True, "novelized": False, "warning": STORY_FALLBACK_WARNING,
                        "available_styles": [s for s in before if s in story_shelf.STYLES],
                        "pages": fallback, "updated_at": row[1],
                    }
        expected = old.get("active_revision", "")
        if regenerate and revision and expected != revision:
            return {"ok": False, "detail": "这一稿刚被更新了，请重新打开再决定是否重写。"}
        if deferred:
            def write(report: Progress) -> dict:
                return self.get_or_generate_story(
                    canonical_key, style=store_style, user_id=user_id, regenerate=regenerate,
                    revision=expected, auto_prefer_cached=auto_prefer_cached, progress=report,
                )
            return self.story_jobs.start(canonical_key, store_style, user_id, write)
        meta_info = self._full_item_meta(canonical_key)
        film_number = str(meta_info.get("number") or canonical_key).strip()

        ch_data = self.get_chapters(canonical_key, **({"user_id": user_id} if user_id != 1 else {}))
        if not ch_data or not ch_data.get("chapters"):
            return {
                "ok": False,
                "canonical_key": canonical_key,
                "detail": "尚未生成字幕剧情章节，请先挂载字幕并执行剧情拆解后再开启故事模式。",
            }

        chapters = list(ch_data["chapters"])
        summary = str(ch_data.get("summary") or "")
        from server.ai.subtitle_access import reader_tracks

        local_cues = (self._story_cues(canonical_key, ch_data, user_id,
                                      scope=reader_tracks(self.db, canonical_key, user_id, selected=True))
                      if prompt_style in novel.LONG_STYLES else self.load_cues(canonical_key, user_id=user_id)[0])
        # Even for already-split legacy chapters, drop opening intro/OP/preview montages
        # and trailing ED/bloopers before planning or writing the Visual Novel.
        chapters = filter_non_story_edge_chapters(chapters, cues=local_cues, meta=meta_info, re_index=False)
        if prompt_style not in novel.LONG_STYLES:
            chapters = chapters[:24]
        story_title = _fallback_story_title(meta_info, summary, chapters)
        epigraph = ""
        pages: list[dict[str, Any]] = []
        novelized = False
        llm_error = ""

        if self.llm.is_configured("story"):
            try:
                if prompt_style in novel.LONG_STYLES:
                    story_title, epigraph, pages, novelized = self._generate_ultimate_novel(
                        canonical_key, meta_info, summary, chapters, local_cues, user_id=user_id, style=prompt_style,
                        progress=progress,
                    )
                else:
                    # Keep the original illustrated short form for the quick read.
                    style_spec = _STORY_STYLES[prompt_style]
                    cue_by_i = {int(c.line_no): c for c in local_cues}
                    ch_bounds_map: dict[int, tuple[int, int]] = {}
                    brief_lines: list[str] = []
                    for i, ch in enumerate(chapters):
                        cidx = int(ch.get("idx") or (i + 1))
                        s_ms = int(ch.get("start_ms") or 0)
                        e_ms = int(ch.get("end_ms") or (s_ms + 300000))
                        ch_bounds_map[cidx] = (s_ms, e_ms)
                        pages.append({
                            "idx": cidx,
                            "page": i + 1,
                            "chapter_idx": cidx,
                            "title": str(ch.get("title") or f"第 {i + 1} 幕"),
                            "context": f"{_fmt_ms_clock(s_ms)} · {ch.get('title') or f'第 {i + 1} 幕'}",
                            "start_ms": s_ms,
                            "end_ms": e_ms,
                            "kind": str(ch.get("kind") or "plot"),
                            "spoiler": bool(ch.get("spoiler")),
                            "narration": str(ch.get("detail") or ch.get("title") or ""),
                            "quote": _clean_story_quote(str(ch.get("quote_text") or "")),
                            "quote_text": _clean_story_quote(str(ch.get("quote_text") or "")),
                            "quote_ms": int(ch.get("quote_ms") or s_ms),
                        })
                        in_ch = [c for c in local_cues if s_ms <= int(c.start_ms) <= e_ms and len(c.text) >= 3]
                        sample_d = ""
                        if in_ch:
                            step = max(1, len(in_ch) // 6)
                            picked_c = [in_ch[k] for k in range(0, len(in_ch), step)][:6]
                            sample_d = "\n    实录对白：" + " | ".join(
                                f"#{c.line_no}[{_fmt_ms_clock(int(c.start_ms))}]{c.text[:22]}" for c in picked_c
                            )
                        kind_lbl = "亲密高潮" if pages[-1]["kind"] == "nsfw" else "剧情推进"
                        brief_lines.append(
                            f"第{i + 1}幕(idx={cidx}, {kind_lbl}, {_fmt_ms_clock(s_ms)}-{_fmt_ms_clock(e_ms)}): "
                            f"标题「{pages[-1]['title']}」 概要={pages[-1]['narration']} 代表台词=「{pages[-1]['quote']}」{sample_d}"
                        )

                    head_parts = []
                    if meta_info.get("title"):
                        head_parts.append(f"影片标题：{meta_info['title']}")
                    if meta_info.get("actors"):
                        head_parts.append("主演：" + "、".join(str(x) for x in meta_info["actors"][:4]))
                    if meta_info.get("plot"):
                        head_parts.append(f"影片简介：{str(meta_info['plot'])[:320]}")
                    if summary:
                        head_parts.append(f"剧情总梗概：{summary}")
                    head_txt = "\n".join(head_parts)

                    n_pages = len(pages)
                    if n_pages <= 7:
                        chunks = [(0, n_pages)]
                    elif n_pages <= 14:
                        mid_pt = (n_pages + 1) // 2
                        chunks = [(0, mid_pt), (mid_pt, n_pages)]
                    else:
                        c1 = (n_pages + 2) // 3
                        c2 = (n_pages * 2 + 2) // 3
                        chunks = [(0, c1), (c1, c2), (c2, n_pages)]

                    def _gen_chunk(arg: tuple[int, tuple[int, int]]) -> dict[str, Any] | None:
                        ci, (lo, hi) = arg
                        need_title = ci == 0
                        seg_n = hi - lo
                        prev_bridge = ""
                        if lo > 0:
                            prev_p = pages[lo - 1]
                            prev_bridge = f"\n前情衔接（第{lo}幕）：「{prev_p['title']}」— {str(prev_p['narration'])[:80]}\n"
                        title_schema = '"story_title": "6-16字贴合全篇剧情与文风的中文标题（不含书名号、不含番号）", ' if need_title else ""
                        sys_p = (
                            f"你是资深影视编剧与小说作家。请以「每幕实录对白」为核心依据，将给定的这 {seg_n} 幕（全篇第 {lo + 1}–{hi} 幕，共 {n_pages} 幕）连贯改写为严格符合以下文风的视觉小说脚本。\n"
                            f"目标文风（务必特征鲜明、绝不混同其他体裁）：\n{style_spec['prompt']}\n\n"
                            "严格输出 JSON：\n"
                            "{" + title_schema +
                            f'"pages": [{{"idx": {pages[lo]["idx"]}, "narration": "65-145字严格符合目标文风的段落", '
                            '"quote": "只挑最点睛的单句原声台词（8-28字，严禁合并多句、严禁换行、不加外层引号）", "frame_lines": [12, 28, 45]}]}\n'
                            "核心要求：\n"
                            f"- 必须完整输出这 {seg_n} 幕（idx 与输入一一对应），不得遗漏或提前截断；\n"
                            "- **文风界限极致清晰**：严格遵守目标文风的人称、句式与节奏；\n"
                            "- **quote 只保留 1 句最点睛台词（≤28字）**：严禁合并多句或加外层引号；\n"
                            "- **严格忠实实录对白与情绪动作**：不凭空捏造未出现的地点/家具/服饰；\n"
                            "- **图文锚定**：每幕从实录对白行号中按时间升序选 3 个尽量错开的 `frame_lines: [l1, l2, l3]`（无对白则空数组）。"
                        )
                        usr_p = f"{head_txt}{prev_bridge}\n--- 本段分幕（第 {lo + 1}–{hi} 幕 / 共 {n_pages} 幕）---\n" + "\n".join(brief_lines[lo:hi])
                        return self._call_story_llm_json(
                            sys_p, usr_p, canonical_key=canonical_key, max_tokens=2200, user_id=user_id, short_form=True,
                        )

                    if len(chunks) == 1:
                        chunk_results = [_gen_chunk((0, chunks[0]))]
                    else:
                        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
                            chunk_results = list(pool.map(_gen_chunk, list(enumerate(chunks))))

                    by_idx: dict[int, dict[str, Any]] = {}
                    for ci, p_res in enumerate(chunk_results):
                        if not isinstance(p_res, dict):
                            continue
                        if ci == 0:
                            gt = _clean_story_title(str(p_res.get("story_title") or ""), film_number)
                            if gt:
                                story_title = gt
                        for item in (p_res.get("pages") or []):
                            if isinstance(item, dict) and item.get("idx") is not None:
                                try:
                                    by_idx[int(item["idx"])] = item
                                except (TypeError, ValueError):
                                    pass
                    if pages and all(
                        _clean_novel_prose(str(by_idx.get(int(p["idx"]), {}).get("narration") or ""))
                        for p in pages
                    ):
                        for p in pages:
                            pidx = int(p["idx"])
                            hit = by_idx.get(pidx)
                            if not hit:
                                continue
                            nar = _clean_novel_prose(str(hit.get("narration") or ""))
                            qt = _clean_story_quote(str(hit.get("quote") or hit.get("quote_text") or ""))
                            if nar:
                                p["narration"] = nar[:420]
                            if qt:
                                p["quote"] = qt[:120]
                                p["quote_text"] = qt[:120]
                            flines = hit.get("frame_lines")
                            s_ms, e_ms = ch_bounds_map.get(pidx, (int(p["start_ms"]), int(p["end_ms"])))
                            span_ch = max(3000, e_ms - s_ms)
                            min_gap = max(3500, span_ch // 5)
                            if isinstance(flines, list) and len(flines) >= 3 and cue_by_i:
                                pts: list[int] = []
                                for fl in flines[:3]:
                                    try:
                                        c_obj = cue_by_i.get(int(fl))
                                    except (TypeError, ValueError):
                                        c_obj = None
                                    if c_obj is not None:
                                        pts.append(max(s_ms, min(e_ms, int(c_obj.start_ms))))
                                if len(pts) == 3:
                                    pts.sort()
                                    for k in range(1, 3):
                                        if pts[k] - pts[k - 1] < min_gap:
                                            pts[k] = min(e_ms, pts[k - 1] + min_gap)
                                    p["frame_times"] = pts
                        novelized = True
            except LLMFuseTrippedError as exc:
                return {
                    "ok": False,
                    "canonical_key": canonical_key,
                    "style": store_style,
                    "fuse_tripped": True,
                    "detail": str(exc) + (" 已保留原稿。" if old.get("novelized") else ""),
                }
            except Exception as exc:
                if isinstance(exc, (novel.IncompleteDraft, LLMRefusalError)):
                    llm_error = str(exc)
                elif "安全策略" in str(exc):
                    llm_error = "模型因安全策略未能提供正文。"
                else:
                    llm_error = "这次没有收到完整正文。可以稍后重试，或先读已有章节。"
                pages = []
                novelized = False

        if not pages:
            novelized = False
            for idx, ch in enumerate(chapters, 1):
                s_ms = int(ch.get("start_ms") or 0)
                e_ms = int(ch.get("end_ms") or (s_ms + 180000))
                qt = _clean_story_quote(str(ch.get("quote_text") or ""))
                pages.append({
                    "idx": int(ch.get("idx") or idx),
                    "page": idx,
                    "chapter_idx": int(ch.get("idx") or idx),
                    "title": str(ch.get("title") or f"第 {idx} 幕"),
                    "context": f"{_fmt_ms_clock(s_ms)} · {ch.get('title') or f'第 {idx} 幕'}",
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "narration": str(ch.get("detail") or ch_data.get("summary") or "故事在此悄然推进。"),
                    "quote": qt,
                    "quote_text": qt,
                    "quote_ms": int(ch.get("quote_ms") or s_ms),
                    "kind": str(ch.get("kind") or "plot"),
                    "spoiler": bool(ch.get("spoiler")),
                })

        if pages:
            pages[0]["_story_title"] = story_title
            if epigraph:
                pages[0]["_epigraph"] = epigraph
                pages[0]["epigraph"] = epigraph
            if prompt_style in novel.LONG_STYLES:
                pages[0]["_prompt_ver"] = ULTIMATE_STORY_PROMPT_VER

        now = utc_now_iso()
        llm_was_configured = self.llm.is_configured("story")
        if not novelized and old["ok"]:
            return {**old, "warning": (llm_error or "这次没有生成新稿。") + " 已保留原稿。", "rewrite_failed": True}
        if novelized or not llm_was_configured:
            pages[0]["_novelized"] = bool(novelized)
            if not novelized:
                pages[0]["_offline_fallback"] = True
            with self.db.user_db() as uconn:
                saved = story_shelf.store(
                    uconn, canonical_key, store_style, json.dumps(pages, ensure_ascii=False), now, expected,
                    offline=not novelized,
                )
                shelf = story_shelf.editions(uconn, canonical_key)
            if not saved:
                return {"ok": False, "detail": "这部小说已在别处更新，为避免覆盖，请重新打开。"}
            if novelized:
                result = self.read_story(canonical_key, style=store_style, alongside=alongside, shelf=shelf)
                return {**result, "cached": False}
        return {
            "ok": True, "canonical_key": canonical_key, "style": store_style,
            "story_title": story_title, "epigraph": epigraph, "word_count": _story_word_count(pages),
            "cached": False, "novelized": False, "warning": llm_error or STORY_FALLBACK_WARNING,
            "available_styles": self._list_cached_story_styles(canonical_key), "pages": pages, "updated_at": now,
        }

    # ==================================================================
    # M3.5b Organic Merge: Complete Online Subtitle Workbench
    # (Pluggable Providers: default xunlei + javzimu, scoring, choice,
    #  owned files, URL/base64 import, health scan, queue & batch auto)
    # ==================================================================

    def _item_meta(self, canonical_key: str) -> dict[str, Any]:
        with self.db.catalog_db() as cconn:
            row = cconn.execute(
                "SELECT id, canonical_key, number, title, runtime_sec, content_type FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        return dict(row) if row else {"id": 0, "canonical_key": canonical_key, "number": canonical_key, "title": "", "runtime_sec": 0}

    def _clear_interrupted_writes(self) -> None:
        # Only our own staging files in managed storage, never the library or a playable track.
        cutoff = time.time() - 600
        try:
            with os.scandir(self.subtitles_dir) as entries:
                for entry in entries:
                    if not re.fullmatch(r"\.avera-sub-[0-9a-f]{32}\.part", entry.name):
                        continue
                    try:
                        if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                            Path(entry.path).unlink(missing_ok=True)
                    except OSError:
                        logging.getLogger(__name__).warning("字幕暂存文件仍被占用，下次保存时重试。")
        except OSError:
            logging.getLogger(__name__).warning("字幕缓存目录暂不可读，稍后重试。")
        self._next_subtitle_cleanup = time.monotonic() + 600

    @staticmethod
    def _publish_track(dst: Path, data: bytes, check_active: Callable[[], Any] | None = None) -> os.stat_result:
        stage = dst.with_name(f".avera-sub-{uuid.uuid4().hex}.part")
        handle = stage.open("xb")
        try:
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
                info = os.fstat(handle.fileno())
            if check_active:
                check_active()
            os.replace(stage, dst)
            return info
        finally:
            stage.unlink(missing_ok=True)

    @contextmanager
    def _cached_write(
        self, dst: Path, data: bytes, check_active: Callable[[], Any] | None, *, preserve=False,
    ) -> Iterator[sqlite3.Connection]:
        """Keep uncommitted cache files out of the next retry without deleting a shared track."""
        with self._cache_write_lock:
            if time.monotonic() >= self._next_subtitle_cleanup:
                self._clear_interrupted_writes()
            created = None
            try:
                with self.db.user_db() as conn:
                    yield conn
                    if check_active:
                        check_active()
                    exists = dst.is_file()
                    if not exists or dst.read_bytes() != data:
                        if preserve and exists:
                            raise ValueError("同名字幕已有其他内容，原件保留。请检查字幕库。")
                        info = self._publish_track(dst, data, check_active)
                        if not exists:
                            created = info
            except BaseException:
                if created is not None and dst.is_file() and os.path.samestat(created, dst.lstat()):
                    dst.unlink(missing_ok=True)
                raise

    def _store_cached_subtitle(
        self,
        raw: bytes,
        *,
        canonical_key: str = "",
        filename: str = "subtitle.srt",
        source: str = "import",
        provider: str = "",
        lang: str = "",
        analysis_only: bool | None = None,
        on_cached: Callable[[sqlite3.Connection, str], None] | None = None,
        check_active: Callable[[], Any] | None = None,
        auto_match: bool = False,
    ) -> dict[str, Any]:
        max_lim = max(MAX_SUB_BYTES, 5 * 1024 * 1024)
        if not raw or len(raw) > max_lim:
            raise ValueError("字幕文件为空或超过 5 MiB 上限")
        text, enc = decode_subtitle_bytes(raw)
        cues = parse_subtitle_cues(text)
        sid = hashlib.sha256(raw).hexdigest()[:24]
        ext = Path(filename).suffix.lower() or ".srt"
        if ext not in SUB_EXTS:
            ext = ".srt"
        stored_name = f"{sid}{ext}"
        dst = self.subtitles_dir / stored_name

        safe_lang = lang or lang_tag_of("", filename)
        # P1-4: Auto-mark analysis_only=1 when item has Chinese hardsub (-C / 中字 with no external sub)
        eff_analysis_only = self._item_has_hardsub_zh(canonical_key) if analysis_only is None else bool(analysis_only)
        now = utc_now_iso()
        with self._cached_write(dst, text.encode("utf-8"), check_active, preserve=source in ("online", "local")) as uconn:
            if canonical_key:
                uconn.execute(
                    "INSERT OR IGNORE INTO subtitle_item(subtitle_id, canonical_key, created_at) VALUES(?,?,?)",
                    (sid, canonical_key, now),
                )
                # Re-opening a sidecar or re-saving an identical online track must not rewrite an import, a selection,
                # or a later manual analysis-only change. Reuse the receipt in this transaction.
                existing = uconn.execute(
                    "SELECT source,provider,analysis_only FROM subtitle_owned WHERE canonical_key=? AND filename=?",
                    (canonical_key, stored_name),
                ).fetchone() if source in ("online", "local") else None
                if existing:
                    source, provider, prev_analysis = existing[0], existing[1], bool(existing[2])
                    if analysis_only is False and prev_analysis:
                        eff_analysis_only = False
                        uconn.execute(
                            "UPDATE subtitle_owned SET analysis_only=0 WHERE canonical_key=? AND filename=?",
                            (canonical_key, stored_name),
                        )
                    else:
                        eff_analysis_only = prev_analysis
                else:
                    if auto_match and source == "online":
                        # Ingest and the nightly check can find the same film at once.
                        # Commit one film credit with its first online track of the day.
                        uconn.execute(
                            "INSERT INTO ingest_flywheel_daily(date,auto_subtitled,updated_at) "
                            "SELECT ?,1,? WHERE NOT EXISTS (SELECT 1 FROM subtitle_owned "
                            "WHERE canonical_key=? AND source='online' AND substr(created_at,1,10)=?) "
                            "ON CONFLICT(date) DO UPDATE SET auto_subtitled=auto_subtitled+1, "
                            "updated_at=excluded.updated_at",
                            (now[:10], now, canonical_key, now[:10]),
                        )
                    uconn.execute(
                        "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                        "VALUES(?,?,?,?,?,?) ON CONFLICT(canonical_key, filename) DO UPDATE SET "
                        "source=excluded.source, provider=excluded.provider, analysis_only=excluded.analysis_only",
                        (canonical_key, stored_name, source, provider, 1 if eff_analysis_only else 0, now),
                    )
                    uconn.execute(
                        "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (canonical_key, filename, source, provider, sid, "save", now),
                    )
                if on_cached:
                    # Both the saved track and the item's progress must survive a power loss together.
                    on_cached(uconn, sid)
        sample = " / ".join(c.text for c in cues[:3])[:160]
        return {
            "id": sid,
            "subtitle_id": sid,
            "name": filename,
            "stored_name": stored_name,
            "ext": ext.lstrip("."),
            "source": source,
            "provider": provider,
            "lang": safe_lang,
            "analysis_only": eff_analysis_only,
            "size": dst.stat().st_size,
            "cues": len(cues),
            "sample": sample,
            "encoding": enc,
            "created_at": now,
        }

    def list_providers(self) -> dict[str, Any]:
        desc = self.providers.describe()
        labels = {"ready": "正常可用", "captcha": "需完成验证", "limited": "限流冷却中", "error": "暂不可用"}
        for item in desc:
            pid = item["provider_id"]
            state, detail = "ready", "可直接检索字幕"
            if pid == "javzimu":
                session = self.javzimu_provider().status()
                if session["need_captcha"]:
                    state, detail = "captcha", "请完成图形验证码后再检索"
                else:
                    detail = f"已验证，剩余 {session['remaining']} 次检索额度"
            elif pid == "avsubtitles":
                remaining = self.providers.get(pid).cooldown_seconds()
                if remaining:
                    state, detail = "limited", f"还需等待 {remaining} 秒后重试"
            issue, until = self._provider_issues.get(pid, ("", 0))
            if state == "ready" and until > time.monotonic():
                if issue == "limited":
                    state, detail = "limited", "来源正在限流，请稍后重试"
                elif issue == "captcha":
                    state, detail = "captcha", "请完成验证后再检索"
                else:
                    state, detail = "error", "最近一次检索失败，请稍后重试"
            item.update(status=state, status_label=labels[state], status_detail=detail)
        return {
            "providers": desc,
            "items": desc,
            "note": "默认启用内置迅雷、Javzimu（中字）与 AVSubtitles（中、日、英）三源，支持插件扩展更多来源。",
        }

    def search_online(
        self,
        *,
        query: str = "",
        canonical_key: str = "",
        provider_ids: list[str] | None = None,
        sources: list[str] | None = None,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        meta = self._item_meta(canonical_key) if canonical_key else {"number": query, "title": ""}
        q = (query or "").strip() or str(meta.get("number") or "")
        ct = catalog_content_type(meta.get("content_type"))
        if ct in NATIVE_CN_TYPES:
            return {"q": q, "items": [], "total": 0, "errors": [], "providers": [],
                    "note": "国产/自拍/漫剧作品通常为原生中文，无需从外语字幕源补字"}
        provider_ids = sources if sources is not None else provider_ids
        hint = ""
        # A batch may narrow the default sources without changing the title-based search.
        if ct in ("anime", "western") and not sources:
            provider_ids = provider_ids or ["xunlei", "subtitlecat"]
            title = query.strip() or str(meta.get("title") or q)
            clean = re.sub(
                r"\[[^\]]*\]|【[^】]*】|\([^)]*(?:\d{3,4}p|[xh].?26[45]|hevc|av1|blu-?ray|web-?dl|4k)[^)]*\)",
                " ", title, flags=re.I,
            )
            q = " ".join(clean.split()) or q
            hint = ("里番" if ct == "anime" else "欧美") + "字幕已自动过滤 JAV 专属源，优先检索迅雷/SubtitleCat；也可直接拖拽字幕组外挂 .ass/.srt 上传"
        provs = [p for p in self.providers.all() if (
            p.provider_id in provider_ids if provider_ids else p.enabled_by_default
        )]
        if not q:
            return {"q": "", "items": [], "total": 0, "errors": [], "providers": [p.provider_id for p in provs], "hint": hint}
        items: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        queries = code_search_variants(q, max_variants=2) or [q]
        seen_online: set[tuple[str, str]] = set()
        for prov in provs:
            if stop_event is not None and stop_event.is_set():
                break
            try:
                for variant in queries:
                    if stop_event is not None and stop_event.is_set():
                        break
                    cands = list(prov.search(variant))
                    for c in cands:
                        d = c.to_dict(number=str(meta.get("number") or q), title=str(meta.get("title") or ""))
                        dedup = (d["provider"], d["ref"])
                        if dedup in seen_online:
                            continue
                        seen_online.add(dedup)
                        items.append(d)
                    if cands and prov.provider_id == "avsubtitles":
                        break
                self._provider_issues.pop(prov.provider_id, None)
            except Exception as exc:
                from server.ai.subtitle_review import _failure
                state, message = _failure(exc)
                # AVSubtitles owns its precise retry deadline, including across restarts.
                if prov.provider_id == "avsubtitles" and state == "limited" and prov.cooldown_seconds():
                    self._provider_issues.pop(prov.provider_id, None)
                else:
                    self._provider_issues[prov.provider_id] = (state, time.monotonic() + 60)
                errors.append({
                    "provider": prov.provider_id,
                    "error": message, "state": state, "captcha": state == "captcha",
                })
        items.sort(key=lambda x: (-int(x["score"]), int(x["rank"]), x["name"]))
        return {
            "q": q,
            "items": items,
            "total": len(items),
            "errors": errors,
            "providers": [p.provider_id for p in provs],
            **({"hint": hint} if hint else {}),
        }

    def _measure_candidate(
        self, cand: dict[str, Any], meta: dict[str, Any], *, progress=None,
    ) -> tuple[dict[str, Any], bytes]:
        """One signed download, one score. Only an automatic winner keeps its bytes until save."""
        prov_id = str(cand.get("provider") or "")
        prov = self.providers.get(prov_id)
        if not prov:
            raise ValueError("来源不可用")
        ref = decode_candidate_ref(prov_id, str(cand.get("ref") or ""), require_sig=True)
        from server.ai import subtitle_evidence as language
        signed = prov_id == "avsubtitles" and "movie" in ref
        if signed:
            if not codes_equivalent(ref["number"], str(meta.get("number") or ref["number"])):
                raise ValueError("这份字幕与当前影片编号不符。")
        raw = prov.download(ref, progress=progress) if signed and progress else prov.download(ref)
        if not raw or len(raw) > MAX_SUB_BYTES:
            raise ValueError("没有可读取的字幕文件")
        text, enc = decode_subtitle_bytes(raw)
        cues = parse_subtitle_cues(text)
        if not cues:
            raise ValueError("没有可读取的时间轴")
        meta_sc, reasons = match_confidence(str(meta.get("number") or ""), str(meta.get("title") or ""), cand)
        ltag = str(cand.get("lang_tag") or lang_tag_of(str(cand.get("lang") or ""), str(cand.get("name") or "")))
        if signed:
            ltag = {"zh": "chs", "zh-cn": "chs", "zh-tw": "cht", "ja": "jpn", "en": "eng"}[ref["language"]]
        evidence = language.facts(cues)
        ltag = language.check(evidence, ltag, require_language=signed)
        cs = content_score(
            cues, _score_decoded_text(text), film_sec=float(meta.get("runtime_sec") or 0),
            site_duration=float(cand.get("site_duration") or 0), lang_tag=ltag, evidence=evidence,
        )
        return {
            "score": int(round(meta_sc * 0.4 + cs["content"] * 0.6)),
            "meta": meta_sc, "content": cs["content"], "score_kind": "full", "lang_tag": ltag,
            "reasons": reasons + cs["reasons"],
            "detail": {
                "cues": cs["cues"], "seg_hits": cs["seg_hits"],
                "seg_empty_run": cs.get("seg_empty_run", 0), "cn_cue_ratio": cs["cn_cue_ratio"],
                "encoding": enc, "language_ratio": cs["language_ratio"], "dialogue": evidence["dialogue"],
                "first": evidence["first"], "last": evidence["last"], "shown": evidence["shown"],
                "longest_gap": evidence["longest_gap"], "script": evidence["script"],
                "duration_known": bool(meta.get("runtime_sec")),
            },
        }, raw

    @staticmethod
    def _score_window(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        window = []
        for cand in (candidates or [])[:14]:
            ref = str(cand.get("ref") or "") if isinstance(cand, dict) else ""
            if ref and ref not in seen:
                seen.add(ref)
                window.append(cand)
        return window

    @staticmethod
    def _candidate_order(cand: dict[str, Any]) -> tuple[int, int, float]:
        return (0 if cand.get("score_kind") == "full" else 1,
                -int(cand.get("score") or 0), -float(cand.get("match_confidence") or 0))

    def _verified_language(self, items, meta, min_score, check_active, lang, diag: dict[str, Any] | None = None):
        """Compare the requested language across sites, then try the established Japanese fallback."""
        from server.ai.subtitle_evidence import family
        preferred = family(lang) or family(lang_tag_of(lang)) or "zh"
        by_family = {"": [], "zh": [], "ja": [], "en": []}
        for item in items:
            tag = item.get("lang_tag") or lang_tag_of(item.get("lang", ""), item.get("name", ""))
            by_family[family(tag)].append(item)
        # Existing saved plans use lang as a naming fallback, not as an exclusive filter.
        if not by_family[preferred]:
            preferred = "zh"
        primary = by_family[preferred] + by_family[""]
        primary.sort(key=self._candidate_order)
        # Respect the existing per-film limit, even after adding a fallback.
        first = self._score_window(primary)
        result = self._best_verified(first, meta, min_score, check_active, diag=diag)
        if result or preferred != "zh" or len(first) >= 14:
            return result
        seen = {it["ref"] for it in first}
        fallback = [it for it in by_family["ja"] if it.get("ref") not in seen]
        return self._best_verified(fallback[:14-len(first)], meta, min_score, check_active, diag=diag)

    def _best_verified(
        self, candidates: list[dict[str, Any]], meta: dict[str, Any], min_score: int,
        check_active: Callable[[], Any],
        diag: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bytes] | None:
        # As in the original automatic matcher, sample serially and keep only the leader in memory.
        # Never turn a metadata-only result or a different film into a successful match.
        from server.ai.avsubtitles_site import SiteIssue
        if diag is not None:
            diag.setdefault("best_below", None)
            diag.setdefault("blocked", [])
        winner = None
        unavailable: set[str] = set()
        measured: set[tuple[str, str, str]] = set()
        film = parse_media_identity(str(meta.get("number") or "") + ".mp4")
        for cand in self._score_window(candidates):
            check_active()
            provider = str(cand.get("provider") or "")
            if provider in unavailable:
                continue
            if not film.is_non_standard:
                other = parse_media_identity(str(cand.get("name") or ""))
                if not other.is_non_standard and other.number != film.number:
                    continue
            basename = str(cand.get("name") or "").replace("\\", "/").rsplit("/", 1)[-1]
            norm_name = " ".join(basename.strip().casefold().split())
            lang_tag = str(cand.get("lang_tag") or lang_tag_of(str(cand.get("lang") or ""), str(cand.get("name") or "")))
            mirror_key = (provider.strip().lower(), norm_name, lang_tag)
            if mirror_key in measured:
                continue
            try:
                scores, raw = self._measure_candidate(cand, meta)
            except SiteIssue as exc:
                if diag is not None:
                    diag["blocked"].append({
                        "provider": provider, "state": str(exc.state or ""), "message": str(exc),
                    })
                if exc.state in ("captcha", "limited", "busy", "changed"):
                    unavailable.add(provider)
                continue
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403, 429):
                    unavailable.add(provider)
                    if diag is not None:
                        diag["blocked"].append({
                            "provider": provider,
                            "state": "limited" if exc.response.status_code == 429 else "auth",
                            "message": f"HTTP {exc.response.status_code}",
                        })
                continue
            except Exception:
                continue
            measured.add(mirror_key)
            checked = {**cand, **scores}
            if scores["score"] < min_score:
                if diag is not None:
                    prev = diag.get("best_below")
                    if not isinstance(prev, dict) or int(scores["score"]) > int(prev.get("score") or 0):
                        diag["best_below"] = {
                            "name": str(checked.get("name") or ""),
                            "provider": provider,
                            "score": int(scores["score"]),
                            "lang": str(checked.get("lang") or ""),
                            "lang_tag": str(checked.get("lang_tag") or lang_tag),
                            "reasons": list(checked.get("reasons") or []),
                        }
                del raw
                continue
            if winner is None or self._candidate_order(checked) < self._candidate_order(winner[0]):
                winner = checked, raw
            del raw
        check_active()
        return winner

    def score_candidates(self, candidates: list[dict[str, Any]], *, canonical_key: str = "", owner: int = 0) -> dict[str, Any]:
        """Full content scoring (1:1 legacy parity: 0.4 * meta + 0.6 * content, parallel top-14)."""
        meta = self._item_meta(canonical_key) if canonical_key else {"number": "", "title": "", "runtime_sec": 0}
        cands = self._score_window(candidates)

        def _eval_one(cand: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
            ref_tok = str(cand["ref"])
            if not self.providers.get(str(cand.get("provider") or "")):
                return ref_tok, None
            try:
                score, raw = self._measure_candidate(cand, meta)
                if owner and canonical_key:
                    self.review.remember(owner, canonical_key, cand["provider"], ref_tok, raw, score["lang_tag"])
                return ref_tok, score
            except Exception:
                return ref_tok, {"score": 0, "meta": 0, "content": 0, "score_kind": "error",
                                 "reasons": ["暂时读不到字幕正文，可稍后重试或选择其他版本。"], "detail": {}}

        scores: dict[str, Any] = {}
        if len(cands) <= 1:
            for c in cands:
                rk, rv = _eval_one(c)
                if rv is not None:
                    scores[rk] = rv
        else:
            # A site may serialize its form sessions. Parallelize across, never within, that site.
            groups: dict[str, list] = {}
            for c in cands:
                groups.setdefault(str(c.get("provider") or ""), []).append(c)

            with ThreadPoolExecutor(max_workers=3) as pool:
                for entries in pool.map(lambda batch: [_eval_one(c) for c in batch], groups.values()):
                    for rk, rv in entries:
                        if rv is not None:
                            scores[rk] = rv
        items = []
        for cand in candidates or []:
            if not isinstance(cand, dict):
                continue
            ref = str(cand.get("ref") or "")
            result = scores.get(ref)
            if result is None:
                pre_score = cand.get("score", cand.get("meta", cand.get("match_confidence", 0)))
                score = min(82, int(pre_score or 0))
                reasons = list(cand.get("reasons") or [])
                if META_ONLY_REASON not in reasons:
                    reasons.append(META_ONLY_REASON)
                result = {"score": score, "meta": score, "score_kind": "meta", "reasons": reasons}
                if ref:
                    scores[ref] = result
            items.append({**cand, **result})
        items.sort(key=self._candidate_order)
        return {"ok": True, "scores": {x["ref"]: scores[x["ref"]] for x in items if x.get("ref")}, "items": items}

    def _try_write_local_sidecar(
        self,
        canonical_key: str,
        *,
        text: str,
        lang_tag: str,
        ext: str,
        provider: str,
        sid: str,
    ) -> list[str]:
        """Write `<video_stem>.<lang_tag><ext>` next to writable local (non-cloud, non-strm) video files (legacy parity)."""
        cloud_keys, _cloud_roots = get_cloud_mount_scope(self.db)
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT id, number FROM catalog_items WHERE canonical_key = ?", (canonical_key,)).fetchone()
            if not row:
                return []
            srcs = cconn.execute(
                "SELECT s.library_key, s.file_path, s.is_online, s.is_strm FROM catalog_sources s "
                "JOIN libraries l ON l.library_key = s.library_key "
                "WHERE s.item_id = ? AND s.is_online = 1 AND l.read_only = 0",
                (int(row["id"]),),
            ).fetchall()
            num = str(row["number"] or canonical_key).strip()
        targets: list[tuple[Path, str]] = []
        for s in srcs:
            if int(s["is_strm"] or 0) or str(s["library_key"] or "") in cloud_keys:
                continue
            fp = str(s["file_path"] or "")
            if not fp:
                continue
            vp = Path(fp)
            if is_path_on_cloud_mount(vp, _cloud_roots):
                continue
            try:
                if vp.parent.is_dir() and os.access(vp.parent, os.W_OK):
                    pair = (vp.parent, vp.stem or num)
                    if pair not in targets:
                        targets.append(pair)
            except OSError:
                continue
        written: list[str] = []
        now = utc_now_iso()
        for folder, stem in targets:
            target = folder / f"{stem}.{lang_tag}{ext}"
            try:
                if target.exists():
                    with self.db.user_db() as uconn:
                        is_own = bool(
                            uconn.execute(
                                "SELECT 1 FROM subtitle_owned WHERE canonical_key = ? AND filename = ?",
                                (canonical_key, target.name),
                            ).fetchone()
                        )
                    if not is_own:
                        for i in range(2, 10):
                            alt = folder / f"{stem}.{lang_tag}-{i}{ext}"
                            if not alt.exists():
                                target = alt
                                break
                        else:
                            continue
                self._publish_track(target, text.encode("utf-8"))
            except OSError:
                continue
            written.append(target.name)
            with self.db.user_db() as uconn:
                uconn.execute(
                    "INSERT INTO subtitle_owned(canonical_key, filename, source, provider, analysis_only, created_at) "
                    "VALUES(?,?,?,?,0,?) ON CONFLICT(canonical_key, filename) DO UPDATE SET "
                    "source=excluded.source, provider=excluded.provider",
                    (canonical_key, target.name, "local", provider, now),
                )
                uconn.execute(
                    "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (canonical_key, target.name, "local", provider, sid, "added", now),
                )
        return written

    def save_online_subtitle(
        self,
        *,
        canonical_key: str,
        provider: str,
        ref: str,
        lang: str = "",
        name: str = "",
        _batch_commit: Callable[[sqlite3.Connection, str], None] | None = None,
        _checked_raw: bytes | None = None,
        _managed_only: bool = False,
        _auto_match: bool = False,
        _owner: int = 0,
        _checked_lang: str = "",
        _check_active: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        prov = self.providers.get(provider)
        if not prov:
            raise ValueError(f"未知字幕来源：{provider}")
        ref_obj = decode_candidate_ref(provider, ref, require_sig=_checked_raw is not None or provider == "avsubtitles")
        if provider == "avsubtitles" and "movie" in ref_obj:
            from server.ai.avsubtitles_site import _id, _origin
            from server.plugins.site_adapters import sites
            if ref_obj.get("origin") != _origin(sites(prov.proxy_router)):
                raise ValueError("字幕来源已改变，请重新查找。")
            identity = self._item_meta(canonical_key)
            if canonical_key and (not identity["id"] or _id(identity["number"] or canonical_key) != _id(ref_obj["number"])):
                raise ValueError("这份字幕与当前影片编号不符。")
        if _owner and canonical_key and _checked_raw is None:
            cached = self.review.recalled(_owner, canonical_key, provider, ref)
            if cached:
                _checked_raw, _checked_lang = cached
        if provider == "avsubtitles" and "movie" in ref_obj and _checked_raw is None:
            result, _checked_raw = self._measure_candidate(
                {"ref": ref, "provider": provider, "name": name, "lang": lang}, self._item_meta(canonical_key))
            _checked_lang = result["lang_tag"]
        raw = _checked_raw if _checked_raw is not None else prov.download(ref_obj)
        text, _enc = decode_subtitle_bytes(raw)
        raw_ext = Path((name or "").strip()).suffix.lower()
        ext = raw_ext if raw_ext in SUB_EXTS else ".srt"
        # lang is the preference persisted with the batch. A known language on
        # the exact candidate we scored takes precedence over that fallback.
        known = _checked_raw is not None and _checked_lang in ("chs", "cht", "chs&eng", "eng", "jpn")
        clean_name = self._clean_save_filename(
            canonical_key, "" if known else name, _checked_lang if known else lang, text, ext,
        )
        tag = _checked_lang if known else lang_tag_of(lang, clean_name)
        if tag == "und" and _cn_ratio(text) >= 0.40:
            tag = "chs"
        stored = self._store_cached_subtitle(
            raw,
            canonical_key=canonical_key,
            filename=clean_name,
            source="online",
            provider=provider,
            lang=tag,
            analysis_only=None if (_auto_match or _batch_commit is not None) else False,
            on_cached=_batch_commit, check_active=_check_active, auto_match=_auto_match,
        )
        # Background matching writes only managed tracks, even when the host media mount is writable.
        if _batch_commit or _managed_only or _auto_match:
            return {"ok": True, "kind": "cache", **stored}
        written = self._try_write_local_sidecar(
            canonical_key,
            text=text,
            lang_tag=tag,
            ext=ext,
            provider=provider,
            sid=str(stored["subtitle_id"]),
        )
        return {
            "ok": True,
            "kind": "library" if written else "cache",
            "files": written or [clean_name],
            "reason": (
                f"已同步落盘为同目录字幕 {', '.join(written)} 并加入字幕库"
                if written
                else "已保存为标准命名托管字幕（原目录只读或为网盘目录，保持不动）"
            ),
            **stored,
            "name": written[0] if written else clean_name,
        }

    def import_subtitle_base64(self, *, content_b64: str, filename: str = "subtitle.srt", canonical_key: str = "") -> dict[str, Any]:
        s = (content_b64 or "").strip()
        if len(s) > 7 * 1024 * 1024:
            raise ValueError("字幕文件过大（上限 5 MiB）")
        raw = base64.b64decode(s, validate=True)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("字幕文件过大（上限 5 MiB）")
        return self._store_cached_subtitle(
            raw, canonical_key=canonical_key, filename=filename, source="import", analysis_only=False
        )

    def import_subtitle_url(self, *, url: str, canonical_key: str = "") -> dict[str, Any]:
        from server.media.image_proxy import is_safe_public_url

        u = (url or "").strip()
        ok, reason = is_safe_public_url(u)
        if not ok:
            raise ValueError(f"已拦截不安全的字幕链接（{reason}）")
        max_bytes = 5 * 1024 * 1024  # 5 MiB cap (P1-4)
        cur_url = u
        for _hop in range(4):
            client_kwargs: dict[str, Any] = {
                "timeout": 12.0,
                "follow_redirects": False,
                "headers": {"User-Agent": "AVera/1.0"},
            }
            if self.proxy_router is not None:
                _ch, px = self.proxy_router.resolve(cur_url, channel="scraper_proxy")
                client_kwargs["trust_env"] = False
                if px:
                    client_kwargs["proxy"] = px
            with httpx.Client(**client_kwargs) as client:
                with client.stream("GET", cur_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            raise ValueError("远程字幕重定向目标为空")
                        nxt = urllib.parse.urljoin(cur_url, loc)
                        ok_hop, reason_hop = is_safe_public_url(nxt)
                        if not ok_hop:
                            raise ValueError(f"已拦截不安全的字幕跳转地址（{reason_hop}）")
                        cur_url = nxt
                        continue
                    resp.raise_for_status()
                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise ValueError("远程字幕文件超过 5 MiB 上限")
                    fname = Path(cur_url.split("?")[0]).name or "subtitle.srt"
                    return self._store_cached_subtitle(
                        bytes(buf), canonical_key=canonical_key, filename=fname, source="url", analysis_only=False
                    )
        raise ValueError("远程字幕重定向次数过多")

    def list_item_subtitles(
        self, canonical_key: str, *, user_id: int = 1, include_cloud: bool = True,
        source_ids: set[int] | None = None, cached_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        disc = self.discover_subtitles(canonical_key, include_cloud=include_cloud, source_ids=source_ids, local_only=True)
        local_list = []
        for d in disc:
            if d["source"] == "local":
                p = Path(d["path"])
                try:
                    sz = p.stat().st_size if p.is_file() else 0
                except OSError:
                    continue
                local_list.append({"name": d["filename"], "size": sz, "lang": lang_tag_of("", d["filename"]),
                                   "source_id": d["source_id"]})

        cached_list = []
        with self.db.user_db() as uconn:
            sids = [
                (str(r["subtitle_id"]), str(r["created_at"]))
                for r in uconn.execute(
                    "SELECT subtitle_id, created_at FROM subtitle_item WHERE canonical_key = ? ORDER BY created_at DESC",
                    (canonical_key,),
                )
            ]
            ch_row = uconn.execute(
                "SELECT subtitle_id, updated_at FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        for sid, cat in sids:
            if cached_ids is not None and sid not in cached_ids:
                continue
            p = self._find_cached_file(sid)
            if p and p.is_file():
                with self.db.user_db() as uconn:
                    orow = uconn.execute(
                        "SELECT analysis_only, provider FROM subtitle_owned WHERE canonical_key = ? AND filename = ?",
                        (canonical_key, p.name),
                    ).fetchone()
                disp_name = self._resolve_display_name(canonical_key, sid, p.name)
                cached_list.append({
                    "id": sid,
                    "name": disp_name,
                    "label": disp_name,
                    "stored_name": p.name,
                    "ext": p.suffix.lstrip("."),
                    "source": (str(orow["provider"]) if orow and orow["provider"] else "已保存字幕"),
                    "lang": lang_tag_of("", disp_name),
                    "analysis_only": bool(orow["analysis_only"]) if orow else False,
                    "size": p.stat().st_size,
                    "created_at": cat,
                })
        choice = {"subtitle_id": str(ch_row["subtitle_id"]), "updated_at": str(ch_row["updated_at"])} if ch_row else None
        if choice and cached_ids is not None and choice["subtitle_id"] and choice["subtitle_id"] not in cached_ids:
            choice = None
        return {
            "local": local_list,
            "cached": cached_list,
            "choice": choice,
            "providers": self.providers.describe(),
            "hint": "支持本地外挂字幕、已缓存字幕以及内置迅雷/Javzimu 在线检索。",
        }

    def _find_cached_file(self, sid: str) -> Path | None:
        if not re.match(r"^[0-9a-f]{24}$", sid or ""):
            return None
        for ext in SUB_EXTS:
            p = self.subtitles_dir / f"{sid}{ext}"
            if not p.is_symlink() and p.is_file():
                return p
        return None

    def load_local_subtitle_to_cache(self, canonical_key: str, filename: str, *,
                                     source_ids: set[int] | None = None, on_cached=None,
                                     include_cloud: bool = True, check_active=None) -> dict[str, Any]:
        matches = [d for d in self.discover_subtitles(
            canonical_key, include_cloud=include_cloud, source_ids=source_ids, local_only=True
        ) if d["filename"] == filename]
        if not matches:
            raise FileNotFoundError("该版本下找不到这份字幕，请刷新后重选。")
        if len(matches) != 1:
            raise ValueError("不同版本有同名字幕，请选定播放版本后重试。")
        match = matches[0]
        path = Path(match["path"])
        if path.is_symlink() or not 0 < path.stat().st_size <= max(MAX_SUB_BYTES, 5 * 1024 * 1024):
            raise ValueError("本地字幕不可读，请核对文件大小与位置。")
        with path.open("rb") as file:
            raw = file.read(max(MAX_SUB_BYTES, 5 * 1024 * 1024) + 1)
        return self._store_cached_subtitle(
            raw, canonical_key=canonical_key, filename=filename, source="local", analysis_only=False,
            check_active=check_active,
            on_cached=(lambda db, sid: on_cached(db, sid, match)) if on_cached else None,
        )

    def get_subtitle_content(self, sid: str, *, fmt: str = "") -> tuple[str, str]:
        p = self._find_cached_file(sid)
        if not p:
            raise FileNotFoundError(f"字幕 {sid} 不存在")
        text, _enc = decode_subtitle_bytes(p.read_bytes())
        if fmt.lower() == "vtt":
            cues = parse_subtitle_cues(text)
            return cues_to_vtt(cues), "text/vtt; charset=utf-8"
        if p.suffix.lower() in (".ass", ".ssa"):
            return text, "text/x-ssa; charset=utf-8"
        if p.suffix.lower() == ".vtt":
            return text, "text/vtt; charset=utf-8"
        return text, "text/plain; charset=utf-8"

    def get_choice(self, canonical_key: str, *, user_id: int = 1) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            r = uconn.execute(
                "SELECT subtitle_id, updated_at FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?",
                (user_id, canonical_key),
            ).fetchone()
        if not r:
            return {}
        return {"canonical_key": canonical_key, "subtitle_id": str(r["subtitle_id"]), "updated_at": str(r["updated_at"]), "detail": None}

    def set_choice(self, canonical_key: str, subtitle_id: str, *, user_id: int = 1, disabled: bool = False) -> dict[str, Any]:
        sid = (subtitle_id or "").strip()
        with self.db.user_db() as uconn:
            if not sid and not disabled:
                uconn.execute("DELETE FROM subtitle_choice WHERE user_id = ? AND canonical_key = ?", (user_id, canonical_key))
            else:
                uconn.execute(
                    "INSERT INTO subtitle_choice(user_id, canonical_key, subtitle_id, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key) DO UPDATE SET subtitle_id=excluded.subtitle_id, updated_at=excluded.updated_at",
                    (user_id, canonical_key, sid, utc_now_iso()),
                )
        return {"ok": True}

    def list_owned(self, canonical_key: str = "", *, q: str = "", limit: int = 200,
                   allow_track=None) -> dict[str, Any]:
        lim = max(1, min(500, int(limit or 200)))
        ck_clean = str(canonical_key or "").strip()
        q_low = str(q or "").strip().lower()
        with self.db.user_db() as uconn:
            if ck_clean:
                rows = uconn.execute(
                    "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned WHERE canonical_key = ? ORDER BY created_at DESC LIMIT ?",
                    (ck_clean, lim),
                ).fetchall()
                total_owned = len(rows)
            else:
                total_owned = int(uconn.execute("SELECT COUNT(*) FROM subtitle_owned").fetchone()[0])
                if q_low:
                    like = f"%{q_low}%"
                    rows = uconn.execute(
                        "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned "
                        "WHERE LOWER(canonical_key) LIKE ? OR LOWER(filename) LIKE ? ORDER BY created_at DESC LIMIT ?",
                        (like, like, lim),
                    ).fetchall()
                else:
                    rows = uconn.execute(
                        "SELECT canonical_key, filename, source, provider, created_at FROM subtitle_owned ORDER BY created_at DESC LIMIT ?",
                        (lim,),
                    ).fetchall()
        items = []
        seen_disp: dict[tuple[str, str], int] = {}
        for r in rows:
            fn = str(r["filename"])
            if allow_track and not allow_track(r["canonical_key"], Path(fn).stem):
                continue
            p = self.subtitles_dir / fn
            exists = p.parent == self.subtitles_dir and not p.is_symlink() and p.is_file()
            cues_n = 0
            sample = ""
            enc = ""
            if exists and ck_clean:
                txt, enc = decode_subtitle_bytes(p.read_bytes())
                cues = parse_subtitle_cues(txt)
                cues_n = len(cues)
                sample = " / ".join(c.text for c in cues[:2])[:120]
            sid = Path(fn).stem if re.match(r"^[0-9a-f]{24}$", Path(fn).stem) else ""
            disp_name = self._resolve_display_name(str(r["canonical_key"]), sid, fn) if sid else fn
            entry = {
                "canonical_key": str(r["canonical_key"]),
                "filename": fn,
                "display_name": disp_name,
                "source": str(r["source"]),
                "provider": str(r["provider"]),
                "created_at": str(r["created_at"]),
                "exists": exists,
                "lang": lang_tag_of("", disp_name),
                "cues": cues_n,
                "sample": sample,
                "encoding": enc,
                "subtitle_id": sid,
                "subtitle_ids": [sid] if sid else [],
            }
            dkey = (entry["canonical_key"], disp_name.lower())
            if dkey in seen_disp:
                prev_idx = seen_disp[dkey]
                prev = items[prev_idx]
                if (entry["exists"], entry["cues"]) > (prev["exists"], prev["cues"]):
                    items[prev_idx] = entry
                continue
            seen_disp[dkey] = len(items)
            items.append(entry)
        return {
            "canonical_key": ck_clean,
            "total": len(items) if ck_clean or allow_track else total_owned,
            "items": items,
            "dirs": 1,
            "hint": "所有在线保存的字幕均托管于独立目录，绝不改动原盘。",
        }

    def delete_owned(self, canonical_key: str, filename: str, *, sid: str = "") -> dict[str, Any]:
        fn = Path(filename or "").name
        with self.db.user_db() as uconn:
            if not fn and sid:
                rows = uconn.execute("SELECT filename FROM subtitle_owned WHERE canonical_key = ?", (canonical_key,)).fetchall()
                matches = [str(row[0]) for row in rows if str(row[0]) == sid or Path(str(row[0])).stem == sid]
                if len(matches) != 1:
                    raise PermissionError("字幕不存在或标识不唯一，已拒绝删除")
                fn = matches[0]
            row = uconn.execute(
                "SELECT 1 FROM subtitle_owned WHERE canonical_key = ? AND filename = ?",
                (canonical_key, fn),
            ).fetchone()
            if not row:
                raise PermissionError(f"字幕文件 {fn} 不属于已托管清单，已拒绝删除")
            uconn.execute("DELETE FROM subtitle_owned WHERE canonical_key = ? AND filename = ?", (canonical_key, fn))
            uconn.execute(
                "INSERT INTO subtitle_version(canonical_key, filename, source, provider, sid, action, created_at) "
                "VALUES(?, ?, 'owned', '', '', 'delete', ?)",
                (canonical_key, fn, utc_now_iso()),
            )
        p = self.subtitles_dir / fn
        if p.is_file():
            p.unlink(missing_ok=True)
        return {"ok": True, "removed": 1, "name": fn}

    def list_versions(self, canonical_key: str = "") -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if canonical_key:
                rows = uconn.execute(
                    "SELECT * FROM subtitle_version WHERE canonical_key = ? ORDER BY id DESC LIMIT 100",
                    (canonical_key,),
                ).fetchall()
            else:
                rows = uconn.execute("SELECT * FROM subtitle_version ORDER BY id DESC LIMIT 200").fetchall()
        return {"items": [dict(r) for r in rows]}

    def _subtitle_cooldown_map(self, uconn, *, include_expired=False) -> dict[str, dict[str, Any]]:
        """Only the health scan needs expired attempts for retry ordering."""
        now = utc_now_iso()
        out: dict[str, dict[str, Any]] = {}
        for r in uconn.execute(
            "SELECT canonical_key, state, note, updated_at FROM subtitle_queue WHERE state = 'skipped'"
        ).fetchall():
            raw = str(r["note"] or "").strip()
            if not raw.startswith("{"):
                continue
            try:
                note = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(note, dict):
                continue
            until = str(note.get("cooldown_until") or "")
            if not until or (not include_expired and until <= now):
                continue
            best = note.get("best_candidate") if isinstance(note.get("best_candidate"), dict) else {}
            out[str(r["canonical_key"])] = {
                "cooldown_until": until,
                "reason_code": str(note.get("reason_code") or ""),
                "best_score": note.get("best_score") if note.get("best_score") is not None else best.get("score"),
                "best_name": note.get("best_name") or best.get("name") or "",
                "best_provider": note.get("best_provider") or best.get("provider") or "",
                "error": str(note.get("error") or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
        return out

    def _record_miss_cooldown(
        self,
        uconn,
        canonical_key: str,
        *,
        reason_code: str,
        error: str,
        best_candidate: dict[str, Any] | None = None,
        days: int | None = None,
        cooldown_hours: int | None = None,
    ) -> str:
        """Remember a dead subtitle lookup so automatic queues skip it for a while."""
        if cooldown_hours is None:
            short = reason_code in ("source_blocked", "error")
            cooldown_hours = _SHORT_MISS_HOURS if short else _LONG_MISS_HOURS
            if days is not None:
                cooldown_hours = int(days) * 24
        if cooldown_hours <= 0:
            return ""
        until = (datetime.now(timezone.utc) + timedelta(hours=cooldown_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        note = json.dumps({
            "reason_code": reason_code,
            "cooldown_hours": cooldown_hours,
            "cooldown_until": until,
            "error": error,
            "best_candidate": best_candidate,
        }, ensure_ascii=False)
        now = utc_now_iso()
        uconn.execute(
            "INSERT INTO subtitle_queue(canonical_key, state, lang, note, created_at, updated_at) "
            "VALUES(?, 'skipped', 'chs', ?, ?, ?) "
            "ON CONFLICT(canonical_key) DO UPDATE SET state='skipped', note=excluded.note, updated_at=excluded.updated_at",
            (canonical_key, note, now, now),
        )
        return until

    @staticmethod
    def _clear_short_cooldowns(conn, keys: list[str] | None = None) -> None:
        # Captcha verification releases only blocked searches. Explicit retries also release errors.
        reasons = ("source_blocked",) if keys is None else ("source_blocked", "error")
        sql = ("DELETE FROM subtitle_queue WHERE state='skipped' AND CASE WHEN json_valid(note) THEN "
               f"json_extract(note,'$.reason_code') IN ({','.join('?' for _ in reasons)}) "
               "AND json_extract(note,'$.cooldown_until') > ? "
               "AND coalesce(json_extract(note,'$.cooldown_hours'), ?) <= ? END")
        if keys is not None:
            sql += f" AND canonical_key IN ({','.join('?' for _ in keys)})"
        conn.execute(sql, (*reasons, utc_now_iso(), _SHORT_MISS_HOURS, _SHORT_MISS_HOURS, *(keys or [])))

    def submit_javzimu_captcha(self, captcha_id: str, answer: str) -> dict[str, Any]:
        result = self.javzimu_provider().verify_captcha(captcha_id, answer)
        if result.get("ok"):
            self._provider_issues.pop("javzimu", None)
            with self.db.user_db() as conn:
                self._clear_short_cooldowns(conn)
        return result

    def _clear_subtitle_cooldown_key(self, canonical_key: str) -> None:
        with self.db.user_db() as uconn:
            uconn.execute(
                "DELETE FROM subtitle_queue WHERE canonical_key = ? AND state = 'skipped' "
                "AND note LIKE '%cooldown_until%'",
                (canonical_key,),
            )

    def clear_subtitle_cooldown(self, canonical_keys: list[str] | None = None) -> int:
        with self.db.user_db() as uconn:
            if canonical_keys:
                keys = [str(k).strip() for k in canonical_keys if str(k).strip()]
                if not keys:
                    return 0
                ph = ",".join("?" for _ in keys)
                cur = uconn.execute(
                    f"DELETE FROM subtitle_queue WHERE state = 'skipped' AND canonical_key IN ({ph})",
                    tuple(keys),
                )
            else:
                cur = uconn.execute(
                    "DELETE FROM subtitle_queue WHERE state = 'skipped' AND note LIKE '%cooldown_until%'"
                )
            return max(0, int(cur.rowcount or 0))

    def health_scan(self, *, limit: int = 500, offset: int = 0, q: str = "", status: str = "",
                    content_type: str = "", scope: str = "all", include_cooldown: bool = True) -> dict[str, Any]:
        lim = max(1, min(2000, int(limit or 500)))
        off = max(0, int(offset or 0))
        q_low = str(q or "").strip().lower()
        st_filter = str(status or "").strip().lower()
        scope_norm = str(scope or "all").strip().lower() or "all"
        from server.domains.queue_scope import auto_queue_eligible_keys

        eligible_keys = auto_queue_eligible_keys(self.db)
        with self.db.catalog_db() as cconn:
            all_rows = cconn.execute(
                "SELECT id, canonical_key, number, title, content_type FROM catalog_items ORDER BY id DESC"
            ).fetchall()
            sub_by_item: dict[int, bool] = {}
            for s in cconn.execute("SELECT item_id, has_external_sub, version_tags_json FROM catalog_sources"):
                iid = int(s["item_id"])
                if s["has_external_sub"] or "中字" in json.loads(s["version_tags_json"] or "[]"):
                    sub_by_item[iid] = True
        with self.db.user_db() as uconn:
            owned_cks = {str(r[0]) for r in uconn.execute("SELECT DISTINCT canonical_key FROM subtitle_owned")}
            item_sub_cks = {str(r[0]) for r in uconn.execute("SELECT DISTINCT canonical_key FROM subtitle_item")}
            analyzed_ch_cks = {str(r[0]) for r in uconn.execute("SELECT DISTINCT canonical_key FROM media_chapters WHERE status='ok'")}
            q_states = {str(r["canonical_key"]): str(r["state"]) for r in uconn.execute("SELECT canonical_key, state FROM subtitle_queue")}
            cooldown_map = self._subtitle_cooldown_map(uconn, include_expired=True)

        ct_filter = content_type.strip().lower()
        by_ct = {k: {"total": 0, "with_sub": 0, "missing": 0} for k in ("jav", "anime", "western", "native_cn")}
        counts = {"ok": 0, "none": 0, "foreign": 0, "native_cn": 0}
        matched: list[dict[str, Any]] = []
        excluded_no_source = 0
        cooldown_count = 0
        actionable_missing = 0
        now = utc_now_iso()
        for r in all_rows:
            ck = str(r["canonical_key"])
            iid = int(r["id"])
            ct = catalog_content_type(r["content_type"])
            group = "native_cn" if ct in NATIVE_CN_TYPES else ("jav" if ct in ("jav", "fc2", "") else ct)
            has_cn = ck in owned_cks or ck in item_sub_cks or sub_by_item.get(iid, False) or ck in analyzed_ch_cks
            st = "ok" if has_cn else ("native_cn" if ct in NATIVE_CN_TYPES else "none")
            if scope_norm == "owned" and ck not in eligible_keys:
                if not has_cn and ct not in NATIVE_CN_TYPES:
                    excluded_no_source += 1
                continue
            counts[st] += 1
            if group in by_ct:
                by_ct[group]["total"] += 1
                by_ct[group]["with_sub"] += int(has_cn)
                by_ct[group]["missing"] += int(st == "none")
            cd = cooldown_map.get(ck) if st == "none" else None
            if cd and cd["cooldown_until"] <= now:
                cd = None
            if st == "none" and ck in eligible_keys:
                if cd:
                    cooldown_count += 1
                else:
                    actionable_missing += 1
            if ct_filter not in ("", "all", group) or (st_filter and st != st_filter):
                continue
            if st_filter == "none" and not include_cooldown and cd:
                continue
            num_s = str(r["number"] or ck)
            title_s = str(r["title"] or "")
            if q_low and q_low not in num_s.lower() and q_low not in title_s.lower() and q_low not in ck.lower():
                continue
            matched.append({
                "metadata_id": iid,
                "canonical_key": ck,
                "number": num_s,
                "title": title_s,
                "status": st,
                "langs": ["chs"] if has_cn else [],
                "content_type": ct,
                "detail": {"ok": "已有中文字幕", "native_cn": "原生中文/无须外挂字幕", "none": "缺少外挂/缓存中文字幕"}[st],
                "checked_at": now,
                "queue_state": q_states.get(ck, ""),
                "cooldown_until": str(cd.get("cooldown_until") or "") if cd else "",
                "last_miss_reason": str(cd.get("reason_code") or "") if cd else "",
                "last_miss_error": str(cd.get("error") or "") if cd else "",
            })
        if st_filter == "none":
            # Stable sort retains descending catalog id for untouched titles and tied timestamps.
            def retry_order(item):
                miss = cooldown_map.get(item["canonical_key"])
                if not miss:
                    return (0, "")
                return (2 if item["cooldown_until"] else 1, miss["updated_at"])

            matched.sort(key=retry_order)
        total = sum(counts.values())
        page_items = matched[off : off + lim]
        return {
            "scope": scope_norm,
            "total": total,
            "with_sub": counts["ok"],
            "missing": counts["none"],
            "native_cn": counts["native_cn"],
            "excluded_no_source": excluded_no_source,
            "cooldown_count": cooldown_count,
            "actionable_missing": actionable_missing,
            "by_content_type": by_ct,
            "matched_total": len(matched),
            "items": page_items,
            "meta": {
                "scanned": total,
                "counts": counts,
                "checked_at": now,
                "stale": False,
                "total": total,
                "returned": len(page_items),
                "scanning": False,
                "scan_done": total,
                "scan_total": total,
                "scan_error": "",
                "scan_mode": "incremental",
                "scan_reused": total,
                "scan_rescanned": 0,
            },
            "started": False,
            "states": ["ok", "none", "foreign", "native_cn"],
            "hint": "可勾选缺字幕影片加入队列，由在线字幕源批量搜索补全。",
        }

    # --- Subtitle Queue & Batch Auto Tasks ---

    def queue_list(self, *, state: str = "") -> dict[str, Any]:
        with self.db.user_db() as uconn:
            if state:
                rows = uconn.execute("SELECT * FROM subtitle_queue WHERE state = ? ORDER BY updated_at DESC", (state,)).fetchall()
            else:
                rows = uconn.execute("SELECT * FROM subtitle_queue ORDER BY updated_at DESC").fetchall()
            all_counts = {
                str(r["state"]): int(r["n"])
                for r in uconn.execute("SELECT state, COUNT(*) AS n FROM subtitle_queue GROUP BY state")
            }
        items = []
        for r in rows:
            d = dict(r)
            d["candidates"] = json.loads(d.pop("candidates_json", "[]") or "[]")
            d["chosen"] = json.loads(d.pop("chosen_json", "{}") or "{}")
            items.append(d)
        return {"items": items, "counts": all_counts}

    def queue_add(self, canonical_keys: list[str], *, lang: str = "chs") -> dict[str, Any]:
        now = utc_now_iso()
        added: list[str] = []
        with self.db.user_db() as uconn:
            for ck in canonical_keys[:500]:
                cks = str(ck).strip()
                if not cks:
                    continue
                uconn.execute(
                    "INSERT INTO subtitle_queue(canonical_key, state, lang, created_at, updated_at) VALUES(?, 'queued', ?, ?, ?) "
                    "ON CONFLICT(canonical_key) DO UPDATE SET state='queued', lang=excluded.lang, updated_at=excluded.updated_at",
                    (cks, lang or "chs", now, now),
                )
                added.append(cks)
        return {"ok": True, "added": added, "skipped": [], "added_count": len(added)}

    def queue_set(self, canonical_key: str, action: str) -> dict[str, Any]:
        act = (action or "").strip().lower()
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            if act == "remove":
                uconn.execute("DELETE FROM subtitle_queue WHERE canonical_key = ?", (canonical_key,))
            elif act in ("skip", "requeue", "fail"):
                st_map = {"skip": "skipped", "requeue": "queued", "fail": "failed"}
                uconn.execute(
                    "UPDATE subtitle_queue SET state = ?, updated_at = ? WHERE canonical_key = ?",
                    (st_map[act], now, canonical_key),
                )
            else:
                raise ValueError(f"不支持的队列操作：{action}")
        return {"ok": True, "canonical_key": canonical_key, "action": act}

    def queue_clear_dead(self, states: list[str] | None = None) -> dict[str, Any]:
        sts = [s for s in (states or ["failed", "skipped"]) if s in ("failed", "skipped")]
        if not sts:
            return {"ok": True, "removed": 0}
        ph = ",".join("?" * len(sts))
        with self.db.user_db() as uconn:
            cur = uconn.execute(f"DELETE FROM subtitle_queue WHERE state IN ({ph})", tuple(sts))
        return {"ok": True, "removed": cur.rowcount}

    def queue_match(self, canonical_key: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        meta = self._item_meta(canonical_key)
        scored = []
        for it in items:
            conf, reasons = match_confidence(str(meta.get("number") or canonical_key), str(meta.get("title") or ""), it)
            scored.append({**it, "confidence": conf, "reasons": reasons})
        scored.sort(key=lambda x: -int(x["confidence"]))
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO subtitle_queue(canonical_key, state, candidates_json, created_at, updated_at) "
                "VALUES(?, 'matched', ?, ?, ?) ON CONFLICT(canonical_key) DO UPDATE SET "
                "state='matched', candidates_json=excluded.candidates_json, updated_at=excluded.updated_at",
                (canonical_key, json.dumps(scored, ensure_ascii=False), now, now),
            )
        return {"ok": True, "canonical_key": canonical_key, "number": meta.get("number") or canonical_key, "candidates": scored}

    def queue_confirm(self, canonical_key: str, *, chosen: dict[str, Any] | None = None, version: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO subtitle_queue(canonical_key, state, chosen_json, version, created_at, updated_at) "
                "VALUES(?, 'confirmed', ?, ?, ?, ?) ON CONFLICT(canonical_key) DO UPDATE SET "
                "state='confirmed', chosen_json=excluded.chosen_json, version=excluded.version, updated_at=excluded.updated_at",
                (canonical_key, json.dumps(chosen or {}, ensure_ascii=False), version, now, now),
            )
        return {"ok": True, "canonical_key": canonical_key, "state": "confirmed"}

    def auto_create_task(self, canonical_keys: list[str], *, min_score: int = 60, lang: str = "chs") -> dict[str, Any]:
        """The ordered inputs and the visible task are committed together before starting work."""
        cks = [str(x).strip() for x in canonical_keys if str(x).strip()][:200]
        if not cks:
            raise ValueError("请先选择需要补字幕的影片。")
        now = utc_now_iso()
        with self.db.user_db() as conn:
            cur = conn.execute(
                "INSERT INTO subtitle_auto_tasks(state, scope, total, note, created_at, updated_at) "
                "VALUES('queued', ?, ?, '等待后台检索…', ?, ?)",
                (f"{len(cks)}部", len(cks), now, now),
            )
            tid = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO subtitle_auto_plans(task_id, keys_json, min_score, lang) VALUES(?,?,?,?)",
                (tid, json.dumps(cks, ensure_ascii=False), int(min_score), lang),
            )
            self._clear_short_cooldowns(conn, cks)
        self._start_batches()
        task = self.auto_get_task(tid)
        return {
            "ok": True,
            "task_id": tid,
            "state": task["state"],
            "total": len(cks),
            "done": task["done"],
            "ok_count": task["ok_count"],
            "hint": f"已启动后台批量检索任务 #{tid}（共 {len(cks)} 部），可随时查询进度或取消。",
        }

    def resume_auto_tasks(self) -> None:
        """An old progress-only record is not a work list. Never reconstruct it by scanning the library."""
        with self._batch_lock:
            if self._batch_threads:
                return
            self._batch_stop.clear()
            now = utc_now_iso()
            with self.db.user_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "DELETE FROM subtitle_auto_plans WHERE task_id NOT IN "
                    "(SELECT id FROM subtitle_auto_tasks WHERE state IN ('running','queued'))"
                )
                conn.execute(
                    "UPDATE subtitle_auto_tasks SET state=CASE WHEN total>0 AND done=total THEN 'done' ELSE 'failed' END,"
                    "note=CASE WHEN total>0 AND done=total THEN '命中 '||ok_count||'/'||total "
                    "ELSE '旧版未保留剩余名单，已查结果仍在。请重新选择未完成的影片补字幕。' END,"
                    "updated_at=?,finished_at=? WHERE state IN ('running','queued') AND id NOT IN "
                    "(SELECT task_id FROM subtitle_auto_plans)", (now, now),
                )
                conn.execute("UPDATE subtitle_auto_plans SET generation=generation+1")
                conn.execute(
                    "UPDATE subtitle_auto_tasks SET state='queued',note='服务已重启，排队继续检索…',updated_at=? "
                    "WHERE state IN ('queued','running')", (now,),
                )
        self._start_batches()

    def stop_auto_tasks(self) -> None:
        # The next server can pick up an in-flight request. Never block shutdown on an offline source.
        with self._batch_lock:
            self._batch_stop.set()
            threads = list(self._batch_threads.values())
        deadline = time.monotonic() + 2
        for worker in threads:
            worker.join(timeout=max(0.0, deadline - time.monotonic()))

    def _start_batches(self) -> None:
        with self._batch_lock:
            slots = 2 - len(self._batch_threads)
            if self._batch_stop.is_set() or slots <= 0:
                return
            with self.db.user_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                plans = conn.execute(
                    "SELECT p.*, t.total, t.done FROM subtitle_auto_plans p "
                    "JOIN subtitle_auto_tasks t ON t.id=p.task_id "
                    "WHERE t.state='queued' ORDER BY t.id LIMIT ?", (slots,),
                ).fetchall()
                for plan in plans:
                    note = (f"服务已重启，从第 {plan['done'] + 1} 部继续检索…" if plan["generation"]
                            else "后台检索中…")
                    conn.execute("UPDATE subtitle_auto_tasks SET state='running',note=?,updated_at=? WHERE id=?",
                                 (note, utc_now_iso(), plan["task_id"]))
            for plan in plans:
                tid = plan["task_id"]
                thread = threading.Thread(target=self._batch_worker, args=(plan,),
                                          name=f"avera-sub-auto-{tid}", daemon=True)
                self._batch_threads[tid] = thread
                thread.start()

    def _batch_worker(self, plan: sqlite3.Row) -> None:
        tid = plan["task_id"]
        try:
            self._run_batch(plan)
        except _BatchStopped:
            pass
        except Exception:
            if not self._batch_stop.is_set():
                now = utc_now_iso()
                with self.db.user_db() as conn:
                    cur = conn.execute(
                        "UPDATE subtitle_auto_tasks SET state='failed',note=?,updated_at=?,finished_at=? "
                        "WHERE id=? AND state='running' AND EXISTS (SELECT 1 FROM subtitle_auto_plans "
                        "WHERE task_id=? AND generation=?)",
                        ("检索进度无法核对，已保留完成记录。请重新选择未完成的影片。", now, now,
                         tid, tid, plan["generation"]),
                    )
                    if cur.rowcount:
                        conn.execute("DELETE FROM subtitle_auto_plans WHERE task_id=?", (tid,))
        finally:
            with self._batch_lock:
                self._batch_threads.pop(tid, None)
            self._start_batches()

    def _run_batch(self, plan: sqlite3.Row) -> None:
        tid, generation = plan["task_id"], plan["generation"]
        keys, min_score, lang = json.loads(plan["keys_json"]), plan["min_score"], plan["lang"]
        if (not isinstance(keys, list) or not 0 < len(keys) == plan["total"] <= 200
                or not all(isinstance(ck, str) and ck for ck in keys)):
            raise ValueError("invalid batch")

        def active(*, progress: bool = False):
            if self._batch_stop.is_set():
                raise _BatchStopped
            with self.db.user_db() as conn:
                task = conn.execute(
                    ("SELECT t.* " if progress else "SELECT 1 ") +
                    "FROM subtitle_auto_tasks t JOIN subtitle_auto_plans p ON t.id=p.task_id "
                    "WHERE t.id=? AND t.state='running' AND p.generation=?", (tid, generation),
                ).fetchone()
            if not task:
                raise _BatchStopped
            return task

        task = active(progress=True)
        results = json.loads(task["results_json"])
        if (not isinstance(results, list) or not 0 <= task["done"] == len(results) < len(keys)
                or [r["canonical_key"] for r in results] != keys[:len(results)]
                or sum(bool(r["ok"]) for r in results) != task["ok_count"]):
            raise ValueError("invalid progress")

        def record(conn: sqlite3.Connection, item: dict[str, Any]) -> None:
            if self._batch_stop.is_set():
                raise _BatchStopped
            done = len(results) + 1
            ok = task["ok_count"] + int(item["ok"])
            last, now = done == len(keys), utc_now_iso()
            note = f"命中 {ok}/{done}" if last else f"进度 {done}/{len(keys)} · 命中 {ok}"
            cur = conn.execute(
                "UPDATE subtitle_auto_tasks SET state=?,done=?,ok_count=?,results_json=?,note=?,updated_at=?,finished_at=? "
                "WHERE id=? AND state='running' AND done=? AND EXISTS (SELECT 1 FROM subtitle_auto_plans "
                "WHERE task_id=? AND generation=?)",
                ("done" if last else "running", done, ok, json.dumps([*results, item], ensure_ascii=False),
                 note, now, now if last else "", tid, done - 1, tid, generation),
            )
            if not cur.rowcount:
                raise _BatchStopped
            if last:
                conn.execute("DELETE FROM subtitle_auto_plans WHERE task_id=?", (tid,))

        tripped_providers: dict[str, str] = {}
        consecutive: dict[str, int] = {}
        for ck in keys[len(results):]:
            task = active(progress=True)
            results = json.loads(task["results_json"])
            diag: dict[str, Any] = {"best_below": None, "blocked": []}
            item_number = ck
            item_title = ""
            provider_errors: list[dict[str, Any]] = []
            try:
                # Include Chinese tracks from the multilingual site before choosing a winner.
                # A Japanese track is not downloaded unless no eligible Chinese track was found.
                meta = self._item_meta(ck)
                item_number = str(meta.get("number") or ck)
                item_title = str(meta.get("title") or "")
                foreign_title = catalog_content_type(meta.get("content_type")) in ("anime", "western")
                if foreign_title:
                    groups = [["xunlei", "subtitlecat"]]
                else:
                    groups = [[p.provider_id for p in self.providers.all() if p.enabled_by_default
                               and p.provider_id not in ("avsubtitles", "subtitlecat")]]
                    multilingual = self.providers.get("avsubtitles")
                    if multilingual and multilingual.enabled_by_default:
                        groups.append(["avsubtitles"])
                items = []
                attempted = []
                for group in groups:
                    enabled = []
                    for pid in group:
                        if pid in tripped_providers:
                            provider_errors.append({"provider": pid, "state": tripped_providers[pid]})
                        else:
                            enabled.append(pid)
                    # An empty filter would re-enable all default sources.
                    if not enabled:
                        continue
                    active()
                    sr = self.search_online(canonical_key=ck, provider_ids=enabled, stop_event=self._batch_stop)
                    attempted.extend(enabled)
                    items.extend(sr["items"])
                    provider_errors.extend(e for e in (sr.get("errors") or []) if isinstance(e, dict))
                match = self._verified_language(items, meta, min_score, active, lang, diag=diag)
                # Search and candidate download failures count at most once per source per film.
                failures = {e["provider"]: e["state"] for e in [*provider_errors, *diag["blocked"]]
                            if e.get("provider") and e.get("state")}
                for pid in attempted:
                    state = failures.get(pid)
                    if (pid, state) in (("javzimu", "captcha"), ("avsubtitles", "limited")):
                        tripped_providers[pid] = state
                    elif state in ("limited", "busy", "error"):
                        consecutive[pid] = consecutive.get(pid, 0) + 1
                        if consecutive[pid] >= 2:
                            tripped_providers[pid] = state
                    else:
                        consecutive.pop(pid, None)
                if match:
                    best, raw = match
                    active()

                    def save_progress(conn: sqlite3.Connection, sid: str) -> None:
                        conn.execute(
                            "DELETE FROM subtitle_queue WHERE canonical_key = ? AND state = 'skipped' "
                            "AND note LIKE '%cooldown_until%'",
                            (ck,),
                        )
                        record(conn, {
                            "canonical_key": ck, "number": item_number, "title": item_title, "ok": True,
                            "provider": best["provider"], "name": best["name"], "score": best["score"],
                            "score_kind": best["score_kind"], "lang_tag": best.get("lang_tag", ""),
                            "subtitle_id": sid,
                            "blocked_providers": _blocked_provider_labels(provider_errors, diag["blocked"]),
                        })

                    self.save_online_subtitle(
                        canonical_key=ck, provider=best["provider"], ref=best["ref"],
                        lang=lang, _checked_lang=best["lang_tag"],
                        name=best["name"], _batch_commit=save_progress, _checked_raw=raw,
                    )
                    del raw, match
                    continue
                miss = _classify_subtitle_miss(items, diag, provider_errors, min_score)
                reason_code = miss["reason_code"]
                error = miss["error"]
                next_step = miss["next_step"]
                cooldown_hours = miss["cooldown_hours"]
                blocked_providers = miss["blocked_providers"]
                best_candidate = miss["best_candidate"]
            except (_BatchStopped, sqlite3.Error):
                raise
            except Exception:
                reason_code = "error"
                error = "本次检索网络异常，暂未获取到字幕"
                cooldown_hours = _SHORT_MISS_HOURS
                next_step = f"自动检索冷却 {cooldown_hours} 小时，可提前手动重试"
                blocked_providers = _blocked_provider_labels(provider_errors, diag["blocked"])
                best_candidate = None
            with self.db.user_db() as conn:
                self._record_miss_cooldown(
                    conn, ck, reason_code=reason_code, error=error,
                    best_candidate=best_candidate, cooldown_hours=cooldown_hours,
                )
                record(conn, {
                    "canonical_key": ck, "number": item_number, "title": item_title, "ok": False,
                    "reason_code": reason_code, "error": error, "next_step": next_step,
                    "cooldown_days": cooldown_hours // 24, "cooldown_hours": cooldown_hours,
                    "blocked_providers": blocked_providers,
                    "best_candidate": best_candidate,
                })

    def auto_clear_tasks(self) -> dict[str, Any]:
        with self.db.user_db() as conn:
            cur = conn.execute("DELETE FROM subtitle_auto_tasks WHERE state IN ('done','cancelled','failed')")
            return {"ok": True, "removed": cur.rowcount}

    def auto_list_tasks(self, *, limit: int = 50) -> dict[str, Any]:
        lim = max(1, min(200, int(limit or 50)))
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT id, state, scope, total, done, ok_count, note, error, results_json, "
                "created_at, updated_at, finished_at "
                "FROM subtitle_auto_tasks ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            active = int(uconn.execute("SELECT COUNT(*) FROM subtitle_auto_tasks WHERE state IN ('queued','running')").fetchone()[0])
        items = []
        for r in rows:
            d = dict(r)
            try:
                results = json.loads(d.pop("results_json", "[]") or "[]")
            except (ValueError, TypeError):
                results = []
            d["summary"] = _summarize_batch_results(results if isinstance(results, list) else [])
            items.append(d)
        return {"items": items, "active": active}

    def auto_get_task(self, task_id: int) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            row = uconn.execute("SELECT * FROM subtitle_auto_tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"任务 #{task_id} 不存在")
        d = dict(row)
        raw_results = json.loads(d.pop("results_json", "[]") or "[]")
        results = raw_results if isinstance(raw_results, list) else []
        # Legacy rows only stored canonical_key/ok; fill display fields when the catalog knows them.
        missing_cks = {
            str(item.get("canonical_key") or "")
            for item in results
            if isinstance(item, dict) and item.get("canonical_key") and not item.get("number")
        }
        catalogs: dict[str, tuple[str, str]] = {}
        if missing_cks:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" for _ in missing_cks)
                for ck, num, title in cconn.execute(
                    f"SELECT canonical_key, number, title FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(missing_cks),
                ):
                    catalogs[str(ck)] = (str(num or ck), str(title or ""))
        enriched: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                enriched.append(item)
                continue
            row_item = dict(item)
            ck = str(row_item.get("canonical_key") or "")
            known = catalogs.get(ck)
            if known:
                if not row_item.get("number"):
                    row_item["number"] = known[0]
                if "title" not in row_item or row_item.get("title") is None:
                    row_item["title"] = known[1]
            enriched.append(row_item)
        d["results"] = enriched
        d["summary"] = _summarize_batch_results(results)
        return d

    def auto_cancel_task(self, task_id: int) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as conn:
            cur = conn.execute(
                "UPDATE subtitle_auto_tasks SET state='cancelled', updated_at=?,finished_at=?,"
                "note='已取消（完成 '||done||'/'||total||'，命中 '||ok_count||'）' "
                "WHERE id=? AND state IN ('queued','running')",
                (now, now, task_id),
            )
            if cur.rowcount:
                conn.execute("DELETE FROM subtitle_auto_plans WHERE task_id=?", (task_id,))
        return {"ok": cur.rowcount > 0, "task_id": task_id, "state": "cancelled"}

    def javzimu_provider(self) -> JavzimuSubtitleProvider:
        prov = self.providers.get("javzimu")
        assert isinstance(prov, JavzimuSubtitleProvider)
        return prov

    def translate_subtitle_on_demand(
        self,
        *,
        canonical_key: str,
        mode: str = "zh",
        source_sid: str = "",
        max_chunks: int = 25,
    ) -> dict[str, Any]:
        """Compatibility call. Require an explicit track and never fill missing translations."""
        from server.ai.subtitle_translation import translate
        return translate(self, canonical_key, 1, source_sid, mode, background=False, max_chunks=max_chunks)

    # ==================================================================
    # P0-9: Cross-Film Plot-Tag Scenes, Analyzed Chapters Wall & Batch Backfill
    # ==================================================================

    def _plot_frame(self, iid: int, chapter: dict[str, Any], index: int) -> str:
        sign = getattr(self, "image_url_fn", None)
        if not callable(sign):
            return ""
        try:
            at = int(chapter.get("thumb_ms") or chapter.get("quote_ms") or chapter.get("start_ms") or 0)
            idx = max(1, int(chapter.get("idx") or index + 1))
        except (TypeError, ValueError, OverflowError):
            return ""
        if at <= 0:
            return ""
        from server.media.scene_art import SCENE_VERSION
        return sign(f"/api/user/chapters/{iid}/thumb/{idx}?t={at}&scene=1&v={SCENE_VERSION}")

    def _plot_landscape(self, iid: int) -> str:
        from server.media.scene_art import SCENE_VERSION

        sign = getattr(self, "image_url_fn", None)
        return sign(f"/api/v1/media/thumb/{iid}?tier=scene&v={SCENE_VERSION}") if callable(sign) else ""

    def _plot_art_for_page(
        self,
        page: list[dict[str, Any]],
        art_rng: random.Random | None = None, *, user_id=0, allowed=None,
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        # Read chapters once for this page only. Keep signed URLs out of the shared summary cache.
        candidates = {ck for tag in page for _, _, _, ck in tag["_art_ids"]}
        keys = sorted(candidates)
        chapters: dict[str, list] = {}
        aliases_by_target: dict[str, list[str]] = {}
        if keys:
            with self.db.user_db() as conn:
                ids, _ = chapter_ids(self.db, conn, keys, user_id, allowed=allowed)
                for target_raw, alias_raw in conn.execute("SELECT target, alias FROM plot_tag_aliases"):
                    t_low = str(target_raw or "").strip().lower()
                    a_str = str(alias_raw or "").strip()
                    if t_low and a_str and not are_plot_tags_false_friends(a_str, t_low):
                        aliases_by_target.setdefault(t_low, []).append(a_str)
                for start in range(0, len(keys), 400):
                    batch = keys[start:start + 400]
                    ph = ",".join("?" for _ in batch)
                    for ck, raw in conn.execute(
                        f"SELECT canonical_key,chapters_json FROM media_chapters "
                        f"WHERE status='ok' AND id IN ({ph})", tuple(ids.get(k) for k in batch)
                    ):
                        try:
                            rows = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(rows, list):
                            chapters[ck] = rows
        output: dict[str, list[str]] = {}
        spotlights: dict[str, dict[str, Any]] = {}
        _BAD_QUOTES = {"undefined", "null", "none", "n/a"}
        for item in page:
            tag = item["tag"]
            tag_canon = CANONICAL_PLOT_SYNONYMS.get(tag, tag).lower()
            aliases = list(aliases_by_target.get(tag_canon, ()))
            if tag_canon != tag.lower():
                aliases.append(tag_canon)
            covers: list[str] = []
            spotlight: dict[str, Any] | None = None
            fallback_candidates: list[tuple[int, int, dict[str, Any]]] = []
            for iid, _, _, ck in item["_art_ids"]:
                if len(covers) >= 3:
                    break
                ch_list = [ch for ch in chapters.get(ck, []) if isinstance(ch, dict)]
                if not ch_list:
                    continue
                options = [
                    (self._score_chapter_for_tag(ch, tag, aliases), i, ch)
                    for i, ch in enumerate(ch_list)
                ]
                positive = [o for o in options if o[0] > 0]
                if not positive:
                    # Remember clean quoted chapter as fallback when legacy chapters lack explicit tag arrays.
                    if not fallback_candidates:
                        for i, ch in enumerate(ch_list):
                            q0 = str(ch.get("quote_text") or "").strip()
                            if len(q0) >= 6 and q0.lower() not in _BAD_QUOTES:
                                fallback_candidates.append((iid, i, ch))
                    continue
                best_sc = max(o[0] for o in positive)
                # Among strong matching chapters of this film, pick randomly when art_rng is supplied
                # so the card cover & quote vary genuinely across visits/shuffles instead of freezing.
                strong = [o for o in positive if o[0] >= best_sc * 0.6]
                if art_rng is not None and len(strong) > 1:
                    weights = [
                        (
                            1.6
                            if (len(str(o[2].get("quote_text") or "").strip()) >= 6
                                and str(o[2].get("quote_text") or "").strip().lower() not in _BAD_QUOTES)
                            else 1.0
                        )
                        * max(0.5, o[0])
                        for o in strong
                    ]
                    score, idx, ch = art_rng.choices(strong, weights=weights, k=1)[0]
                else:
                    score, idx, ch = max(
                        strong,
                        key=lambda x: (
                            x[0],
                            1 if (len(str(x[2].get("quote_text") or "").strip()) >= 6
                                  and str(x[2].get("quote_text") or "").strip().lower() not in _BAD_QUOTES) else 0,
                        ),
                    )
                frame = self._plot_frame(iid, ch, idx)
                if frame:
                    covers.append(frame)
                    if spotlight is None:
                        ch_idx = max(1, int(ch.get("idx") or idx + 1))
                        qtxt = str(ch.get("quote_text") or "").strip()[:48]
                        if qtxt.lower() in _BAD_QUOTES:
                            qtxt = ""
                        try:
                            start_ms = int(ch.get("quote_ms") or ch.get("start_ms") or 0)
                        except (TypeError, ValueError, OverflowError):
                            start_ms = 0
                        spotlight = {
                            "featured_mid": iid,
                            "featured_chapter_idx": ch_idx,
                            "featured_start_ms": max(0, start_ms),
                            "featured_quote": qtxt,
                        }
            # Fallback for tags whose sampled analyzed films are legacy chapters without per-chapter tag arrays:
            # still pick a real quoted chapter frame so cover + quote + pinned #1 scene stay 100% aligned!
            if not covers and fallback_candidates:
                pick_iid, pick_idx, pick_ch = (
                    art_rng.choice(fallback_candidates)
                    if (art_rng is not None and len(fallback_candidates) > 1)
                    else fallback_candidates[0]
                )
                frame = self._plot_frame(pick_iid, pick_ch, pick_idx)
                if frame:
                    covers.append(frame)
                    ch_idx = max(1, int(pick_ch.get("idx") or pick_idx + 1))
                    qtxt = str(pick_ch.get("quote_text") or "").strip()[:48]
                    try:
                        start_ms = int(pick_ch.get("quote_ms") or pick_ch.get("start_ms") or 0)
                    except (TypeError, ValueError, OverflowError):
                        start_ms = 0
                    spotlight = {
                        "featured_mid": pick_iid,
                        "featured_chapter_idx": ch_idx,
                        "featured_start_ms": max(0, start_ms),
                        "featured_quote": qtxt,
                    }
            output[tag] = covers
            if spotlight is not None:
                spotlights[tag] = spotlight
        return output, spotlights

    @staticmethod
    def _weighted_shuffle_tags(
        bucket: list[dict[str, Any]],
        rng: random.Random,
        fresh_tags: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if len(bucket) <= 1:
            return list(bucket)
        scored: list[tuple[float, str, dict[str, Any]]] = []
        for row in bucket:
            w = 1.0
            if row.get("_art_ids"):
                w *= 1.35
            if row.get("hook_quote"):
                w *= 1.35
            if fresh_tags and row.get("tag") in fresh_tags:
                w *= 1.45
            u = max(1e-9, rng.random())
            scored.append((u ** (1.0 / w), str(row.get("tag") or ""), row))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [row for _, _, row in scored]

    def list_plot_tags_summary(
        self,
        *,
        user_id: int = 0,
        limit: int = 80,
        offset: int = 0,
        q: str = "",
        include_candidates: bool = False,
        sort: str = "discover",
        seed: int = 0,
        sign_fn: Any = None,
        allowed_library_keys: set[str] | None = None,
        group_canonical_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        sort_aliases = {
            "": "discover",
            "discover": "discover",
            "surprise": "discover",
            "random": "random",
            "shuffle": "random",
            "fresh": "fresh",
            "recent": "fresh",
            "recent_update": "fresh",
            "hidden": "hidden",
            "niche": "hidden",
            "gem": "hidden",
            "popular": "popular",
            "count": "popular",
        }
        sort_mode = sort_aliases.get(str(sort or "").strip().lower(), "discover")
        with self._plot_tags_lock:
            visibility = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
            version = self.db.version("catalog_items", "media_plot_tags", "plot_tags", "media_chapters", "catalog_sources", *CHOICE_TABLES)
            version = (version, user_id, visibility, None if group_canonical_keys is None else tuple(sorted(group_canonical_keys)))
            cached = self._plot_tags_summary_caches.get(version)
            self._plot_tags_summary_cache = cached
            if not cached or time.monotonic() >= cached[0] or cached[2] != version:
                # Don't read the catalog on a fresh install with no bindings.
                with self.db.user_db() as uconn:
                    art_by_ck = {}
                    if uconn.execute("SELECT 1 FROM media_plot_tags LIMIT 1").fetchone():
                        with self.db.catalog_db() as cconn:
                            where = ""
                            if visibility is not None:
                                marks = ",".join("?" for _ in visibility) or "NULL"
                                where = (" WHERE id IN (SELECT item_id FROM catalog_sources "
                                         f"WHERE library_key IN ({marks}))")
                            art_by_ck = {
                                ck: (iid, bool(fan), bool(stills), ck)
                                for ck, iid, fan, stills in cconn.execute(
                                    "SELECT canonical_key,id,fanart_path!='',extrafanart_json!='[]' "
                                    "FROM catalog_items" + where, visibility or ()
                                )
                            }
                            if group_canonical_keys is not None:
                                art_by_ck = {ck: art for ck, art in art_by_ck.items() if ck in group_canonical_keys}
                    tag_status = {
                        str(r["name"]): str(r["status"] or "candidate")
                        for r in uconn.execute("SELECT name, status FROM plot_tags").fetchall()
                    }
                    analyzed_cks = {
                        str(r[0])
                        for r in uconn.execute("SELECT canonical_key FROM media_chapters WHERE status='ok'")
                    }
                    picked, ambiguous = chapter_ids(self.db, uconn, analyzed_cks & art_by_ck.keys(),
                                                      user_id, allowed=allowed_library_keys)
                    analyzed_cks = picked.keys()
                    # Aggregate ONLY real catalog canonical_keys & collect art-bearing sample cks for EVERY tag
                    # (canonical_key, tag_name) is unique. Stream once ordered newest-first per tag so we
                    # also capture each tag's latest arrival timestamp for freshness sorting.
                    counts: dict[str, int] = {}
                    latest_by_tag: dict[str, str] = {}
                    tag_analyzed_cks: dict[str, list[str]] = {}
                    tag_analyzed_seen: dict[str, int] = {}
                    tag_fallback_cks: dict[str, list[str]] = {}
                    tag_fallback_seen: dict[str, int] = {}
                    tag_sample_rng: dict[str, random.Random] = {}
                    for tn, ck, created_at in uconn.execute(
                        "SELECT tag_name, canonical_key, created_at FROM media_plot_tags "
                        "ORDER BY tag_name, created_at DESC, canonical_key"
                    ):
                        art = art_by_ck.get(ck)
                        if not tn or not art or ck in ambiguous:
                            continue
                        counts[tn] = counts.get(tn, 0) + 1
                        ts = str(created_at or "")
                        if ts > latest_by_tag.get(tn, ""):
                            latest_by_tag[tn] = ts
                        # Reservoir-sample up to 24 chapter-analyzed works (so card covers + quotes always
                        # pull from real jumpable scenes and rotate widely!) plus up to 16 fallback works.
                        if ck in analyzed_cks:
                            n_a = tag_analyzed_seen.get(tn, 0) + 1
                            tag_analyzed_seen[tn] = n_a
                            pool = tag_analyzed_cks.setdefault(tn, [])
                            if len(pool) < 24:
                                pool.append(ck)
                            else:
                                srng = tag_sample_rng.get(tn)
                                if srng is None:
                                    srng = random.Random(hashlib.md5(tn.encode("utf-8")).digest()[:8])
                                    tag_sample_rng[tn] = srng
                                j = srng.randint(0, n_a - 1)
                                if j < 24:
                                    pool[j] = ck
                        else:
                            n_f = tag_fallback_seen.get(tn, 0) + 1
                            tag_fallback_seen[tn] = n_f
                            pool = tag_fallback_cks.setdefault(tn, [])
                            if len(pool) < 16:
                                pool.append(ck)
                            else:
                                srng = tag_sample_rng.get(tn)
                                if srng is None:
                                    srng = random.Random(hashlib.md5(tn.encode("utf-8")).digest()[:8])
                                    tag_sample_rng[tn] = srng
                                j = srng.randint(0, n_f - 1)
                                if j < 16:
                                    pool[j] = ck

                    tag_art_cks: dict[str, list[str]] = {
                        tn: (tag_analyzed_cks.get(tn, []) + tag_fallback_cks.get(tn, []))
                        for tn in counts
                    }

                    summary: list[dict[str, Any]] = []
                    for tn, count in counts.items():
                        canonical = CANONICAL_PLOT_SYNONYMS.get(tn, tn)
                        st = tag_status.get(tn, "seed" if canonical in _SEED_NAMES else "candidate")
                        summary.append({
                            "tag": tn,
                            "status": st,
                            "film_count": count,
                            "scene_count": count,
                            "latest_at": latest_by_tag.get(tn, ""),
                        })
                    summary.sort(key=lambda x: (-x["film_count"], x["tag"]))

                    # Sample hook quotes across up to 180 active curated tags so discovered / fresh /
                    # hidden-gem tags carry real dialogue hooks too (not just the top-count 40).
                    top_for_quotes = [
                        str(x["tag"]) for x in summary if x["status"] in ("seed", "custom", "promoted")
                    ][:180]
                    quote_by_tag: dict[str, str] = {}
                    sample_cks = list({ck_s for tn in top_for_quotes for ck_s in (tag_art_cks.get(tn) or [])[:3]})
                    if sample_cks:
                        ch_by_ck: dict[str, list] = {}
                        for start in range(0, len(sample_cks), 500):
                            chunk = sample_cks[start : start + 500]
                            ph2 = ",".join("?" * len(chunk))
                            for r in uconn.execute(
                                f"SELECT canonical_key, chapters_json FROM media_chapters WHERE id IN ({ph2}) AND status='ok'",
                                tuple(picked.get(key) for key in chunk),
                            ):
                                try:
                                    chapters = json.loads(r["chapters_json"] or "[]")
                                except (TypeError, ValueError):
                                    continue
                                if isinstance(chapters, list):
                                    ch_by_ck[r["canonical_key"]] = chapters
                        used_quotes: set[str] = set()
                        for tn in top_for_quotes:
                            tlow = tn.lower()
                            best_q = ""
                            best_score = -1
                            for ck_s in (tag_art_cks.get(tn) or [])[:3]:
                                try:
                                    for ch in ch_by_ck.get(ck_s, ()):
                                        ctags = {CANONICAL_PLOT_SYNONYMS.get(str(t), str(t)).lower()
                                                 for t in (ch.get("tags") or [])}
                                        qtxt = str(ch.get("quote_text") or "").strip()
                                        if len(qtxt) < 6 or qtxt[:48] in used_quotes:
                                            continue
                                        sc = 10 if tlow in ctags else 0
                                        sc += 4 if 8 <= len(qtxt) <= 34 else 1
                                        if sc > best_score:
                                            best_score, best_q = sc, qtxt[:48]
                                            if sc >= 14:
                                                break
                                except Exception:
                                    continue
                                if best_score >= 14:
                                    break
                            if best_q:
                                quote_by_tag[tn] = best_q
                                used_quotes.add(best_q)

                used_art_ids: set[int] = set()
                for item in summary:
                    tn = str(item["tag"])
                    a_ids = {art_by_ck[ck][0] for ck in tag_analyzed_cks.get(tn, []) if ck in art_by_ck}
                    cands = [art_by_ck[ck] for ck in tag_art_cks.get(tn, []) if ck in art_by_ck]
                    cands.sort(key=lambda x: (0 if x[0] in a_ids else 1, 1 if x[0] in used_art_ids else 0, 0 if x[1] else 1))
                    # Keep the bounded alternatives until the requested page can
                    # rule out missing art and unidentifiable edits.
                    if cands:
                        used_art_ids.add(cands[0][0])
                    item["_art_ids"] = cands
                    item["_analyzed_ids"] = a_ids
                    item["hook_quote"] = quote_by_tag.get(tn, "")

                cached = self._plot_tags_summary_cache = (time.monotonic() + 60, summary, version)
                self._plot_tags_summary_caches[version] = cached
                if len(self._plot_tags_summary_caches) > 32:
                    self._plot_tags_summary_caches.pop(next(iter(self._plot_tags_summary_caches)))

            ql = (q or "").strip().lower()
            if ql:
                # Explicit search: search across ALL non-noisy plot tags (including long-tail candidates)
                # so zero tags are lost when searching while default browse stays curated.
                filtered = [
                    raw_item
                    for raw_item in cached[1]
                    if ql in str(raw_item.get("tag") or "").lower()
                    and (
                        include_candidates
                        or raw_item["status"] == "custom"
                        or not is_noisy_plot_tag(raw_item["tag"])
                    )
                ]
                filtered.sort(
                    key=lambda x: (
                        0 if str(x.get("tag") or "").lower() == ql else (1 if str(x.get("tag") or "").lower().startswith(ql) else 2),
                        -int(x.get("film_count") or 0),
                        str(x.get("tag") or ""),
                    )
                )
                eff_seed = int(seed or 0)
            else:
                if include_candidates:
                    filtered = list(cached[1])
                else:
                    # Default curated plaza: show custom + seed + high-signal promoted tags (film_count >= 5
                    # when library is rich; falls back gracefully for smaller libraries).
                    base_curated = [
                        raw_item
                        for raw_item in cached[1]
                        if raw_item["status"] == "custom"
                        or (raw_item["status"] in ("seed", "promoted") and not is_noisy_plot_tag(raw_item["tag"]))
                    ]
                    if sort_mode == "hidden":
                        # Hidden-gem mode unlocks clean niche tags (2+ films) normally tucked below the top fold.
                        niche_curated = [
                            raw_item
                            for raw_item in base_curated
                            if raw_item["status"] in ("custom", "seed")
                            or int(raw_item.get("film_count") or 0) >= 2
                        ]
                        filtered = niche_curated if len(niche_curated) >= 12 else base_curated
                    else:
                        strict_curated = [
                            raw_item
                            for raw_item in base_curated
                            if raw_item["status"] in ("custom", "seed")
                            or int(raw_item.get("film_count") or 0) >= 5
                        ]
                        filtered = strict_curated if len(strict_curated) >= 24 else base_curated

                eff_seed = int(seed or 0)
                if eff_seed <= 0 and sort_mode in ("discover", "random", "hidden"):
                    # Rotating 2-hour default seed keeps passive visits lively while remaining
                    # deterministic across pages during a browsing session.
                    eff_seed = int(time.time() // 7200) + 1

                if sort_mode == "popular":
                    pass  # cached[1] is already sorted by (-film_count, tag)
                elif sort_mode == "fresh":
                    filtered.sort(
                        key=lambda x: (
                            str(x.get("latest_at") or ""),
                            int(x.get("film_count") or 0),
                            str(x.get("tag") or ""),
                        ),
                        reverse=True,
                    )
                elif sort_mode == "random":
                    rng = random.Random(eff_seed)
                    rng.shuffle(filtered)
                elif sort_mode == "hidden":
                    rng = random.Random(eff_seed)
                    gems = [x for x in filtered if 2 <= int(x.get("film_count") or 0) <= 25]
                    mid = [x for x in filtered if 26 <= int(x.get("film_count") or 0) <= 60]
                    rest = [x for x in filtered if int(x.get("film_count") or 0) > 60 or int(x.get("film_count") or 0) < 2]
                    filtered = (
                        self._weighted_shuffle_tags(gems, rng)
                        + self._weighted_shuffle_tags(mid, rng)
                        + self._weighted_shuffle_tags(rest, rng)
                    )
                else:
                    # "discover" (default): stratified editorial surprise mix combining
                    # specific mid-tier tropes, curated hidden gems, recently updated tags,
                    # and familiar popular anchors instead of a static count wall.
                    rng = random.Random(eff_seed)
                    n = len(filtered)
                    if n < 8:
                        filtered = self._weighted_shuffle_tags(filtered, rng)
                    else:
                        dated = [x for x in filtered if x.get("latest_at")]
                        dated.sort(key=lambda x: str(x.get("latest_at") or ""), reverse=True)
                        fresh_tags = {str(x["tag"]) for x in dated[: max(4, n // 5)]}

                        pop_cut = max(2, min(n // 5, 16))
                        mid_cut = max(pop_cut + 2, min(pop_cut + int(n * 0.45), n - 2))
                        queues = {
                            "pop": self._weighted_shuffle_tags(filtered[:pop_cut], rng, fresh_tags),
                            "mid": self._weighted_shuffle_tags(filtered[pop_cut:mid_cut], rng, fresh_tags),
                            "gem": self._weighted_shuffle_tags(filtered[mid_cut:], rng, fresh_tags),
                        }
                        pattern = ("mid", "gem", "pop", "mid")
                        ordered: list[dict[str, Any]] = []
                        pi = 0
                        while queues["pop"] or queues["mid"] or queues["gem"]:
                            key = pattern[pi % len(pattern)]
                            pi += 1
                            if queues[key]:
                                ordered.append(queues[key].pop(0))
                        filtered = ordered

            total = len(filtered)
            off = max(0, int(offset or 0))
            lim = max(1, min(500, int(limit or 80)))
            page = filtered[off : off + lim]
            art_seed = eff_seed if eff_seed > 0 else (int(time.time() // 600) + 1)
            art_rng: random.Random | None = None
            if not ql and page:
                # Randomize lead cover & spotlight scene across the tag's full sample pool
                # (seeded deterministically by art_seed so pagination & reshuffles stay crisp).
                art_rng = random.Random(art_seed ^ 0x9E3779B9)
                used_page_art: set[int] = set()
                rotated_page: list[dict[str, Any]] = []
                for tag_item in page:
                    cands = list(tag_item.get("_art_ids") or [])
                    a_ids = tag_item.get("_analyzed_ids") or ()
                    if len(cands) > 1:
                        art_rng.shuffle(cands)
                        cands.sort(key=lambda x: (
                            0 if x[0] in a_ids else 1,
                            1 if x[0] in used_page_art else 0,
                            0 if x[1] else 1,
                        ))
                    if cands:
                        used_page_art.add(cands[0][0])
                    rotated_page.append(dict(tag_item, _art_ids=cands))
                page = rotated_page
        art, spotlights, options = {}, {}, {}
        if callable(sign_fn):
            from server.media.scene_art import scene_options

            options = scene_options(self.db, (a[0] for tag in page for a in tag["_art_ids"]))
            page = [dict(tag, _art_ids=[a for a in tag["_art_ids"] if a[0] in options][:12]) for tag in page]
            art, spotlights = self._plot_art_for_page(page, art_rng=art_rng, user_id=user_id,
                                                       allowed=allowed_library_keys)
        items = []
        for raw_item in page:
            d = {k: v for k, v in raw_item.items() if k not in ("_art_ids", "_analyzed_ids")}
            covers = list(art.get(d["tag"], []))
            spot = spotlights.get(d["tag"])
            # Old native clients consume name/count; the v1 API also exposes
            # tag/film_count. Both refer to the same visible, deduplicated films.
            d["name"], d["count"] = d["tag"], d["film_count"]
            fallback_mid = 0
            if callable(sign_fn):
                # The generic film thumbnail can return a poster. Use only the
                # landscape-checked scene route and never retry the same stills.
                for iid, _, _, _ in raw_item["_art_ids"]:
                    if len(covers) >= 3:
                        break
                    if not options[iid] or any(f"/chapters/{iid}/" in url for url in covers):
                        continue
                    if still := self._plot_landscape(iid):
                        if not covers and fallback_mid <= 0:
                            fallback_mid = iid
                        covers.append(still)
            if spot:
                d["sample_mid"] = int(spot["featured_mid"])
                d["featured_mid"] = int(spot["featured_mid"])
                d["featured_chapter_idx"] = int(spot["featured_chapter_idx"])
                d["featured_start_ms"] = int(spot["featured_start_ms"])
                # Unify card cover and card quote: if the featured scene has a real dialogue quote,
                # show THAT exact quote on the card so clicking in leads straight to it!
                if spot.get("featured_quote"):
                    d["hook_quote"] = str(spot["featured_quote"])
            elif fallback_mid > 0:
                d["sample_mid"] = fallback_mid
                d["featured_mid"] = fallback_mid
                d["featured_chapter_idx"] = 0
                d["featured_start_ms"] = 0
            elif raw_item.get("_art_ids"):
                first_iid = int(raw_item["_art_ids"][0][0])
                d["sample_mid"] = first_iid
                d["featured_mid"] = first_iid
                d["featured_chapter_idx"] = 0
                d["featured_start_ms"] = 0
            d["covers"] = covers
            d["cover"] = covers[0] if covers else ""
            items.append(d)
        return {
            "ok": True,
            "items": items,
            "total": total,
            "offset": off,
            "limit": lim,
            "has_more": (off + len(items)) < total,
            "sort": sort_mode,
            "seed": eff_seed,
        }

    def list_plot_tag_scenes(
        self,
        tag: str,
        *,
        limit: int = 40,
        offset: int = 0,
        actor: str = "",
        user_id: int = 0,
        pin_mid: int = 0,
        pin_chapter: int = 0,
        sign_fn: Any = None,
        allowed_library_keys: set[str] | None = None,
        group_canonical_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        """Return PlotTagMediaResp (`tag` object, best jumpable `scenes`, and deduplicated real film `items`)."""
        from server.domains.discovery import stable_facet_id
        from server.providers.base import compute_marks

        def chapter_rows(raw: str) -> list[dict[str, Any]]:
            try:
                decoded = json.loads(raw or "[]")
            except (ValueError, TypeError):
                return []
            return [c for c in decoded if isinstance(c, dict)] if isinstance(decoded, list) else []

        want_raw = (tag or "").strip()
        want = CANONICAL_PLOT_SYNONYMS.get(want_raw, want_raw).lower()
        tag_obj = {
            "id": stable_facet_id("plot_tag", want_raw),
            "name": want_raw,
            "tag": want_raw,
            "count": 0,
        }
        if not want:
            return {"ok": True, "tag": tag_obj, "scenes": [], "items": [], "total": 0, "top_actors": []}

        with self.db.user_db() as uconn:
            aliases = [
                str(r["alias"])
                for r in uconn.execute(
                    "SELECT alias FROM plot_tag_aliases WHERE lower(target) = ?",
                    (want,),
                ).fetchall() if not are_plot_tags_false_friends(r["alias"], want)
            ]
            # Imported libraries may still use the older spelling. An exact
            # wall card must lead to the same titles counted on that card,
            # even when a chapter has not yet been generated.
            tagged_cks = []
            for label in dict.fromkeys((want_raw.lower(), want)):
                tagged_cks = [
                    str(r["canonical_key"])
                    for r in uconn.execute(
                        "SELECT DISTINCT canonical_key FROM media_plot_tags "
                        "WHERE lower(tag_name) = ? ORDER BY created_at DESC", (label,),
                    )
                ]
                if tagged_cks:
                    break
            if want != want_raw.lower():
                aliases.append(want)
            ch_by_ck: dict[str, list[dict[str, Any]]] = {}
            candidates = tagged_cks or [r[0] for r in uconn.execute(
                "SELECT canonical_key FROM media_chapters WHERE status='ok' "
                "GROUP BY canonical_key ORDER BY max(updated_at) DESC LIMIT 800"
            )]
            def matching_drafts(missing):
                scores = {}
                for ck, raw in uconn.execute(
                    "SELECT canonical_key,chapters_json FROM media_chapters WHERE status='ok' "
                    "AND canonical_key IN (SELECT value FROM json_each(?)) ORDER BY updated_at DESC,id DESC",
                    (json.dumps(sorted(missing)),),
                ):
                    for ch in chapter_rows(raw):
                        score = self._score_chapter_for_tag(ch, want_raw, aliases)
                        if score >= 4.0:
                            quote = want_raw.lower() in str(ch.get("quote_text") or "").lower()
                            scores[ck] = max(scores.get(ck, (False, 0)), (quote, score))
                return probe_batch(self.db, user_id, scores)

            picked, ambiguous = chapter_ids(self.db, uconn, candidates, user_id, allowed=allowed_library_keys,
                                             recovery=matching_drafts)
            for ck, raw in uconn.execute(
                "SELECT canonical_key,chapters_json FROM media_chapters WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps(list(picked.values())),),
            ):
                ch_by_ck[ck] = chapter_rows(raw)
            explicit = bool(tagged_cks)
            tagged_cks = [ck for ck in candidates if (explicit and ck not in ambiguous) or any(
                self._score_chapter_for_tag(ch, want_raw, aliases) >= 4.0 for ch in ch_by_ck.get(ck, ())
            )]

        if not tagged_cks:
            return {"ok": True, "tag": tag_obj, "scenes": [], "items": [], "total": 0, "top_actors": []}

        if group_canonical_keys is not None:
            tagged_cks = [ck for ck in tagged_cks if ck in group_canonical_keys]

        # Resolve ONLY real catalog_items (strictly drop LEGACY-ID-* ghosts!)
        meta_map: dict[str, dict[str, Any]] = {}
        marks_by_id: dict[int, list[str]] = {}
        with self.db.catalog_db() as cconn:
            if allowed_library_keys is not None:
                marks = ",".join("?" for _ in allowed_library_keys) or "NULL"
                visible = {row[0] for row in cconn.execute(
                    "SELECT canonical_key FROM catalog_items WHERE id IN "
                    f"(SELECT item_id FROM catalog_sources WHERE library_key IN ({marks}))",
                    sorted(allowed_library_keys)
                )}
                tagged_cks = [ck for ck in tagged_cks if ck in visible]
            for start in range(0, len(tagged_cks), 500):
                chunk = tagged_cks[start : start + 500]
                ph = ",".join("?" * len(chunk))
                rows = cconn.execute(
                    f"SELECT id, canonical_key, number, title, actors_json, tags_json, studio, release_date, "
                    f"runtime_sec, scores_json, poster_path, fanart_path, updated_at "
                    f"FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(chunk),
                ).fetchall()
                ids = [int(cr["id"]) for cr in rows]
                for cr in rows:
                    meta_map[str(cr["canonical_key"])] = dict(cr)
                if ids:
                    ph_i = ",".join("?" * len(ids))
                    by_tags: dict[int, set[str]] = {}
                    by_sub: dict[int, bool] = {}
                    for sr in cconn.execute(
                        f"SELECT item_id, version_tags_json, has_external_sub, library_key FROM catalog_sources WHERE item_id IN ({ph_i})",
                        tuple(ids),
                    ):
                        if allowed_library_keys is not None and sr["library_key"] not in allowed_library_keys:
                            continue
                        sid = int(sr["item_id"])
                        by_tags.setdefault(sid, set()).update(json.loads(sr["version_tags_json"] or "[]"))
                        if sr["has_external_sub"]:
                            by_sub[sid] = True
                    for iid in ids:
                        marks_by_id[iid] = compute_marks(by_tags.get(iid, set()), has_external_sub=by_sub.get(iid, False))

        valid_cks = [ck for ck in tagged_cks if ck in meta_map]
        # Build the actor bar before applying the actor filter or pagination.
        with self.db.catalog_db() as conn:
            actor_rows = list(conn.execute("SELECT id, canonical_name, gender, avatar_path, aliases_json FROM actors"))
            actor_by_name = {str(r[1]): r for r in actor_rows}
            from server.db.text_norm import to_simplified
            import unicodedata
            def actor_norm(value):
                return "".join(to_simplified(unicodedata.normalize("NFKC", str(value))).casefold().split())
            actor_equivalents = {actor_norm(actor)} if actor.strip() else set()
            for row in actor_rows:
                try:
                    aliases = json.loads(row[4] or "[]")
                    aliases = aliases if isinstance(aliases, list) else []
                except (ValueError, TypeError):
                    aliases = []
                names = {actor_norm(n) for n in [row[1], *aliases] if isinstance(n, str) and n.strip()}
                if actor_norm(actor) in names:
                    actor_equivalents.update(names)
            linked = {}
            if meta_map:
                mids = [int(m["id"]) for m in meta_map.values()]
                for mid, name in conn.execute(
                    "SELECT ia.item_id, a.canonical_name FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
                    "WHERE ia.item_id IN (SELECT value FROM json_each(?))", (json.dumps(mids),)):
                    linked.setdefault(int(mid), set()).add(str(name))
        actor_works = {}
        for ck in valid_cks:
            m = meta_map[ck]
            try:
                names = json.loads(m.get("actors_json") or "[]")
                names = {n for n in names if isinstance(n, str)} if isinstance(names, list) else set()
            except (ValueError, TypeError):
                names = set()
            names |= linked.get(int(m["id"]), set())
            m["_actor_names"] = names
            for name in names:
                ar = actor_by_name.get(name)
                if ar and str(ar[2] or "").lower() not in ("male", "m", "\u7537"):
                    actor_works.setdefault(name, []).append(ck)
        top_actors = []
        pub = getattr(self, "image_url_fn", None)
        for name, keys in actor_works.items():
            ar = actor_by_name[name]
            mid = int(meta_map[keys[0]]["id"])
            urls = sign_fn(mid) if callable(sign_fn) else {}
            avatar = str(ar[3] or "")
            top_actors.append({"actor_id": int(ar[0]), "name": name,
                               "avatar": pub(avatar) if avatar and callable(pub) else avatar,
                               "count": len(keys), "cover": urls.get("thumb_md", "")})
        top_actors.sort(key=lambda r: (-r["count"], r["name"]))
        top_actors = top_actors[:16]
        if actor.strip():
            valid_cks = [ck for ck in valid_cks if any(actor_norm(n) in actor_equivalents for n in meta_map[ck]["_actor_names"])]
        # Prefer items with cover artwork first
        valid_cks.sort(
            key=lambda ck: (
                0 if (meta_map[ck].get("poster_path") or meta_map[ck].get("fanart_path")) else 1,
                str(meta_map[ck].get("updated_at") or ""),
            ),
            reverse=False,
        )
        pin_mid_int = max(0, int(pin_mid or 0))
        pin_ch_int = max(0, int(pin_chapter or 0))
        pinned_ck = ""
        if pin_mid_int > 0:
            for ck in valid_cks:
                if int(meta_map[ck]["id"]) == pin_mid_int:
                    pinned_ck = ck
                    break
            if pinned_ck:
                valid_cks.remove(pinned_ck)
                valid_cks.insert(0, pinned_ck)
        total_films = len(valid_cks)
        tag_obj["count"] = total_films
        off = max(0, int(offset or 0))
        lim = max(1, min(100, int(limit or 40)))
        page_cks = valid_cks[off : off + lim]

        from server.media.live_portrait import get_live_cover_path
        from server.media.scene_art import scene_options

        options = scene_options(self.db, (int(meta_map[k]["id"]) for k in page_cks))

        items: list[dict[str, Any]] = []
        scenes: list[dict[str, Any]] = []
        for ck in page_cks:
            m = meta_map[ck]
            iid = int(m["id"])
            urls = sign_fn(iid) if callable(sign_fn) else {}
            poster_u = urls.get("thumb_md", "") if m.get("poster_path") else (urls.get("thumb_orig", "") if m.get("fanart_path") else "")
            fanart_u = urls.get("thumb_orig", "") if m.get("fanart_path") else poster_u
            scores = json.loads(m.get("scores_json") or "{}")
            score = 0.0
            for sk in ("javdb", "r18dev", "javbus", "emby", "nfo", "avg"):
                try:
                    val = float(scores.get(sk) or 0)
                    if val:
                        score = round(val, 2)
                        break
                except (TypeError, ValueError):
                    pass
            card: dict[str, Any] = {
                "id": iid,
                "canonical_key": ck,
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "actors": json.loads(m.get("actors_json") or "[]")[:6],
                "tags": json.loads(m.get("tags_json") or "[]")[:8],
                "studio": str(m.get("studio") or ""),
                "release": str(m.get("release_date") or ""),
                "runtime": int(m.get("runtime_sec") or 0),
                "score": score,
                "poster": poster_u,
                "fanart": fanart_u,
                "marks": marks_by_id.get(iid, []),
            }
            lc_p = get_live_cover_path(self.subtitles_dir.parent, iid, wide=False)
            pub_fn = getattr(self, "image_url_fn", None)
            if lc_p and callable(pub_fn):
                card["live_cover"] = pub_fn(
                    f"/api/user/items/{iid}/live-cover?v={int(lc_p.stat().st_mtime)}"
                )
            items.append(card)

            # Legacy picks a second representative moment at >= 2.2. An
            # unscored, work-level tag still belongs in the film list but is
            # not evidence that the very first chapter contains this scene.
            is_pinned_film = bool(pinned_ck and ck == pinned_ck and off == 0)
            scored_chs = []
            for index, chapter in enumerate(ch_by_ck.get(ck) or []):
                try:
                    idx = max(1, int(chapter.get("idx") or index + 1))
                    start = int(chapter.get("quote_ms") or chapter.get("start_ms", -1))
                    end = int(chapter.get("end_ms") or (start + 30000))
                except (TypeError, ValueError, OverflowError):
                    continue
                if start < 0 or end <= start:
                    continue
                match = self._score_chapter_for_tag(chapter, want_raw, aliases)
                is_exact_pin = is_pinned_film and pin_ch_int > 0 and idx == pin_ch_int
                if match <= 0 and not is_exact_pin:
                    continue
                scored_chs.append((1 if is_exact_pin else 0, match, idx, chapter, start, end))
            scored_chs.sort(key=lambda x: (-x[0], -x[1], x[2]))
            used_times: set[int] = set()
            for exact_pin, match, idx, ch, start, end in scored_chs:
                if len(scenes) >= 24 or len(used_times) >= 2 or (used_times and match < 2.2):
                    break
                if start in used_times:
                    continue
                used_times.add(start)
                landscape = self._plot_landscape(iid) if m.get("fanart_path") and options.get(iid) else ""
                frame = self._plot_frame(iid, ch, idx - 1) if iid in options else ""
                detail = str(ch.get("detail") or ch.get("summary") or "")
                quote = str(ch.get("quote_text") or "")
                pinned_scene = bool(is_pinned_film and len(scenes) == 0 and (exact_pin or pin_ch_int <= 0))
                scenes.append({
                    "metadata_id": iid,
                    "id": iid,
                    "canonical_key": ck,
                    "number": card["number"],
                    "title": card["title"],
                    "actors": card["actors"][:3],
                    "studio": card["studio"],
                    "score": score,
                    "poster": poster_u,
                    "fanart": landscape,
                    "thumb": frame or landscape,
                    "chapter_idx": idx,
                    "chapter_title": str(ch.get("title") or ""),
                    "kind": str(ch.get("kind") or "plot"),
                    "quote_text": quote or detail,
                    "detail": detail if quote and detail != quote else "",
                    "match_score": round(match, 2),
                    "start_ms": start,
                    "end_ms": end,
                    "start_sec": int(round(start / 1000.0)),
                    "is_pinned": pinned_scene,
                })

        return {
            "ok": True,
            "tag": tag_obj,
            "scenes": scenes,
            "items": items,
            "total": total_films,
            "top_actors": top_actors,
        }

    def list_actor_plot_tags(self, actor_id: int, *, allowed_library_keys=None, limit: int = 12, user_id=0):
        from server.domains.discovery import stable_facet_id
        with self.db.catalog_db() as conn:
            row = conn.execute("SELECT canonical_name FROM actors WHERE id=?", (actor_id,)).fetchone()
            if not row:
                return {"ok": True, "actor_id": actor_id, "items": []}
            name = str(row[0])
            scope = "" if allowed_library_keys is None else (
                " AND EXISTS(SELECT 1 FROM catalog_sources s WHERE s.item_id=i.id "
                "AND s.library_key IN (SELECT value FROM json_each(?)))")
            params = [actor_id, name]
            if allowed_library_keys is not None:
                params.append(json.dumps(sorted(allowed_library_keys)))
            keys = [r[0] for r in conn.execute(
                "SELECT i.canonical_key FROM catalog_items i WHERE (EXISTS(SELECT 1 FROM item_actors ia "
                "WHERE ia.item_id=i.id AND ia.actor_id=?) OR EXISTS(SELECT 1 FROM json_each(i.actors_json) "
                "WHERE value=?))" + scope, params)]
        with self.db.user_db() as conn:
            picked, ambiguous = chapter_ids(self.db, conn, keys, user_id, allowed=allowed_library_keys)
            keys = [k for k in keys if k not in ambiguous]
            rows = list(conn.execute(
                "SELECT tag_name, COUNT(DISTINCT canonical_key) FROM media_plot_tags "
                "WHERE canonical_key IN (SELECT value FROM json_each(?)) GROUP BY tag_name ORDER BY 2 DESC, tag_name LIMIT ?",
                (json.dumps(keys), max(1, min(100, int(limit))))))
            chapters = list(conn.execute(
                "SELECT chapters_json FROM media_chapters WHERE status='ok' AND id IN "
                "(SELECT value FROM json_each(?))", (json.dumps(list(picked.values())),)))
        items = []
        for tag, count in rows:
            quote = ""
            for (raw,) in chapters:
                try:
                    chs = json.loads(raw or "[]")
                except (ValueError, TypeError):
                    continue
                for ch in chs if isinstance(chs, list) else []:
                    if isinstance(ch, dict) and self._score_chapter_for_tag(ch, tag, []) >= 4:
                        quote = str(ch.get("quote_text") or "")
                        if quote:
                            break
                if quote:
                    break
            items.append({"id": stable_facet_id("plot_tag", tag), "tag": tag, "name": tag,
                          "count": int(count), "hook_quote": quote})
        return {"ok": True, "actor_id": actor_id, "items": items}

    def list_chapter_items(self, **kwargs: Any) -> dict[str, Any]:
        return self.list_analyzed_films(**kwargs)

    def list_analyzed_films(
        self, *, limit: int = 30, offset: int = 0, sign_fn: Any = None, content_type: str = "",
        q: str = "", story_only: bool = False, exclude_story: bool = False,
        sort: str = "recent", mood: str = "", seed: int = 0,
        user_id: int = 0, include_counts: bool = False,
        allowed_library_keys: set[str] | None = None, hidden_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        # Cache unsigned data, then issue fresh URLs for each caller.
        libs = None if allowed_library_keys is None else tuple(sorted(allowed_library_keys))
        hidden = None if hidden_ids is None else tuple(sorted(hidden_ids))
        key = (limit, offset, content_type, q, story_only, exclude_story, sort, mood, seed,
               user_id, include_counts, libs, hidden)
        version = self.db.version("catalog_items", "catalog_sources", "media_chapters", "story_scripts",
                                  "favorites", "media_plot_tags", *CHOICE_TABLES)
        result = self._analyzed_films_cache.get_or_create(
            key, lambda: self._list_analyzed_films_uncached(
                limit=limit, offset=offset, sign_fn=lambda _: {"thumb_md": "__poster__", "fanart": "__fanart__"},
                content_type=content_type, q=q, story_only=story_only, exclude_story=exclude_story,
                sort=sort, mood=mood, seed=seed, user_id=user_id, include_counts=include_counts,
                allowed_library_keys=allowed_library_keys, hidden_ids=hidden_ids), version=version)
        for item in result.get("items", []):
            signed = sign_fn(item["id"]) if callable(sign_fn) and item["id"] else {}
            item["poster"] = signed.get("thumb_md", "") if item["poster"] else ""
            item["fanart"] = signed.get("fanart", "") if item["fanart"] else ""
        return result

    def _list_analyzed_films_uncached(
        self, *, limit: int = 30, offset: int = 0, sign_fn: Any = None, content_type: str = "",
        q: str = "", story_only: bool = False, exclude_story: bool = False,
        sort: str = "recent", mood: str = "", seed: int = 0,
        user_id: int = 0, include_counts: bool = False,
        allowed_library_keys: set[str] | None = None, hidden_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        """Count visible films before category filtering. Hydrate only the requested page."""
        lim = max(1, min(100, int(limit or 30)))
        off = max(0, int(offset or 0))
        selected = content_type_filter(content_type)
        needle = q.strip().casefold()
        sort_key = (sort or "recent").strip().lower()
        if sort_key not in ("recent", "chapters", "random", "dialogue"):
            sort_key = "recent"
        mood_key = (mood or "").strip().lower()
        if mood_key not in ("", "dialogue", "long", "recent", "favorite"):
            mood_key = ""
        seed_int = int(seed or 0)
        scope = (None if allowed_library_keys is None else tuple(sorted(allowed_library_keys)),
                 None if hidden_ids is None else tuple(sorted(hidden_ids)))
        def load_categories():
            with self.db.catalog_db() as cconn:
                return dict(visible_categories(cconn, allowed_library_keys, hidden_ids))
        categories = self._analyzed_index_cache.get_or_create(
            ("categories", *scope), load_categories,
            version=self.db.version("catalog_items", "catalog_sources", "libraries"))
        def load_search_index():
            with self.db.catalog_db() as cconn:
                return [(ck, number, title, json.loads(actors or "[]")) for ck, number, title, actors in cconn.execute(
                    "SELECT canonical_key,number,title,CASE WHEN json_valid(actors_json) "
                    "THEN CASE WHEN json_type(actors_json)='array' THEN actors_json ELSE '[]' END ELSE '[]' END FROM catalog_items")]
        search_rows = (self._analyzed_index_cache.get_or_create(
            ("search",), load_search_index, version=self.db.version("catalog_items")) if needle else [])
        matching_keys = {
            ck for ck, number, title, actors in search_rows
            if ck in categories and (needle in (number or "").casefold() or needle in (title or "").casefold()
                                     or any(needle in str(actor).casefold() for actor in actors))
        }
        counts: dict[str, int] = {}
        total = 0
        story_total = 0
        unwritten_total = 0
        mood_counts: dict[str, int] = {"dialogue": 0, "long": 0, "recent": 0, "favorite": 0}
        rows = []
        story_meta_map: dict[str, dict[str, Any]] = {}
        fav_cks: set[str] = set()
        mpt_by_ck: dict[str, list[str]] = {}
        with self.db.user_db() as uconn:
            if user_id and (include_counts or mood_key == "favorite" or exclude_story or story_only):
                fav_cks = {
                    str(r[0]) for r in uconn.execute(
                        "SELECT canonical_key FROM favorites WHERE user_id = ?", (int(user_id),)
                    )
                }
            # Collect valid story canonical keys + their newest update timestamp
            story_upd_by_ck: dict[str, str] = {}
            story_title_match_cks: set[str] = set()
            for sk, s_style, s_raw, s_upd in uconn.execute(
                "SELECT canonical_key, style, pages_json, updated_at FROM story_scripts ORDER BY updated_at DESC"
            ):
                norm_st = story_shelf.OLD_NAMES.get(s_style, s_style)
                if norm_st not in story_shelf.STYLES:
                    continue
                pages = story_shelf.decode(s_raw)
                if not pages:
                    continue
                sck = str(sk)
                if sck not in story_upd_by_ck or str(s_upd or "") > story_upd_by_ck[sck]:
                    story_upd_by_ck[sck] = str(s_upd or "")
                if needle and isinstance(pages[0], dict):
                    stitle = str(pages[0].get("_story_title") or "").casefold()
                    if needle in stitle:
                        story_title_match_cks.add(sck)
            valid_story_cks = set(story_upd_by_ck.keys())

            # The same chapter index serves every page and filter in this process.
            def load_chapter_index():
                with self.db.user_db() as index_conn:
                    try:
                        result = index_conn.execute(
                            "SELECT id,canonical_key,summary,updated_at,"
                            "COALESCE(json_array_length(chapters_json),0),"
                            "CASE WHEN (chapters_json LIKE '%\"quote\":%' OR chapters_json LIKE '%\"quote_text\":%') "
                            "AND length(chapters_json)>=600 THEN 1 ELSE 0 END,length(chapters_json) "
                            "FROM media_chapters WHERE status='ok' ORDER BY updated_at DESC,id DESC"
                        ).fetchall()
                    except Exception:
                        result = index_conn.execute(
                            "SELECT id,canonical_key,summary,updated_at,0,0,length(chapters_json) "
                            "FROM media_chapters WHERE status='ok' ORDER BY updated_at DESC,id DESC"
                        ).fetchall()
                    return [tuple(row) for row in result]
            base_rows = self._analyzed_index_cache.get_or_create(
                ("chapters",), load_chapter_index, version=self.db.version("media_chapters"))

            recent_cutoff = ""
            if include_counts or mood_key == "recent":
                try:
                    recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
                except Exception:
                    recent_cutoff = ""

            seen: set[str] = set()
            candidates: list[tuple[int, str, str, int, int, int]] = []
            picked, ambiguous = chapter_ids(self.db, uconn, (r[1] for r in base_rows if r[1] in categories),
                                              user_id, allowed=allowed_library_keys)
            for rid, ck, summary, upd, ch_len, rich_q, raw_len in base_rows:
                if picked.get(ck) != rid:
                    continue
                ck_s = str(ck)
                if ck_s in seen or ck_s not in categories:
                    continue
                seen.add(ck_s)
                has_st = ck_s in valid_story_cks
                if has_st:
                    story_total += 1
                else:
                    unwritten_total += 1
                    if include_counts:
                        if rich_q:
                            mood_counts["dialogue"] += 1
                        if int(ch_len or 0) >= 10:
                            mood_counts["long"] += 1
                        if recent_cutoff and str(upd or "") >= recent_cutoff:
                            mood_counts["recent"] += 1
                        if ck_s in fav_cks:
                            mood_counts["favorite"] += 1

                if story_only and not has_st:
                    continue
                if exclude_story and has_st:
                    continue
                if mood_key == "dialogue" and not rich_q:
                    continue
                if mood_key == "long" and int(ch_len or 0) < 10:
                    continue
                if mood_key == "recent" and not (recent_cutoff and str(upd or "") >= recent_cutoff):
                    continue
                if mood_key == "favorite" and ck_s not in fav_cks:
                    continue
                if needle and (
                    ck_s not in matching_keys
                    and ck_s not in story_title_match_cks
                    and needle not in ck_s.casefold()
                    and needle not in (summary or "").casefold()
                ):
                    continue
                ct = categories.get(ck_s, "")
                if ct:
                    counts[ct] = counts.get(ct, 0) + 1
                if selected and ct not in selected:
                    continue
                eff_upd = story_upd_by_ck.get(ck_s, str(upd or "")) if story_only else str(upd or "")
                candidates.append((int(rid), ck_s, eff_upd, int(ch_len or 0), int(rich_q or 0), int(raw_len or 0)))

            if sort_key == "chapters":
                candidates.sort(key=lambda x: (-x[3], -x[5], x[2] == "", x[0]))
            elif sort_key == "dialogue":
                candidates.sort(key=lambda x: (-x[4], -x[5], -x[3]))
            elif sort_key == "random":
                s_tag = str(seed_int or 1)
                candidates.sort(key=lambda x: hashlib.md5(f"{s_tag}:{x[1]}".encode("utf-8")).hexdigest())
            elif story_only:
                # For bookshelf, default 'recent' orders by story creation/update timestamp
                candidates.sort(key=lambda x: (x[2], x[0]), reverse=True)

            total = len(candidates)
            page_cands = candidates[off : off + lim]
            ids = [c[0] for c in page_cands]
            order_pos = {c[0]: idx for idx, c in enumerate(page_cands)}

            if counts.get("cn"):
                counts["cn"] += counts.get("cn_studio", 0)
            if ids:
                ph = ",".join("?" * len(ids))
                fetched = uconn.execute(
                    f"SELECT id, canonical_key, chapters_json, summary, updated_at FROM media_chapters WHERE id IN ({ph})",
                    ids,
                ).fetchall()
                rows = sorted(fetched, key=lambda r: order_pos.get(int(r["id"]), 999999))
                keys = [str(r["canonical_key"]) for r in rows]
                story_meta_map = _novel_meta_by_key(uconn, keys)
                for ck, name in uconn.execute(
                    f"SELECT canonical_key, tag_name FROM media_plot_tags WHERE canonical_key IN ({ph}) AND tag_name!=''",
                    keys,
                ):
                    mpt_by_ck.setdefault(str(ck), []).append(str(name))
        cks = [str(r["canonical_key"]) for r in rows]
        meta_map: dict[str, dict[str, Any]] = {}
        if cks:
            with self.db.catalog_db() as cconn:
                ph = ",".join("?" * len(cks))
                for cr in cconn.execute(
                    f"SELECT id, canonical_key, number, title, actors_json, poster_path, fanart_path "
                    f"FROM catalog_items WHERE canonical_key IN ({ph})",
                    tuple(cks),
                ).fetchall():
                    meta_map[str(cr["canonical_key"])] = dict(cr)
        items = []
        for r in rows:
            ck = str(r["canonical_key"])
            m = meta_map.get(ck) or {}
            iid = int(m.get("id") or 0)
            chapters = json.loads(r["chapters_json"] or "[]")
            smeta = story_meta_map.get(ck)
            has_st = bool(smeta)
            signed = sign_fn(iid) if (callable(sign_fn) and iid) else {}
            st_title = ""
            if smeta:
                st_title = str(smeta.get("story_title") or "").strip()
                if not st_title:
                    st_title = _fallback_story_title(m, str(r["summary"] or ""), chapters)
            hook_quote = _extract_chapter_hook_quote(chapters, str(r["summary"] or ""))
            items.append({
                "id": iid,
                "canonical_key": ck,
                "content_type": categories.get(ck, ""),
                "number": str(m.get("number") or ck),
                "title": str(m.get("title") or ""),
                "actors": json.loads(m.get("actors_json") or "[]")[:3],
                "chapter_count": len(chapters),
                "summary": r["summary"] or "",
                "hook_quote": hook_quote,
                "plot_tags": [] if ck in ambiguous else mpt_by_ck.get(ck, []),
                "has_story": has_st,
                "story_title": st_title,
                "story_epigraph": str((smeta or {}).get("story_epigraph") or ""),
                "story_styles": list((smeta or {}).get("styles") or []),
                "story_updated_at": str((smeta or {}).get("story_updated_at") or ""),
                "is_favorite": ck in fav_cks,
                "poster": signed.get("thumb_md", "") if (iid and m.get("poster_path")) else "",
                "fanart": signed.get("fanart", "") if (iid and m.get("fanart_path")) else "",
                "updated_at": str(r["updated_at"]),
            })
        out: dict[str, Any] = {
            "ok": True,
            "items": items,
            "total": total,
            "type_counts": counts,
            "limit": lim,
            "offset": off,
        }
        if include_counts:
            out["story_total"] = story_total
            out["unwritten_total"] = unwritten_total
            out["mood_counts"] = mood_counts
        return out

    def get_chapters_policy(self) -> dict[str, Any]:
        default = {"warm_mode": "on_demand", "offpeak_only": False}
        try:
            with self.db.user_db() as uconn:
                row = uconn.execute("SELECT value_json FROM app_settings WHERE key = 'chapters_backfill_policy'").fetchone()
                if row and row["value_json"]:
                    parsed = json.loads(row["value_json"])
                    if isinstance(parsed, dict):
                        wm = str(parsed.get("warm_mode") or "on_demand")
                        if wm not in ("on_demand", "new_only", "backfill"):
                            wm = "on_demand"
                        return {"warm_mode": wm, "offpeak_only": bool(parsed.get("offpeak_only", False))}
        except Exception:
            pass
        return default

    def save_chapters_policy(self, *, warm_mode: str | None = None, offpeak_only: bool | None = None) -> dict[str, Any]:
        cur = self.get_chapters_policy()
        if warm_mode is not None and warm_mode in ("on_demand", "new_only", "backfill"):
            cur["warm_mode"] = warm_mode
        if offpeak_only is not None:
            cur["offpeak_only"] = bool(offpeak_only)
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES('chapters_backfill_policy', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso()),
            )
        triggered = False
        if llm_gate(self.llm, "plot_split", cur) == "ready" and not self.playback_active():
            result = self.start_chapters_backfill(limit=10, auto_find_subtitles=False, automatic=True)
            triggered = not result.get("already_running") and bool(result.get("total"))
        return {"ok": True, **cur, "triggered": triggered}

    def estimate_chapters_backfill(self, *, limit: int = 20) -> dict[str, Any]:
        lim = max(1, min(200, int(limit or 20)))
        estimate = self._estimate_cache.get_or_create(
            (lim,), lambda: self._estimate_chapters(lim),
            version=self.db.version("catalog_items", "catalog_sources", "watch_later", "media_chapters", "plot_tags", "app_settings"),
        )

        return {**estimate, "idle_stats": idle_stats(self.db)}

    def _chapters_cooldown_keys(self, uconn: Any, *, cooldown_days: int = 7) -> tuple[set[str], set[str], set[str]]:
        """Return (done_ok_cks, permanent_skip_cks, recent_no_sub_cks)."""
        import datetime as _dt

        cutoff = (
            _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=cooldown_days)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        done_ok: set[str] = set()
        no_plot: set[str] = set()
        no_sub_recent: set[str] = set()
        for ck, st, upd in uconn.execute(
            "SELECT canonical_key, status, updated_at FROM media_chapters"
        ).fetchall():
            k = str(ck or "")
            if not k:
                continue
            status = str(st or "")
            if status == "ok":
                done_ok.add(k)
            elif status == "no_plot":
                no_plot.add(k)
            elif status == "no_sub" and str(upd or "") >= cutoff:
                no_sub_recent.add(k)
        return done_ok, no_plot, no_sub_recent

    def _keys_with_known_subtitles(self, uconn: Any, cconn: Any) -> set[str]:
        """Fast DB-only check for items that already have cached or companion subtitles."""
        known: set[str] = set()
        for sql in (
            "SELECT DISTINCT canonical_key FROM subtitle_item",
            "SELECT DISTINCT canonical_key FROM subtitle_owned",
        ):
            try:
                for (ck,) in uconn.execute(sql).fetchall():
                    if ck:
                        known.add(str(ck))
            except Exception:
                pass
        try:
            for (ck,) in cconn.execute(
                "SELECT DISTINCT ci.canonical_key FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE cs.has_external_sub = 1"
            ).fetchall():
                if ck:
                    known.add(str(ck))
        except Exception:
            pass
        return known

    def _estimate_chapters(self, lim: int) -> dict[str, Any]:
        from server.domains.queue_scope import auto_queue_eligible_keys

        eligible_owned = auto_queue_eligible_keys(self.db)
        with self.db.user_db() as uconn:
            done_cks, no_plot_cks, no_sub_recent = self._chapters_cooldown_keys(uconn)
            active_tags = int(
                uconn.execute("SELECT COUNT(*) FROM plot_tags WHERE status IN ('seed', 'custom', 'promoted')").fetchone()[0]
            )
            cand_tags = int(
                uconn.execute("SELECT COUNT(*) FROM plot_tags WHERE status = 'candidate'").fetchone()[0]
            )
        with self.db.catalog_db() as cconn:
            eligible_total = done_eligible = excluded_unowned = no_sub_cooldown = 0
            pending_total = 0
            for ck, ct in cconn.execute("SELECT canonical_key, content_type FROM catalog_items"):
                if not is_auto_plot_split_eligible(ct):
                    continue
                k = str(ck)
                if k not in eligible_owned:
                    excluded_unowned += 1
                    continue
                eligible_total += 1
                if k in done_cks:
                    done_eligible += 1
                elif k in no_plot_cks:
                    continue
                elif k in no_sub_recent:
                    no_sub_cooldown += 1
                else:
                    pending_total += 1
        batch_count = min(lim, pending_total)
        # Typical chapter split consumes ~1,600 tokens (~¥0.002 on DeepSeek/Gemini Flash)
        est_tokens = batch_count * 1600
        est_cny = round(batch_count * 0.002, 3)
        return {
            "ok": True,
            "eligible_total": eligible_total,
            "done_total": done_eligible,
            "pending_total": pending_total,
            "excluded_unowned": excluded_unowned,
            "no_sub_cooldown": no_sub_cooldown,
            "batch_count": batch_count,
            "est_tokens": est_tokens,
            "est_cny": est_cny,
            "active_plot_tags": active_tags,
            "candidate_plot_tags": cand_tags,
            "policy": self.get_chapters_policy(),
        }

    def _chapter_targets(self, limit: int, *, force: bool, automatic: bool):
        from server.domains.queue_scope import auto_queue_eligible_keys

        lim = max(1, min(200, int(limit or 20)))
        eligible_owned = auto_queue_eligible_keys(self.db)

        with self.db.user_db() as uconn:
            if force:
                skip_cks: set[str] = set()
            else:
                done_cks, no_plot_cks, no_sub_recent = self._chapters_cooldown_keys(uconn)
                skip_cks = done_cks | no_plot_cks | no_sub_recent
            with self.db.catalog_db() as cconn:
                known_subs = self._keys_with_known_subtitles(uconn, cconn)
                raw_rows = [
                    (str(ck), str(num or ck))
                    for ck, num, ct in cconn.execute(
                        "SELECT canonical_key, number, content_type FROM catalog_items ORDER BY id DESC"
                    )
                    if is_auto_plot_split_eligible(ct)
                    and (not automatic or (ck in known_subs and catalog_content_type(ct) not in NATIVE_CN_TYPES))
                    and str(ck) in eligible_owned
                    and str(ck) not in skip_cks
                ]
        # Priority: items that already have subtitles first, then owned items needing subtitle lookup
        with_sub_rows = [r for r in raw_rows if r[0] in known_subs]
        without_sub_rows = [r for r in raw_rows if r[0] not in known_subs]
        targets = (with_sub_rows + without_sub_rows)[:lim]
        return targets, known_subs

    def start_chapters_backfill(
        self, *, limit: int = 20, force: bool = False, auto_find_subtitles: bool = True,
        automatic: bool = False, should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Background batch chapter analysis with ownership gate, subtitle-first priority & no_sub cooldown."""
        if not self._chapter_start_lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, **self.get_chapters_backfill_status()}
        try:
            if getattr(self, "_chap_bf_running", False):
                return {"ok": True, "already_running": True, **self.get_chapters_backfill_status()}
            targets, known_subs = self._chapter_targets(limit, force=force, automatic=automatic)
            # A paused model cannot start a new manual batch. Keep the local fallback available.
            if targets and not automatic and self.llm.cfg.paused and self.llm.is_configured("plot_split"):
                reason = "AI 分析已暂停，请先恢复后再启动回填"
                return {"ok": False, "running": False, "total": 0, "done": 0, "ok_count": 0,
                        "skipped": 0, "errors": 0, "error": reason, "last_error": reason}
            self._chap_bf_stop = threading.Event()
            self._chap_bf_running = True
        finally:
            self._chapter_start_lock.release()
        self._chap_bf_state: dict[str, Any] = {
            "running": True,
            "total": 0,
            "done": 0,
            "ok_count": 0,
            "skipped": 0,
            "errors": 0,
            "subtitles_found": 0,
            "current_number": "",
            "current_stage": "准备待拆列表",
            "last_error": "",
            "recent_log": [],
            "started_at": utc_now_iso(),
        }
        self._chap_bf_state["total"] = len(targets)

        def _append_log(line: str) -> None:
            import datetime as _dt
            ts = _dt.datetime.now().strftime("%H:%M:%S")
            logs = self._chap_bf_state.setdefault("recent_log", [])
            logs.append(f"{ts} {line}")
            if len(logs) > 8:
                del logs[:-8]

        def paused() -> bool:
            return (self._chap_bf_stop.is_set() or bool(should_stop and should_stop()) or self.playback_active()
                    or llm_gate(self.llm, "plot_split", self.get_chapters_policy()) != "ready")

        def _run() -> None:
            online_sub_attempts = 0
            max_online_sub_attempts = 8
            try:
                for ck, num in targets:
                    if automatic and paused():
                        self._chap_bf_state["current_stage"] = "已暂停"
                        return
                    if self._chap_bf_stop.is_set():
                        self._chap_bf_state["current_stage"] = "已手动停止"
                        _append_log("已停止剩余任务")
                        break
                    self._chap_bf_state["current_number"] = num
                    tried_sub_fetch = False
                    if auto_find_subtitles and ck not in known_subs:
                        try:
                            cues_now, _sha, _ao = self.load_cues(ck)
                        except Exception:
                            cues_now = []
                        if len(cues_now) < MIN_PLOT_LINES:
                            self._chap_bf_state["current_stage"] = "先查找字幕"
                            got_sub = False
                            try:
                                ext = self.extract_embedded_soft_sub(ck)
                                if ext and ext.get("ok"):
                                    got_sub = True
                                    self._chap_bf_state["subtitles_found"] += 1
                                    _append_log(f"{num} · 已提取内嵌字幕")
                            except Exception:
                                pass
                            if not got_sub and online_sub_attempts < max_online_sub_attempts and not self._chap_bf_stop.is_set():
                                online_sub_attempts += 1
                                tried_sub_fetch = True
                                try:
                                    mres = self.auto_match_one(ck, stop_event=self._chap_bf_stop)
                                    if mres and mres.get("ok") and mres.get("saved"):
                                        got_sub = True
                                        self._chap_bf_state["subtitles_found"] += 1
                                        _append_log(f"{num} · 在线补齐字幕成功")
                                except Exception:
                                    pass
                    self._chap_bf_state["current_stage"] = "读取字幕并拆解章节"
                    try:
                        if automatic:
                            policy = self.get_chapters_policy()
                            res = self.analyze_chapters(ck, ignore_window=not policy["offpeak_only"], should_stop=paused)
                            if res.get("status") == "paused":
                                self._chap_bf_state["current_stage"] = "已暂停"
                                return
                        else:
                            res = self.analyze_chapters(ck, force=force)
                        if res.get("fuse_tripped") or res.get("status") == "fuse_tripped":
                            raise LLMFuseTrippedError("触发额度保护")
                        if res.get("ok") and res.get("status") == "ok":
                            self._chap_bf_state["ok_count"] += 1
                            chap_n = len(res.get("chapters") or [])
                            _append_log(f"{num} · 拆解完成（{chap_n} 个章节）")
                        else:
                            self._chap_bf_state["skipped"] += 1
                            reason = str(res.get("reason") or res.get("message") or "暂无可用字幕")[:32]
                            if tried_sub_fetch and "字幕" in reason:
                                reason = "暂无字幕（已尝试在线匹配）"
                            _append_log(f"{num} · 跳过（{reason}）")
                    except LLMInputTooLargeError:
                        self._chap_bf_state["skipped"] += 1
                        _append_log(f"{num} · 跳过（单部台词过长已跳过）")
                    except LLMFuseTrippedError:
                        self._chap_bf_state.update(fuse_tripped=True, current_stage="触发额度保护已暂停")
                        return
                    except Exception as exc:
                        self._chap_bf_state["errors"] += 1
                        self._chap_bf_state["last_error"] = str(exc)[:160]
                        _append_log(f"{num} · 失败（{str(exc)[:40]}）")
                    self._chap_bf_state["done"] += 1
                if not self._chap_bf_stop.is_set():
                    self._chap_bf_state["current_stage"] = "本批完成"
            finally:
                try:
                    if self._chap_bf_state["ok_count"] > 0 and not self._chap_bf_state.get("fuse_tripped"):
                        from server.ai.idle import clear_track_alert
                        clear_track_alert(self.db, ("chapters",))
                finally:
                    self._chap_bf_state["running"] = False
                    self._chap_bf_state["current_number"] = ""
                    self._chap_bf_running = False

        if should_stop is not None:
            batch = self._chap_bf_state
            _run()
            return {"ok": True, **batch}
        try:
            threading.Thread(target=_run, name="avera-chapters-backfill", daemon=True).start()
        except Exception:
            self._chap_bf_state["running"] = self._chap_bf_running = False
            raise
        return {"ok": True, **self.get_chapters_backfill_status()}

    def stop_chapters_backfill(self) -> dict[str, Any]:
        ev = getattr(self, "_chap_bf_stop", None)
        if ev is not None:
            ev.set()
        return {"ok": True, "stop_requested": True, **self.get_chapters_backfill_status()}

    def get_chapters_backfill_status(self) -> dict[str, Any]:
        st = getattr(self, "_chap_bf_state", None) or {
            "running": False,
            "total": 0,
            "done": 0,
            "ok_count": 0,
            "skipped": 0,
            "errors": 0,
            "current_number": "",
            "current_stage": "",
            "last_error": "",
            "recent_log": [],
        }
        return {"ok": True, **st, "policy": self.get_chapters_policy(), "idle_stats": idle_stats(self.db)}
