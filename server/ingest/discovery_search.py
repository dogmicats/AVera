"""Scoped recall and per-source accounting for explicit searches. No delivery here."""
import json
import re
import unicodedata
from collections import Counter

from server.domains.creator_review import clean_name, compact, match_term
from server.media.cn_parser import to_simplified_zh

# No full release names, file paths or local aliases are sent by this adapter.
def variants(terms):
    result = list(terms)
    for query in terms:
        for other in (to_simplified_zh(query), clean_name(query), re.sub(r"[\s_\-]+", "", query)):
            if len(other) >= 2 and other.casefold() not in {s.casefold() for s in result}:
                result.append(other)
    return result[:8]


def matches(terms, text):
    text = to_simplified_zh(text[:4096])
    return any(match_term(to_simplified_zh(t), text) for t in terms)


def saved(db, uid, terms, series):
    """Personal search uses only this user's saved hints. Never fan out private terms."""
    keys = [compact(t) for t in terms if compact(t)]
    found, incomplete = [], False
    with db.user_db() as conn:
        if series:
            for row in conn.execute("SELECT items_json FROM short_drama_sources WHERE user_id=?", (uid,)):
                try:
                    entries = json.loads(row[0])
                except (ValueError, TypeError, RecursionError):
                    incomplete = True
                    continue
                if not isinstance(entries, list):
                    incomplete = True
                    continue
                for item in entries:
                    if not isinstance(item, dict) or not isinstance(item.get("title"), str):
                        incomplete = True
                        continue
                    if matches(terms, item["title"]):
                        found.append(item)
        # Only use hints deliberately retained by this user. Never query the legacy shared cache.
        for row in conn.execute(
                "SELECT title,uri,file_size FROM sniff_scoped WHERE user_id=? AND protocol IN ('magnet','ed2k') "
                "ORDER BY id DESC LIMIT 20000", (uid,)):
            if not isinstance(row[0], str):
                incomplete = True
                continue
            text = compact(row[0])
            if any(key in text for key in keys):
                found.append({"title": row[0], "uri": row[1], "file_size": row[2]})
    return found, incomplete


def explain(tried, failed, stats):
    rows = []
    for source in dict.fromkeys([*tried, *sorted(failed)]):
        counts = stats.get(source, Counter())
        status = ("partial" if counts["responded"] else "failed") if source in failed else (
            "matched" if counts["matched"] else "filtered" if counts["seen"] else "empty")
        rows.append(dict(source=source, status=status, seen=counts["seen"], matched=counts["matched"],
                         added=counts["added"], discarded=counts["seen"] - counts["matched"]))
    return rows


_RANGE = re.compile(
    r"(?<!\d)(?:(?:第\s*(?P<season>\d{1,2})\s*季|S(?P<s>\d{1,2}))\s*)?"
    r"(?:第|EP?)?\s*(?P<a>\d{1,3})\s*[集话期]?\s*(?:-|~|～|至|到|—)\s*"
    r"(?:第|EP?)?\s*(?P<b>\d{1,3})(?!\d)\s*[集话期]?", re.I)
_CUT = re.compile(r"精剪|混剪|剪辑|高光|片段|预告|花絮|解说|速看|抢先看|trailer|highlights?", re.I)
_THEME = re.compile(r"男同(?!学|事|桌|伴|行)(?:性恋|题材|志)?|男男|耽美|同志题材|(?<![a-z])(?:gay|bl(?![-_ ]?\d))(?![a-z])", re.I)


def theme(title):
    value = unicodedata.normalize("NFKC", title).replace("\u200b", "")
    return "male_romance" if _THEME.search(value) or re.search(
        r"男[×xX✕/＆&]男|男性向け男性|男生[和与]男生的恋爱|男孩[间之]+的爱情|同性爱情[（(]男|"
        r"(?<![a-z])(?:yaoi|boys?['’]?\s*love|m/m|g[. _-]a[. _-]y)(?![a-z])", value, re.I
    ) else "unknown"


def allowed_listing(item):
    parts = [item.get(k) for k in ("title", "category", "summary", "description", "genre", "tags", "subtitle")]
    return item.get("theme") != "male_romance" and theme(" ".join(str(x) for x in parts if x)) == "unknown"


def drama_display(item):
    """Three feeds append an advertising sentence. Keep raw identity for all joins."""
    title = item["title"]
    if item.get("source") not in ("net", "recent", "happ") or item.get("locked_fields") or item.get("manual"):
        return title, ""
    m = re.fullmatch(r"([^:：]{2,})[:：]([^:：]{5,})", title)
    if not m:
        return title, ""
    name, tail = (v.strip() for v in m.groups())
    if (len(name) < 2 or len(re.findall(r"[一-鿿]", tail)) < 5
            or re.search(r"(?:第.{1,4}[季部章集]|[上下前后]篇|篇$|篇章|特别版|番外|剧场版|续集|外传|S\d+)", tail, re.I)):
        return title, ""
    return name, tail


def span(title):
    """Coverage is declared by a title, never a proof of playback or completeness."""
    cut = bool(_CUT.search(title))
    match = _RANGE.search(title)
    if match and re.search(r"第|[集话期]|EP?\s*\d|合集|全集", match[0] + title[match.end():match.end()+4], re.I):
        first, last = int(match["a"]), int(match["b"])
        if 0 < first < last <= 500 and not re.match(r"\s*[-~至到]\s*\d", title[match.end():]):
            return dict(start=match.start(), season=int(match["s"] or match["season"] or 0),
                        first=first, last=last, format="clip" if cut else "bundle")
    if cut or re.search("合集|全集|合辑|合并版", title):
        return dict(start=len(title), season=0, first=0, last=0, format="clip" if cut else "unknown")
    return None


def coverage(title):
    value = span(title)
    if not value:
        return {}
    label = {"clip": "剪辑 · 不计完整集数", "unknown": "合集 · 范围待确认",
             "bundle": f"标注第 {value['first']}–{value['last']} 集 · 合辑"}[value["format"]]
    return {"format": value["format"], "coverage_label": label, "range_season": value["season"],
            "episode_range": [value["first"], value["last"]] if value["format"] == "bundle" else []}
