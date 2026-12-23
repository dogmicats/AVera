"""Unified 7-Type Private Media Classifier & Multi-Episode Parser (First-Principles Chassis V2).

Supports ALL real-world private video ecosystems cleanly without dumping non-JAV files into error triage:
  - jav      (🇯🇵 JAV)         : Standard Japanese commercial/uncensored/amateur JAV codes
  - fc2      (📹 FC2)         : FC2-PPV independent videos
  - anime    (🎨 里番)        : H-anime / OVA / OAD / fansub multi-episode series
  - cn       (🇨🇳 国产)        : Chinese studio productions (MD/91CM/XK/TM/GDCM/PMC/JD/TX/etc.)
  - western  (🌍 欧美)        : Western studios & OnlyFans/Fansly (`Site.YY.MM.DD.Title`)
  - comic_3d (🧊 3D/漫剧)     : 3D CG / MMD / SFM / VAM / Iwara / Motion Comics
  - clip     (📱 小视频/私藏) : Unscraped short clips, phone/Twitter/TG videos, personal archives

4-Level Priority Cascade:
  1. Locked manual `content_type` override (never overwritten)
  2. Directory default type configured on the Storage Source (rock-solid user insurance!)
  3. Directory-independent intrinsic patterns (codes, studios, OVA/episode syntax, folder soft hints)
  4. Smart ambiguity router (short/portrait/phone/bare-digit -> silent `clip`; only genuine dirty JAV -> triage)
"""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.media.cn_parser import parse_cn_metadata, studio_prefixes
from server.media.metadata_common import anime_location, without_numbered_hosts

CONTENT_TYPE_META: dict[str, dict[str, Any]] = {
    "jav": {
        "code": "jav",
        "label": "JAV",
        "icon": "🇯🇵",
        "default_view": "poster_2x3",
        "scraper_mode": "jav",
        "creator_centric": False,
        "perceptual_dedup": False,
        "series_collapse": False,
        "builtin": True,
        "hint": "自动番号归一、多源刮削、竖版人脸裁图与中字匹配",
    },
    "fc2": {
        "code": "fc2",
        "label": "FC2",
        "icon": "📹",
        "default_view": "landscape_16x9",
        "scraper_mode": "fc2",
        "creator_centric": True,
        "perceptual_dedup": False,
        "series_collapse": False,
        "builtin": True,
        "hint": "按 FC2 番号与卖家识别，横屏展示不误切封面",
    },
    "anime": {
        "code": "anime",
        "label": "里番",
        "icon": "🎨",
        "default_view": "poster_2x3",
        "scraper_mode": "bangumi",
        "creator_centric": False,
        "perceptual_dedup": True,
        "series_collapse": True,
        "builtin": True,
        "hint": "免 Key 自动查 Bangumi 中文档案，支持系列折叠与多集连播",
    },
    "cn": {
        "code": "cn",
        "label": "国产厂牌",
        "icon": "🎬",
        "default_view": "landscape_16x9",
        "scraper_mode": "cn_studio",
        "creator_centric": True,
        "perceptual_dedup": True,
        "series_collapse": False,
        "builtin": True,
        "hint": "自动识别麻豆/糖心/91制片厂/星空等厂牌编号，对接 TPDB 与离线厂牌百科",
    },
    "cn_selfie": {
        "code": "cn_selfie",
        "label": "国产自拍/网黄",
        "icon": "🔥",
        "default_view": "shorts_9x16",
        "scraper_mode": "fansdb_creator",
        "creator_centric": True,
        "perceptual_dedup": True,
        "series_collapse": False,
        "builtin": True,
        "hint": "零手填自动建创作者档案与人脸头像、旁车吸收、支持抗重编码视觉去重",
    },
    "western": {
        "code": "western",
        "label": "欧美",
        "icon": "🌍",
        "default_view": "landscape_16x9",
        "scraper_mode": "stashbox_tpdb",
        "creator_centric": True,
        "perceptual_dedup": True,
        "series_collapse": False,
        "builtin": True,
        "hint": "支持 StashDB/FansDB/TPDB 指纹反查、演员发片追更雷达与同片降重",
    },
    "comic_3d": {
        "code": "comic_3d",
        "label": "3D/AI漫剧",
        "icon": "🧊",
        "default_view": "landscape_16x9",
        "scraper_mode": "dlsite_comic",
        "creator_centric": True,
        "perceptual_dedup": True,
        "series_collapse": True,
        "builtin": True,
        "hint": "精准解析中文 AI 漫剧分集/合集与工作室，支持系列折叠连播与 DLsite 识别",
    },
    "clip": {
        "code": "clip",
        "label": "小视频",
        "icon": "📱",
        "default_view": "shorts_9x16",
        "scraper_mode": "none",
        "creator_centric": True,
        "perceptual_dedup": True,
        "series_collapse": False,
        "builtin": True,
        "hint": "竖屏短片直通入库，不进收件箱、不污染长片统计与推荐",
    },
}
VALID_CONTENT_TYPES = set(CONTENT_TYPE_META.keys()) | {"cn_studio"}

# Thread-safe runtime registry for plugin-registered custom content types (NEVER overwrites built-ins)
_CUSTOM_CT_LOCK = threading.Lock()
_CUSTOM_CONTENT_TYPES: dict[str, dict[str, Any]] = {}
_CUSTOM_CT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,23}$")


