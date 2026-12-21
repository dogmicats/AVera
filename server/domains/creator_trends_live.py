"""Live trending creator aggregator powered by real public release/seeder signals.

Mines genuinely active creators (OnlyFans / Fansly / Twitter / 国产自拍) from live public RSS feeds
using real release frequency + seeder heat — never fabricated static lists.
"""
from __future__ import annotations

import datetime as dt
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Any
from urllib.parse import quote_plus

import httpx

from server.domains.creators import _CLUSTER_STOPWORDS, _SCENE_TAG_KEYWORDS
from server.media.cn_parser import _creator as parse_cn_creator, strip_ad_domains, to_simplified_zh
from server.media.metadata_common import ascii_tag_matches
from server.plugins.site_adapters import sites

_LIVE_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("OnlyFans", "onlyfans", "OnlyFans"),
    ("Fansly", "onlyfans", "Fansly"),
    ("国产", "cn_selfie", "国产自拍"),
    ("推特", "cn_selfie", "Twitter"),
)

_OF_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[\[\(【\s])(?:OnlyFans|Fansly)\s*[-–—:：|]\s*([A-Za-z][A-Za-z0-9_. ]{1,28}?)(?=\s*(?:[-–—|｜\[\(【]|20\d{2}|collection|pack|bundle|leaked|mega|onlyfans|fansly|合集|全集|新作|$))", re.I),
    re.compile(r"[\[\(【]\s*(?:OnlyFans|Fansly)\s*[\]\)】]\s*([A-Za-z][A-Za-z0-9_. ]{1,28}?)(?=\s*(?:[-–—|｜\[\(【]|20\d{2}|collection|pack|bundle|leaked|合集|全集|$))", re.I),
    re.compile(r"^([A-Za-z][A-Za-z0-9_.]{2,24})\s*[-–—]\s*(?:OnlyFans|Fansly)\b", re.I),
)

_CN_BRACKET_RE = re.compile(r"[【\[『]\s*([^】\]』]{2,18}?)\s*[】\]』]")
_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9.])@([A-Za-z][A-Za-z0-9_]{2,28})")
_BAD_TREND_NAMES: frozenset[str] = _CLUSTER_STOPWORDS | {
    "onlyfans", "fansly", "pornhub", "twitter", "x", "telegram", "tg", "patreon", "manyvids",
    "chaturbate", "myfreecams", "camsoda", "stripchat", "bongacams", "adult", "asian", "chinese",
    "japanese", "korean", "amateur", "leaked", "leak", "pack", "mega", "bundle", "archive",
    "update", "latest", "complete", "full", "collection", "uncensored", "hd", "4k", "1080p",
    "720p", "2024", "2025", "2026", "麻豆", "糖心", "天美", "星空", "精东", "果冻", "蜜桃",
    "国产", "自拍", "网黄", "网红", "福利姬", "探花", "合集", "精品", "无水印", "高清", "流出",
    "泄密", "原画", "完整版", "最新", "原创", "国产精品", "国产原创", "推特网黄", "推特网红",
    "极品", "反差", "反差婊", "女神", "大神", "精选", "推荐", "稀缺", "资源", "下载",
}


from server.domains.creator_review import uncertain


def _clean_candidate_name(raw: str) -> str:
    s = strip_ad_domains(to_simplified_zh(raw or ""))
    s = re.sub(r"\s+", " ", s).strip(" -_·•|｜:：()（）[]【】")
    s = re.sub(r"\s*(?:20\d{2}(?:[-./]\d{1,2})?|合集|全集|全套|打包|新作|最新|精选|流出|泄密|无水印|高清|原画|collection|pack|bundle|onlyfans|fansly)+$", "", s, flags=re.I).strip(" -_·•|｜")
    if len(s) < 2 or len(s) > 28 or uncertain(s):
        return ""
    if s.casefold() in _BAD_TREND_NAMES:
        return ""
    if re.fullmatch(r"[\d\s\-_./]+", s):
        return ""
    if re.search(r"\.(?:com|net|org|cc|tv|xyz|vip|top|mp4|mkv|zip|rar)$", s, re.I):
        return ""
    if re.search(r"^(?:http|www\.|fc2|ppv|ssis|snis|ipx|mida|abf|sone|jur|ebwh)", s, re.I):
        return ""
    return s


