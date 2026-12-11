"""Pure, network-free filename primitives shared by local metadata parsers."""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path, PurePosixPath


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
