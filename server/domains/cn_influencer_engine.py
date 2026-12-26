"""General-purpose CN / Influencer (国产/网黄) Intelligence Engine.

Built from first principles for unstructured UGC / OnlyFans / Twitter / amateur libraries:
1. Universal Noise-Shell Stripper: removes forum uploader tags (`xxx@sis001@`, `2048.cc@`),
   site watermarks (`【U6A6.SU】`, `TG@xxxBOT`), pack/size/date markers (`75P 56V 50.4G`),
   and promotional ad text without destroying embedded creator names.
2. Two-Track Long-Sentence Creator Extraction:
   - Track A (zero-LLM, offline): self-growing dictionary boundary matching, real `@handle`
     extraction, CJK bracket anchors (`『name』`, non-hype `【name】`), role-suffix anchors
     (`福利姬Asuku`, `学生妹delight`, `06年母狗 mini咪妮`), and parent-folder handle/volume detection.
   - Track B (optional LLM batch): sends unique unresolved long folder names in tiny batches
     for 4-way semantic classification (`creator` | `studio` | `compilation` | `ad_or_none`)
     with strict post-validation guardrails.
3. Self-Growing Dictionary Flywheel:
   - Automatically absorbs built-in & external hot-list profiles (`creator_discover_entries`)
     and backfills avatars/bios/tags/aliases onto matching local creators.
   - Persists newly verified/extracted creators into `avera_self_growing_cn` pack so future
     scans recognize them at zero cost.
4. Smart Local Visual Cover & Face Avatar Backfill (STRICT cloud-mount guardrail):
   - Extracts skip-intro sharpest/face-bearing frame as WebP cover for local non-cloud videos
     and crops 1:1 YuNet face avatars for creators still missing portraits.
"""
from __future__ import annotations

import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from PIL import Image

from server.cache import TTLCache
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.creators import (
    CreatorHubService,
    _CLUSTER_STOPWORDS,
    _parse_aliases_json,
    clean_selfie_filename,
)
from server.domains.local_metadata import refresh_local_fts
from server.media.cloud_guard import get_cloud_mount_scope, is_library_cloud_mount, is_path_on_cloud_mount
from server.media.cn_parser import strip_ad_domains, to_simplified_zh
from server.media.fingerprint import extract_skip_intro_previews
from server.scraper.cropper import _get_yunet_detector

_CN_CREATOR_KINDS = ("cn_selfie", "twitter_creator", "onlyfans", "onlyfans_creator", "cn_studio")
_SELF_GROWING_PACK_ID = "avera_self_growing_cn"

# Forum/site/bot @watermarks that must NEVER be mistaken for social handles
_FAKE_AT_RE = re.compile(
    r"(?:^|[\s_\-/])(?:[a-z0-9._-]+\.(?:com|cc|net|org|su|tv|me|xyz|vip|top|icu|cn)|"
    r"auto_create|bei88|sis001|2048|tg|telegram|qq|wechat|vx|wx)@[a-z0-9._\-\u4e00-\u9fff]+",
    re.I,
)
_REAL_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._-])@([A-Za-z][A-Za-z0-9_]{2,26})(?![A-Za-z0-9_])")
_BOT_OR_SITE_HANDLE_RE = re.compile(r"(?:bot$|vipbot|sis001|2048|pornhub|xvideos|onlyfans|twitter|telegram)", re.I)

# Pack / volume / size / date / index noise
_PACK_STAT_RE = re.compile(
    r"(?:[\[【(（]\s*)?(?:\d+\s*[PVGvpg]\s*){1,3}(?:\d+(?:\.\d+)?\s*[GMK]B?)?(?:\s*磁链种子)?(?:\s*[\]】)）])?|"
    r"\b\d+(?:\.\d+)?\s*(?:GB|MB|G|V|P)\b|"
    r"(?:20)?\d{2}[.\-/年]\d{1,2}[.\-/月]\d{0,2}日?",
    re.I,
)
_LEAD_INDEX_RE = re.compile(r"^\s*\d{2,5}\s*[-._、）\)]\s*")
_SITE_BRACKET_RE = re.compile(
    r"[\[【(（][^\]】)）]{1,40}(?:\.(?:com|cc|su|net|org|tv|me|xyz|vip|top|cn|icu)|"
    r"磁链|种子|更新最快|最快更新|AI高清|2K修复|无水|大礼包|完整收藏|全套|合集|75P|56V|50\.4G|181V)[^\]】)）]{0,20}[\]】)）]?",
    re.I,
)

# Promotional spam & non-person compilation signals (universal patterns, not single-user filenames)
_AD_SPAM_RE = re.compile(
    r"(?:扫码添加|客服微信|私房猛药|助勃|增硬|延时不射|无效可退|磁链种子|福利导航|"
    r"澳门赌场|博彩|威尼斯人|成人色游|男人必备|全网网红国产|全网更新最快|最快更新|"
    r"auto_create@|第一弹|且看且珍惜|最近更新|最新更新|国产精品|国产网红|sis001|2048社区|"
    r"度云大泄密|精品泄密|付费群新作|操B打电话|寸止挑战|最强寸止|游戏挑战|极品稀缺|大开眼界|"
    r"^(?:上午|下午)\s*\d*)",
    re.I,
)
_COMPILATION_RE = re.compile(
    r"(?:等\s*\d+\s*[位名个]|多[位名个]女神|全国优质探花|优质探花大?合集|史诗级猎奇|翻车现场|"
    r"调教母狗教材|各种少妇学生妹|社[S死]翻车|AI短剧|大合集.*探花|探花.*大合集|"
    r"强行推倒多个|小伙爱强推)",
    re.I,
)
_HYPE_BRACKET_RE = re.compile(
    r"(?:究极核弹|国产精品|顶级女神|网红摄影|极品航空|空姐女神|史诗级猎奇|强烈推荐|"
    r"极品稀缺|大开眼界|稀缺|寸止|挑战|游戏|"
    r"劲爆|调教大神|度云大泄密|精品泄密|AI高清|AI短剧|最新流出|重磅|免费国产|全网|"
    r"无水福利|VIP|SVIP|完整版|高清|2K|4K|1080P|720P|OnlyFans|Twitter|推特|影片|视频|"
    r"\d+[PVG]|磁链|种子|U\d[A-Z]\d)",
    re.I,
)
_PLOT_SENTENCE_RE = re.compile(
    r"(?:刚刚结婚|偷情记录|被曝光|学校楼道|口交狂吐|扒掉内裤|被爸爸牵着|大鸡巴|精液灌满|"
    r"白浆都跑|撅高高屁股|屁股都抽开|肉便器|爆艹内射|反差学妹|清纯带点野性|精彩绝对引爆)",
    re.I,
)
_ANIME_OR_NON_CREATOR_WORDS = frozenset({
    "海贼", "火影", "三国", "影片", "视频", "合集", "全集", "散片", "流出", "泄密",
    "探花", "国产", "自拍", "网黄", "网红", "福利姬", "私拍", "调教", "母狗", "少妇",
    "学生妹", "女神", "大神", "极品", "反差", "萝莉", "御姐", "人妻", "空姐", "学妹",
    "学姐", "嫩妹", "美女", "小可爱", "小母狗", "国产精品", "国产网红", "最近更新",
    "第一弹", "成人色游", "男人必备", "且看且珍惜", "ai短剧", "4v", "5v", "6v", "7v",
    "v", "p", "mp4", "video", "videos", "onlyfans", "twitter", "fansly", "telegram",
    "sis001", "2048", "burningman", "剧情", "挤奶", "上午", "下午",
})
_ROLE_ANCHOR_RE = re.compile(
    r"(?:福利姬|OnlyFans|onlyfans|推特大神|推特网红|推特女神|推特极品|网黄|博主|学生妹|小?母狗|调教大神|摄影师)"
    r"[\s:：·•\-_]{0,4}"
    r"((?:mini|MINI)[\u4e00-\u9fff]{1,5}|[\u4e00-\u9fff]{1,5}(?:MINI|mini)|"
    r"[\u4e00-\u9fff]{2,4}(?:酱|妹|姐|娘|子)|"
    r"[A-Za-z][A-Za-z0-9_]{3,20})",
)
_ENGLISH_NOISE_TOKENS = frozenset({
    "onlyfans", "twitter", "fansly", "telegram", "video", "videos", "movie", "movies",
    "clip", "clips", "vip", "svip", "pua", "sm", "jk", "ol", "hd", "fhd", "uhd", "ai",
    "mp4", "mkv", "mov", "avi", "raw", "full", "pack", "bundle", "collection", "complete",
    "super", "hot", "sex", "porn", "girl", "girls", "cute", "teen", "cosplay", "cos",
    "selfie", "leaked", "free", "update", "part", "vol", "burningman", "com", "net",
})
_CODE_GARBAGE_RE = re.compile(r"^(?:[A-Z]{4,12}\d{1,2}\.\d{1,2}|\d{2}[A-Z]{2,4}\d{1,3}|\d+[PVG]|[A-Z]{5,}\d{2}\s*\(\d+)$")
_BRACKET_DOUBLE_RE = re.compile(r"『([^『』]{2,32})』")
_BRACKET_SQUARE_RE = re.compile(r"【([^【】]{2,26})】")
_PARENT_HANDLE_DIR_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{3,24})(?:[-_ ](?:20)?\d{2}[.\-_]\d{1,2}(?:[.\-_]\d{1,2})?)$")


