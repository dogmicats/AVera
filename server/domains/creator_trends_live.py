"""Live trending creator aggregator powered by real public release/seeder signals.

Mines genuinely active creators (OnlyFans / Fansly / Twitter / 国产自拍 / 糖心 / 福利姬 / JVID)
from live public RSS feeds using real release frequency + seeder heat, purges non-human noise
via the strict influencer gatekeeper, and resolves genuine subject-attributed portraits & release
previews from official Fansly profile APIs and the exact Sukebei release detail pages.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus, urlsplit

import httpx

from server.domains.cn_influencer_engine import (
    extract_influencer_signal,
    is_clean_influencer_name,
    strip_noise_shells,
)
from server.domains.creator_review import uncertain
from server.domains.creators import _CLUSTER_STOPWORDS, _SCENE_TAG_KEYWORDS
from server.media.cn_parser import _creator as parse_cn_creator, strip_ad_domains, to_simplified_zh
from server.media.metadata_common import ascii_tag_matches
from server.plugins.site_adapters import sites

_LIVE_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("OnlyFans", "onlyfans", "OnlyFans"),
    ("Fansly", "onlyfans", "Fansly"),
    ("国产", "cn_selfie", "国产自拍"),
    ("推特", "twitter_creator", "Twitter"),
    ("糖心", "cn_selfie", "糖心Vlog"),
    ("福利姬", "cn_selfie", "福利姬"),
    ("JVID", "cn_selfie", "JVID"),
    ("SWAG", "cn_selfie", "SWAG"),
    ("Fansone", "onlyfans", "FansOne"),
    ("ManyVids", "onlyfans", "ManyVids"),
    ("CandFans", "onlyfans", "CandFans"),
    ("ED Mosaic", "cn_selfie", "ED Mosaic"),
    ("Cosplay", "cn_selfie", "Cosplay"),
    ("网黄", "cn_selfie", "国产自拍"),
)

_OF_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:^|[\[\(【\s])(?:OnlyFans|Fansly)\s*[-–—:：|]\s*([A-Za-z][A-Za-z0-9_. ]{1,28}?)"
        r"(?=\s*(?:[-–—|｜\[\(【]|20\d{2}|collection|pack|bundle|leaked|mega|onlyfans|fansly|合集|全集|新作|$))",
        re.I,
    ),
    re.compile(
        r"[\[\(【]\s*(?:OnlyFans|Fansly)\s*[\]\)】]\s*([A-Za-z][A-Za-z0-9_. ]{1,28}?)"
        r"(?=\s*(?:[-–—|｜\[\(【]|20\d{2}|collection|pack|bundle|leaked|合集|全集|$))",
        re.I,
    ),
    re.compile(r"^([A-Za-z][A-Za-z0-9_.]{2,24})\s*[-–—]\s*(?:OnlyFans|Fansly)\b", re.I),
)

_CN_BRACKET_RE = re.compile(r"[【\[『「]\s*([^】\]』」]{2,18}?)\s*[】\]』」]")
_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9.])@([A-Za-z][A-Za-z0-9_]{2,28})")

_BAD_TREND_NAMES: frozenset[str] = _CLUSTER_STOPWORDS | {
    "fantia", "fansone", "candfans", "myclub", "gumroad", "booth", "dlsite", "cosplaybunker", "swag", "中文字幕", "中字", "国语", "粤语", "无码", "有码", "字幕组", "高清中字", "官方", "开票", "开幕", "开篇", "大秀", "精选集",
    "onlyfans", "fansly", "pornhub", "twitter", "x", "telegram", "tg", "patreon", "manyvids",
    "chaturbate", "myfreecams", "camsoda", "stripchat", "bongacams", "adult", "asian", "chinese",
    "japanese", "korean", "amateur", "leaked", "leak", "pack", "mega", "bundle", "archive",
    "update", "latest", "complete", "full", "collection", "uncensored", "hd", "4k", "1080p",
    "720p", "2024", "2025", "2026", "2027", "麻豆", "糖心", "天美", "星空", "精东", "果冻", "蜜桃",
    "国产", "自拍", "网黄", "网红", "福利姬", "探花", "合集", "精品", "无水印", "高清", "流出",
    "泄密", "原画", "完整版", "最新", "原创", "国产精品", "国产原创", "推特网黄", "推特网红",
    "极品", "反差", "反差婊", "女神", "大神", "精选", "推荐", "稀缺", "资源", "下载",
    "ai增强", "ai高清", "2k修复", "4k增强", "4k修复", "全球首发", "精品自拍", "萝莉猎手",
    "新人首作", "大乱斗", "无码破解", "中文精选", "每日精选", "黄播", "直播", "私拍", "公鸡俱乐部",
    "糖心vlog", "jvid", "ed mosaic", "twav", "91制片厂", "乌鸦传媒", "大象传媒", "皇家华人",
}

_TREND_NOISE_RE = re.compile(
    r"(?:^swag(?:开票|开幕|开篇|大秀|企划|系列|合集|直播|女神|精选)|开票大秀|开幕大秀|中文字幕|国语对白|^ai\s*(?:增强|高清|修复|换脸|短剧)|^\d{1,2}月份?$|^20\d{2}年?|"
    r"全球首发|精品自拍|新人首作|福利私拍|免费国产|无水印|原版|完整版|高清版|增强版|"
    r"系列|国产篇|福利合集|合拍|大乱斗|约啪|爆操|内射|自慰|喷水|羡慕死|高潮|双洞|母狗|骚货|炮王|猎手|探花|"
    r"[，。！？!?~～]|"
    r"\s+(?:and|with|feat\.?|ft\.?|vs\.?|x|&)\s+|\s*[&×]\s*)",
    re.I,
)

# Hosts whose viewer pages embed a real preview image URL in HTML
_IMAGE_HOST_VIEWERS = (
    "imagetwist.com",
    "imgbox.com",
    "pixhost.to",
    "ibb.co",
    "postimg.cc",
    "imgbb.com",
)
_DIRECT_IMG_RE = re.compile(r"https?://[^\s\"'<>()]+\.(?:jpg|jpeg|png|webp)(?:\?[^\s\"'<>()]*)?", re.I)
_VIEWER_LINK_RE = re.compile(
    r"https?://(?:www\.)?(?:imagetwist\.com|imgbox\.com|pixhost\.to|ibb\.co|postimg\.cc)/[^\s\"'<>()]+",
    re.I,
)
_IGNORED_IMG_DOMAINS = (
    "nyaa.si", "sukebei.nyaa.si", "gravatar.com", "w3.org", "github.com",
    "pinterest.com", "pinimg.com", "shutterstock.com", "istockphoto.com",
)


def _clean_candidate_name(raw: str) -> str:
    s = strip_ad_domains(to_simplified_zh(raw or ""))
    s = re.sub(r"\s+", " ", s).strip(" -_·•|｜:：()（）[]【】『』「」")
    if (re.match(r"^(?:fantia|onlyfans|fansly|fansone|candfans|patreon|fanbox|pixiv|gumroad|booth|dlsite|twitter|x|weibo|tg|telegram|fc2|ppv|user|uid|id|creator|club|room|post|clip|video|member|account)[-_.\s#]*\d+$", s, re.I)
            or re.search(r"(?:同人|出版|倶楽部|俱乐部|部屋|住処|制作|編集部|スタジオ|アニメ|漫画|イラスト|CG集|音声|\banime\b|\bdoujin\b|\bhentai\b|\bmanga\b|\b3dcg\b|\billust\b|syndrome|\breducing\s*mosaic\b|\buncensored\b|\bcosplaytales\b|\bblue\s*moon\b)", s, re.I)
            or re.search(r"[\u3040-\u309f\u30a0-\u30ff]{9,}|(?:ばーじょん|バージョン|限定|特典|総集編)$", s)):
        return ""
    s = re.sub(
        r"\s*(?:20\d{2}(?:[-./]\d{1,2})?|合集|全集|全套|打包|新作|最新|精选|流出|泄密|无水印|高清|原画|"
        r"collection|pack|bundle|onlyfans|fansly)+$",
        "",
        s,
        flags=re.I,
    ).strip(" -_·•|｜")
    if len(s) < 2 or len(s) > 26 or uncertain(s):
        return ""
    if s.casefold() in _BAD_TREND_NAMES:
        return ""
    if _TREND_NOISE_RE.search(s):
        return ""
    if re.fullmatch(r"[\d\s\-_./月日年vpPVgGmM]+", s):
        return ""
    if re.search(r"\.(?:com|net|org|cc|tv|xyz|vip|top|mp4|mkv|zip|rar)$", s, re.I):
        return ""
    if re.search(r"^(?:http|www\.|fc2|ppv|ssis|snis|ipx|mida|abf|sone|jur|ebwh)", s, re.I):
        return ""
    # Reject sentence-length Chinese titles (real creator names are short nicknames/handles)
    cjk_count = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    if cjk_count > 8:
        return ""
    if not is_clean_influencer_name(s):
        return ""
    return s


def _normalize_platform(value: str) -> str:
    names = {"onlyfans": "OnlyFans", "fansly": "Fansly", "fansone": "FansOne", "candfans": "CandFans", "manyvids": "ManyVids", "fantia": "Fantia", "twitter": "Twitter", "swag": "SWAG", "jvid": "JVID", "糖心": "糖心Vlog", "糖心vlog": "糖心Vlog"}
    return names.get((value or "").strip().casefold(), value or "")


def _extract_creator_from_release(
    title: str,
    default_kind: str,
    default_platform: str,
    known_dict: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, list[str], str, str]:
    """Extract (creator_name, aliases, kind, platform) from a public release title."""
    cleaned = strip_noise_shells(strip_ad_domains(title or ""))
    structured = re.match(r"^\s*(?:[\[【]\s*(Fantia|OnlyFans|Fansly|FansOne|CandFans|Patreon|SWAG|JVID|糖心|中文字幕)\s*[\]】]\s*(?:[\[【]([^\]】]+)[\]】]|[-–—:：]\s*([^\[【]+))|(Fantia|OnlyFans|Fansly|FansOne|CandFans|Patreon|SWAG|JVID|糖心)\s*[-–—:：]\s*([^\[【]+))", title or "", re.I)
    if structured:
        platform = _normalize_platform(structured.group(1) or structured.group(4))
        raw = (structured.group(2) or structured.group(3) or structured.group(5)).strip()
        match = re.match(r"^(.+?)\s*[(（]([^()（）]+)[)）]$", raw)
        name = _clean_candidate_name(match.group(1) if match else raw)
        alias = _clean_candidate_name(match.group(2)) if match else ""
        if name:
            kind = "onlyfans" if platform in {"OnlyFans", "Fansly", "FansOne", "CandFans"} else default_kind
            return name, [alias] if alias else [], kind, platform if platform != "中文字幕" else _normalize_platform(default_platform)

    # 1. Unified offline influencer signal extractor (handles known dictionary, real @handles, role anchors, clean brackets)
    sig = extract_influencer_signal(cleaned, known_dict=known_dict or {})
    if sig.get("type") == "studio":
        return "", [], default_kind, default_platform
    if sig.get("type") == "creator" and sig.get("name"):
        cand = _clean_candidate_name(sig["name"])
        if cand:
            aliases = [a for a in (sig.get("aliases") or []) if _clean_candidate_name(a.lstrip("@"))]
            if sig.get("proof") == "at_handle":
                aliases.append("@" + cand)
            plat = default_platform
            low = cleaned.lower()
            if "fansly" in low:
                plat, ckind = "Fansly", "onlyfans"
            elif "onlyfans" in low:
                plat, ckind = "OnlyFans", "onlyfans"
            elif "jvid" in low:
                plat, ckind = "JVID", "cn_selfie"
            elif "糖心" in cleaned:
                plat, ckind = "糖心Vlog", "cn_selfie"
            elif "推特" in cleaned or "twitter" in low or any(a.startswith("@") for a in aliases):
                plat, ckind = "Twitter", "twitter_creator"
            else:
                ckind = default_kind
            return cand, aliases, ckind, plat

    # 2. Strong Chinese/known creator patterns
    name, aliases, plat = parse_cn_creator(cleaned)
    name = _clean_candidate_name(name)
    if name:
        kind = "onlyfans" if plat in ("onlyfans", "fansly") else default_kind
        return name, [a for a in aliases if _clean_candidate_name(a)], kind, _normalize_platform(plat or default_platform)

    # 3. OnlyFans / Fansly structured title patterns
    for rx in _OF_NAME_PATTERNS:
        m = rx.search(cleaned)
        if m:
            cand = _clean_candidate_name(m.group(1))
            if cand:
                plat_hit = "Fansly" if "fansly" in cleaned.lower() else "OnlyFans"
                return cand, [], "onlyfans", plat_hit

    # 4. @handle mention
    hm = _HANDLE_RE.search(cleaned)
    if hm:
        cand = _clean_candidate_name(hm.group(1))
        if cand:
            return cand, [f"@{cand}"], "twitter_creator", "Twitter"

    # 5. Bracketed creator name (skipping hype/quality/site brackets like 【AI增强】【全球首发】)
    for bm in _CN_BRACKET_RE.finditer(cleaned):
        cand = _clean_candidate_name(bm.group(1))
        if cand:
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
    """Parse Sukebei RSS XML into normalized release records with seeders, downloads & view URL."""
    if not xml_text or "<rss" not in xml_text.lower():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title or re.search(r"(?:同人|3DCG|アニメ|漫画|イラスト|CG集|Reducing\s*Mosaic|\bhentai\b|\banime\b)", title, re.I):
            continue
        guid = (item.findtext("guid") or "").strip()
        link = (item.findtext("link") or "").strip()
        view_url = guid if "/view/" in guid else (link if "/view/" in link else "")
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
            "view_url": view_url,
        })
    return out


def _make_client_kw(
    url: str,
    proxy_router: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 6.0,
    referer: str = "",
) -> dict[str, Any]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    }
    if referer:
        headers["Referer"] = referer
    kw: dict[str, Any] = {
        "timeout": timeout_sec,
        "follow_redirects": False,
        "trust_env": False,
        "headers": headers,
    }
    if transport is not None:
        kw["transport"] = transport
    elif proxy_router is not None:
        _ch, px = proxy_router.resolve(url, channel="scraper_proxy")
        if px:
            kw["proxy"] = px
    return kw


def _is_usable_img_url(url: str) -> bool:
    if not url or len(url) > 2048:
        return False
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if not host or "." not in host:
        return False
    return not any(host == d or host.endswith("." + d) for d in _IGNORED_IMG_DOMAINS)


def _is_viewer_host(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in _IMAGE_HOST_VIEWERS)


def _resolve_image_host_page(
    page_url: str,
    *,
    proxy_router: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 5.0,
) -> tuple[str, str]:
    """Resolve an image-host viewer page (imagetwist/imgbox/pixhost/ibb/postimg) to (direct_img_url, referer)."""
    try:
        if not _is_viewer_host(page_url) or urlsplit(page_url).username is not None:
            return "", ""
        kw = _make_client_kw(page_url, proxy_router=proxy_router, transport=transport, timeout_sec=timeout_sec)
        with httpx.Client(**kw) as hc:
            resp = hc.get(page_url)
        if resp.status_code != 200:
            return "", ""
        ct = (resp.headers.get("content-type") or "").lower()
        if ct.startswith("image/"):
            return str(resp.url), ""
        body = resp.text[:120_000]
        # Prefer explicit main photo tags (`class="pic"`, `id="img"`, `og:image`, `img-responsive`)
        patterns = (
            r'<img[^>]+class="[^"]*\b(?:pic|img-responsive|image-viewer)\b[^"]*"[^>]+src="(https?://[^"]+)"',
            r'<img[^>]+src="(https?://[^"]+)"[^>]+class="[^"]*\b(?:pic|img-responsive)\b[^"]*"',
            r'<meta[^>]+property="og:image"[^>]+content="(https?://[^"]+)"',
            r'<meta[^>]+content="(https?://[^"]+)"[^>]+property="og:image"',
        )
        for pat in patterns:
            m = re.search(pat, body, re.I)
            if m and _is_usable_img_url(m.group(1)):
                return m.group(1), str(resp.url)
        return "", ""
    except Exception:
        return "", ""


def extract_sukebei_view_images(
    view_url: str,
    *,
    proxy_router: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 5.0,
    max_images: int = 2,
) -> list[tuple[str, str]]:
    """Fetch a Sukebei `/view/{id}` page and return [(image_url, referer), ...] from its release description."""
    if not re.fullmatch(r"https://sukebei\.nyaa\.si/view/[0-9]+", view_url or ""):
        return []
    try:
        kw = _make_client_kw(view_url, proxy_router=proxy_router, transport=transport, timeout_sec=timeout_sec)
        with httpx.Client(**kw) as hc:
            resp = hc.get(view_url)
        if resp.status_code != 200:
            return []
        m = re.search(r'id="torrent-description"[^>]*>(.*?)</div>', resp.text, re.S)
        if not m:
            return []
        desc = m.group(1)
    except Exception:
        return []

    raw_urls: list[str] = []
    for u in _DIRECT_IMG_RE.findall(desc):
        if u not in raw_urls and _is_usable_img_url(u):
            raw_urls.append(u)
    for u in _VIEWER_LINK_RE.findall(desc):
        if u not in raw_urls and _is_usable_img_url(u):
            raw_urls.append(u)

    resolved: list[tuple[str, str]] = []
    seen: set[str] = set()
    for candidate in raw_urls[:6]:
        if len(resolved) >= max_images:
            break
        if _is_viewer_host(candidate):
            direct, ref = _resolve_image_host_page(
                candidate, proxy_router=proxy_router, transport=transport, timeout_sec=timeout_sec,
            )
            if direct and direct not in seen:
                seen.add(direct)
                resolved.append((direct, ref))
        else:
            if candidate not in seen:
                seen.add(candidate)
                resolved.append((candidate, view_url))
    return resolved


def fetch_fansly_public_profile(
    username: str,
    *,
    proxy_router: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 4.5,
) -> dict[str, Any] | None:
    """Query Fansly's unauthenticated public account API for official avatar, banner, bio & follower count."""
    handle = re.sub(r"[^A-Za-z0-9_.-]", "", str(username or "").strip().lstrip("@"))
    if len(handle) < 3 or len(handle) > 32:
        return None
    url = f"https://apiv3.fansly.com/api/v1/account?usernames={quote_plus(handle)}"
    try:
        kw = _make_client_kw(url, proxy_router=proxy_router, transport=transport, timeout_sec=timeout_sec)
        with httpx.Client(**kw) as hc:
            resp = hc.get(url)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        accounts = payload.get("response") or []
        if not isinstance(accounts, list) or not accounts:
            return None
        acc = accounts[0]
        if not isinstance(acc, dict):
            return None

        def _pick_media_url(obj: Any) -> str:
            if not isinstance(obj, dict):
                return ""
            for loc in obj.get("locations") or []:
                u = str((loc or {}).get("location") or "").strip()
                if u.startswith(("http://", "https://")):
                    return u
            for var in obj.get("variants") or []:
                for loc in (var or {}).get("locations") or []:
                    u = str((loc or {}).get("location") or "").strip()
                    if u.startswith(("http://", "https://")):
                        return u
            return ""

        if str(acc.get("username") or "").casefold() != handle.casefold():
            return None
        avatar = _pick_media_url(acc.get("avatar"))
        banner = _pick_media_url(acc.get("banner"))
        followers = int(acc.get("followCount") or 0)
        about = re.sub(r"\s+", " ", str(acc.get("about") or "")).strip()[:240]
        if not avatar and not banner:
            return None
        return {
            "username": str(acc["username"]),
            "account": "fansly:" + str(acc.get("id") or ""),
            "display_name": str(acc.get("displayName") or "").strip(),
            "avatar_url": avatar,
            "banner_url": banner,
            "followers": followers,
            "about": about,
        }
    except Exception:
        return None