def register_custom_content_type(spec: dict[str, Any], *, plugin_id: str = "") -> dict[str, Any]:
    """Register a plugin-defined custom content_type cleanly without altering built-ins."""
    if not isinstance(spec, dict):
        raise ValueError("内容大类配置必须为字典")
    key = str(spec.get("key") or spec.get("code") or "").strip().lower()
    if not _CUSTOM_CT_KEY_RE.match(key):
        raise ValueError(f"非法大类标识 {key!r}（仅允许小写字母开头、2-24 位小写字母/数字/下划线）")
    if key in CONTENT_TYPE_META:
        raise ValueError(f"禁止覆盖内置大类 {key!r}，请使用自定义标识")
    label = str(spec.get("label") or key).strip()[:24]
    icon = str(spec.get("icon") or "✨").strip()[:4]
    default_view = str(spec.get("default_view") or "landscape_16x9").strip()
    if default_view not in ("poster_2x3", "landscape_16x9", "shorts_9x16", "square_1x1"):
        default_view = "landscape_16x9"
    dir_kws = [str(k).strip() for k in (spec.get("dir_keywords") or []) if str(k).strip()][:20]
    fn_regex_raw = str(spec.get("filename_regex") or "").strip()
    compiled_re = None
    if fn_regex_raw:
        try:
            compiled_re = re.compile(fn_regex_raw, re.I)
        except re.error as exc:
            raise ValueError(f"无效的 filename_regex：{exc}") from exc
    entry = {
        "code": key,
        "label": label,
        "icon": icon,
        "default_view": default_view,
        "scraper_mode": str(spec.get("scraper_mode") or "none").strip()[:32],
        "creator_centric": bool(spec.get("creator_centric", True)),
        "perceptual_dedup": bool(spec.get("perceptual_dedup", False)),
        "series_collapse": bool(spec.get("series_collapse", False)),
        "builtin": False,
        "plugin_id": str(plugin_id or spec.get("plugin_id") or "").strip(),
        "dir_keywords": dir_kws,
        "filename_regex": fn_regex_raw,
        "_compiled_re": compiled_re,
        "hint": str(spec.get("hint") or f"由插件扩展的自定义大类：{label}")[:120],
    }
    with _CUSTOM_CT_LOCK:
        _CUSTOM_CONTENT_TYPES[key] = entry
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def unregister_plugin_content_types(plugin_id: str) -> int:
    pid = (plugin_id or "").strip()
    if not pid:
        return 0
    removed = 0
    with _CUSTOM_CT_LOCK:
        for k in list(_CUSTOM_CONTENT_TYPES.keys()):
            if _CUSTOM_CONTENT_TYPES[k].get("plugin_id") == pid:
                del _CUSTOM_CONTENT_TYPES[k]
                removed += 1
    return removed


def clear_all_custom_content_types() -> None:
    with _CUSTOM_CT_LOCK:
        _CUSTOM_CONTENT_TYPES.clear()


def get_all_content_type_meta() -> dict[str, dict[str, Any]]:
    """Return built-in 8 categories merged with all currently active plugin custom categories."""
    out = {k: dict(v) for k, v in CONTENT_TYPE_META.items()}
    with _CUSTOM_CT_LOCK:
        for k, v in _CUSTOM_CONTENT_TYPES.items():
            out[k] = {fk: fv for fk, fv in v.items() if not fk.startswith("_")}
    return out


def get_valid_content_types() -> set[str]:
    with _CUSTOM_CT_LOCK:
        return set(VALID_CONTENT_TYPES) | set(_CUSTOM_CONTENT_TYPES.keys())


def _match_custom_content_type(combined_hay: str, filename: str) -> str:
    low = (combined_hay or "").lower()
    with _CUSTOM_CT_LOCK:
        items = list(_CUSTOM_CONTENT_TYPES.items())
    for key, spec in items:
        cre = spec.get("_compiled_re")
        if cre is not None and cre.search(filename or ""):
            return key
        for kw in spec.get("dir_keywords") or []:
            if kw.lower() in low:
                return key
    return ""

# --- Pattern Rules ---
_FC2_RE = re.compile(r"(?<![a-z0-9])fc2(?:[\s._-]*ppv)?[\s._-]*(\d{5,8})(?!\d)", re.I)

# Chinese studio code prefixes (distinct from standard JAV codes!)
_CN_CODE_RE = re.compile(
    r"(?<![a-z0-9])("
    r"91(?:cm|kcm|tcm|ycm|fhm|zcm)|gdcm|md(?:x|s|y|sr|ag|wp|ht|cm|p|m)?|msd|mky|mcy|mcw|mfx|mgl|"
    r"tm(?:w|g|y|q|bc|tc|xl|p)?|xk(?:tc|ty|qp|vp|y|cy|ga|xb)?|pmc|pmx|pm|jd(?:sy|xy|ya|yp|kr|yg)?|"
    r"cus|tx|szl|ras|ph|wy|hkd|mini|tz|ls|dxs|mmz|emx|ly|qt|xsj|wtb|mtvq|gx|da|edmosaic|twav|swic|"
    r"avji|madou|guochan|jvid"
    r")[\s._-]?(\d{2,5})(?!\d)",
    re.I,
)
_CN_KW_RE = re.compile(
    r"(?:麻豆|糖心|果冻传媒|天美传媒|星空传媒|蜜桃传媒|精东影业|91制片厂|杏吧|探花|国产(?:原创|传媒|精品)|"
    r"大象传媒|乌鸦传媒|葫芦影业|香蕉视频|扣扣传媒|冠希传媒)",
    re.I,
)
_CN_SELFIE_KW_RE = re.compile(
    r"(?:国产自拍|推特(?:网黄|网红|大神|女神|福利姬|反差)?|网黄|福利姬|电报流出|tg流出|微信群流出|"
    r"91大神|反差婊|母狗|玩偶姐姐|hongkongdoll|nana[_\s-]?taipei|小宝寻花|微博福利|推特合集|网黄合集|自拍合集)",
    re.I,
)