def _extract_creator_from_release(title: str, default_kind: str, default_platform: str) -> tuple[str, list[str], str, str]:
    """Extract (creator_name, aliases, kind, platform) from a public release title."""
    cleaned = strip_ad_domains(title or "")
    # 1. Strong Chinese/known creator patterns
    name, aliases, plat = parse_cn_creator(cleaned)
    name = _clean_candidate_name(name)
    if name:
        kind = "onlyfans" if plat in ("onlyfans", "fansly") else default_kind
        return name, [a for a in aliases if _clean_candidate_name(a)], kind, (plat or default_platform)

    # 2. OnlyFans / Fansly structured title patterns
    for rx in _OF_NAME_PATTERNS:
        m = rx.search(cleaned)
        if m:
            cand = _clean_candidate_name(m.group(1))
            if cand:
                plat_hit = "Fansly" if "fansly" in cleaned.lower() else "OnlyFans"
                return cand, [], "onlyfans", plat_hit

    # 3. @handle mention
    hm = _HANDLE_RE.search(cleaned)
    if hm:
        cand = _clean_candidate_name(hm.group(1))
        if cand:
            return cand, [f"@{cand}"], "cn_selfie", "Twitter"

    # 4. Bracketed Chinese/creator prefix like 【小鹿】...
    for bm in _CN_BRACKET_RE.finditer(cleaned):
        cand = _clean_candidate_name(bm.group(1))
        if cand and not re.search(r"(?:探花|合集|自拍|流出|泄密|无水印|高清|完整|推荐|原画|国产|视频|推特|电报)", cand):
            return cand, [], default_kind, default_platform

    return "", [], default_kind, default_platform


def _extract_style_tags(texts: list[str], platform: str) -> list[str]:
    joined = " ".join(texts)
    low = joined.lower()
    tags: list[str] = []
    if platform and platform not in ("", "国产自拍"):
        tags.append(platform)
    for kw in _SCENE_TAG_KEYWORDS:
        if (ascii_tag_matches(kw, joined) if kw.isascii() else kw.lower() in low) and kw not in tags:
            tags.append(kw)
        if len(tags) >= 5:
            break
    return tags


def parse_sukebei_rss_items(xml_text: str) -> list[dict[str, Any]]:
    """Parse Sukebei RSS XML into normalized release records with seeders & downloads."""
    if not xml_text or "<rss" not in xml_text.lower():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        seeders = 0
        downloads = 0
        digest = ""
        size_text = ""
        pub_date = (item.findtext("pubDate") or "").strip()
        for child in item:
            tag = child.tag.rsplit("}", 1)[-1].lower()
            val = (child.text or "").strip()
            if tag == "seeders" and val.isdigit():
                seeders = int(val)
            elif tag == "downloads" and val.isdigit():
                downloads = int(val)
            elif tag == "infohash":
                digest = val
            elif tag == "size":
                size_text = val
        out.append({
            "title": title,
            "seeders": seeders,
            "downloads": downloads,
            "size_text": size_text,
            "pub_date": pub_date,
            "hash": digest,
        })
    return out