def _norm_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip().lstrip("@")
    s = to_simplified_zh(s)
    return re.sub(r"[\s\u3000・･\-_（）()【】『』\[\]]+", "", s).casefold()


def strip_noise_shells(text: str) -> str:
    """Remove forum uploaders, ad domains, volume/size tags, and leading numbering."""
    s = strip_ad_domains(to_simplified_zh(str(text or "").strip()))
    s = _FAKE_AT_RE.sub(" ", s)
    s = _SITE_BRACKET_RE.sub(" ", s)
    s = _LEAD_INDEX_RE.sub("", s)
    s = _PACK_STAT_RE.sub(" ", s)
    s = re.sub(r"[\s]+", " ", s).strip(" -_·•~|｜:：/\\】]）)")
    return s


def is_clean_influencer_name(name: str) -> bool:
    """Strict gatekeeper: only real, readable creator/studio names may enter the Influencer wall."""
    raw = str(name or "").strip()
    if not raw or len(raw) < 2 or len(raw) > 18:
        return False
    if raw.startswith(("【", "[", "(", "（")) or raw.endswith(("【", "[", "(", "（", "】", "]")):
        return False
    if any(ch in raw for ch in ("/", "\\", "\n", "\r", "！", "!", "？", "?", "。", "，", ",", "～", "~", "】")):
        return False
    # Reject unbalanced brackets / parens (e.g. `上午 (349`, `HDGYUSDF12 (3`)
    if raw.count("(") != raw.count(")") or raw.count("（") != raw.count("）") or raw.count("[") != raw.count("]"):
        return False
    if _AD_SPAM_RE.search(raw) or _COMPILATION_RE.search(raw) or _PLOT_SENTENCE_RE.search(raw):
        return False
    if re.search(r"(?:\d+\s*[PVG]\b|\d+\.\d+\s*G|\.(?:com|cc|su|net|org|tv|me|xyz|vip|cn))", raw, re.I):
        return False
    if _CODE_GARBAGE_RE.fullmatch(raw):
        return False
    low = _norm_key(raw)
    if not low or low in _ANIME_OR_NON_CREATOR_WORDS or low in _ENGLISH_NOISE_TOKENS or low in _CLUSTER_STOPWORDS:
        return False
    # Reject multi-clause Chinese sentences (>10 CJK chars with spaces or descriptor stacking)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", raw))
    if cjk_count >= 9:
        return False
    if " " in raw and len(raw.split()) >= 3:
        return False
    if re.fullmatch(r"[\d._\-]+", raw):
        return False
    return True