# Anime / Hentai / OVA patterns
_ANIME_KW_RE = re.compile(
    r"(?:里番|裏番|h动漫|h动画|无修动漫|肉番|hentai|pink\s*pineapple|bunnywalker|poro|queen\s*bee|t-rex|"
    r"mary\s*jane|collaboration\s*works|ms\s*pictures|majin|chippai|showten|bootleg|suiseisha|suzuki\s*mirano|"
    r"魔人|雷火剑|动画化|18禁动画|成人动漫)",
    re.I,
)
_ANIME_OVA_RE = re.compile(r"(?:^|[\s._\-\[\]()【】])(?:ova|oad|oav|the\s+animation)(?:[\s._\-\[\]()【】\d]|$)", re.I)
_FANSUB_BRACKET_RE = re.compile(r"^\s*[\[【][^\]】]{2,28}[\]】]")

# 3D / MMD / Motion Comic / Chinese NSFW AI Comic-Drama patterns
_COMIC_3D_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:3d|mmd|sfm|vam|iwara|blender|koikatsu|hs2|hmv|pmv|2d动画|cg动画|3d动画|3d同人|3d区)(?![a-z0-9])|"
    r"ai漫剧|漫剧|动态漫|有声漫|同人动画|国漫3d|国漫同人|同人3d|蒂法|不知火舞3d|云韵3d|美杜莎3d|斗破同人|斗罗同人)",
    re.I,
)

# Western patterns (`Site.YY.MM.DD.Title` or well-known Western studios / platforms)
_WESTERN_DATE_RE = re.compile(r"^[a-z0-9]{3,20}\.\d{2}\.\d{2}\.\d{2}\.", re.I)
_WESTERN_KW_RE = re.compile(
    r"(?:(?<![a-z])(?:brazzers|blacked(?:raw)?|vixen|tushy(?:raw)?|deeper|slayed|naughtyamerica|bangbros|"
    r"evilangel|realitykings|mofos|faketaxi|fakehub|onlyfans|fansly|manyvids|pornhub|xvideos|xhamster|"
    r"brazzersexxtra|digitalplayground|twistys|teamskeet|mylf|julesjordan|kink|metart|x-art|hegre|sexart|"
    r"babes|nubiles|puretaboo|adulttime|girlsway|dorcelclub|marc\s*dorcel|private\.com|western)(?![a-z])|"
    r"欧美(?:精选|高清|无码|片)?)",
    re.I,
)

# Generic social / phone / camera / unorganized short clip filenames
_GENERIC_CLIP_STEM_RE = re.compile(
    r"^(?:"
    r"(?:vid|img|mov|pxl|dji|dcim|mmexport|wx_camera|wechat|tg|telegram|twitter|x|douyin|tiktok|kuaishou|bili|clip|video|movie|download|export|screen|rec|capture|save)[_\-\s]*\d[\w\-]*|"
    r"\d{1,16}|"
    r"[a-f0-9]{16,64}|"
    r"\d{4}[-_]\d{2}[-_]\d{2}[\s_-]\d{2}[-_]\d{2}.*"
    r")$",
    re.I,
)
_CLIP_DIR_KW_RE = re.compile(
    r"(?:小视频|短视频|私藏|随拍|自拍|推特|twitter|telegram|tg收藏|福利姬|网红|直播录屏|录屏|其他嘿嘿|杂项|杂片|shorts?|clips?)",
    re.I,
)