def purge_invalid_live_trends(db: Any) -> int:
    """Remove historical `live_trend` entries whose names fail the clean-influencer gatekeeper."""
    if db is None:
        return 0
    from server.domains.cn_discovery import uid
    removed = 0
    with db.user_db() as conn:
        rows = conn.execute(
            "SELECT canonical_key, canonical_name, avatar_url, updated_at FROM creator_discover_entries "
            "WHERE source_kind='live_trend' AND dismissed=0"
        ).fetchall()
        pins = set()
        for (raw,) in conn.execute("SELECT value_json FROM app_settings WHERE key LIKE 'cn_discovery_pins_v1_%'"):
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    pins.update(data)
            except (ValueError, TypeError):
                # A malformed pin store must not cause an irreversible purge.
                return 0
        bad_keys = [
            (r["canonical_key"], r["avatar_url"], r["updated_at"])
            for r in rows
            if uid("person", r["canonical_key"]) not in pins and not _clean_candidate_name(r["canonical_name"])
        ]
        if bad_keys:
            conn.execute("BEGIN IMMEDIATE")
            # Recheck pins under the same write lock as deletion; a concurrent
            # user pin must not be erased after the first read.
            pins = set()
            for (raw,) in conn.execute("SELECT value_json FROM app_settings WHERE key LIKE 'cn_discovery_pins_v1_%'"):
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        pins.update(data)
                except (ValueError, TypeError):
                    return 0
            bad_keys = [row for row in bad_keys if uid("person", row[0]) not in pins]
            removed = conn.executemany(
                "DELETE FROM creator_discover_entries WHERE source_kind='live_trend' AND dismissed=0 "
                "AND canonical_key=? AND avatar_url=? AND updated_at=?", bad_keys,
            ).rowcount
    return removed