def extract_influencer_signal(
    rel_path: str,
    title: str = "",
    known_dict: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Track A (zero-LLM) structural extractor across full relative path (parent + child + filename).

    Returns:
        {
          "type": "creator" | "studio" | "compilation" | "ad_or_none" | "unresolved",
          "name": str,
          "platform": str,
          "confidence": "high" | "medium" | "low",
          "proof": str,
        }
    """
    raw_path = str(rel_path or "").replace("\\", "/").strip("/")
    parts = [p.strip() for p in raw_path.split("/") if p.strip()]
    dirs = parts[:-1] if len(parts) > 1 else []
    stem = Path(parts[-1]).stem if parts else str(title or "").strip()
    full_raw = " / ".join([*dirs, stem, str(title or "")])
    full_simp = to_simplified_zh(full_raw)
    platform = (
        "onlyfans" if re.search(r"\bonlyfans\b", full_raw, re.I)
        else "twitter" if re.search(r"推特|twitter|@[a-z]", full_raw, re.I)
        else ""
    )

    # 0) Check self-growing dictionary FIRST (longest match wins across clean tokens/substrings)
    if known_dict:
        cleaned_full_norm = _norm_key(strip_noise_shells(full_raw))
        # Also test exact directory/bracket tokens so short names don't false-match inside random words
        token_pool = []
        for seg in [*dirs, stem]:
            token_pool.append(_norm_key(seg))
            token_pool.append(_norm_key(strip_noise_shells(seg)))
            for m in _BRACKET_DOUBLE_RE.finditer(seg):
                token_pool.append(_norm_key(m.group(1)))
            for m in _BRACKET_SQUARE_RE.finditer(seg):
                token_pool.append(_norm_key(m.group(1)))
            for m in _REAL_HANDLE_RE.finditer(strip_noise_shells(seg)):
                token_pool.append(_norm_key(m.group(1)))
        token_set = {t for t in token_pool if len(t) >= 2}
        # Exact token match first
        for tk in sorted(token_set, key=len, reverse=True):
            if tk in known_dict:
                cname, ckind = known_dict[tk]
                return {"type": "studio" if ckind == "cn_studio" else "creator", "name": cname, "platform": platform, "confidence": "high", "proof": "dictionary_exact"}
        # Substring match only for sufficiently distinctive dictionary keys (len >= 4 or CJK len >= 3)
        for dk in sorted(known_dict.keys(), key=len, reverse=True):
            is_cjk = bool(re.search(r"[\u4e00-\u9fff]", dk))
            if (is_cjk and len(dk) >= 3) or (not is_cjk and len(dk) >= 5):
                if dk in cleaned_full_norm:
                    cname, ckind = known_dict[dk]
                    return {"type": "studio" if ckind == "cn_studio" else "creator", "name": cname, "platform": platform, "confidence": "high", "proof": "dictionary_substr"}

    # 1) Hard compilation / pure ad-spam checks (except when a clear creator handle is present in parent/path)
    dir_blob = " ".join(dirs) if dirs else stem
    if _COMPILATION_RE.search(to_simplified_zh(dir_blob)):
        return {"type": "compilation", "name": "", "platform": platform, "confidence": "high", "proof": "compilation_pattern"}

    # 2) Real social @handle after stripping forum/bot @watermarks
    stripped_dirs = [strip_noise_shells(d) for d in dirs]
    for seg in [*stripped_dirs, strip_noise_shells(stem)]:
        for m in _REAL_HANDLE_RE.finditer(seg):
            handle = m.group(1).strip()
            if not _BOT_OR_SITE_HANDLE_RE.search(handle) and handle.lower() not in _ENGLISH_NOISE_TOKENS and is_clean_influencer_name(handle):
                return {"type": "creator", "name": handle, "platform": platform or "twitter", "confidence": "high", "proof": "at_handle"}

    # 3) Parent folder clean handle + date prefix (e.g. `delight_0077-23.8.24`)
    for d in dirs:
        pm = _PARENT_HANDLE_DIR_RE.fullmatch(d.strip())
        if pm:
            cand = pm.group(1).strip()
            if cand.lower() not in _ENGLISH_NOISE_TOKENS and not _CODE_GARBAGE_RE.fullmatch(cand) and is_clean_influencer_name(cand):
                return {"type": "creator", "name": cand, "platform": platform or "onlyfans", "confidence": "high", "proof": "parent_handle_dir"}

    # 4) CJK『...』bracket anchor (very common on Chinese UGC packs: 『小宅酱』, 『宝马神』, 『AKAGUCCI7』, 『悠悠』)
    for d in dirs:
        for m in _BRACKET_DOUBLE_RE.finditer(d):
            inner = to_simplified_zh(m.group(1).strip())
            if is_clean_influencer_name(inner):
                return {"type": "creator", "name": inner, "platform": platform, "confidence": "high", "proof": "double_corner_bracket"}

    # 5) Non-hype【...】bracket anchor (skips 【究极核弹】【国产精品】, hits 【ChloePussy69】【罗利布林】【咪妮】【oOooo】)
    for d in dirs:
        for m in _BRACKET_SQUARE_RE.finditer(d):
            inner = to_simplified_zh(m.group(1).strip())
            if _HYPE_BRACKET_RE.search(inner):
                continue
            if is_clean_influencer_name(inner):
                return {"type": "creator", "name": inner, "platform": platform, "confidence": "high", "proof": "square_bracket"}

    # 6) Role-suffix anchor inside long Chinese sentence (e.g. `福利姬Asuku`, `学生妹delight`, `06年母狗 mini咪妮`)
    for d in dirs:
        simp_d = strip_noise_shells(d)
        for m in _ROLE_ANCHOR_RE.finditer(simp_d):
            cand = m.group(1).strip()
            if cand.lower() in _ENGLISH_NOISE_TOKENS:
                continue
            if is_clean_influencer_name(cand):
                return {"type": "creator", "name": cand, "platform": platform, "confidence": "medium", "proof": "role_anchor"}

    # 7) Clean short folder name (e.g. `柚子猫`, `小橘娘`, `LovELolita7`, `91D先生`, `瘦子`)
    for d in reversed(dirs):
        cleaned = strip_noise_shells(d)
        if is_clean_influencer_name(cleaned):
            # Ignore generic numbered folders like `v`, `part1`, `deer01` only if pure generic; keep distinctive ones
            if not re.fullmatch(r"(?:cd|disc|part|vol|v|p)\d*", cleaned, re.I):
                return {"type": "creator", "name": cleaned, "platform": platform, "confidence": "medium", "proof": "clean_short_dir"}

    # 8) Pure ad / plot sentence without any creator anchor
    if _AD_SPAM_RE.search(full_simp) or _PLOT_SENTENCE_RE.search(full_simp):
        return {"type": "ad_or_none", "name": "", "platform": platform, "confidence": "high", "proof": "ad_or_plot"}

    return {"type": "unresolved", "name": "", "platform": platform, "confidence": "low", "proof": "none"}


def _pick_best_frame_as_cover(frame_paths: list[Path], out_path: Path) -> bool:
    """Pick the clearest face-bearing (or sharpest non-black) preview frame and save as 16:9/original WebP cover."""
    det = _get_yunet_detector()
    best_im: Image.Image | None = None
    best_score = -1.0

    for fp in frame_paths:
        if not fp.is_file():
            continue
        try:
            with Image.open(fp) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                if w < 120 or h < 90:
                    continue
                # Quick brightness/variance check to reject solid black/white frames
                small = rgb.resize((64, 36))
                px = list(small.getdata())
                lum = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in px]
                mean_l = sum(lum) / len(lum)
                if mean_l < 14 or mean_l > 245:
                    continue
                var_l = sum((v - mean_l) ** 2 for v in lum) / len(lum)
                score = min(var_l / 2500.0, 1.0)
                if det is not None:
                    try:
                        import cv2
                        import numpy as np

                        bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
                        det.setInputSize((w, h))
                        _, faces = det.detect(bgr)
                        if faces is not None and len(faces) > 0:
                            top_face = max(faces, key=lambda f: float(f[-1]) * float(f[2]) * float(f[3]))
                            conf = float(top_face[-1])
                            if conf >= 0.55:
                                score += 2.0 + conf
                    except Exception:
                        pass
                if score > best_score:
                    best_score = score
                    best_im = rgb.copy()
        except Exception:
            continue

    if best_im is None:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Resize down to max 960px wide for fast Web loading while keeping crispness
    if best_im.width > 960:
        nh = max(1, int(best_im.height * 960 / best_im.width))
        best_im = best_im.resize((960, nh), Image.Resampling.LANCZOS)
    best_im.save(out_path, format="WEBP", quality=84, method=4)
    return out_path.is_file() and out_path.stat().st_size > 1024


class CnInfluencerEngine:
    """Two-track CN/Influencer extraction, self-growing dictionary, and local visual backfill."""

    def __init__(
        self,
        db: DatabaseManager,
        creators: CreatorHubService,
        *,
        creator_enrichment: Any | None = None,
        llm_core: Any | None = None,
        assets_dir: Path | None = None,
    ) -> None:
        self.db = db
        self._feed_cache = TTLCache(60, 32)
        self.creators = creators
        self.creator_enrichment = creator_enrichment
        self.llm_core = llm_core
        self.assets_dir = Path(assets_dir) if assets_dir is not None else db.backups_dir.parent / "assets"

    def _build_self_growing_dictionary(self) -> tuple[dict[str, tuple[str, str]], list[dict[str, Any]]]:
        """Build unified lookup from confirmed local creators + active discover entries (built-in & hot lists)."""
        lookup: dict[str, tuple[str, str]] = {}
        discover_rows: list[dict[str, Any]] = []

        # 1) Active discover entries (hot lists / plugins / curated)
        with self.db.user_db() as uconn:
            for r in uconn.execute(
                "SELECT canonical_name, kind, aliases_json, handles_json, avatar_url, bio, platform, style_tags_json "
                "FROM creator_discover_entries WHERE dismissed = 0"
            ).fetchall():
                d = dict(r)
                cname = str(d["canonical_name"] or "").strip()
                ckind = str(d["kind"] or "cn_selfie")
                if not cname:
                    continue
                discover_rows.append(d)
                terms = [cname, *_parse_aliases_json(d.get("aliases_json")), *_parse_aliases_json(d.get("handles_json"))]
                for t in terms:
                    k = _norm_key(t)
                    if len(k) >= 2 and k not in _ANIME_OR_NON_CREATOR_WORDS:
                        lookup.setdefault(k, (cname, ckind))

        # 2) Clean local creators take precedence for canonical display spelling
        with self.db.catalog_db() as cconn:
            for r in cconn.execute(
                "SELECT canonical_name, creator_kind, aliases_json, social_handle "
                "FROM actors WHERE creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio')"
            ).fetchall():
                cname = str(r["canonical_name"] or "").strip()
                if not is_clean_influencer_name(cname):
                    continue
                ckind = str(r["creator_kind"] or "cn_selfie")
                terms = [cname, *_parse_aliases_json(r["aliases_json"]), str(r["social_handle"] or "").strip()]
                for t in terms:
                    k = _norm_key(t)
                    if len(k) >= 2 and k not in _ANIME_OR_NON_CREATOR_WORDS:
                        lookup[k] = (cname, ckind)

        return lookup, discover_rows

    def sync_discover_into_local_creators(self, *, dry_run: bool = False) -> int:
        """Backfill avatars, aliases, handles, platform, bio, and tags from discover entries onto matching local creators."""
        _, discover_rows = self._build_self_growing_dictionary()
        if not discover_rows:
            return 0
        disc_by_term: dict[str, dict[str, Any]] = {}
        for d in discover_rows:
            terms = [d["canonical_name"], *_parse_aliases_json(d.get("aliases_json")), *_parse_aliases_json(d.get("handles_json"))]
            for t in terms:
                k = _norm_key(t)
                if len(k) >= 2:
                    prev = disc_by_term.get(k)
                    if prev is None or (not str(prev.get("avatar_url") or "").strip() and str(d.get("avatar_url") or "").strip()):
                        disc_by_term[k] = d

        updated = 0
        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT * FROM actors WHERE creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio')"
            ).fetchall()
            for r in rows:
                terms = [str(r["canonical_name"] or ""), *_parse_aliases_json(r["aliases_json"]), str(r["social_handle"] or "")]
                matched = next((disc_by_term[_norm_key(t)] for t in terms if _norm_key(t) in disc_by_term), None)
                if not matched:
                    continue
                locks = set(_parse_aliases_json(r["locked_fields_json"]))
                cur_av = str(r["avatar_path"] or "").strip()
                new_av = cur_av
                if not cur_av and "avatar_path" not in locks and str(matched.get("avatar_url") or "").strip():
                    new_av = str(matched["avatar_url"]).strip()
                cur_al = _parse_aliases_json(r["aliases_json"])
                extra_al = [
                    x for x in [matched["canonical_name"], *_parse_aliases_json(matched.get("aliases_json"))]
                    if x and _norm_key(x) != _norm_key(r["canonical_name"])
                ]
                new_al = cur_al if locks & {"aliases", "aliases_json"} else list(dict.fromkeys([*cur_al, *extra_al]))
                cur_plat = str(r["platform"] or "").strip()
                new_plat = cur_plat or ("" if "platform" in locks else str(matched.get("platform") or "").strip())
                cur_sh = str(r["social_handle"] or "").strip()
                m_handles = _parse_aliases_json(matched.get("handles_json"))
                new_sh = cur_sh or ("" if "social_handle" in locks else (m_handles[0] if m_handles else ""))
                cur_tags = _parse_aliases_json(r["tags_json"])
                m_tags = _parse_aliases_json(matched.get("style_tags_json"))
                new_tags = cur_tags if "tags" in locks else list(dict.fromkeys([*cur_tags, *m_tags]))[:16]
                cur_bio = json.loads(str(r["bio_json"] or "{}")) if r["bio_json"] else {}
                new_bio = dict(cur_bio) if isinstance(cur_bio, dict) else {}
                if not (locks & {"bio", "bio_json"}) and not str(new_bio.get("bio") or new_bio.get("overview") or "").strip():
                    if str(matched.get("bio") or "").strip():
                        new_bio["bio"] = str(matched["bio"]).strip()

                changed = (
                    new_av != cur_av
                    or new_al != cur_al
                    or new_plat != cur_plat
                    or new_sh != cur_sh
                    or new_tags != cur_tags
                    or new_bio != cur_bio
                )
                if changed:
                    updated += 1
                    if not dry_run:
                        cconn.execute(
                            "UPDATE actors SET avatar_path=?, aliases_json=?, platform=?, social_handle=?, tags_json=?, bio_json=?, updated_at=? WHERE id=?",
                            (
                                new_av,
                                json.dumps(new_al, ensure_ascii=False),
                                new_plat,
                                new_sh,
                                json.dumps(new_tags, ensure_ascii=False),
                                json.dumps(new_bio, ensure_ascii=False),
                                now,
                                int(r["id"]),
                            ),
                        )
        return updated

    def _classify_folders_with_llm(self, folder_names: list[str]) -> dict[str, dict[str, Any]]:
        """Track B: Batch-classify unresolved long folder names via configured LLM with strict post-validation."""
        if not folder_names or self.llm_core is None:
            return {}
        task_type = ""
        for cand_slot in ("metadata_translate", "chat", "translate"):
            try:
                if self.llm_core.is_configured(cand_slot):
                    task_type = cand_slot
                    break
            except Exception:
                continue
        if not task_type:
            return {}

        results: dict[str, dict[str, Any]] = {}
        sys_prompt = (
            "你是成人国产自拍/OnlyFans/Twitter 媒体库的目录清洗分类器。请严格输出 JSON 数组，不要输出任何额外文字。\n"
            "对输入的每个目录名，判断它属于以下 4 类之一：\n"
            "- creator: 明确指向单个博主/网黄/福利姬（抽出最干净简短的艺名或账号，如 delight、Asuku、小宅酱、咪妮MINI）\n"
            "- studio: 明确指向固定厂牌或探花系列（如 91D先生、瘦子探花、麻豆传媒）\n"
            "- compilation: 多人合集、主题大礼包、猎奇/翻车/探花杂烩（name 留空）\n"
            "- ad_or_none: 广告水印、纯剧情描述、无明确博主名（name 留空）\n"
            '输出格式：[{"idx":0,"type":"creator","name":"干净名字","aliases":[],"platform":"onlyfans|twitter|cn","tags":[]}]'
        )
        batch_size = 28
        for start in range(0, min(len(folder_names), 84), batch_size):
            chunk = folder_names[start : start + batch_size]
            lines = [f"{i}: {name[:110]}" for i, name in enumerate(chunk)]
            try:
                resp = self.llm_core.chat_complete(
                    sys_prompt,
                    "请分类以下目录名：\n" + "\n".join(lines),
                    task_type=task_type,
                    max_tokens=1600,
                    ignore_window=True,
                )
                content = str((resp or {}).get("content") or (resp or {}).get("text") or "").strip()
                m = re.search(r"\[[\s\S]*\]", content)
                if not m:
                    continue
                arr = json.loads(m.group(0))
                if not isinstance(arr, list):
                    continue
                for entry in arr:
                    if not isinstance(entry, dict):
                        continue
                    idx = entry.get("idx")
                    if not isinstance(idx, int) or not 0 <= idx < len(chunk):
                        continue
                    etype = str(entry.get("type") or "ad_or_none").strip().lower()
                    ename = str(entry.get("name") or "").strip()
                    if etype in ("creator", "studio"):
                        if not is_clean_influencer_name(ename):
                            continue
                        results[chunk[idx]] = {
                            "type": etype,
                            "name": ename,
                            "aliases": [str(a).strip() for a in (entry.get("aliases") or []) if is_clean_influencer_name(str(a))],
                            "platform": str(entry.get("platform") or "").strip()[:24],
                            "tags": [str(t).strip() for t in (entry.get("tags") or []) if isinstance(t, str) and 1 <= len(t.strip()) <= 12][:6],
                            "proof": "llm_semantic",
                        }
                    elif etype in ("compilation", "ad_or_none"):
                        results[chunk[idx]] = {"type": etype, "name": "", "proof": "llm_semantic"}
            except Exception:
                continue
        return results

    def _ensure_creator(self, cconn: Any, name: str, *, creator_kind: str = "cn_selfie", platform: str = "", aliases: list[str] | None = None, tags: list[str] | None = None, now: str = "") -> int:
        now = now or utc_now_iso()
        norm_target = _norm_key(name)
        existing = cconn.execute("SELECT * FROM actors WHERE canonical_name = ?", (name,)).fetchone()
        if not existing:
            for r in cconn.execute(
                "SELECT * FROM actors WHERE creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio')"
            ).fetchall():
                all_t = [r["canonical_name"], *_parse_aliases_json(r["aliases_json"]), str(r["social_handle"] or "")]
                if any(_norm_key(t) == norm_target for t in all_t if t):
                    existing = r
                    break
        if existing:
            aid = int(existing["id"])
            locks = set(_parse_aliases_json(existing["locked_fields_json"]))
            cur_al = _parse_aliases_json(existing["aliases_json"])
            new_al = cur_al if locks & {"aliases", "aliases_json"} else list(dict.fromkeys([
                *cur_al,
                *(a for a in (aliases or []) if a and _norm_key(a) != _norm_key(existing["canonical_name"])),
                *([name] if _norm_key(name) != _norm_key(existing["canonical_name"]) else []),
            ]))
            cur_tags = _parse_aliases_json(existing["tags_json"])
            new_tags = cur_tags if "tags" in locks else list(dict.fromkeys([*cur_tags, *(tags or [])]))[:16]
            new_plat = str(existing["platform"] or "") or ("" if "platform" in locks else platform)
            if new_al != cur_al or new_tags != cur_tags or new_plat != str(existing["platform"] or ""):
                cconn.execute(
                    "UPDATE actors SET aliases_json=?, tags_json=?, platform=?, updated_at=? WHERE id=?",
                    (json.dumps(new_al, ensure_ascii=False), json.dumps(new_tags, ensure_ascii=False), new_plat, now, aid),
                )
            return aid
        cconn.execute(
            "INSERT INTO actors(canonical_name, aliases_json, creator_kind, platform, tags_json, auto_match_enabled, profile_source, confidence, updated_at) "
            "VALUES(?,?,?,?,?,1,'cn_engine','high',?)",
            (
                name,
                json.dumps([a for a in (aliases or []) if _norm_key(a) != norm_target], ensure_ascii=False),
                creator_kind,
                platform,
                json.dumps((tags or [])[:16], ensure_ascii=False),
                now,
            ),
        )
        return int(cconn.execute("SELECT id FROM actors WHERE canonical_name=?", (name,)).fetchone()[0])

    def _merge_cn_creator_pair(self, cconn: Any, src_id: int, dst_id: int, now: str) -> int:
        """Losslessly merge a variant CN creator into its canonical target in catalog.db."""
        if src_id == dst_id:
            return 0
        srow = cconn.execute("SELECT * FROM actors WHERE id=?", (src_id,)).fetchone()
        drow = cconn.execute("SELECT * FROM actors WHERE id=?", (dst_id,)).fetchone()
        if not srow or not drow:
            return 0
        src_name = str(srow["canonical_name"])
        dst_name = str(drow["canonical_name"])
        moved = 0
        item_ids = [int(r[0]) for r in cconn.execute("SELECT item_id FROM item_actors WHERE actor_id=?", (src_id,)).fetchall()]
        for iid in item_ids:
            cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, dst_id))
            frow = cconn.execute("SELECT actors_json, locked_fields_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
            if frow and not ({"actors", "actors_json"} & set(_parse_aliases_json(frow["locked_fields_json"]))):
                acts = _parse_aliases_json(frow["actors_json"])
                new_acts = list(dict.fromkeys(dst_name if a == src_name else a for a in acts))
                if dst_name not in new_acts:
                    new_acts.append(dst_name)
                cconn.execute("UPDATE catalog_items SET actors_json=?, updated_at=? WHERE id=?", (json.dumps(new_acts, ensure_ascii=False), now, iid))
                refresh_local_fts(cconn, iid)
            moved += 1
        d_al = _parse_aliases_json(drow["aliases_json"])
        s_al = _parse_aliases_json(srow["aliases_json"])
        merged_al = list(dict.fromkeys([
            *d_al,
            *([src_name] if is_clean_influencer_name(src_name) and _norm_key(src_name) != _norm_key(dst_name) else []),
            *(a for a in s_al if is_clean_influencer_name(a) and _norm_key(a) != _norm_key(dst_name)),
        ]))
        new_av = str(drow["avatar_path"] or "") or str(srow["avatar_path"] or "")
        cconn.execute(
            "UPDATE actors SET aliases_json=?, avatar_path=?, updated_at=? WHERE id=?",
            (json.dumps(merged_al, ensure_ascii=False), new_av, now, dst_id),
        )
        cconn.execute("DELETE FROM actors WHERE id=?", (src_id,))
        return moved

    def _unlink_and_drop_garbage_actor(self, cconn: Any, actor_id: int, actor_name: str, *, block_token: bool, now: str) -> int:
        """Detach items from a garbage pseudo-creator (NEVER deleting videos!) and remove the fake actor row."""
        item_ids = [int(r[0]) for r in cconn.execute("SELECT item_id FROM item_actors WHERE actor_id=?", (actor_id,)).fetchall()]
        for iid in item_ids:
            cconn.execute("DELETE FROM item_actors WHERE item_id=? AND actor_id=?", (iid, actor_id))
            frow = cconn.execute("SELECT actors_json, locked_fields_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
            if frow and not ({"actors", "actors_json"} & set(_parse_aliases_json(frow["locked_fields_json"]))):
                acts = [a for a in _parse_aliases_json(frow["actors_json"]) if a != actor_name]
                cconn.execute("UPDATE catalog_items SET actors_json=?, updated_at=? WHERE id=?", (json.dumps(acts, ensure_ascii=False), now, iid))
                refresh_local_fts(cconn, iid)
        cconn.execute("DELETE FROM actors WHERE id=?", (actor_id,))
        if block_token and actor_name:
            cconn.execute(
                "INSERT OR IGNORE INTO creator_blocklist(token_norm, reason, created_at) VALUES(?, 'cn_engine_noise', ?)",
                (actor_name.strip().lower(), now),
            )
        return len(item_ids)

    def _backfill_local_visuals(self, *, limit: int = 200) -> dict[str, int]:
        """Generate crisp skip-intro local covers & YuNet face avatars for local non-cloud CN/Influencer media."""
        covers_generated = 0
        avatars_generated = 0
        now = utc_now_iso()
        mounted, cloud_roots = get_cloud_mount_scope(self.db)
        tmp_dir = self.assets_dir / "vhash_previews"
        cover_dir = self.assets_dir / "cn_covers"

        with self.db.catalog_db() as cconn:
            # Prioritize items belonging to real creators first, then unassigned items
            rows = cconn.execute(
                "SELECT ci.id, ci.canonical_key, cs.file_path, cs.library_key, cs.duration_sec, cs.is_strm, "
                "EXISTS(SELECT 1 FROM item_actors ia WHERE ia.item_id = ci.id) AS has_creator "
                "FROM catalog_items ci "
                "JOIN catalog_sources cs ON cs.item_id = ci.id "
                "WHERE ci.content_type IN ('cn_selfie','cn_studio') "
                "AND coalesce(trim(ci.poster_path),'') = '' AND coalesce(trim(ci.fanart_path),'') = '' "
                "AND cs.is_online = 1 AND cs.is_strm = 0 AND cs.file_path != '' "
                "GROUP BY ci.id ORDER BY has_creator DESC, cs.duration_sec DESC, ci.id DESC LIMIT ?",
                (max(1, int(limit)) * 2,),
            ).fetchall()

        lib_cloud_cache: dict[str, bool] = {}
        processed = 0
        for r in rows:
            if processed >= limit:
                break
            lk = str(r["library_key"] or "")
            fp_str = str(r["file_path"] or "")
            if lk not in lib_cloud_cache:
                lib_cloud_cache[lk] = (lk in mounted) or is_library_cloud_mount(self.db, lk)
            if lib_cloud_cache[lk] or is_path_on_cloud_mount(fp_str, cloud_roots):
                continue
            fp = Path(fp_str)
            if not fp.is_file() or fp.suffix.lower() == ".strm":
                continue
            processed += 1
            iid = int(r["id"])
            out_cover = cover_dir / f"cn_cover_{iid}.webp"
            if not out_cover.is_file():
                frames = extract_skip_intro_previews(
                    fp,
                    tmp_dir,
                    key_prefix=f"cn_{iid}",
                    duration_sec=int(r["duration_sec"] or 0),
                    count=4,
                )
                frame_paths = [Path(g) for g in frames]
                try:
                    if not frame_paths or not _pick_best_frame_as_cover(frame_paths, out_cover):
                        continue
                finally:
                    for fp_tmp in frame_paths:
                        try:
                            fp_tmp.unlink(missing_ok=True)
                        except OSError:
                            pass
            if out_cover.is_file():
                with self.db.catalog_db() as cconn:
                    cconn.execute(
                        "UPDATE catalog_items SET poster_path=?, updated_at=? WHERE id=? AND coalesce(trim(poster_path),'')=''",
                        (str(out_cover), now, iid),
                    )
                covers_generated += 1

        # Now extract 1:1 YuNet face avatars for clean CN creators still missing avatars
        # (including zero-cloud-IO cached_stills already extracted locally for cloud-mounted items!)
        from server.domains.creator_enrichment import _extract_best_face_avatar
        from server.domains.library_art import cached_stills

        with self.db.catalog_db() as cconn:
            missing_av_ids = [
                int(r[0])
                for r in cconn.execute(
                    "SELECT a.id FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                    "WHERE a.creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio') "
                    "AND coalesce(trim(a.avatar_path),'') = '' "
                    "GROUP BY a.id ORDER BY COUNT(DISTINCT ia.item_id) DESC LIMIT 80"
                ).fetchall()
            ]
        for aid in missing_av_ids:
            try:
                done = False
                if self.creator_enrichment is not None and hasattr(self.creator_enrichment, "auto_extract_creator_avatar"):
                    res = self.creator_enrichment.auto_extract_creator_avatar(aid)
                    if isinstance(res, dict) and res.get("ok") and not res.get("skipped") and res.get("avatar_path"):
                        avatars_generated += 1
                        done = True
                if not done:
                    # Zero-cloud-IO cached_stills fallback: crop face from locally cached cloud/local stills!
                    with self.db.catalog_db() as cconn:
                        item_ids = [
                            int(r[0])
                            for r in cconn.execute(
                                "SELECT item_id FROM item_actors WHERE actor_id=? ORDER BY item_id DESC LIMIT 20",
                                (aid,),
                            ).fetchall()
                        ]
                    stills_map = cached_stills(self.db, item_ids) if item_ids else {}
                    frame_paths = [Path(p) for p in stills_map.values() if p and Path(p).is_file()]
                    if frame_paths:
                        out_av = self.assets_dir / "creator_avatars" / f"creator_avatar_{aid}.webp"
                        if _extract_best_face_avatar(frame_paths[:8], out_av):
                            with self.db.catalog_db() as cconn:
                                cconn.execute(
                                    "UPDATE actors SET avatar_path=?, updated_at=? WHERE id=? AND coalesce(trim(avatar_path),'')=''",
                                    (str(out_av), now, aid),
                                )
                            avatars_generated += 1
            except Exception:
                continue

        return {"covers_generated": covers_generated, "avatars_generated": avatars_generated}

    def _record_self_growing_pack(self) -> int:
        """Persist current verified CN/Influencer dictionary count into creator_packs for visibility & export."""
        now = utc_now_iso()
        with self.db.catalog_db() as cconn:
            cnt = int(
                cconn.execute(
                    "SELECT COUNT(*) FROM actors WHERE creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio')"
                ).fetchone()[0]
            )
            cconn.execute(
                "INSERT INTO creator_packs(pack_id, name, source_url, pack_format, entry_count, enabled, last_synced_at, created_at, updated_at) "
                "VALUES(?, '自进化国产/网黄词典', '', 'avera_v1', ?, 1, ?, ?, ?) "
                "ON CONFLICT(pack_id) DO UPDATE SET entry_count=excluded.entry_count, last_synced_at=excluded.last_synced_at, updated_at=excluded.updated_at",
                (_SELF_GROWING_PACK_ID, cnt, now, now, now),
            )
        return cnt

    def reorganize_cn_influencers(
        self,
        *,
        dry_run: bool = False,
        use_llm: bool = True,
        backfill_visuals: bool = True,
        visual_limit: int = 200,
    ) -> dict[str, Any]:
        """Full zero-config reorganization for CN/Influencer libraries (works on any user's NAS)."""
        now = utc_now_iso()
        discover_synced = self.sync_discover_into_local_creators(dry_run=dry_run)
        known_dict, _ = self._build_self_growing_dictionary()

        removed_garbage: list[dict[str, Any]] = []
        rescued_creators: list[dict[str, Any]] = []
        merged_variants: list[dict[str, Any]] = []

        # Collect all dirty existing CN actors + unassigned folders
        with self.db.catalog_db() as cconn:
            cn_actors = [
                dict(r)
                for r in cconn.execute(
                    "SELECT * FROM actors WHERE creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio') ORDER BY id ASC"
                ).fetchall()
            ]
            dirty_actors = []
            for a in cn_actors:
                locks = set(_parse_aliases_json(a.get("locked_fields_json")))
                if locks & {"canonical_name", "name"}:
                    continue
                if not is_clean_influencer_name(str(a["canonical_name"] or "")):
                    dirty_actors.append(a)

            # Map dirty actor -> sample rel_paths & item_ids
            dirty_paths: dict[int, list[tuple[int, str, str]]] = {}
            for a in dirty_actors:
                aid = int(a["id"])
                rows = cconn.execute(
                    "SELECT DISTINCT ci.id, coalesce(cs.rel_path, cs.file_path, '') AS rp, ci.title "
                    "FROM item_actors ia JOIN catalog_items ci ON ci.id = ia.item_id "
                    "LEFT JOIN catalog_sources cs ON cs.item_id = ci.id WHERE ia.actor_id = ?",
                    (aid,),
                ).fetchall()
                dirty_paths[aid] = [(int(r["id"]), str(r["rp"] or ""), str(r["title"] or "")) for r in rows]

            # Also gather unassigned cn_selfie top folders (with >= 2 items) so we rescue missed creators like Asuku!
            unassigned_rows = cconn.execute(
                "SELECT ci.id, coalesce(cs.rel_path, cs.file_path, '') AS rp, ci.title "
                "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id = ci.id "
                "LEFT JOIN item_actors ia ON ia.item_id = ci.id "
                "WHERE ia.item_id IS NULL AND ci.content_type IN ('cn_selfie','cn_studio')"
            ).fetchall()

        # Run Track A across dirty actors & unassigned folders; collect unresolved folders for Track B LLM!
        folder_items: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
        for r in unassigned_rows:
            rp = str(r["rp"] or "").replace("\\", "/").strip("/")
            top_dir = rp.split("/", 1)[0] if "/" in rp else ""
            if top_dir:
                folder_items[top_dir].append((int(r["id"]), rp, str(r["title"] or "")))

        dirty_decisions: dict[int, dict[str, Any]] = {}
        unresolved_folders: list[str] = []
        unresolved_dirty_map: dict[str, int] = {}

        for a in dirty_actors:
            aid = int(a["id"])
            samples = dirty_paths.get(aid) or []
            votes: Counter[tuple[str, str, str]] = Counter()
            for _, rp, ttl in samples[:8]:
                sig = extract_influencer_signal(rp, ttl, known_dict)
                if sig["type"] in ("creator", "studio") and sig["name"]:
                    votes[(sig["type"], sig["name"], sig["platform"])] += 1
                elif sig["type"] in ("compilation", "ad_or_none"):
                    votes[(sig["type"], "", "")] += 1
            if votes:
                (vtype, vname, vplat), _ = votes.most_common(1)[0]
                dirty_decisions[aid] = {"type": vtype, "name": vname, "platform": vplat, "proof": "track_a"}
            else:
                # Candidate for Track B LLM
                rep = str(a["canonical_name"] or "")
                if samples and "/" in samples[0][1].replace("\\", "/"):
                    rep = samples[0][1].replace("\\", "/").split("/", 1)[0]
                unresolved_folders.append(rep)
                unresolved_dirty_map[rep] = aid

        unassigned_decisions: dict[str, dict[str, Any]] = {}
        for folder, items in folder_items.items():
            if len(items) < 2:
                continue
            sig = extract_influencer_signal(items[0][1], items[0][2], known_dict)
            if sig["type"] in ("creator", "studio") and sig["name"]:
                unassigned_decisions[folder] = sig
            elif sig["type"] == "unresolved":
                unresolved_folders.append(folder)

        if use_llm and unresolved_folders:
            llm_out = self._classify_folders_with_llm(list(dict.fromkeys(unresolved_folders)))
            for folder, dec in llm_out.items():
                if folder in unresolved_dirty_map:
                    dirty_decisions[unresolved_dirty_map[folder]] = dec
                if folder in folder_items and dec.get("type") in ("creator", "studio") and dec.get("name"):
                    unassigned_decisions[folder] = dec

        # Apply Phase 2 (clean dirty actors + rescue real names) & Phase 3 (claim rescued unassigned folders)
        with self.db.catalog_db() as cconn:
            if not dry_run:
                cconn.execute("BEGIN IMMEDIATE")

            for a in dirty_actors:
                aid = int(a["id"])
                aname = str(a["canonical_name"] or "")
                samples = dirty_paths.get(aid) or []
                dec = dirty_decisions.get(aid) or {"type": "ad_or_none", "name": "", "proof": "gatekeeper"}
                if dec["type"] in ("creator", "studio") and dec.get("name") and is_clean_influencer_name(dec["name"]):
                    rescued_creators.append({
                        "from_dirty": aname,
                        "rescued_name": dec["name"],
                        "items": len(samples),
                        "proof": dec.get("proof", "track_a"),
                    })
                    if not dry_run:
                        ckind = "cn_studio" if dec["type"] == "studio" else ("onlyfans" if dec.get("platform") == "onlyfans" else "cn_selfie")
                        target_id = self._ensure_creator(
                            cconn,
                            dec["name"],
                            creator_kind=ckind,
                            platform=dec.get("platform", ""),
                            aliases=dec.get("aliases"),
                            tags=dec.get("tags"),
                            now=now,
                        )
                        if target_id != aid:
                            self._merge_cn_creator_pair(cconn, aid, target_id, now)
                else:
                    removed_garbage.append({
                        "actor_id": aid,
                        "name": aname,
                        "unlinked_items": len(samples),
                        "reason": dec.get("type", "ad_or_none"),
                    })
                    if not dry_run:
                        self._unlink_and_drop_garbage_actor(
                            cconn, aid, aname, block_token=(dec.get("type") != "compilation"), now=now
                        )

            # Phase 3: Bind rescued creators from unassigned folders (e.g. Asuku!)
            for folder, dec in unassigned_decisions.items():
                if dec.get("type") not in ("creator", "studio") or not is_clean_influencer_name(dec.get("name", "")):
                    continue
                items = folder_items.get(folder) or []
                if not items:
                    continue
                rescued_creators.append({
                    "from_folder": folder[:60],
                    "rescued_name": dec["name"],
                    "items": len(items),
                    "proof": dec.get("proof", "track_a"),
                })
                if not dry_run:
                    ckind = "cn_studio" if dec["type"] == "studio" else ("onlyfans" if dec.get("platform") == "onlyfans" else "cn_selfie")
                    cid = self._ensure_creator(
                        cconn,
                        dec["name"],
                        creator_kind=ckind,
                        platform=dec.get("platform", ""),
                        aliases=dec.get("aliases"),
                        tags=dec.get("tags"),
                        now=now,
                    )
                    cname = str(cconn.execute("SELECT canonical_name FROM actors WHERE id=?", (cid,)).fetchone()[0])
                    for iid, _, _ in items:
                        cconn.execute("INSERT OR IGNORE INTO item_actors(item_id, actor_id) VALUES(?,?)", (iid, cid))
                        frow = cconn.execute("SELECT actors_json, locked_fields_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
                        if frow and not ({"actors", "actors_json"} & set(_parse_aliases_json(frow["locked_fields_json"]))):
                            acts = list(dict.fromkeys([*_parse_aliases_json(frow["actors_json"]), cname]))
                            cconn.execute("UPDATE catalog_items SET actors_json=?, updated_at=? WHERE id=?", (json.dumps(acts, ensure_ascii=False), now, iid))
                            refresh_local_fts(cconn, iid)

            # Phase 4: Merge obvious variant duplicates among clean CN creators
            # (e.g. LovELolita7 -> LoveLolita, 瘦子 -> 瘦子探花, mini咪妮/咪妮 -> 咪妮MINI, deer01 -> deerlong)
            remaining = [
                dict(r)
                for r in cconn.execute(
                    "SELECT a.*, COUNT(DISTINCT ia.item_id) AS wcnt FROM actors a "
                    "LEFT JOIN item_actors ia ON ia.actor_id = a.id "
                    "WHERE a.creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator','cn_studio') "
                    "GROUP BY a.id ORDER BY wcnt DESC, a.id ASC"
                ).fetchall()
            ]
            retired_ids: set[int] = set()
            by_norm: dict[str, dict[str, Any]] = {}
            for r in remaining:
                aid = int(r["id"])
                if aid in retired_ids:
                    continue
                nm = str(r["canonical_name"] or "")
                nk = _norm_key(nm)
                # 4a) Exact normalized match or trailing-digit handle variant (LovELolita7 -> LoveLolita)
                base_alpha = re.sub(r"\d+$", "", nk) if re.fullmatch(r"[a-z]{5,}\d{1,2}", nk) else ""
                # 4b) Bilingual mini/MINI reorder or optional `mini` suffix (咪妮 / mini咪妮 <-> 咪妮MINI)
                reordered = ""
                with_mini = ""
                if nk.startswith("mini") and len(nk) > 4:
                    reordered = nk[4:] + "mini"
                elif nk.endswith("mini") and len(nk) > 4:
                    reordered = "mini" + nk[:-4]
                elif 2 <= len(nk) <= 4 and re.fullmatch(r"[\u4e00-\u9fff]+", nk):
                    with_mini = nk + "mini"
                # 4c) Known suffix pair (瘦子 <-> 瘦子探花)
                tanhua_pair = nk + "探花" if (2 <= len(nk) <= 4 and not nk.endswith("探花")) else ""

                target = (
                    by_norm.get(nk)
                    or (by_norm.get(base_alpha) if base_alpha else None)
                    or (by_norm.get(reordered) if reordered else None)
                    or (by_norm.get(with_mini) if with_mini else None)
                    or (by_norm.get(tanhua_pair) if tanhua_pair else None)
                )
                if target is not None and int(target["id"]) != aid and int(target["id"]) not in retired_ids:
                    locks = set(_parse_aliases_json(r.get("locked_fields_json")))
                    if not (locks & {"canonical_name", "name"}):
                        merged_variants.append({
                            "source_id": aid,
                            "source_name": nm,
                            "target_id": int(target["id"]),
                            "target_name": str(target["canonical_name"]),
                            "works": int(r["wcnt"] or 0),
                        })
                        if not dry_run:
                            self._merge_cn_creator_pair(cconn, aid, int(target["id"]), now)
                        retired_ids.add(aid)
                        continue

                by_norm[nk] = r
                if base_alpha:
                    by_norm.setdefault(base_alpha, r)
                for al in _parse_aliases_json(r.get("aliases_json")):
                    ak = _norm_key(al)
                    if len(ak) >= 3:
                        by_norm.setdefault(ak, r)

        # Phase 5: Re-sync discover avatars (in case rescued creators match discover!) + local visual backfill
        visuals = {"covers_generated": 0, "avatars_generated": 0}
        dict_count = 0
        if not dry_run:
            discover_synced += self.sync_discover_into_local_creators(dry_run=False)
            if backfill_visuals:
                visuals = self._backfill_local_visuals(limit=visual_limit)
            dict_count = self._record_self_growing_pack()

        return {
            "ok": True,
            "dry_run": dry_run,
            "discover_synced": discover_synced,
            "removed_garbage": removed_garbage,
            "rescued_creators": rescued_creators,
            "merged_variants": merged_variants,
            "visuals": visuals,
            "dictionary_size": dict_count,
            "summary": {
                "discover_synced": discover_synced,
                "removed_garbage": len(removed_garbage),
                "rescued_creators": len(rescued_creators),
                "merged_variants": len(merged_variants),
                "covers_generated": visuals["covers_generated"],
                "avatars_generated": visuals["avatars_generated"],
            },
        }

    def list_cn_feed(
        self,
        *,
        user_id: int = 1,
        allowed_library_keys: set[str] | None = None,
        scope: str = "all",
        length: str = "all",
        sort: str = "latest",
        q: str = "",
        limit: int = 48,
        offset: int = 0,
        sign_fn: Any = None,
    ) -> dict[str, Any]:
        """Fast visual video wall endpoint for the 国产/网黄「刷片」tab (supports unassigned/long/short/random)."""
        where = ["ci.content_type IN ('cn_selfie','cn_studio')"]
        params: list[Any] = []
        if allowed_library_keys is not None:
            if not allowed_library_keys:
                return {"ok": True, "items": [], "total": 0, "offset": offset, "limit": limit}
            ph = ",".join("?" for _ in allowed_library_keys)
            where.append(f"EXISTS(SELECT 1 FROM catalog_sources cs WHERE cs.item_id=ci.id AND cs.library_key IN ({ph}))")
            params.extend(sorted(allowed_library_keys))
        if scope == "unassigned":
            where.append("NOT EXISTS(SELECT 1 FROM item_actors ia WHERE ia.item_id=ci.id)")
        elif scope == "assigned":
            where.append("EXISTS(SELECT 1 FROM item_actors ia WHERE ia.item_id=ci.id)")

        q_clean = str(q or "").strip()
        if q_clean:
            where.append("(ci.title LIKE ? OR ci.actors_json LIKE ?)")
            params.extend([f"%{q_clean}%", f"%{q_clean}%"])

        def load_filtered():
            sql = (
                "SELECT ci.id, ci.canonical_key, ci.title, ci.actors_json, ci.tags_json, "
                "ci.poster_path, ci.fanart_path, ci.runtime_sec, ci.updated_at, "
                "MAX(coalesce(cs.duration_sec, 0)) AS src_dur, "
                "MAX(coalesce(cs.video_height, 0)) AS max_h, "
                "MAX(coalesce(cs.file_size, 0)) AS max_size, "
                "MAX(coalesce(cs.created_at, ci.updated_at)) AS arrived_at "
                "FROM catalog_items ci "
                "LEFT JOIN catalog_sources cs ON cs.item_id = ci.id "
                f"WHERE {' AND '.join(where)} GROUP BY ci.id"
            )
            with self.db.catalog_db() as cconn:
                rows = [dict(r) for r in cconn.execute(sql, params).fetchall()]
                actor_map: dict[int, list[tuple[int, str]]] = defaultdict(list)
                if rows:
                    ids = [int(r["id"]) for r in rows]
                    for ar in cconn.execute(
                        "SELECT ia.item_id, a.id AS actor_id, a.canonical_name FROM item_actors ia "
                        "JOIN actors a ON a.id = ia.actor_id "
                        "WHERE ia.item_id IN (SELECT value FROM json_each(?))",
                        (json.dumps(ids),),
                    ).fetchall():
                        actor_map[int(ar["item_id"])].append((int(ar["actor_id"]), str(ar["canonical_name"])))

            from server.domains.library_art import cached_stills

            stills_by_id = cached_stills(self.db, [int(r["id"]) for r in rows]) if rows else {}
            filtered: list[dict[str, Any]] = []
            for r in rows:
                dur = int(r["src_dur"] or 0) or int(r["runtime_sec"] or 0)
                if length == "long" and dur < 600:
                    continue
                if length == "short" and not (0 < dur < 600):
                    continue
                iid = int(r["id"])
                raw_title = str(r["title"] or r["canonical_key"] or "")
                cleaned_title = clean_selfie_filename(strip_noise_shells(raw_title)).get("clean_title") or raw_title
                creators_list = actor_map.get(iid) or []
                raw_poster = r["poster_path"] or r["fanart_path"] or stills_by_id.get(iid, "")
                poster = self.creators._pub_url(raw_poster) if raw_poster else ""
                h = int(r["max_h"] or 0)
                res_label = "4K" if h >= 2000 else "1080p" if h >= 1000 else "720p" if h >= 700 else ""
                filtered.append({
                    "id": iid,
                    "canonical_key": str(r["canonical_key"] or ""),
                    "title": cleaned_title,
                    "raw_title": raw_title,
                    "duration_sec": dur,
                    "file_size": int(r["max_size"] or 0),
                    "resolution": res_label,
                    "poster": poster,
                    "_sign_poster": bool(r["poster_path"] or r["fanart_path"]),
                    "has_poster": bool(poster),
                    "arrived_at": str(r["arrived_at"] or r["updated_at"] or ""),
                    "creators": [{"id": aid, "name": anm} for aid, anm in creators_list],
                    "has_creator": bool(creators_list),
                    "tags": _parse_aliases_json(r["tags_json"])[:6],
                })

            return filtered

        key = (tuple(sorted(allowed_library_keys)) if allowed_library_keys is not None else None, scope, length, q_clean)
        cached = self._feed_cache.get_or_create(key, load_filtered, version=self.db.version("catalog_items", "catalog_sources", "item_actors", "actors"), shared=True)
        if sort == "duration_desc":
            ordered = sorted(cached, key=lambda x: (-x["duration_sec"], -int(x["has_poster"]), -x["id"]))
        elif sort == "random":
            ordered = sorted(cached, key=lambda x: (-int(x["has_poster"]), random.random()))
        else:
            ordered = sorted(cached, key=lambda x: (int(x["has_poster"]), x["arrived_at"], x["id"]), reverse=True)

        total = len(ordered)
        page_rows = ordered[offset : offset + limit]
        page = []
        for row in page_rows:
            item = {k: v for k, v in row.items() if k != "_sign_poster"}
            if sign_fn and row.get("_sign_poster"):
                signed = sign_fn(row["id"])
                item["poster"] = signed.get("thumb_sm") or signed.get("poster") or ""
                item["has_poster"] = bool(item["poster"])
            page.append(item)
        return {"ok": True, "items": page, "total": total, "offset": offset, "limit": limit}