# Episode / OVA / Chinese AI Comic-Drama parsing (Anitomy-inspired + CJK series rules)
_EP_STRIP_BRACKETS_RE = re.compile(r"[\[【\(（][^\]】\)）]{1,40}[\]】\)）]")
_EP_LEADING_STUDIO_RE = re.compile(r"^\s*[\[【]([^\]】]{2,26})[\]】]")
_EP_GENERIC_BRACKET_NOISE_RE = re.compile(
    r"(?:ai漫剧|漫剧|动态漫|3d同人|国漫同人|国漫3d|里番|无修|無修|未删减|完整版|高清|原画|中字|字幕|"
    r"4k|1080p|720p|2160p|60fps|60帧|hevc|x264|x265|合集|全集|连载|完结|同人|新作|精品|汉化|自购)",
    re.I,
)
_EP_COMPILATION_RANGE_RE = re.compile(
    r"(?ix)"
    r"(?:"
    r"(?:第?\s*(?P<r1>\d{1,3})\s*[-~～至到]\s*(?P<r2>\d{1,3})\s*[话話集卷巻回期章部])|"
    r"(?:ep?\s*(?P<er1>\d{1,3})\s*[-~～]\s*ep?\s*(?P<er2>\d{1,3}))|"
    r"(?:(?P<comp_kw>总集篇|總集篇|全集打包|全集合集|全\d{1,3}[话話集]|合集版))"
    r")"
)
_EP_EXPLICIT_RE = re.compile(
    r"(?ix)"
    r"(?:"
    r"(?:s(?P<season>\d{1,2})\s*e(?P<se_ep>\d{1,3}(?:\.\d)?))|"
    r"(?:第\s*(?P<cn_ep>\d{1,3}(?:\.\d)?|[一二两兩三四五六七八九十百]+)\s*[话話集卷巻部期回章篇])|"
    r"(?:(?P<ova_tag>ova|oad|oav|sp|special)\s*[-_.\s]*(?P<ova_num>\d{1,2})?)|"
    r"(?:(?P<vol_cn>上卷|下卷|中卷|上集|中集|下集|前篇|中篇|后篇|後篇|前編|後編|完结篇|完結篇|番外篇?))|"
    r"(?:(?:\bep|episode|vol\.?|part)\s*[-_.\s]*(?P<ep_num>\d{1,3}(?:\.\d)?))|"
    r"(?:[\(（【\[#]\s*(?P<br_num>\d{1,3})\s*[\)）】\]]?(?=\s*(?:$|[\s._\-]|4k|1080|720|60fps|无修|中字|完结)))|"
    r"(?:(?<![a-z0-9])p(?P<p_num>\d{1,3})(?!\d))|"
    r"(?:[\s\-_]+(?P<trail_num>\d{1,3})(?:\s*(?:v\d|end|fin|raw|uncensored|无修|無修|4k|1080p|60fps|60帧|中字))?$)"
    r")"
)
_BARE_EP_STEM_RE = re.compile(
    r"^(?:(?:ep|ova|oad|sp|vol|part|p|第|#)?\s*(?:\d{1,3}|[一二两兩三四五六七八九十]+)\s*[话話集卷巻回期章]?|上卷|中卷|下卷|上集|下集|前篇|后篇)$",
    re.I,
)
_CN_DIGIT_MAP: dict[str, int] = {
    "零": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _cn_num_to_float(raw: str) -> float:
    s = (raw or "").strip()
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        pass
    total = 0
    cur = 0
    for ch in s:
        if ch in _CN_DIGIT_MAP:
            cur = _CN_DIGIT_MAP[ch]
        elif ch == "十":
            total += (cur if cur > 0 else 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur if cur > 0 else 1) * 100
            cur = 0
    total += cur
    return float(total) if total > 0 else 0.0


# Garbled / ad-prefixed dirty JAV hint (files that SHOULD go to clustered triage when unparsed & long)
_DIRTY_AD_PREFIX_RE = re.compile(
    r"(?:[a-z0-9]{2,15}\.(?:com|net|cc|xyz|tv|me|vip|top|org|la|pw|club)|"
    r"[\[【][^\]】]*(?:hhd800|sis001|1024|t66y|98t|sehuatang|jav|4k|hd|bt|mp4)[^\]】]*[\]】]|"
    r"[a-z]{2,6}[-_]?\d{2,5})",
    re.I,
)


@dataclass
class MediaClassification:
    content_type: str  # jav | fc2 | anime | cn | cn_selfie | western | comic_3d | clip | <custom_plugin_type>
    confidence: str    # high | medium | low
    reason: str
    should_scrape_jav: bool
    should_triage: bool
    has_metadata_expected: bool
    episode_group_key: str = ""
    episode_no: str = ""
    episode_sort_num: float = 0.0
    is_compilation_ep: bool = False
    series_title: str = ""
    suggested_title: str = ""
    detected_studio: str = ""


def normalize_content_type(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s in get_valid_content_types():
        return s
    alias_map = {
        "av": "jav",
        "censored": "jav",
        "uncensored": "jav",
        "amateur": "jav",
        "hentai": "anime",
        "ova": "anime",
        "里番": "anime",
        "动漫": "anime",
        "国产": "cn",
        "国产厂牌": "cn",
        "cn_studio": "cn_studio",
        "chinese": "cn",
        "madou": "cn",
        "国产自拍": "cn_selfie",
        "网黄": "cn_selfie",
        "推特网黄": "cn_selfie",
        "自拍": "cn_selfie",
        "selfie": "cn_selfie",
        "twitter": "cn_selfie",
        "onlyfans": "cn_selfie",
        "福利姬": "cn_selfie",
        "欧美": "western",
        "us": "western",
        "eu": "western",
        "3d": "comic_3d",
        "mmd": "comic_3d",
        "漫剧": "comic_3d",
        "短剧": "comic_3d",
        "短劇": "comic_3d",
        "comic": "comic_3d",
        "short": "clip",
        "shorts": "clip",
        "小视频": "clip",
        "私藏": "clip",
        "private": "clip",
    }
    return alias_map.get(s, "")


def catalog_content_type(raw: str | None) -> str:
    """Keep custom keys queryable even when their plugin is temporarily offline."""
    return normalize_content_type(raw) or (raw or "").strip().lower() or "jav"


def content_type_filter(raw: str) -> set[str]:
    keys = {catalog_content_type(k) for k in raw.split(",") if k.strip()}
    if "cn" in keys:
        keys.add("cn_studio")
    return keys


def infer_dir_default_content_type(name: str = "", path: str = "") -> str:
    """Smartly infer an optional directory default content_type from folder name / path."""
    hay = f"{name} {path}".strip()
    if not hay:
        return ""
    if anime_location(hay):
        return "anime"
    if short_drama_folder(hay):
        return "comic_3d"
    if _ANIME_KW_RE.search(hay):
        return "anime"
    if _COMIC_3D_RE.search(hay):
        return "comic_3d"
    if _CN_SELFIE_KW_RE.search(hay):
        return "cn_selfie"
    if _CN_KW_RE.search(hay):
        return "cn"
    if _WESTERN_KW_RE.search(hay):
        return "western"
    if re.search(r"(?<![a-z0-9])fc2(?![a-z0-9])", hay, re.I):
        return "fc2"
    if re.search(r"(?<![a-z])(?:jav|giga)(?![a-z])|破解|无码流出|無碼流出|有码|有碼|无码|無碼", hay, re.I):
        return "jav"
    if _CLIP_DIR_KW_RE.search(hay):
        return "clip"
    return ""


def parse_episode_details(filename: str, parent_dir: str = "") -> dict[str, Any]:
    """Deep multi-episode & Chinese AI Comic-Drama parser.

    Returns `{series_title, episode_no, episode_group_key, episode_sort_num, is_compilation_ep, detected_studio}`.
    - Handles Chinese numerals (`第十二集` -> `E12`, `sort_num=12.0`), decimal specials (`12.5`),
      bracketed numbers (`(01)` / `【03】` / `#05` / `P02`), and multi-episode compilations (`第01-05集合集`).
    - Extracts clean studio/creator name from leading bracket (e.g. `【玄机3D工作室】`) while ignoring generic tags.
    """
    stem = Path(filename).stem.strip()
    parent = Path(parent_dir).name.strip() if parent_dir else ""
    empty = {
        "series_title": "",
        "episode_no": "",
        "episode_group_key": "",
        "episode_sort_num": 0.0,
        "is_compilation_ep": False,
        "detected_studio": "",
    }
    if not stem:
        return empty

    detected_studio = ""
    ms = _EP_LEADING_STUDIO_RE.match(stem)
    if ms:
        cand_st = ms.group(1).strip()
        if cand_st and not _EP_GENERIC_BRACKET_NOISE_RE.search(cand_st) and not cand_st.isdigit():
            detected_studio = cand_st

    ep_no = ""
    sort_num = 0.0
    is_comp = False
    series_raw = stem

    # 1. Check multi-episode compilation range FIRST (e.g. `第01-05集合集`, `EP01-EP12`, `全12集`)
    mc = _EP_COMPILATION_RANGE_RE.search(stem)
    if mc:
        is_comp = True
        sort_num = -1.0
        if mc.group("r1") and mc.group("r2"):
            ep_no = f"合集({int(mc.group('r1'))}-{int(mc.group('r2'))})"
        elif mc.group("er1") and mc.group("er2"):
            ep_no = f"合集({int(mc.group('er1'))}-{int(mc.group('er2'))})"
        else:
            ep_no = str(mc.group("comp_kw") or "合集")
        series_raw = stem[: mc.start()].strip(" -_.《》") or parent or stem
    elif _BARE_EP_STEM_RE.match(stem) and parent:
        m_num = re.search(r"(\d{1,3}|[一二两兩三四五六七八九十]+)", stem)
        if m_num:
            n_val = _cn_num_to_float(m_num.group(1))
            sort_num = n_val
            ep_no = f"E{int(n_val):02d}" if n_val == int(n_val) and n_val > 0 else stem.upper()
        else:
            ep_no = stem.upper()
            vol_ord = {"上卷": 1.0, "上集": 1.0, "前篇": 1.0, "中卷": 2.0, "中篇": 2.0, "下卷": 3.0, "下集": 3.0, "后篇": 3.0}
            sort_num = vol_ord.get(stem, 900.0)
        series_raw = parent
    else:
        m = _EP_EXPLICIT_RE.search(stem)
        if m:
            if m.group("se_ep"):
                s_i = int(m.group("season"))
                e_f = float(m.group("se_ep"))
                sort_num = s_i * 1000.0 + e_f
                ep_no = f"S{s_i:02d}E{int(e_f):02d}" if e_f == int(e_f) else f"S{s_i:02d}E{e_f:g}"
            elif m.group("cn_ep"):
                e_f = _cn_num_to_float(m.group("cn_ep"))
                sort_num = e_f
                ep_no = f"E{int(e_f):02d}" if e_f == int(e_f) and e_f > 0 else f"E{m.group('cn_ep')}"
            elif m.group("ova_tag"):
                n = m.group("ova_num") or "1"
                n_i = int(n) if n.isdigit() else 1
                sort_num = 1000.0 + float(n_i)
                ep_no = f"{m.group('ova_tag').upper()}{n_i:02d}" if n.isdigit() else m.group("ova_tag").upper()
            elif m.group("vol_cn"):
                vc = m.group("vol_cn")
                ep_no = vc
                vol_ord = {
                    "上卷": 1.0, "上集": 1.0, "前篇": 1.0, "前編": 1.0,
                    "中卷": 2.0, "中集": 2.0, "中篇": 2.0,
                    "下卷": 3.0, "下集": 3.0, "后篇": 3.0, "後篇": 3.0, "後編": 3.0,
                    "完结篇": 99.0, "完結篇": 99.0, "番外": 1001.0, "番外篇": 1001.0,
                }
                sort_num = vol_ord.get(vc, 900.0)
            elif m.group("ep_num"):
                e_f = float(m.group("ep_num"))
                sort_num = e_f
                ep_no = f"E{int(e_f):02d}" if e_f == int(e_f) else f"E{e_f:g}"
            elif m.group("br_num"):
                e_i = int(m.group("br_num"))
                sort_num = float(e_i)
                ep_no = f"E{e_i:02d}"
            elif m.group("p_num"):
                e_i = int(m.group("p_num"))
                sort_num = float(e_i)
                ep_no = f"P{e_i:02d}"
            elif m.group("trail_num"):
                e_i = int(m.group("trail_num"))
                sort_num = float(e_i)
                ep_no = f"E{e_i:02d}"
            series_raw = stem[: m.start()].strip(" -_.《》") or parent or stem

    # Clean release group tags / resolution / AI comic noise to get rock-solid canonical series title
    cleaned = _EP_STRIP_BRACKETS_RE.sub(" ", series_raw)
    cleaned = cleaned.replace("《", " ").replace("》", " ")
    cleaned = re.sub(
        r"(?i)(?:\b(?:1080p|720p|2160p|4k|60fps|30fps|bdrip|webrip|hevc|x264|x265|10bit|uncensored|raw)\b|"
        r"4k60帧|60帧|无修版?|無修版?|未删减|完整版|高清版?|ai漫剧|3d同人|国漫同人|完结|连载中?)",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"[\s._\-]+", " ", cleaned).strip()
    if not cleaned:
        cleaned = re.sub(r"[《》]", "", _EP_STRIP_BRACKETS_RE.sub(" ", parent or stem)).strip() or parent or stem

    if not ep_no:
        return {
            "series_title": cleaned,
            "episode_no": "",
            "episode_group_key": "",
            "episode_sort_num": 0.0,
            "is_compilation_ep": False,
            "detected_studio": detected_studio,
        }

    norm_key = re.sub(r"[\s._\-]+", "", cleaned).lower()
    ep_group_key = f"EP-{hashlib.sha1(norm_key.encode('utf-8')).hexdigest()[:10]}"
    return {
        "series_title": cleaned,
        "episode_no": ep_no,
        "episode_group_key": ep_group_key,
        "episode_sort_num": sort_num,
        "is_compilation_ep": is_comp,
        "detected_studio": detected_studio,
    }


_SHORT_FOLDER = re.compile(r"短[剧劇]|漫[剧劇]|(?:^|[/\\ _-])short[ ._-]?dramas?(?:$|[/\\ _-])", re.I)
_SEASON = re.compile(
    r"(?:第\s*([零〇一二两兩三四五六七八九十百\d]{1,5})\s*季|(?<![a-z])(?:season[._ -]*|S)(\d{1,3}))$", re.I
)
_SHORT_QUALITY = re.compile(
    r"(?:^|[\s._\-【\[(（])(?:[248]k|(?:2160|1440|1080|720|480)p?|x26[45]|hevc|webrip|原画|高清|中字|字幕|无水印|完整版|未删减|完结|修复版|v\d)(?:[】\])）])?$", re.I
)
_SHORT_SKIP = re.compile(
    r"合集|全集|"
    r"(?:第|EP?|S\d+E)\s*\d+\.\d+(?![a-z0-9])|(?:第|EP?)?\d+\s*[-~～至到]\s*(?:第|EP?)?\d+(?:集|话|話|$)", re.I
)


def short_drama_folder(value: str) -> bool:
    return bool(_SHORT_FOLDER.search(value))


def short_series_parts(value: str) -> tuple[str, int]:
    """Keep sequels distinct. Only an explicit season suffix may be detached."""
    title = unicodedata.normalize("NFKC", value).strip(" ._-《》")
    m = _SEASON.search(title)
    if m:
        season = int(_cn_num_to_float(m[1] or m[2]))
        return title[:m.start()].strip(" ._-《》"), season
    return title, 0


_SHORT_PREFIX = re.compile(
    r"^(?:(?:[a-z0-9-]+\.)+[a-z]{2,12}@|(?:[a-z0-9-]+\.)+(?:cc|com|org|net|tv)-"
    r"|(?:97d\s+org|2048\s+cc|sis001|auto[ _]create)?@"
    r"|[【\[]\s*(?:AI|成人)?(?:短|漫)[剧劇]\s*[】\]])\s*", re.I
)
_SHORT_RANGE = re.compile(r"(?<!\d)(\d{1,3})\s*[-~～至]\s*(\d{1,3})(?:集|全集)?$")


def short_folder_title(value: str) -> tuple[str, tuple[int, int] | None]:
    """Clean legacy folder metadata, retaining its declared range separately."""
    title = _short_prefix_free(value)
    match = _SHORT_RANGE.search(title)
    if match and match.start() and 0 < int(match[1]) < int(match[2]):
        return title[:match.start()].rstrip(" ._-"), (int(match[1]), int(match[2]))
    return title, None


def _short_prefix_free(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).strip()
    while match := _SHORT_PREFIX.match(value):
        value = value[match.end():]
    return value


def parse_short_episode(filename: str, parent_dir: str = "") -> dict[str, Any] | None:
    """Refine the existing series parser for files in a short-drama library only."""
    stem = _short_prefix_free(Path(filename).stem)
    while stem and (match := _SHORT_QUALITY.search(stem)):
        stem = stem[:match.start()].rstrip(" ._-")
    if not stem or short_series_extra(stem) or _SHORT_SKIP.search(stem) or _EP_COMPILATION_RANGE_RE.search(stem):
        return None
    folders = [s for s in parent_dir.replace("\\", "/").split("/") if s]
    parent, folder_season = short_series_parts(short_folder_title(folders[-1])[0] if folders else "")
    if not parent and folder_season and len(folders) >= 2:
        parent = short_folder_title(folders[-2])[0]
    # The general parser supports fractional specials and part numbers. Neither is a numbered episode here.
    marker = re.search(r"(?i)(?:(?<![a-z])(?:S\d{1,3}[ ._-]*E|EP?(?:isode)?[ ._-]*)|第\s*)(\d{1,4}|[零一二三四五六七八九十百两兩]{1,5})(?:\s*[话話集回])?(?=$|[\s._\-【\[(（])", stem)
    raw = re.sub(r"(?<=\D)\.(\d{1,3})$", r" \1", stem)
    if marker:
        if re.search(r"(?:第\s*\d+\s*集|[Ee][Pp]?\d+)", stem[marker.end():]):
            return None
        first, digits = marker[0], marker[1]
        number = int(_cn_num_to_float(digits))
        if not 0 < number <= 999:
            return None
        prefix = stem[:marker.start()].rstrip(" ._-")
        explicit = re.match(r"[Ss](\d+)", first)
        if explicit:
            prefix += " S" + explicit[1]
        raw = f"{prefix} 第{number}集".strip()
    parsed = parse_episode_details(raw + ".mp4", parent)
    m = re.fullmatch(r"E(\d{1,3})", parsed["episode_no"])
    if not m or not 0 < int(m[1]) <= 999:
        return None
    episode = int(m[1])
    title, season = short_series_parts(parsed["series_title"])
    if not title:
        title = parent
    if not title or (season and folder_season and season != folder_season):
        return None
    if re.fullmatch(r"(?i)(?:AI|成人|热门|国产)?(?:短[剧劇]|漫[剧劇])|season|short[ ._-]?dramas?", title):
        return None
    season = season or folder_season
    if season > 999 or (not marker and (episode in (480, 720) or re.search(r"\d{4}$", stem))):
        return None
    norm = re.sub(r"[\s._\-]+", "", title).lower()
    parsed.update(series_title=title, episode_no=(f"S{season:02d}" if season else "") + f"E{episode:02d}",
                  episode_sort_num=float(season * 1000 + episode),
                  episode_group_key=f"EP-{hashlib.sha1(norm.encode('utf-8')).hexdigest()[:10]}")
    return parsed


def short_series_span(filename: str, parent_dir: str) -> tuple[str, int, tuple[int, ...]] | None:
    """A range must be written on the file. Never expand a season count, trailer or a guessed gap."""
    stem = unicodedata.normalize("NFKC", Path(filename).stem)
    if short_series_extra(stem):
        return None
    span = _EP_COMPILATION_RANGE_RE.search(stem)
    if span:
        if not (span["r1"] or span["er1"]):
            return None
        first = int(span["r1"] or span["er1"])
        last = int(span["r2"] or span["er2"])
        if not 0 < first < last <= 999 or last - first >= 500:
            return None
        parsed = parse_short_episode(f"{stem[:span.start()]} 第{first}集.mp4", parent_dir)
        if not parsed:
            return None
        numbers = tuple(range(first, last + 1))
    else:
        parsed = parse_short_episode(filename, parent_dir)
        if not parsed:
            return None
        numbers = (int(parsed["episode_no"].split("E")[-1]),)
    season = int(parsed["episode_sort_num"]) // 1000
    return parsed["series_title"], season, numbers


def short_series_extra(stem: str) -> bool:
    return bool(re.search(
        r"预告|預告|花絮|片段|混剪|精剪|剪辑|速看|高光|解说|番外|特辑|特輯|先导|精[选選]|试看|試看|"
        r"(?:^|[._ \-])(?:teaser|preview|trailer|sample|extra|special|ova|sp)(?:[._ \-\d]|$)",
        stem, re.I,
    ))


def parse_episode_info(filename: str, parent_dir: str = "") -> tuple[str, str, str]:
    """Backward-compatible wrapper returning `(series_title, episode_no, episode_group_key)`."""
    d = parse_episode_details(filename, parent_dir)
    return d["series_title"], d["episode_no"], d["episode_group_key"]


def build_non_standard_canonical_key(
    *,
    filename: str,
    parent_dir: str = "",
    oshash: str = "",
    content_type: str = "clip",
    cn_code: str = "",
) -> str:
    """Collision-free stable canonical_key for non-JAV items.

    - Chinese studio codes (`MD-0234`, `91CM-120`) use their normalized code directly.
    - Local files with `oshash` use `FP-<oshash[:12]>` (100% move/rename-proof & collision-free even for 100x `01.mp4`!).
    - Cloud files without `oshash` include `parent_dir` + `stem` so `AnimeA/01.mp4` != `AnimeB/01.mp4`!
    """
    if cn_code:
        return cn_code.upper()
    if oshash:
        return f"FP-{oshash[:12].upper()}"
    stem = Path(filename).stem.strip().lower()
    parent = Path(parent_dir).name.strip().lower() if parent_dir else ""
    seed = f"{content_type}|{parent}|{stem}"
    return f"NS-{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:12].upper()}"


def classify_media_item(
    *,
    file_path: str,
    filename: str = "",
    number: str = "",
    is_non_standard: bool = False,
    dir_default_type: str = "",
    locked_content_type: str = "",
    duration_sec: int = 0,
    orientation: str = "",
    studio: str = "",
    tags: list[str] | None = None,
    has_nfo: bool = False,
) -> MediaClassification:
    """Classify any video file into 1 of 7 canonical content_types with smart triage routing."""
    p = Path(str(file_path or filename or "unknown.mp4").replace("\\", "/"))
    fname = filename or p.name
    stem = p.stem
    parent_str = str(p.parent).replace("\\", "/")
    full_hay = f"{parent_str}/{fname}"
    tag_hay = " ".join(str(t) for t in (tags or [])) + " " + (studio or "")
    combined = f"{full_hay} {tag_hay}"

    def _with_ep(ctype: str, conf: str, reason: str, scrape_jav: bool, triage: bool, meta_exp: bool) -> MediaClassification:
        ep_d = (
            parse_episode_details(fname, parent_str)
            if ctype in ("anime", "comic_3d") or get_all_content_type_meta().get(ctype, {}).get("series_collapse")
            else {
                "series_title": "",
                "episode_no": "",
                "episode_group_key": "",
                "episode_sort_num": 0.0,
                "is_compilation_ep": False,
                "detected_studio": "",
            }
        )
        s_title = ep_d["series_title"]
        ep_no = ep_d["episode_no"]
        ep_gk = ep_d["episode_group_key"]
        suggested = f"{s_title} {ep_no}".strip() if (s_title and ep_no) else (s_title or stem)
        return MediaClassification(
            content_type=ctype,
            confidence=conf,
            reason=reason,
            should_scrape_jav=scrape_jav,
            should_triage=triage,
            has_metadata_expected=meta_exp,
            episode_group_key=ep_gk,
            episode_no=ep_no,
            episode_sort_num=float(ep_d["episode_sort_num"]),
            is_compilation_ep=bool(ep_d["is_compilation_ep"]),
            series_title=s_title,
            suggested_title=suggested,
            detected_studio=str(ep_d["detected_studio"] or ""),
        )

    # Level 1: User-locked content_type override
    locked_ct = normalize_content_type(locked_content_type)
    if locked_ct:
        return _with_ep(
            locked_ct,
            "high",
            f"locked:{locked_ct}",
            scrape_jav=(locked_ct in ("jav", "fc2") and not is_non_standard),
            triage=False,
            meta_exp=(locked_ct != "clip"),
        )

    # Level 2: Explicit Storage Source / Directory default content_type (strongest user insurance!)
    dir_ct = normalize_content_type(dir_default_type)
    if dir_ct in ("", "jav", "fc2") and anime_location(parent_str, fname):
        return _with_ep("anime", "high", "anime_location", scrape_jav=False, triage=False, meta_exp=True)
    if dir_ct in ("cn", "cn_selfie", "cn_studio") and (
        parse_cn_metadata(fname).get("cn_code") or studio in studio_prefixes().values()
    ):
        return _with_ep("cn_studio", "high", "explicit_cn_studio", scrape_jav=False, triage=False, meta_exp=True)
    if dir_ct:
        return _with_ep(
            dir_ct,
            "high",
            f"dir_default:{dir_ct}",
            scrape_jav=(dir_ct in ("jav", "fc2") and not is_non_standard),
            triage=(dir_ct == "jav" and is_non_standard and not has_nfo and not _GENERIC_CLIP_STEM_RE.match(stem)),
            meta_exp=(dir_ct != "clip"),
        )

    # Level 3: Directory-independent intrinsic content & pattern rules
    custom_ct = _match_custom_content_type(combined, fname)
    if custom_ct:
        return _with_ep(custom_ct, "high", f"plugin_custom:{custom_ct}", scrape_jav=False, triage=False, meta_exp=True)

    if _FC2_RE.search(number or "") or _FC2_RE.search(fname) or re.search(r"/fc2(?:/|$)", parent_str, re.I):
        return _with_ep("fc2", "high", "fc2_code", scrape_jav=(not is_non_standard), triage=False, meta_exp=True)

    m_cn = extract_cn_code(fname) or extract_cn_code(number)
    if m_cn or _CN_KW_RE.search(combined):
        return _with_ep("cn", "high", "cn_studio_pattern", scrape_jav=False, triage=False, meta_exp=True)

    if _CN_SELFIE_KW_RE.search(combined):
        return _with_ep("cn_selfie", "high", "cn_selfie_pattern", scrape_jav=False, triage=False, meta_exp=False)

    if _COMIC_3D_RE.search(combined):
        return _with_ep("comic_3d", "high", "comic_3d_pattern", scrape_jav=False, triage=False, meta_exp=False)

    if _ANIME_KW_RE.search(combined) or (_ANIME_OVA_RE.search(fname) and is_non_standard) or (
        _FANSUB_BRACKET_RE.match(fname) and is_non_standard and not _DIRTY_AD_PREFIX_RE.search(fname)
    ):
        return _with_ep("anime", "high", "anime_pattern", scrape_jav=False, triage=False, meta_exp=True)

    if _WESTERN_DATE_RE.match(fname) or _WESTERN_KW_RE.search(combined):
        return _with_ep("western", "high", "western_pattern", scrape_jav=False, triage=False, meta_exp=True)

    if short_drama_folder(parent_str):
        return _with_ep("comic_3d", "high", "short_series_folder", scrape_jav=False, triage=False, meta_exp=False)

    # Standard JAV code (parsed cleanly by canonical.py!)
    if not is_non_standard and number:
        return _with_ep("jav", "high", "jav_code", scrape_jav=True, triage=False, meta_exp=True)

    # Folder soft hints for uncoded files (e.g. `01.mp4` inside `/media/里番/作品A/` or `/media/其他嘿嘿/`)
    folder_hint = infer_dir_default_content_type("", parent_str)
    # An inferred JAV folder alone cannot resolve an unparsed name. Keep the clip/triage checks below.
    if folder_hint and folder_hint != "jav":
        return _with_ep(
            folder_hint,
            "high",
            f"folder_hint:{folder_hint}",
            scrape_jav=False,
            triage=False,
            meta_exp=(folder_hint != "clip"),
        )

    # Level 4: Smart Ambiguity Router (Anti-Inbox-Flood!)
    # Short videos (<10m), portrait smartphone/Twitter clips, or generic social/digit filenames -> silent `clip`!
    if (
        (0 < duration_sec < 600)
        or orientation == "portrait"
        or bool(_GENERIC_CLIP_STEM_RE.match(stem))
        or len(stem.strip()) <= 4
    ):
        reason = (
            "portrait_clip"
            if orientation == "portrait"
            else ("short_duration_clip" if 0 < duration_sec < 600 else "generic_clip_name")
        )
        return _with_ep("clip", "high", reason, scrape_jav=False, triage=False, meta_exp=False)

    # Long or unknown-duration unclassified file with non-generic stem -> route to Clustered Triage!
    # (Short <10m clips, portrait clips, generic social/numeric stems, and clip/anime/cn/3d/western folders already bypassed triage above.)
    looks_dirty_jav = bool(_DIRTY_AD_PREFIX_RE.search(fname)) or duration_sec == 0 or duration_sec >= 1200
    return _with_ep(
        "jav" if looks_dirty_jav else "clip",
        "low",
        "ambiguous_dirty_name" if looks_dirty_jav else "unclassified_clip",
        scrape_jav=False,
        triage=(looks_dirty_jav and not has_nfo),
        meta_exp=looks_dirty_jav,
    )


def extract_cn_code(filename: str) -> str:
    """Return normalized Chinese studio code (e.g. 'MD-0234', '91CM-120') if matched, else ''."""
    m = _CN_CODE_RE.search(without_numbered_hosts(filename or ""))
    if not m:
        return ""
    return f"{m.group(1).upper()}-{m.group(2)}"


def is_long_form_stats_eligible(content_type: str, duration_sec: int = 0) -> bool:
    """Short clips (<3 min or content_type='clip') must NEVER pollute long-form movie watch stats or wash-scans."""
    ct = normalize_content_type(content_type)
    if ct == "clip":
        return False
    if 0 < duration_sec < 180:
        return False
    return True