def _load_known_dict(db: Any) -> dict[str, tuple[str, str]]:
    """Build lightweight normalized lookup map from existing curated + local creators."""
    known: dict[str, tuple[str, str]] = {}
    if db is None:
        return known
    try:
        with db.user_db() as conn:
            for row in conn.execute(
                "SELECT canonical_name, aliases_json, handles_json, kind "
                "FROM creator_discover_entries WHERE dismissed=0 AND source_kind='curated'"
            ):
                cname = str(row["canonical_name"] or "").strip()
                kind = str(row["kind"] or "cn_selfie")
                if not cname:
                    continue
                terms = [cname]
                try:
                    terms.extend(json.loads(row["aliases_json"] or "[]"))
                    terms.extend(json.loads(row["handles_json"] or "[]"))
                except Exception:
                    pass
                for t in terms:
                    k = to_simplified_zh(str(t or "").strip().lstrip("@")).casefold()
                    if len(k) >= 2:
                        known.setdefault(k, (cname, kind))
    except Exception:
        pass
    return known


def _bilingual_dedup_key(name: str) -> str:
    """Order-insensitive token key so 'Tokar 浵卡' and '浵卡Tokar' merge cleanly."""
    low = to_simplified_zh(name).casefold()
    tokens = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", low)
    if len(tokens) >= 2:
        return "|".join(sorted(tokens))
    return low



