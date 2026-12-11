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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONTENT_TYPE_META: dict[str, dict[str, Any]] = {
    "jav": {
        "code": "jav",
        "label": "JAV",
        "icon": "🇯🇵",
        "default_view": "poster_2x3",
        "scraper_mode": "jav",
        "creator_centric": False,
        "perceptual_dedup": False,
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
        "hint": "按 FC2 番号与卖家识别，横屏展示不误切封面",
    },
    "anime": {
        "code": "anime",
        "label": "里番",
        "icon": "🎨",
        "default_view": "poster_2x3",
        "scraper_mode": "none",
        "creator_centric": False,
        "perceptual_dedup": True,
        "hint": "跳过 JAV 刮削，自动识别 OVA/分集并防同名 01.mp4 撞车",
    },
    "cn": {
        "code": "cn",
        "label": "国产厂牌",
        "icon": "🎬",
        "default_view": "landscape_16x9",
        "scraper_mode": "cn_studio",
        "creator_centric": True,
        "perceptual_dedup": True,
        "hint": "识别麻豆/糖心/91制片厂/星空等厂牌编号，跳过 JAV 刮削",
    },
    "cn_selfie": {
        "code": "cn_selfie",
        "label": "国产自拍/网黄",
        "icon": "🔥",
        "default_view": "shorts_9x16",
        "scraper_mode": "creator_only",
        "creator_centric": True,
        "perceptual_dedup": True,
        "hint": "按网黄/推特别名自动归拢、跳过片头抽封面、支持抗重编码视觉去重",
    },
    "western": {
        "code": "western",
        "label": "欧美",
        "icon": "🌍",
        "default_view": "landscape_16x9",
        "scraper_mode": "none",
        "creator_centric": True,
        "perceptual_dedup": True,
        "hint": "识别欧美厂牌/OF 命名，横屏展示不误切封面",
    },
    "comic_3d": {
        "code": "comic_3d",
        "label": "3D/漫剧",
        "icon": "🧊",
        "default_view": "landscape_16x9",
        "scraper_mode": "none",
        "creator_centric": True,
        "perceptual_dedup": True,
        "hint": "识别 3D/MMD/同人漫剧与作者，支持抗重编码视觉去重",
    },
    "clip": {
        "code": "clip",
        "label": "小视频",
        "icon": "📱",
        "default_view": "shorts_9x16",
        "scraper_mode": "none",
        "creator_centric": True,
        "perceptual_dedup": True,
        "hint": "竖屏短片直通入库，不进收件箱、不污染长片统计与推荐",
    },
}
VALID_CONTENT_TYPES = set(CONTENT_TYPE_META.keys())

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

