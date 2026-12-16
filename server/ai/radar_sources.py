"""Read the site's public catalogue by the object the user actually followed.

A search result alone is not a filmography. Resolve a named catalogue first,
then read its releases. Unknown layouts and ambiguous names never mean zero.
"""
from __future__ import annotations

import hashlib
import ssl
import socket

import httpx
from html import unescape
import re
import unicodedata
from urllib.parse import quote, urljoin

from server.ingest.inventory import episode_key, inventory_scope

KINDS = {"studio": ("maker", "makers"), "series": ("series", "series"),
         "director": ("director", "directors"), "keyword": ("all", "")}
LABELS = {"actor": "演员", "studio": "厂牌", "series": "系列", "director": "导演",
          "keyword": "关键词", "creator": "创作者", "anime": "动画"}
_EMPTY = re.compile(r"無搜尋結果|沒有找到|沒有相關|找不到相關|沒有符合|未找到|暂无相关|無相關影片|No (?:matching )?results", re.I)
_NEXT = re.compile(r'<(?:a|link)\b[^>]*\brel=["\']next["\']', re.I)
_LINK = re.compile(r'<a\b([^>]+)>(.*?)</a>', re.I | re.S)
_HREF = re.compile(r'\bhref=["\']([^"\']+)["\']', re.I)


def _text(raw: str) -> str:
    visible = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", raw, flags=re.I | re.S)
    return unescape(re.sub(r"<[^>]+>", "", visible)).strip()