def _creator_dedup_tokens(name, aliases=(), handles=()):
    stop = {"onlyfans", "fansly", "fantia", "twitter", "cosplay", "chinese", "asian", "model", "video", "studio", "fansone", "candfans", "manyvids"}
    result = set()
    for value in (name, *aliases, *handles):
        value = to_simplified_zh(str(value or "")).casefold().lstrip("@")
        compact = re.sub(r"[\s·•\-_]+", "", value)
        if compact:
            result.add("full:" + compact)
        bilingual = _bilingual_dedup_key(value)
        if bilingual:
            result.add("full:" + bilingual)
        tokens = (token.strip("_") for token in re.findall(r"[a-z0-9_]{5,}", value))
        result.update("handle:" + token for token in tokens if len(token) >= 5 and token not in stop)
    return result


def _credited_work(title, name, kind):
    from server.ingest.cn_directory import eligible
    if not eligible(title) or re.search(r"多人|合集|联动|同框|[、&＋+]", title):
        return False
    credit, _, category, _ = _extract_creator_from_release(title, "cn_selfie", "")
    return category == kind and credit.casefold() == name.casefold()


def _release_images(view_urls, proxy_router, transport):
    previews, referers = [], {}
    for url in view_urls[:2]:
        for image, ref in extract_sukebei_view_images(
            url, proxy_router=proxy_router, transport=transport, timeout_sec=4.5, max_images=2,
        ):
            if image not in previews:
                previews.append(image)
                if ref:
                    referers[image] = ref
            if len(previews) == 3:
                break
        if len(previews) == 3:
            break
    return ("", previews, referers) if previews else None