# 3D / MMD / Motion Comic patterns
_COMIC_3D_RE = re.compile(
    r"(?:(?<![a-z0-9])(?:3d|mmd|sfm|vam|iwara|blender|koikatsu|hs2|hmv|pmv|2d动画|cg动画|3d动画|3d同人|3d区)(?![a-z0-9])|"
    r"漫剧|动态漫|同人动画|国漫3d|同人3d|蒂法|不知火舞3d|云韵3d|美杜莎3d)",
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

# Episode / OVA parsing (Anitomy-inspired)
_EP_STRIP_BRACKETS_RE = re.compile(r"[\[【\(（][^\]】\)）]{1,40}[\]】\)）]")
_EP_EXPLICIT_RE = re.compile(
    r"(?ix)"
    r"(?:"
    r"(?:s(?P<season>\d{1,2})\s*e(?P<se_ep>\d{1,3}))|"
    r"(?:第\s*(?P<cn_ep>\d{1,3}|[一二三四五六七八九十]+)\s*[话話集卷巻部期])|"
    r"(?:(?P<ova_tag>ova|oad|oav|sp|special)\s*[-_.\s]*(?P<ova_num>\d{1,2})?)|"
    r"(?:(?P<vol_cn>上卷|下卷|中卷|前篇|后篇|後篇|前編|後編|完结篇|完結編))|"
    r"(?:(?:\bep|episode|vol\.?)\s*[-_.\s]*(?P<ep_num>\d{1,3}))|"
    r"(?:[\s\-_]+(?P<trail_num>\d{1,3})(?:\s*(?:v\d|end|fin|raw|uncensored|无修|無修))?$)"
    r")"
)
_BARE_EP_STEM_RE = re.compile(r"^(?:(?:ep|ova|oad|sp|vol|第)?\s*\d{1,3}\s*[话話集卷巻]?|上卷|下卷|前篇|后篇)$", re.I)

# Garbled / ad-prefixed dirty JAV hint (files that SHOULD go to clustered triage when unparsed & long)
_DIRTY_AD_PREFIX_RE = re.compile(
    r"(?:[a-z0-9]{2,15}\.(?:com|net|cc|xyz|tv|me|vip|top|org|la|pw|club)|"
    r"[\[【][^\]】]*(?:hhd800|sis001|1024|t66y|98t|sehuatang|jav|4k|hd|bt|mp4)[^\]】]*[\]】]|"
    r"[a-z]{2,6}[-_]?\d{2,5})",
    re.I,
)


@dataclass
class MediaClassification:
    content_type: str  # jav | fc2 | anime | cn | western | comic_3d | clip
    confidence: str    # high | medium | low
    reason: str
    should_scrape_jav: bool
    should_triage: bool
    has_metadata_expected: bool
    episode_group_key: str = ""
    episode_no: str = ""
    series_title: str = ""
    suggested_title: str = ""


def normalize_content_type(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s in VALID_CONTENT_TYPES:
        return s
    alias_map = {
        "av": "jav",
        "censored": "jav",
        "uncensored": "jav",
        "hentai": "anime",
        "ova": "anime",
        "里番": "anime",
        "动漫": "anime",
        "国产": "cn",
        "国产厂牌": "cn",
        "cn_studio": "cn",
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
        "comic": "comic_3d",
        "short": "clip",
        "shorts": "clip",
        "小视频": "clip",
        "私藏": "clip",
        "private": "clip",
    }
    return alias_map.get(s, "")


def infer_dir_default_content_type(name: str = "", path: str = "") -> str:
    """Smartly infer an optional directory default content_type from folder name / path."""
    hay = f"{name} {path}".strip()
    if not hay:
        return ""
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
    if _CLIP_DIR_KW_RE.search(hay):
        return "clip"
    return ""


def parse_episode_info(filename: str, parent_dir: str = "") -> tuple[str, str, str]:
    """Parse multi-episode series info (Anitomy-inspired).

    Returns `(series_title, episode_no, episode_group_key)`.
    If stem is bare episode number (e.g. `01.mp4` inside `魔法少女/`), automatically uses `parent_dir`
    so `作品A/01.mp4` and `作品B/01.mp4` belong to separate series and NEVER collide.
    """
    stem = Path(filename).stem.strip()
    parent = Path(parent_dir).name.strip() if parent_dir else ""
    if not stem:
        return "", "", ""

    ep_no = ""
    series_raw = stem

    if _BARE_EP_STEM_RE.match(stem) and parent:
        ep_no = stem.upper()
        series_raw = parent
    else:
        m = _EP_EXPLICIT_RE.search(stem)
        if m:
            if m.group("se_ep"):
                ep_no = f"S{int(m.group('season')):02d}E{int(m.group('se_ep')):02d}"
            elif m.group("cn_ep"):
                ep_no = f"E{m.group('cn_ep')}"
            elif m.group("ova_tag"):
                n = m.group("ova_num") or "1"
                ep_no = f"{m.group('ova_tag').upper()}{int(n):02d}" if n.isdigit() else m.group("ova_tag").upper()
            elif m.group("vol_cn"):
                ep_no = m.group("vol_cn")
            elif m.group("ep_num"):
                ep_no = f"E{int(m.group('ep_num')):02d}"
            elif m.group("trail_num"):
                ep_no = f"E{int(m.group('trail_num')):02d}"
            series_raw = stem[: m.start()].strip(" -_.") or parent or stem

    # Clean release group tags / resolution brackets to get stable series title
    cleaned = _EP_STRIP_BRACKETS_RE.sub(" ", series_raw)
    cleaned = re.sub(r"(?i)\b(?:1080p|720p|2160p|4k|bdrip|webrip|hevc|x264|x265|10bit|uncensored|raw)\b", " ", cleaned)
    cleaned = re.sub(r"[\s._\-]+", " ", cleaned).strip()
    if not cleaned:
        cleaned = parent or stem

    if not ep_no:
        return cleaned, "", ""

    norm_key = re.sub(r"[\s._\-]+", "", cleaned).lower()
    ep_group_key = f"EP-{hashlib.sha1(norm_key.encode('utf-8')).hexdigest()[:10]}"
    return cleaned, ep_no, ep_group_key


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
    p = Path(file_path or filename or "unknown.mp4")
    fname = filename or p.name
    stem = p.stem
    parent_str = str(p.parent).replace("\\", "/")
    full_hay = f"{parent_str}/{fname}"
    tag_hay = " ".join(str(t) for t in (tags or [])) + " " + (studio or "")
    combined = f"{full_hay} {tag_hay}"

    def _with_ep(ctype: str, conf: str, reason: str, scrape_jav: bool, triage: bool, meta_exp: bool) -> MediaClassification:
        s_title, ep_no, ep_gk = ("", "", "")
        if ctype in ("anime", "comic_3d"):
            s_title, ep_no, ep_gk = parse_episode_info(fname, parent_str)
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
            series_title=s_title,
            suggested_title=suggested,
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
    if _FC2_RE.search(number or "") or _FC2_RE.search(fname) or re.search(r"/fc2(?:/|$)", parent_str, re.I):
        return _with_ep("fc2", "high", "fc2_code", scrape_jav=(not is_non_standard), triage=False, meta_exp=True)

    m_cn = _CN_CODE_RE.search(fname) or _CN_CODE_RE.search(number or "")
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

    # Standard JAV code (parsed cleanly by canonical.py!)
    if not is_non_standard and number:
        return _with_ep("jav", "high", "jav_code", scrape_jav=True, triage=False, meta_exp=True)

    # Folder soft hints for uncoded files (e.g. `01.mp4` inside `/media/里番/作品A/` or `/media/其他嘿嘿/`)
    folder_hint = infer_dir_default_content_type("", parent_str)
    if folder_hint:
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
        "clip",
        "low",
        "ambiguous_dirty_name" if looks_dirty_jav else "unclassified_clip",
        scrape_jav=False,
        triage=(looks_dirty_jav and not has_nfo),
        meta_exp=False,
    )


def extract_cn_code(filename: str) -> str:
    """Return normalized Chinese studio code (e.g. 'MD-0234', '91CM-120') if matched, else ''."""
    m = _CN_CODE_RE.search(filename or "")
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
