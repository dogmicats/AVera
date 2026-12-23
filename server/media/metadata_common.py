"""Pure, network-free filename primitives shared by local metadata parsers."""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path, PurePosixPath


_ANIME_FOLDER = re.compile(r"里番|裏番|(?<![a-z])(?:hentai|anime)(?![a-z])", re.I)
_ANIME_RELEASE = re.compile(
    r"^\s*[\[【](?:(?:魔人|雷火剑|majin)[\]】]|[^\]】]{1,64}[\]】].*(?:第\s*\d+\s*[話话集]|\bOVA\b))", re.I,
)


def anime_location(folder: str, filename: str = "") -> bool:
    """Strong folder and fansub evidence, independent of any guessed catalogue number."""
    return bool(_ANIME_FOLDER.search(folder) or _ANIME_RELEASE.search(filename))


# An old library may still have a person called "Com" from earlier imports.
# Never turn a web address, media extension or its suffix into an automatic
# credit. Real manual and sidecar credits are intentionally outside this path.
_DOMAIN_SUFFIXES = frozenset(
    "com net org cc tv xyz vip me top site icu club cn io co info app gg tw hk jp "
    "shop online fun live link run mobi biz tech".split()
)
_SUFFIX = "|".join(sorted(_DOMAIN_SUFFIXES, key=lambda term: (-len(term), term)))
AD_DOMAIN = rf"[a-z0-9][a-z0-9.-]{{0,251}}\.(?:{_SUFFIX})(?![a-z0-9])"
_ADDRESS = re.compile(rf"[\[【(（]\s*{AD_DOMAIN}\s*[\]】)）]|(?:https?://)?{AD_DOMAIN}", re.I)
_DOTS = str.maketrans("．。｡", "...")


# A promotional host may itself look like a catalog code. Match the
# numbered label adjacent to the suffix, not the entire dotted filename.
# A full address match can consume the real code in MD-0234.Example.net.
_NUMBERED_HOST = re.compile(
    rf"(?<![a-z0-9])[a-z0-9]{{0,20}}[a-z][.-]?\d{{2,12}}[a-z0-9]{{0,12}}\.(?:{_SUFFIX})(?![a-z0-9])",
    re.I,
)


def without_numbered_hosts(value: str) -> str:
    """Mask address labels for code detection. Never change the display name."""
    if not any(mark in value for mark in ".．。｡"):
        return value
    return _NUMBERED_HOST.sub(" ", value.translate(_DOTS))


def without_domains(value: str) -> str:
    """Mask addresses, preserving punctuation in the rest of the title."""
    if not any(mark in value for mark in ".．。｡"):
        return value
    # Map punctuation for matching only. Replacing the original text would
    # turn unrelated Chinese full stops into western periods.
    normalized = value.translate(_DOTS)
    if normalized == value:
        return _ADDRESS.sub(" ", value)
    chunks = []
    start = 0
    for part in _ADDRESS.finditer(normalized):
        chunks.append(value[start:part.start()])
        start = part.end()
    return " ".join([*chunks, value[start:]])


def is_address_token(value: str) -> bool:
    raw = str(value or "").translate(_DOTS).strip(" @＠.-_").casefold()
    return (not raw or raw in _DOMAIN_SUFFIXES or raw in {
        "www", "http", "https", "mp4", "mkv", "avi", "mov", "wmv", "webm", "m4v",
    } or bool(_ADDRESS.fullmatch(raw)))


def ascii_tag_matches(tag: str, text: str) -> bool:
    """ASCII letters delimit abbreviations, including next to Chinese or digits."""
    return bool(re.search(r"(?<![A-Za-z])" + re.escape(tag) + r"(?![A-Za-z])", text, re.I))


def path_context(file_path: str | Path, library_root: str | Path = "") -> tuple[str, list[str]]:
    p = PurePosixPath(str(file_path).replace("\\", "/"))
    parents: list[str] = []
    root = PurePosixPath(str(library_root).replace("\\", "/")) if library_root else None
    # Never inherit the library root, its ancestors, or unrelated host directories.
    if root is not None and root not in p.parents:
        return p.stem, []
    for parent in p.parents:
        if parent == root or not parent.name:
            break
        parents.append(parent.name)
        if len(parents) == 3:
            break
    return p.stem, parents


_TECH_RE = re.compile(
    r"(?<![A-Za-z])(?:\d{3,4}p|[248]k|xxx|hevc|avc|[xh][ ._-]?26[45]|\d+bit|prt|uhd|fhd|hls|"
    r"web[ ._-]?(?:dl|rip)|bluray|aac(?:\d[ .]\d)?|\d+fps|\d+k)(?![A-Za-z])", re.I
)


def clean_technical(text: str) -> str:
    text = re.sub(r"[\[【][^\]】]*\.(?:com|cc|net|org|tv|xyz)[^\]】]*[\]】]", " ", text, flags=re.I)
    text = _TECH_RE.sub(" ", text)
    text = re.sub(r"(?<![A-Za-z])AI[ ._-]*Upscal(?:e|ed)(?![A-Za-z])", " ", text, flags=re.I)
    text = re.sub(r"[\[\]()【】]\s*[\[\]()【】]", " ", text)
    text = re.sub(r"[\[\]()【】]", " ", text)
    text = re.sub(r"[._]+", " ", text)
    return re.sub(r"\s+", " ", text).strip(" -_,.~")


def fingerprint_key(file_path: str | Path, oshash: str = "") -> str:
    """No media I/O: cloud/empty fallbacks include the entire source path."""
    value = oshash.upper() or hashlib.sha1(str(file_path).replace("\\", "/").encode("utf-8")).hexdigest().upper()
    return "FP-" + value


_DATE_PATTERNS = (
    (re.compile(r"(?<!\d)((?:19|20)\d{2})[-.](\d{1,2})[-.](\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{2})(?!\d)"), "short"),
    (re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})[, ]+((?:19|20)\d{2})\b", re.I), "english"),
)


def extract_date(text: str) -> tuple[str, str]:
    for pattern, order in _DATE_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        try:
            if order == "english":
                month = "jan feb mar apr may jun jul aug sep oct nov dec".split().index(m[1][:3].lower()) + 1
                parsed = date(int(m[3]), month, int(m[2]))
            elif order == "dmy":
                parsed = date(int(m[3]), int(m[2]), int(m[1]))
            else:
                parsed = date(int(m[1]) + (2000 if order == "short" else 0), int(m[2]), int(m[3]))
        except ValueError:
            continue
        return parsed.isoformat(), text[:m.start()] + " " + text[m.end():]
    return "", text