def _preview_targets(conn):
    """Only public, corroborated names may leave the server for work lookups."""
    from server.ingest import cn_directory, cn_identity, cn_portraits
    if not cn_directory.get(conn, cn_portraits.ENABLED, False):
        return {}
    rows = {row["canonical_key"]: row for row, _, _ in cn_portraits._targets(conn)}
    for row, (_, _, fan, _) in cn_identity._candidates(conn):
        if fan:
            rows[row["canonical_key"]] = row
    from server.domains.creator_visuals import CreatorVisualsService
    return {k: row for k, row in rows.items() if not CreatorVisualsService._locked(row)}


def _verified_fansly(conn):
    from server.ingest import cn_directory, cn_identity
    if not cn_directory.get(conn, cn_identity.ENABLED, False):
        return {}
    entries = cn_directory.get(conn, cn_identity.INDEX, {}).get("entries", [])
    current = {e["key"]: e for e in entries if e["account"].startswith("fansly:")
               and e["checked"] >= time.time() - 7 * cn_identity.DAY}
    return {row["canonical_key"]: (fan, current[row["canonical_key"]]["account"])
            for row, (_, _, fan, _) in cn_identity._candidates(conn)
            if fan and current.get(row["canonical_key"], {}).get("rev") == cn_identity._rev(row)}


