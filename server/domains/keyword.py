"""Local search. One required group per word, field alternatives inside a group.

Port of the word grouping in Amane core/filters.py and the relevance levels
in api/browse.py. Keep the literal query intact for history and display.
"""
from __future__ import annotations

from functools import lru_cache
from itertools import product
import re

from server.db.canonical import code_search_variants
from server.db.text_norm import _char_map, norm_query


_SPLIT = re.compile(r"[\s,、，;/；|{}]+")
_CODE = re.compile(r"[a-z][a-z0-9]{0,11}[-_]\d{1,9}[a-z]?$", re.I)
_NON_CODE = re.compile(r"[-_\s]+")


def words(q: str) -> list[str]:
    parts = []
    for tok in _SPLIT.split(norm_query(q)):
        if _CODE.fullmatch(tok):
            parts.append(tok)
        else:
            parts.extend(w for w in re.split(r"[-_]+", tok) if w)
    return list(dict.fromkeys(parts))


@lru_cache(maxsize=1)
def _spellings():
    # Reverse the very same table used for simplified Chinese / Japanese
    # normalization. A cheap negative check must not hide a traditional title.
    variants = {}
    for point in (*_char_map(), *range(0xf900, 0xfb00), *range(0x2f800, 0x2fa20)):
        raw = chr(point)
        value = norm_query(raw)
        if raw != value and len(value) == 1:
            variants.setdefault(value, set()).add(raw)
    return variants


def spellings(terms) -> tuple[str, ...] | None:
    """None disables the prefilter. A large product must never be truncated."""
    forms = set()
    for term in terms:
        if not re.fullmatch(r"[\u3400-\u9fff\u3040-\u30ff]+", term):
            return None
        options = []
        size = 1
        for char in term:
            chars = {char, *_spellings().get(char, ())}
            size *= len(chars)
            if size + len(forms) > 36:
                return None
            options.append(chars)
        forms.update("".join(p) for p in product(*options))
    return tuple(forms)


def index(row: dict, names: list[str] | tuple[str, ...]) -> tuple[str, str, str, str, str]:
    """Lazily index a row in the versioned catalog snapshot. No private overrides here."""
    cached = row.get("_keywords")
    if cached is not None:
        return cached
    num = _NON_CODE.sub("", norm_query(row["number"] or ""))
    title = norm_query((row["title"] or "") + " " + (row["original_title"] or ""))
    cast = norm_query(" ".join((*row["_actors"], *names)))
    series = norm_query(row["series"] or "")
    rest = norm_query(" ".join([row["canonical_key"], row["number"] or "", row["studio"] or "",
                                row["director"] or "", *row["_tags"]]))
    return row.setdefault("_keywords", (num, title, cast, series, " ".join((rest, title, cast, series))))


def override_text(fields: dict) -> tuple[str, str]:
    texts = []
    for key in ("number", "title", "plot", "series", "studio", "actors", "tags", "note", "director"):
        value = fields.get(key)
        if isinstance(value, str):
            texts.append(value)
        elif isinstance(value, list):
            texts.extend(v for v in value if isinstance(v, str))
    return norm_query(" ".join(texts)), norm_query(str(fields.get("title") or ""))


class KeywordMatch:
    def __init__(self, tokens, expansions, *, any_word=False):
        self.terms = []
        for t in tokens:
            compact = _NON_CODE.sub("", t)
            compact_forms = [compact] if compact else []
            for var in code_search_variants(t, max_variants=3):
                cvar = _NON_CODE.sub("", norm_query(var))
                if cvar and cvar not in compact_forms:
                    compact_forms.append(cvar)
            self.terms.append((t, tuple(compact_forms), tuple(norm_query(v) for v in expansions[t] if v.strip())))
        self.any_word = any_word
        self.probe = None if any_word else next((v for t, _, more in self.terms if (v := spellings((t, *more)))), None)

    def possible(self, row, linked, override):
        if "_keywords" in row or override:
            return True
        ascii_term = None if self.any_word else next(
            ((word, compacts) for word, compacts, aliases in self.terms
             if word.isascii() and word.isalnum() and not aliases), None)
        if not self.probe and not ascii_term:
            return True
        text = " ".join([row["title"] or "", row["original_title"] or "", row["canonical_key"],
                         row["number"] or "", row["studio"] or "", row["series"] or "", row["director"] or "",
                         *row["_actors"], *linked, *row["_tags"]])
        if self.probe:
            return any(s in text for s in self.probe)
        word, compacts = ascii_term
        return (word in norm_query(text) or
                any(c in _NON_CODE.sub("", norm_query(row["number"] or "")) for c in compacts))

    def match(self, index, override=None) -> tuple[int, tuple[str, ...]] | None:
        num, title, cast, series, hay = index
        reasons = []
        rank = 4
        for word, compacts, variants in self.terms:
            matched_compact = next((c for c in compacts if c in num), "")
            if matched_compact:
                field = "番号"
                rank = min(rank, 0 if num == matched_compact else 1 if num.startswith(matched_compact) else 3)
            elif word in cast:
                field = "演员"
            elif word in title:
                field = "片名"
                rank = min(rank, 2)
            elif word in series:
                field = "系列"
                rank = min(rank, 3)
            elif word in hay:
                field = "资料"
            elif override and word in override[0]:
                field = "自定资料"
            elif any(v in hay or (override and v in override[0]) for v in variants):
                field = "别名或拼音"
            elif self.any_word:
                continue
            else:
                return None
            reasons.append(f"{field} · {word}")
        if not reasons:
            return None
        return rank, tuple(reasons)
