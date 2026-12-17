"""CJK normalization, pinyin/alias lookup, and SQLite relevance scoring.

Directly inherits the verified algorithm from legacy amane-user/core/text.py and
amane-user/data/{jp2s,t2s,pinyin,alias}.tsv.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from pathlib import Path

# These are versioned application resources, outside the ignored runtime data tree.
DATA_DIR = Path(__file__).resolve().parent.parent / "search_tables"

_SEP_RE = re.compile(
    r"[\s\-_·・./\\|,，、;；:：()（）\[\]【】「」『』!！?？'\"“”‘’+~@#&*]+"
)


@functools.lru_cache(maxsize=1)
def _char_map() -> dict[int, str]:
    table: dict[int, str] = {}
    for fname in ("jp2s.tsv", "t2s.tsv"):
        p = DATA_DIR / fname
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and len(parts[0]) == 1 and parts[1]:
                table[ord(parts[0])] = parts[1]
    return table


@functools.lru_cache(maxsize=1)
def load_builtin_aliases() -> dict[str, list[tuple[str, str]]]:
    """Map normalized alias -> list of (kind, target)."""
    out: dict[str, list[tuple[str, str]]] = {}
    p = DATA_DIR / "alias.tsv"
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            alias_norm = norm_query(parts[0])
            if alias_norm:
                out.setdefault(alias_norm, []).append((parts[1].strip(), parts[2].strip()))
    return out


@functools.lru_cache(maxsize=1)
def _pinyin_map() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    p = DATA_DIR / "pinyin.tsv"
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0]:
            out[parts[0]] = (parts[1], parts[2])
    return out


def to_simplified(text: str) -> str:
    if not text:
        return ""
    return text.translate(_char_map())


def norm_query(text: str) -> str:
    """NFKC + jp2s/t2s + lowercase + whitespace squeeze."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = to_simplified(s).lower()
    return re.sub(r"\s+", " ", s).strip()


def to_pinyin_keys(text: str) -> tuple[str, str]:
    """Return (initials, full_pinyin) for CJK text."""
    pmap = _pinyin_map()
    initials: list[str] = []
    full: list[str] = []
    for ch in to_simplified(text):
        entry = pmap.get(ch)
        if entry:
            initials.append(entry[0])
            full.append(entry[1])
        elif ch.isalnum():
            c = ch.lower()
            initials.append(c)
            full.append(c)
    return "".join(initials), "".join(full)


def _norm_kw(text: object) -> str:
    if not text:
        return ""
    s = to_simplified(unicodedata.normalize("NFKC", str(text))).lower()
    return _SEP_RE.sub("", s)


def _subseq(needle: str, hay: str) -> bool:
    if not needle:
        return False
    it = iter(hay)
    return all(ch in it for ch in needle)


def rel_score(text: object, kw: object) -> int | None:
    """Relevance rank (0=exact, 1=prefix, 2=word-prefix, 3=contains, 4=short-subseq, None=miss)."""
    name = _norm_kw(text)
    key = _norm_kw(kw)
    if not key or not name:
        return None
    if name == key:
        return 0
    if name.startswith(key):
        return 1
    raw = to_simplified(unicodedata.normalize("NFKC", str(text))).lower()
    for word in _SEP_RE.split(raw):
        if word and _norm_kw(word).startswith(key):
            return 2
    if key in name:
        return 3
    if 2 <= len(key) <= 6 and len(name) - len(key) <= 6 and _subseq(key, name):
        return 4
    return None