def fetch_live_creator_trends(
    proxy_router: Any = None,
    *,
    db: Any = None,
    transport: httpx.BaseTransport | None = None,
    timeout_sec: float = 7.0,
    max_creators: int = 36,
    resolve_visuals: bool = True,
    max_visual_lookups: int = 8,
) -> dict[str, Any]:
    """Fetch real-time trending creators from live public RSS seeder/release heat + real release visuals."""
    view = sites(db or proxy_router)
    known_dict = _load_known_dict(db)
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    bilingual_to_key: dict[tuple[str, str], tuple[str, str]] = {}
    fetched_feeds = 0
    total_releases = 0

    def _fetch_one_feed(spec: tuple[str, str, str]) -> tuple[str, str, list[dict[str, Any]]]:
        query, default_kind, default_platform = spec
        url = view.url("sukebei", f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(query)}&c=2_2")
        kw = _make_client_kw(url, proxy_router=proxy_router, transport=transport, timeout_sec=timeout_sec)
        try:
            with httpx.Client(**view.client_options("sukebei", url, kw)) as hc:
                resp = hc.get(url)
            if resp.status_code != 200:
                return default_kind, default_platform, []
            return default_kind, default_platform, parse_sukebei_rss_items(resp.text)
        except Exception:
            return default_kind, default_platform, []

    feed_results: list[tuple[str, str, list[dict[str, Any]]]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for res in pool.map(_fetch_one_feed, _LIVE_QUERIES):
            if res[2]:
                fetched_feeds += 1
                total_releases += len(res[2])
            feed_results.append(res)

    from server.ingest.creator_public import valid_hash
    indexed: list[dict[str, Any]] = []
    seen_releases: set[str | tuple[str, str]] = set()
    for default_kind, default_platform, releases in feed_results:
        for rel in releases:
            release = rel["hash"].lower() if valid_hash(rel.get("hash")) else (
                rel["title"].strip().casefold(), rel["size_text"])
            if release in seen_releases:
                continue
            seen_releases.add(release)
            # A missing credit must not discard the publication itself.
            indexed.append(rel)
            name, aliases, kind, platform = _extract_creator_from_release(
                rel["title"], default_kind, default_platform, known_dict=known_dict,
            )
            if not name:
                continue
            raw_key = to_simplified_zh(name).casefold()
            tokens = _creator_dedup_tokens(name, aliases)
            key = next((k for k, existing in agg.items() if tokens & _creator_dedup_tokens(existing["canonical_name"], existing["aliases"], existing["handles"])), (kind, raw_key))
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
                    "view_urls": [],
                }
                agg[key] = ent
            elif name.casefold() != ent["canonical_name"].casefold():
                ent["aliases"].add(name)
            ent["aliases"].update(aliases)
            ent["handles"].update(a for a in aliases if a.startswith("@"))
            ent["release_count"] += 1
            ent["total_seeders"] += int(rel["seeders"])
            ent["max_seeders"] = max(ent["max_seeders"], int(rel["seeders"]))
            ent["total_downloads"] += int(rel["downloads"])
            clean_t = strip_ad_domains(rel["title"])[:80]
            if clean_t and clean_t not in ent["titles"] and len(ent["titles"]) < 5:
                ent["titles"].append(clean_t)
            vu = str(rel.get("view_url") or "").strip()
            if (vu and vu not in ent["view_urls"] and len(ent["view_urls"]) < 3
                    and _credited_work(rel["title"], ent["canonical_name"], kind)):
                ent["view_urls"].append(vu)

    # Rank by real release activity + seeder heat
    ranked: list[tuple[float, dict[str, Any]]] = []
    for ent in agg.values():
        # Filter out one-off low-seeder noise
        if ent["release_count"] < 2 and ent["total_seeders"] < 15:
            continue
        heat = ent["total_seeders"] + ent["release_count"] * 18 + min(200, ent["total_downloads"] * 0.05)
        ranked.append((heat, ent))
    ranked.sort(key=lambda pair: (-pair[0], -pair[1]["release_count"], pair[1]["canonical_name"].casefold()))

    selected = ranked[:max_creators]

    public_rows, accounts = {}, {}
    if db and resolve_visuals and selected and max_visual_lookups > 0:
        with db.user_db() as conn:
            public_rows = _preview_targets(conn)
            accounts = _verified_fansly(conn)

    def _resolve_entry_visuals(
        canonical_name: str,
        kind: str,
        platform: str,
        view_urls: list[str],
    ) -> tuple[tuple[str, str], dict[str, Any]]:
        key = to_simplified_zh(canonical_name).casefold()
        previews: list[str] = []
        referers: dict[str, str] = {}
        followers = 0
        official_about = ""

        # Account portraits are supplied only by cn_identity.image_map, which
        # rechecks the opt-in, account binding and revision at display time.
        if key in accounts and platform.lower() == "fansly":
            handle, account = accounts[key]
            fp = fetch_fansly_public_profile(handle, proxy_router=proxy_router, transport=transport, timeout_sec=4.0)
            if fp and fp.get("account") == account:
                followers = fp["followers"]
                official_about = fp["about"]
                if key in public_rows and fp["banner_url"]:
                    previews.append(fp["banner_url"])

        if key not in public_rows or public_rows[key]["kind"] != kind:
            view_urls = []
        release = _release_images(view_urls, proxy_router, transport)
        if release:
            _, shots, referers = release
            previews.extend(shots)

        return (kind, key), {
            "avatar_url": "",
            "preview_images": previews[:3],
            "referers": referers,
            "followers": followers,
            "about": official_about,
        }

    # Resolve real subject-attributed visuals (Fansly official API + Sukebei release /view/{id} previews)
    visual_hints: dict[tuple[str, str], dict[str, Any]] = {}
    remaining_view_targets: list[dict[str, Any]] = []
    if public_rows or accounts:
        targets = selected[:max_visual_lookups]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for k, info in pool.map(
                lambda pair: _resolve_entry_visuals(
                    pair[1]["canonical_name"], pair[1]["kind"], pair[1]["platform"], pair[1]["view_urls"],
                ),
                targets,
            ):
                if info["followers"] or info["about"] or info["preview_images"]:
                    visual_hints[k] = info
        for _heat, ent in selected[max_visual_lookups:]:
            row = public_rows.get(to_simplified_zh(ent["canonical_name"]).casefold())
            if row and row["kind"] == ent["kind"] and ent["view_urls"]:
                remaining_view_targets.append({
                    "canonical_key": to_simplified_zh(ent["canonical_name"]).casefold(),
                    "canonical_name": ent["canonical_name"],
                    "kind": ent["kind"],
                    "view_urls": list(ent["view_urls"]),
                })

    items: list[dict[str, Any]] = []
    today_label = dt.datetime.now(dt.timezone.utc).strftime("%m-%d")
    for rank_idx, (heat, ent) in enumerate(selected, start=1):
        key = to_simplified_zh(ent["canonical_name"]).casefold()
        vh = visual_hints.get((ent["kind"], key)) or {}
        style_tags = _extract_style_tags(ent["titles"], ent["platform"])
        score = min(98.0, round(62.0 + min(36.0, heat / 12.0), 1))
        tier = "近期活跃"
        badge = f"热榜 #{rank_idx} · 近期 {ent['release_count']} 部新发布"
        if vh.get("followers", 0) >= 1000:
            fol_k = vh["followers"] / 1000.0
            badge += f" · {fol_k:.1f}k 粉丝"
        elif ent["total_seeders"] > 0:
            badge += f" · 热度 {ent['total_seeders']}"
        bio = f"公开索引近期发布（{today_label} 更新）：近期收录 {ent['release_count']} 条热门发布，累计热度 {ent['total_seeders']}。"
        if vh.get("about"):
            bio = f"{vh['about']}（{today_label} 近期收录 {ent['release_count']} 部）"
        items.append({
            "canonical_name": ent["canonical_name"],
            "display_name": ent["canonical_name"],
            "aliases": sorted(a for a in ent["aliases"] if not a.startswith("@") and a != ent["canonical_name"])[:6],
            "handles": sorted(ent["handles"])[:4],
            "kind": ent["kind"],
            "platform": ent["platform"],
            "tier": tier,
            "bio": bio,
            "style_tags": style_tags,
            "signature_works": ent["titles"][:3],
            "recent_highlights": ent["titles"][:2],
            "search_keywords": [ent["canonical_name"], *sorted(ent["aliases"])[:2]],
            "trend_score": score,
            "trend_badge": badge,
            "avatar_url": vh.get("avatar_url", ""),
            "preview_images": vh.get("preview_images", []),
            "_referers": vh.get("referers", {}),
        })

    return {
        "ok": True,
        "feeds_fetched": fetched_feeds,
        "_public_releases": indexed,
        "_visual_hints": {key: info for (_, key), info in visual_hints.items()},
        "_remaining_view_targets": remaining_view_targets,
        "releases_scanned": total_releases,
        "items": items,
    }