def _norm(raw: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", raw).casefold().split())


def _catalogue(html: str, prefix: str, target: str) -> tuple[str, str]:
    """Follow only a same-provider object link. Never guess among several hits."""
    options: dict[str, str] = {}
    for attrs, body in _LINK.findall(html):
        href = _HREF.search(attrs)
        if not href or not re.fullmatch(rf"/{prefix}/[A-Za-z0-9_-]+", href[1]):
            continue
        label = re.search(r"<strong\b[^>]*>(.*?)</strong>", body, re.I | re.S)
        if label:
            options[href[1]] = _norm(_text(label[1]))
    name = _norm(target)
    exact = [url for url, text in options.items() if text == name]
    if len(exact) == 1:
        return exact[0], ""
    # A single unambiguous studio abbreviation such as S1 → S1 NO.1 STYLE.
    if prefix == "makers" and len(options) == 1 and len(name) >= 2:
        url, text = next(iter(options.items()))
        if text.startswith(name + " "):
            return url, ""
    if options:
        return "", "来源没有唯一匹配的对象，请核对订阅全名后重试。"
    return "", "来源未提供可确认的对象，请核对名称或稍后重试。"


def _blocked(html: str) -> bool:
    return "登入 | JavDB" in html or 'action="/users/sign_in"' in html or "driver-verify" in html


def parse_release_page(html: str, base: str, normalize) -> tuple[list[dict], bool, str]:
    """Parse public movie-list cards, preserving the existing actor card fields."""
    if not html or _blocked(html):
        return [], False, "来源暂时无法读取，请检查来源连接后重试。"
    if "movie-list" not in html:
        if _EMPTY.search(_text(html)):
            return [], False, ""
        return [], False, "来源没有返回可识别的作品列表，请稍后重试。"
    blocks = re.split(r'<div\s+class=["\']item["\']\s*>', html)[1:]
    items: list[dict] = []
    for block in blocks:
        code = re.search(r"<strong\b[^>]*>([^<]+)</strong>", block)
        number = normalize(_text(code[1])) if code else ""
        if not number:
            continue
        label = re.search(r'\btitle="([^"]+)"', block)
        date = re.search(r'(\d{4}-\d{2}-\d{2})', block)
        image = re.search(r'<img[^>]+src="([^"]+)"', block)
        items.append({
            "number": number, "title": unescape(label[1]).strip() if label else "",
            "release_date": date[1] if date else "", "cover": urljoin(base, unescape(image[1])) if image else "",
            "runtime": 0, "tags": [], "cast_count": 1, "source": "javdb",
        })
    if len(items) != len(blocks) or (not items and not _EMPTY.search(_text(html))):
        return items, False, "部分作品缺少可辨认的编号，已保留读到的内容，请稍后重试。"
    return items, bool(_NEXT.search(html)), ""


def connection_reason(error: BaseException) -> str:
    """Never expose addresses, credentials or server text in the shared status."""
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return "连接超时，请稍后再试。"
    if isinstance(error, httpx.ProxyError):
        return "代理连接失败，请检查刮削代理设置。"
    if isinstance(error, PermissionError):
        return "站点地址未通过核对，请检查来源设置。"
    cause = error
    for _ in range(5):
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "站点证书无法确认，请检查站点地址和网络。"
        if isinstance(cause, ssl.SSLError):
            return "建立安全连接时中断，请检查网络。"
        if isinstance(cause, socket.gaierror):
            return "服务器无法解析域名，请检查网络。"
        cause = cause.__cause__
        if cause is None:
            break
    # SSLCertVerificationError is also a ValueError on CPython.
    if isinstance(error, ValueError):
        return "站点响应格式异常，请核对站点规则。"
    return "连接中断，请检查网络或稍后重试。"


def response_reason(code: int, body: str) -> str:
    if not code:
        return body or "未收到站点响应，请检查网络或稍后重试。"
    if code == 429:
        return "站点暂时限流，请稍后再试。"
    if code in (401, 403):
        return "站点拒绝访问，请检查是否需要登录或验证。"
    if code == 200:
        return "没有读到预期内容，请检查来源设置。"
    return f"来源返回 HTTP {code}，请检查站点地址或稍后重试。"


def read_pages(fetch, base: str, url: str, normalize, *, max_pages: int,
               initial_html: str | None = None, known: set[str] | None = None,
               cursor: dict | None = None) -> tuple[list[dict], str]:
    """Walk actual next pages up to the configured limit. Keep earlier pages on failure."""
    results: dict[str, dict] = {}
    # Recheck the head on every retry. Verify overlap at the previous boundary
    # before advancing, since new releases can shift the catalogue between runs.
    cursor = cursor if cursor is not None else {}
    resume = int(cursor.get("page", 1))
    offset = max(resume - 1, 2)
    anchor = cursor.get("numbers") or []
    pages = [1, *range(offset, offset + max_pages - 1)]
    for page in pages:
        page_url = url if page == 1 else f"{url}{'&' if '?' in url else '?'}page={page}"
        if page == 1 and initial_html is not None:
            code, html = 200, initial_html
        else:
            code, html = fetch(page_url)
        if code != 200:
            return list(results.values()), f"来源读取中断，已保留原有记录。{response_reason(code, html)}"
        items, more, error = parse_release_page(html, base, normalize)
        before = len(results)
        for item in items:
            results.setdefault(item["number"], item)
        if error:
            return list(results.values()), error
        if page == offset and resume > 2 and not set(anchor).intersection(it["number"] for it in items):
            cursor.clear()
            return list(results.values()), "来源目录已变化，将从第一批重新核对。"
        if not more:
            cursor.clear()
            break
        if before == len(results):
            return list(results.values()), "来源重复了上一页，未能查完，请稍后重试。"
        if known and items and all(it["number"] in known for it in items):
            cursor.clear()
            break
        if max_pages > 1 and page >= resume - 1:
            cursor.update(page=page + 1, numbers=[it["number"] for it in items])
        if page == pages[-1]:
            return list(results.values()), "仍有较早的作品未查完，可再次更新继续核对。"
    return list(results.values()), ""


def catalogue_releases(service, kind: str, target: str, full: bool, normalize,
                       known: set[str] | None = None, cursor: dict | None = None) -> tuple[list[dict], str]:
    if kind not in KINDS:
        return [], "当前来源不支持这一类订阅，请先保留关注。"
    if not service._provider_ok("javdb"):
        return [], "来源暂时无法连接，请稍后重试。"
    category, prefix = KINDS[kind]
    error = "来源暂时无法读取，请检查来源连接后重试。"
    # Never stop at a partial first page on recovery: those rows were saved
    # before the outage. A successful incremental check can stop at overlap.
    if full:
        known = None
    for base in service._manifest().get("javdb_mirrors") or ["https://javdb.com"]:
        base = base.rstrip("/")
        url = f"{base}/search?q={quote(target, safe='')}&f={category}"
        code, html = service._http_fetch(url)
        if code != 200 or not html:
            error = response_reason(code, html)
            continue
        if _blocked(html):
            error = "来源要求登录或验证，请先核对站点访问状态。"
            continue
        if prefix:
            path, reason = _catalogue(html, prefix, target)
            if not path:
                # A missing person/studio is not an empty release calendar.
                return [], reason
            url = base + path
            html = None
        items, error = read_pages(service._http_fetch, base, url, normalize,
                                  max_pages=4, initial_html=html, known=known, cursor=cursor)
        if kind == "keyword":
            # The site's general search may also match a cast member or tag.
            items = [it for it in items if _norm(target) in _norm(it["title"])]
        if not error or items:
            service._provider_mark("javdb", not error or bool(cursor), error)
            return items, error
    service._provider_mark("javdb", False, error)
    return [], error


def anime_releases(service, target: str) -> tuple[list[dict], str]:
    client = service.creator_enrichment._build_clients().get("bgm")
    if client is None:
        return [], "动画来源未启用，可在资料源设置中启用 Bangumi。"
    hits = client.search_anime(target, limit=15)
    if client.last_network_error:
        return [], "未能连接动画来源，请稍后重试。"
    matches = [hit for hit in hits if _norm(target) in {
        _norm(hit["title"]), _norm(hit.get("original_title") or "")
    }]
    if len(matches) != 1:
        return [], "没有唯一匹配的动画，请核对作品全名或分季名称。"
    show = matches[0]
    sid = str(show["external_id"])
    episodes, reason = client.episodes(sid)
    expected = int(show.get("eps") or 0)
    if not reason and expected > len(episodes):
        reason = f"已公布 {len(episodes)} 集的详情，共预计 {expected} 集。其余待来源补充。"
    if not episodes and not reason:
        return [], "来源尚未公布分集，暂时无法判断缺集。"
    items = {}
    for episode in episodes:
        no = episode.get("sort") or episode.get("ep")
        key = episode_key(sid, no)
        if not key or key in items:
            reason = "来源中的集号不完整或重复，已保留可确认的集数。"
            continue
        title = episode.get("name_cn") or episode.get("name") or ""
        number = key.split("-E", 1)[1].replace("P", ".")
        items[key] = {
            "canonical_key": key, "title": f"{target} 第 {number} 集 {title}".strip(),
            "release_date": str(episode.get("airdate") or "")[:10],
            "external_id": f"bangumi_episode:{episode['id']}", "source": "bangumi",
            "search_query": f"{target} {number}", "cover_url": show.get("cover_url", ""),
        }
    return list(items.values()), reason


def creator_releases(service, rule: dict, user_id: int) -> tuple[list[dict], str]:
    """Reuse only the creator's existing configured discovery sources."""
    from server.ingest.pool import extract_all_numbers

    profile = service.creator_hub.get_creator_detail(
        rule["creator_id"], allowed_library_keys=inventory_scope(service.db, user_id),
    )["creator"]
    handle = profile["social_handle"]
    result = service.creator_sniffer.sniff_creator_resources(
        profile["name"], aliases=profile["aliases"], handles=[handle] if handle else [],
        kind=profile["creator_kind"], limit=100, plugin_manager=service.plugin_manager,
    )
    if not result["sources_tried"]:
        return [], "尚未启用创作者来源，请配置索引源或启用创作者嗅探插件。"
    items = {}
    for resource in result["items"]:
        title, uri = resource["title"], resource["uri"]
        numbers = extract_all_numbers(title)
        # A compilation of unrelated numbers or an arbitrary title is not
        # evidence for individual matches. Retain the publisher's resource ID.
        ref = uri
        if resource["protocol"] == "magnet":
            ref = uri.partition("&")[0].casefold()
        elif resource["protocol"] == "ed2k":
            ref = uri.split("|")[4].casefold()
        key = numbers[0] if len(numbers) == 1 else "CR-" + hashlib.sha256(ref.encode()).hexdigest()[:24].upper()
        item = items.setdefault(key, {
            "canonical_key": key, "title": title, "tags": resource.get("tags") or [], "links": [],
            "file_size": resource.get("file_size") or 0, "source": "creator", "search_query": title,
        })
        if uri not in item["links"]:
            item["links"].append(uri)
    error = "部分创作者来源未查完，请检查来源连接后重试。" if result.get("failed_sources") else ""
    return list(items.values()), error