def fetch_live_creator_trends(
    proxy_router: Any = None,
    *,
    db: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 8.0,
    max_creators: int = 36,
) -> dict[str, Any]:
    """Fetch real-time trending creators from live public RSS seeder/release heat."""
    view = sites(db or proxy_router)
    agg: dict[str, dict[str, Any]] = {}
    fetched_feeds = 0
    total_releases = 0

    from server.ingest.creator_public import valid_hash
    indexed = []
    seen_releases = set()
    for query, default_kind, default_platform in _LIVE_QUERIES:
        url = view.url("sukebei", f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(query)}&c=2_2")
        kw: dict[str, Any] = {
            "timeout": timeout_sec,
            "follow_redirects": True,
            "headers": {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        }
        if transport is not None:
            kw["transport"] = transport
        elif proxy_router is not None:
            _ch, px = proxy_router.resolve(url, channel="scraper_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        try:
            with httpx.Client(**view.client_options("sukebei", url, kw)) as hc:
                resp = hc.get(url)
            if resp.status_code != 200:
                continue
            releases = parse_sukebei_rss_items(resp.text)
            fetched_feeds += 1
            total_releases += len(releases)
        except Exception:
            continue

        for rel in releases:
            release = rel["hash"].lower() if valid_hash(rel.get("hash")) else (
                rel["title"].strip().casefold(), rel["size_text"])
            if release in seen_releases:
                continue
            seen_releases.add(release)
            # A missing credit must not discard the publication itself.
            indexed.append(rel)
            name, aliases, kind, platform = _extract_creator_from_release(
                rel["title"], default_kind, default_platform,
            )
            if not name:
                continue
            key = (kind, to_simplified_zh(name).casefold())
            ent = agg.get(key)
            if ent is None:
                ent = {
                    "canonical_name": name,
                    "aliases": set(aliases),
                    "handles": set(a for a in aliases if a.startswith("@")),
                    "kind": kind,
                    "platform": platform,
                    "release_count": 0,
                    "total_seeders": 0,
                    "max_seeders": 0,
                    "total_downloads": 0,
                    "titles": [],
                }
                agg[key] = ent
            ent["aliases"].update(aliases)
            ent["handles"].update(a for a in aliases if a.startswith("@"))
            ent["release_count"] += 1
            ent["total_seeders"] += int(rel["seeders"])
            ent["max_seeders"] = max(ent["max_seeders"], int(rel["seeders"]))
            ent["total_downloads"] += int(rel["downloads"])
            clean_t = strip_ad_domains(rel["title"])[:80]
            if clean_t and clean_t not in ent["titles"] and len(ent["titles"]) < 5:
                ent["titles"].append(clean_t)

    # Rank by real release activity + seeder heat
    ranked: list[tuple[float, dict[str, Any]]] = []
    for ent in agg.values():
        # Filter out one-off zero-seeder noise
        if ent["release_count"] < 2 and ent["total_seeders"] < 15:
            continue
        heat = ent["total_seeders"] + ent["release_count"] * 18 + min(200, ent["total_downloads"] * 0.05)
        ranked.append((heat, ent))
    ranked.sort(key=lambda pair: (-pair[0], -pair[1]["release_count"], pair[1]["canonical_name"].casefold()))

    items: list[dict[str, Any]] = []
    today_label = dt.datetime.now(dt.timezone.utc).strftime("%m-%d")
    for rank_idx, (heat, ent) in enumerate(ranked[:max_creators], start=1):
        style_tags = _extract_style_tags(ent["titles"], ent["platform"])
        score = min(98.0, round(62.0 + min(36.0, heat / 12.0), 1))
        tier = "近期活跃"
        badge = f"发布热度 #{rank_idx} · {ent['release_count']} 部近期资源"
        if ent["total_seeders"] > 0:
            badge += f" · 热度 {ent['total_seeders']}"
        items.append({
            "canonical_name": ent["canonical_name"],
            "display_name": ent["canonical_name"],
            "aliases": sorted(a for a in ent["aliases"] if not a.startswith("@") and a != ent["canonical_name"])[:6],
            "handles": sorted(ent["handles"])[:4],
            "kind": ent["kind"],
            "platform": ent["platform"],
            "tier": tier,
            "bio": f"公开索引近期发布（{today_label} 更新）：近期收录 {ent['release_count']} 条热门发布，累计热度 {ent['total_seeders']}。",
            "style_tags": style_tags,
            "signature_works": ent["titles"][:3],
            "recent_highlights": ent["titles"][:2],
            "search_keywords": [ent["canonical_name"], *sorted(ent["aliases"])[:2]],
            "trend_score": score,
            "trend_badge": badge,
        })

    return {
        "ok": True,
        "feeds_fetched": fetched_feeds,
        "_public_releases": indexed,
        "releases_scanned": total_releases,
        "items": items,
    }