def resolve_view_targets_batch(
    targets: list[dict[str, Any]],
    *,
    proxy_router: Any = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, tuple[str, list[str], dict[str, str]]]:
    """Polite background resolver for already-collected Sukebei `/view/{id}` URLs (zero extra RSS searches)."""
    if not targets:
        return {}

    def _one(t: dict[str, Any]) -> tuple[str, tuple[str, list[str], dict[str, str]] | None]:
        return t["canonical_key"], _release_images(t["view_urls"], proxy_router, transport)

    out: dict[str, tuple[str, list[str], dict[str, str]]] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for ck, res in pool.map(_one, targets):
            if ck and res is not None:
                out[ck] = res
    return out


def collect_missing_visual_hints(
    db: Any,
    proxy_router: Any = None,
    *,
    transport: httpx.BaseTransport | None = None,
    max_entries: int = 28,
    visuals: Any = None,
) -> dict[str, tuple[str, list[str], dict[str, str]]]:
    """Backfill release stills only for permitted, publicly credited subjects."""
    if db is None or max_entries <= 0:
        return {}
    from server.ingest.cn_directory import eligible, get
    from server.ingest.cn_portraits import ENABLED

    with db.user_db() as conn:
        rows = sorted(_preview_targets(conn).values(),
                      key=lambda row: (row["source_kind"] != "live_trend", -row["trend_score"], row["canonical_key"]))
        missing_rows = [row for row in rows if not row["avatar_url"]
                        and not json.loads(row["preview_images_json"])][:max_entries]

    if not missing_rows:
        return {}

    view = sites(db or proxy_router)

    def _lookup_one(row: dict[str, Any]) -> tuple[str, tuple[str, list[str], dict[str, str]] | None]:
        ck = row["canonical_key"]
        name = str(row["canonical_name"] or "").strip()
        if not eligible(name):
            return ck, None
        with db.user_db() as conn:
            if not get(conn, ENABLED, False):
                return ck, None
        rss_url = view.url("sukebei", f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(name)}&c=2_2")
        try:
            kw = _make_client_kw(rss_url, proxy_router=proxy_router, transport=transport, timeout_sec=5.0)
            with httpx.Client(**view.client_options("sukebei", rss_url, kw)) as hc:
                resp = hc.get(rss_url)
            if resp.status_code != 200:
                return ck, None
            rels = parse_sukebei_rss_items(resp.text)
        except (httpx.HTTPError, ValueError, OSError):
            return ck, None
        rels.sort(key=lambda r: (-r["seeders"], -r["downloads"]))
        urls = [rel["view_url"] for rel in rels if rel["view_url"] and
                _credited_work(rel["title"], name, row["kind"])]
        return ck, _release_images(urls, proxy_router, transport)

    out: dict[str, tuple[str, list[str], dict[str, str]]] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for ck, res in pool.map(_lookup_one, missing_rows):
            if res is not None:
                out[ck] = res
    return out


collect_curated_visual_hints = collect_missing_visual_hints
