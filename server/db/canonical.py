"""Canonical key parser, version-tag extractor, and multi-part disc detector."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from server.db.ltx import ltx_filename_tags
from server.media.metadata_common import anime_location, without_numbered_hosts

AD_PREFIXES = (
    "hhd800.com@", "bbs2048.org@", "2048论坛@fun2048.com", "fun2048.com@", "icao.me@", "22-sht.me",
    "4k2.com@", "kcf9.com@", "zzpp01.com@", "freedl.org@", "www.98T.la@", "www.98T.la", "rh2048.com@",
    "big2048.com@", "guochan2048.com@", "x1080x.com@", "fulibl.com@", "sexinsex.net@", "sis001.com@",
    "h_720", "hhb_000", "7mmtv.tv@", "missav.com@", "jable.tv@", "supjav.com@", "netflav.com@",
)
AD_MARKERS = ("[456k.me]", "[ThZu.Cc]", "[Thz.la]", "[98t.tv]", "[LTX]", "【破解】", "【中字】", "【无码】", "[无码破解]")
AD_SUFFIXES = (
    "at Streamtape.com", "at Doodstream.com", "_restored", "(有水印)", "（有水印）",
    "-HD", "-FHD", "-whole", "-gg5", "-uncensored", "-cracked", "-leaked",
)
_SITE_MARKER_RE = re.compile("|".join(map(re.escape, sorted(AD_PREFIXES + AD_MARKERS, key=len, reverse=True))), re.I)
_AD_SUFFIX_RE = re.compile(
    r"\s+at\s+[a-z0-9.-]+\.(?:com|net|org|co|cc|tv|me|io|to)\b|_restored|[(（]\s*有水印\s*[)）]"
    r"|[-_](?:HD|FHD|whole|gg5|uncensored|cracked|leaked)\b", re.I,
)
_JUNK_VIDEO_RE = re.compile(
    r"直播盒子|美少女直播|美女直播|秀[场場]直播|妹妹直播|精彩直播|直播[间間]"
    r"|最新情[报報]|社[区區]最新|最新位址|最新地址|最新[网網]址|永久地址|永久域名|防失[联聯]|防屏蔽|回家地址"
    r"|信[誉譽]保[证證]|服[务務]全球|[注註][册冊]免[费費]送|房[间間]火爆|美女荷官|真人[视視][讯訊]"
    r"|澳[门門]威尼斯|葡京[赌賭][场場]|新葡京|澳[门門][银銀]河|太[阳陽]城|[开開]元棋牌|博彩|首存送|彩金"
    r"|18\+[游遊][戏戲]|[游遊][戏戲]大全|手[游遊]大全|[黄黃]油大全"
    r"|H[游遊][戏戲](?=[^/\\]*[a-z0-9-]+\.(?:com|net|org|cc|tv|co|vip)(?![a-z]))"
    r"|uur76\.mp4|uur93\.com\.mp4|[广廣]告[视視][频頻]",
    re.I,
)


def is_junk_ad_video(filename: str) -> bool:
    """Detect bundled torrent spam/promo video clips (including spaced-out & Traditional variants)."""
    raw = unicodedata.normalize("NFKC", str(filename or ""))
    # Never misclassify a real numbered work whose title happens to mention a keyword.
    if re.search(r"(?<![A-Za-z0-9])(?:FC2[-_\s]?PPV[-_\s]?\d{5,8}|HEYZO[-_\s]?\d{4}|[A-Za-z]{2,6}-\d{2,6})(?![A-Za-z0-9])", raw, re.I):
        return False
    compact = re.sub(r"\s+", "", raw)
    return bool(_JUNK_VIDEO_RE.search(raw) or _JUNK_VIDEO_RE.search(compact))


# Strip common download-site ad prefixes such as "hhd800.com@", "[site.cc]", "www.xxx.com-"
_AD_HOST = r"(?i:(?:https?://)?(?:www\.)?[a-z0-9-]+\.)"
_AD_TLD = (
    r"(?:com|net|org|cc|la|tv|me|io|co|vip|top|xyz|info|biz|pw|club|site|pro|app|gg|to|uk|jp|tw|hk|cx|sx|"
    r"ws|bz|li|im|one|fun|icu|live|online|store|shop|work|world|cloud|wiki|moe|ac|sh|ai)"
)
_DOMAIN_VIDEO = re.compile(
    rf"(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.){{1,4}}{_AD_TLD}"
    r"(?:\s*\(\d{1,3}\))?\.(?:mp4|m4v|mkv|webm|ts|avi|mov|wmv|flv|mpg|mpeg)", re.I | re.ASCII,
)


def is_domain_companion(path: str | Path, size: int) -> bool:
    """Small ad clip inside a numbered bundle. Never classify by size or substring alone."""
    if not 0 < size <= 64 * 1024**2:
        return False
    parent, _, leaf = unicodedata.normalize("NFKC", str(path)).replace("\\", "/").rpartition("/")
    if not _DOMAIN_VIDEO.fullmatch(leaf.strip()) or re.search(r"[a-zA-Z]{2,8}-[0-9]{2,6}", leaf):
        return False
    folder = parent.rsplit("/", 1)[-1]
    return any(p.search(folder) for p in (_FC2_RE, _HEYZO_RE, _DATE_UNCENSORED_RE,
                                          _BARE_DATE_UNCENSORED_RE, _TOKYO_HOT_RE, _STD_CODE_RE))


_AD_PREFIX_RE = re.compile(
    rf"^(?:(?:\[[^\]]+\]|\([^\)]+\)|【[^】]+】)\s*|{_AD_HOST}{_AD_TLD}[@_\-\s]+)+",
    re.I,
)
_BRACKET_CODE_RE = re.compile(r"[\[【(]\s*([a-z0-9]{2,8}-\d{2,5})\s*[\]】)]", re.I)
# Only mask explicit measurements when guessing a number from a file. The
# prefix alone is ambiguous (HEVC_10bit is metadata, HEVC-010 is a code).
_MEDIA_UNIT_RE = re.compile(
    r"(?:(?<![a-z0-9])hdr10|(?<!\d)(?:\d{1,2}[\s_-]?bits?|\d{2,3}(?:\.\d+)?\s?(?:fps|hz)"
    r"|(?:480|576|720|1080|1440|2160|4320)[pi]|\d{3,4}[x×]\d{3,4}))(?![a-z0-9])", re.I,
)
# Without a separator require a lowercase-to-uppercase boundary or an explicit code hyphen.
_GLUED_AD_PREFIX_RE = re.compile(
    rf"^{_AD_HOST}(?:{_AD_TLD}"
    r"(?=(?:[A-Z]{2,6}|\d{3}[A-Z]{3,5})[-_\s]?\d{2,5}|FC2|HEYZO|1PON|CARIB)"
    rf"|(?i:{_AD_TLD})" r"(?=[A-Za-z]{2,6}-\d{2,5}))"
)

# Keep the three catalog digits before a glued version (HMN-7880.11.2LtX) or counter (SONE-2001発).
_INLINE_LTX = r"(?<=\d)\d+\.\d+(?:\.\d+)*\s*ltx(?![a-z0-9])"
_LTX_SUFFIX_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,6}[-_\s]?\d{3})" + _INLINE_LTX, re.I)
_COUNTER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,6}-\d{3})\d+(?=[発人本番時間回名連歳才日枚個度弾作選位割倍%％])")


def _clean_candidate(text: str) -> str:
    text = _AD_SUFFIX_RE.sub("", _SITE_MARKER_RE.sub("", text)).strip(" -_@.")
    text = _AD_PREFIX_RE.sub("", text).strip()
    text = _GLUED_AD_PREFIX_RE.sub("", text)
    text = _LTX_SUFFIX_RE.sub(r"\1", text)
    return _COUNTER_RE.sub(r"\1", text)


# Multi-part suffixes: explicit CD/Disc/Part takes strict priority over single-letter (-A/-B only; NEVER treat -C sub tag as CD3!)
_EXPLICIT_PART_RE = re.compile(
    r"(?<![a-z])(?:cd|disc|disk|part)[\s._-]?(0?[1-9]|[1-9]\d)(?=$|[-_\s.]|\b)",
    re.I,
)
_LETTER_PART_RE = re.compile(r"[-_]([abAB])(?=$|[-_\s\.]|\b)")

# FC2-PPV-1234567
_FC2_RE = re.compile(r"(?<![A-Za-z0-9])FC2[-_\s]*(?:PPV[-_\s]*)?(\d{5,8})(?!\d)", re.I)

# Uncensored date/dash styles: 1PONDO 010123_001, CARIB 010123-001, HEYZO-1234, 10MUSUME, bare 010123_001 / 010123-001
_HEYZO_RE = re.compile(r"(?<![A-Za-z0-9])HEYZO[-_\s]*(\d{3,5})(?!\d)", re.I)
_TOKYO_HOT_RE = re.compile(r"(?<![A-Za-z0-9])(?:TOKYO[-_\s]?HOT[-_\s]*)?(n\d{4}|k\d{4})(?!\d)", re.I)
_DATE_UNCENSORED_RE = re.compile(
    r"(?<![A-Za-z0-9])(1PONDO|1PON|CARIB|CARIBBEANCOM|10MUSUME|PACOPACOMAMA|PACO|MURAMURA)[-_\s]*(\d{6})([-_])(\d{2,3})(?!\d)",
    re.I,
)
_BARE_DATE_UNCENSORED_RE = re.compile(r"(?<![A-Za-z0-9])(\d{6})([-_])(\d{2,3})(?!\d)")
# Amateur 3-digit prefix codes (259LUXU-1700, 200GANA-2800, 300MIUM-900, 261ARA-500) + Classic JAV code
_STD_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{3}[A-Za-z]{3,5}|T28|S2MBD|3DSVR|550ENE|[A-Za-z]{2,6})[-_\s]?(\d{2,5})(?![0-9])",
    re.I,
)
_GENERIC_NON_CODE_WORDS = {
    "CLIP", "VID", "VIDEO", "IMG", "DSC", "MOV", "MP4", "MKV", "AVI", "WMV",
    "PART", "DISC", "DISK", "CD", "EP", "VOL", "FILE", "TEST", "DEMO", "CAM",
    "REC", "CAP", "SAMPLE", "TRACK", "MOVIE", "UNKNOWN", "TEMP", "BACKUP",
}
_KEEP_2DIGIT_PREFIXES = {
    "T28", "GIGA", "THP", "GIGP", "SPSG", "GRET", "GHKR", "GHKO", "GHKP",
    "GHPM", "GHTK", "GINE", "GIRO", "GRED", "GSAD", "GTJ", "GVRD", "ZMAR", "TBSS", "ZEAA",
}

_VERSION_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("中字", re.compile(r"(?:[-_\s\.\[\(](?:C|CH|CHS|CHT|CN|SUB)(?=$|[-_\s\.\]\)\b])|中字|中文|字幕)", re.I)),
    ("破解", re.compile(r"(?:[-_\s\.\[\(]UC(?=$|[-_\s\.\]\)\b])|破解|无码破解|無碼破解|モザイク破壊|破壊版|無修正破壊|马赛克破坏|馬賽克破壞|去码|去马|除码|demosaic|de-mosaic|decensored|cracked)", re.I)),
    ("无码流出", re.compile(r"(?:流出|leaked|uncensored[\s_-]?leak)", re.I)),
    ("无码", re.compile(r"(?:[-_\s\.\[\(]U(?=$|[-_\s\.\]\)\b])|无码|無碼|uncensored)", re.I)),
    ("4K", re.compile(r"(?:\b4k\b|2160p)", re.I)),
    ("1080P", re.compile(r"\b1080p\b", re.I)),
    ("720P", re.compile(r"\b720p\b", re.I)),
    ("HDR", re.compile(r"\bhdr(?:10|(?!-\d{2,5}\b))\b", re.I)),
    ("60FPS", re.compile(r"\b60fps\b", re.I)),
]


@dataclass
class ParsedMediaIdentity:
    canonical_key: str
    number: str
    is_non_standard: bool = False
    disc_part: str = ""
    version_tags: list[str] = field(default_factory=list)


def normalize_number(raw: str) -> str:
    """Normalize an explicit catalog number into a canonical_key."""
    s = (raw or "").strip()
    if not s:
        return ""
    s = _clean_candidate(s)

    m = _FC2_RE.search(s)
    if m:
        return f"FC2-PPV-{m.group(1)}"

    m = _HEYZO_RE.search(s)
    if m:
        return f"HEYZO-{m.group(1).zfill(4)}"

    m = _DATE_UNCENSORED_RE.search(s)
    if m:
        brand = m.group(1).upper()
        if brand == "1PON":
            brand = "1PONDO"
        elif brand == "CARIBBEANCOM":
            brand = "CARIB"
        elif brand == "PACOPACOMAMA":
            brand = "PACO"
        return f"{brand}-{m.group(2)}-{m.group(4)}"

    m = _BARE_DATE_UNCENSORED_RE.search(s)
    if m:
        return f"{m.group(1)}{m.group(2)}{m.group(3)}"

    m = _TOKYO_HOT_RE.search(s)
    if m and not re.search(r"[A-Za-z]{2,6}[-_\s]?\d{2,5}", s):
        return m.group(1).upper()

    for m in _STD_CODE_RE.finditer(s):
        prefix = m.group(1).upper()
        if prefix in _GENERIC_NON_CODE_WORDS:
            continue
        digits = m.group(2)
        if len(digits) < 3 and prefix not in _KEEP_2DIGIT_PREFIXES:
            digits = digits.zfill(3)
        return f"{prefix}-{digits}"

    m = _TOKYO_HOT_RE.search(s)
    if m:
        return m.group(1).upper()

    cleaned = re.sub(r"[^A-Za-z0-9\-_]+", "-", s.upper()).strip("-")
    return cleaned


_LEADING_ZERO_CODE_RE = re.compile(
    r"^\s*(\d{3}[A-Za-z]{3,5}|T28|S2MBD|3DSVR|550ENE|[A-Za-z]{2,8})[-_\s]?(\d{1,5})\s*$",
    re.I,
)


def _split_prefix_number(raw: str) -> tuple[str, str] | None:
    """Split a standard prefix+number code like GHMT-036 / GHMT-36 / T28-09."""
    s = (raw or "").strip()
    if not s:
        return None
    if _FC2_RE.fullmatch(s) or _DATE_UNCENSORED_RE.fullmatch(s) or _BARE_DATE_UNCENSORED_RE.fullmatch(s):
        return None
    m = _LEADING_ZERO_CODE_RE.fullmatch(s)
    if not m:
        return None
    prefix = m.group(1).upper()
    if prefix in _GENERIC_NON_CODE_WORDS:
        return None
    return prefix, m.group(2)


def code_equivalence_key(raw: str) -> str:
    """Return a leading-zero-invariant identity for prefix+number codes (e.g. GHMT-036 == GHMT-36)."""
    s = (raw or "").strip()
    if not s:
        return ""
    parts = _split_prefix_number(s)
    if parts:
        prefix, digits = parts
        stripped = digits.lstrip("0") or "0"
        return f"{prefix}:{stripped}"
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def codes_equivalent(a: str, b: str) -> bool:
    """True when two catalog codes refer to the same work, allowing leading-zero differences."""
    ka = code_equivalence_key(a)
    kb = code_equivalence_key(b)
    return bool(ka and kb and ka == kb)


def code_search_variants(raw: str, *, max_variants: int = 2) -> list[str]:
    """Return primary code plus leading-zero sibling spelling(s) when number < 100 or zero-padded.

    Examples:
      - GHMT-036 -> ['GHMT-036', 'GHMT-36']
      - GHMT-36  -> ['GHMT-36', 'GHMT-036']
      - GHMT-005 -> ['GHMT-005', 'GHMT-05'] (or + 'GHMT-5' when max_variants >= 3)
      - ABF-403  -> ['ABF-403'] (no extra queries for standard >= 100 codes)
    """
    s = (raw or "").strip()
    if not s:
        return []
    parts = _split_prefix_number(s)
    if not parts:
        return [s]
    prefix, digits = parts
    num = int(digits)
    primary = f"{prefix}-{digits}"
    if num <= 0 or (num >= 100 and not digits.startswith("0")):
        return [primary]
    out: list[str] = [primary]
    candidates: list[str] = []
    unpadded = str(num)
    two_digit = f"{num:02d}"
    three_digit = f"{num:03d}"
    if len(digits) >= 3:
        candidates.extend([f"{prefix}-{two_digit}", f"{prefix}-{unpadded}"])
    elif len(digits) == 2:
        candidates.extend([f"{prefix}-{three_digit}", f"{prefix}-{unpadded}"])
    else:
        candidates.extend([f"{prefix}-{three_digit}", f"{prefix}-{two_digit}"])
    for cand in candidates:
        if cand not in out:
            out.append(cand)
        if len(out) >= max(1, max_variants):
            break
    return out


def code_matches_text(target_code: str, text: str) -> bool:
    """Check whether `text` mentions `target_code` (or a leading-zero variant) with digit boundaries."""
    if not target_code or not text:
        return False
    parts = _split_prefix_number(target_code)
    if not parts:
        compact = re.sub(r"[^A-Za-z0-9]", "", target_code).upper()
        return bool(compact and compact in re.sub(r"[^A-Za-z0-9]", "", text).upper())
    prefix, digits = parts
    stripped = digits.lstrip("0") or "0"
    pat = rf"(?<![A-Za-z0-9]){re.escape(prefix)}[-_\s\.]*0*{re.escape(stripped)}(?!\d)"
    return re.search(pat, text, re.I) is not None


def extract_version_tags(text: str, *, filename: str | None = None) -> list[str]:
    text = re.sub(rf"(?i)(?<![a-z0-9])(?:www\.)?[a-z0-9-]+\.{_AD_TLD}(?=[@_\-\s]|$)", " ", text)
    tags = list(ltx_filename_tags(filename if filename is not None else text))
    text = text.replace("_", " ")  # Video tags bounded by underscores are separate words.
    for label, pat in _VERSION_RULES:
        if pat.search(text):
            tags.append(label)
    # UC includes Chinese subtitles. Never infer LTX from UC or a generic U tag.
    if "破解" in tags and "中字" not in tags:
        if re.search(r"[-_\s\.\[\(]UC(?=$|[-_\s\.\]\)\b])", text, re.I):
            tags.append("中字")
    return sorted(set(tags))


def extract_disc_part(stem: str) -> str:
    m = _EXPLICIT_PART_RE.search(stem)
    if m:
        return f"CD{int(m.group(1))}"
    m2 = _LETTER_PART_RE.search(stem)
    if m2:
        idx = ord(m2.group(1).upper()) - ord("A") + 1
        return f"CD{idx}"
    return ""


def parse_media_identity(
    file_path: str | Path,
    explicit_number: str = "",
) -> ParsedMediaIdentity:
    """Resolve canonical_key, disc_part, and version_tags from filename and optional NFO number."""
    p = Path(str(file_path).replace("\\", "/"))
    stem = p.stem
    parent_name = p.parent.name if p.parent else ""
    combined_for_tags = f"{parent_name} {stem}"
    version_tags = extract_version_tags(combined_for_tags, filename=p.name)
    disc_part = extract_disc_part(stem)

    if explicit_number and explicit_number.strip():
        ck = normalize_number(explicit_number)
        if ck:
            return ParsedMediaIdentity(
                canonical_key=ck,
                number=ck,
                is_non_standard=False,
                disc_part=disc_part,
                version_tags=version_tags,
            )

    # A fansub distribution identifier is not a JAV product number.
    candidates = () if anime_location(str(p.parent), p.name) else (stem, parent_name)
    for candidate in candidates:
        cleaned = without_numbered_hosts(_clean_candidate(candidate))
        cleaned = _MEDIA_UNIT_RE.sub(" ", cleaned)
        for pat in (_FC2_RE, _HEYZO_RE, _DATE_UNCENSORED_RE, _BARE_DATE_UNCENSORED_RE, _TOKYO_HOT_RE):
            if pat.search(cleaned):
                ck = normalize_number(cleaned)
                if ck:
                    return ParsedMediaIdentity(
                        canonical_key=ck,
                        number=ck,
                        is_non_standard=False,
                        disc_part=disc_part,
                        version_tags=version_tags,
                    )
        # An ad block may also contain a bracketed work number. Only a single
        # explicit code is a fallback, after numbers outside the brackets.
        if prefix := _AD_PREFIX_RE.match(candidate):
            bracketed = _BRACKET_CODE_RE.findall(prefix[0])
            if len(bracketed) == 1:
                cleaned += " " + bracketed[0]
        for m in _STD_CODE_RE.finditer(cleaned):
            if m.group(1).upper() in _GENERIC_NON_CODE_WORDS:
                continue
            ck = normalize_number(m.group(0))
            if ck:
                return ParsedMediaIdentity(
                    canonical_key=ck,
                    number=ck,
                    is_non_standard=False,
                    disc_part=disc_part,
                    version_tags=version_tags,
                )

    # Non-standard fallback: stable fingerprint based on normalized filename + parent
    fp_src = f"{parent_name.lower()}/{stem.lower()}".encode("utf-8", errors="ignore")
    digest = hashlib.sha1(fp_src).hexdigest()[:12].upper()
    ck = f"NONSTD-{digest}"
    return ParsedMediaIdentity(
        canonical_key=ck,
        number=stem[:64],
        is_non_standard=True,
        disc_part=disc_part,
        version_tags=version_tags,
    )
