"""Magnet / ED2K Light Sniffer, Fake-Torrent Denoiser & Standard Wanted RSS Export (DESIGN_CARETAKER_ECOSYSTEM.md §3)."""

from __future__ import annotations

from contextlib import nullcontext
from collections import Counter, defaultdict
from server.ingest import discovery_search
import datetime as dt
import html
import json
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from itertools import islice, zip_longest
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit
from xml.sax.saxutils import escape

import httpx

from server.plugins.site_adapters import sites

from server.config import ProxyRouter
from server.db.canonical import code_matches_text, code_search_variants, extract_version_tags, normalize_number
from server.db.connection import DatabaseManager, utc_now_iso
from server.scraper.quality import quality_score_of

_MAGNET_RE = re.compile(r"magnet:\?xt=urn:btih:[A-Za-z0-9]{32,40}[^\s\"'<>]*", re.I)
_ED2K_RE = re.compile(r"ed2k://\|file\|([^|]+)\|(\d+)\|([A-Fa-f0-9]{32})\|/?", re.I)
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(TB|TiB|GB|GiB|MB|MiB|KB|KiB)", re.I)
MIN_VIDEO_BYTES = 50 * 1024 * 1024  # Filter out <50MB fake/ad spam files


def _parse_size_to_bytes(text: str) -> int:
    m = _SIZE_RE.search(text or "")
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).lower()
    mult = {
        "tb": 1024**4, "tib": 1024**4,
        "gb": 1024**3, "gib": 1024**3,
        "mb": 1024**2, "mib": 1024**2,
        "kb": 1024, "kib": 1024,
    }.get(unit, 1)
    return int(val * mult)


def _format_size_text(num_bytes: int) -> str:
    b = int(num_bytes or 0)
    if b <= 0:
        return ""
    if b >= 1024**3:
        return f"{b / (1024**3):.2f} GB"
    if b >= 1024**2:
        return f"{b / (1024**2):.0f} MB"
    return f"{b / 1024:.0f} KB"


def _format_link_entry(item: dict[str, Any]) -> dict[str, Any]:
    """Attach UI-friendly fields (`kind`, `label`, `size_text`, `score`) while keeping canonical keys."""
    out = dict(item)
    proto = str(out.get("protocol") or out.get("kind") or "magnet")
    fsize = int(out.get("file_size") or 0)
    title = str(out.get("title") or out.get("label") or out.get("uri") or "")
    badges = list(out.get("badges") or [])
    q_score = int(out.get("quality_score") or out.get("score") or 0)
    out["protocol"] = proto
    out["kind"] = proto
    out["title"] = title
    out["label"] = title
    out["file_size"] = fsize
    out["size_text"] = _format_size_text(fsize)
    out["badges"] = badges
    out["quality_score"] = q_score
    out["score"] = q_score
    return out


def _clean_html_text(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", txt).strip()


def parse_javdb_magnets_html(html: str, target_canonical_key: str) -> list[str]:
    """Extract enriched magnet URIs from JavDB detail `#magnets-content` HTML."""
    ck = normalize_number(target_canonical_key) or target_canonical_key.strip().upper()
    out: list[str] = []
    block_m = re.search(r'id=["\']magnets-content["\'][^>]*>(.*?)(?:</section>|<div\s+class=["\']panel-block|\Z)', html or "", re.S | re.I)
    scope = block_m.group(1) if block_m else (html or "")
    for item_m in re.finditer(r'<div\s+class=["\'][^"\']*\bitem\b[^"\']*["\'][^>]*>(.*?)</div>\s*</div>', scope, re.S | re.I):
        blk = item_m.group(1)
        mag_m = _MAGNET_RE.search(blk)
        if not mag_m:
            continue
        uri = mag_m.group(0).replace("&amp;", "&")
        name_m = re.search(r'<span\s+class=["\']name["\'][^>]*>(.*?)</span>', blk, re.S | re.I)
        meta_m = re.search(r'<span\s+class=["\']meta["\'][^>]*>(.*?)</span>', blk, re.S | re.I)
        name = _clean_html_text(name_m.group(1)) if name_m else ck
        meta_txt = _clean_html_text(meta_m.group(1)) if meta_m else ""
        tags_txt = _clean_html_text(blk)
        suffix_tags: list[str] = []
        if "字幕" in tags_txt and not re.search(r"(-C|中字|字幕)", name, re.I):
            suffix_tags.append("中字")
        if ("高清" in tags_txt or "HD" in tags_txt.upper()) and "HD" not in name.upper() and "1080" not in name:
            suffix_tags.append("HD")
        if ("破解" in tags_txt or "无码" in tags_txt or "無碼" in tags_txt) and not re.search(r"(-U|破解|无码|UC)", name, re.I):
            suffix_tags.append("破解")
        if not code_matches_text(ck, name):
            name = f"{ck} {name}".strip()
        if suffix_tags:
            name = f"{name} [{' '.join(suffix_tags)}]"
        fsize = _parse_size_to_bytes(meta_txt or blk)
        if "dn=" not in uri.lower():
            uri += f"&dn={quote_plus(name)}"
        elif suffix_tags:
            # Replace dn so version badges are preserved cleanly during scoring
            uri = re.sub(r"([?&])dn=[^&]*", rf"\1dn={quote_plus(name)}", uri, count=1)
        if fsize > 0 and "xl=" not in uri.lower():
            uri += f"&xl={fsize}"
        out.append(uri)
    return out


def parse_javbus_ajax_magnets_html(html: str, target_canonical_key: str) -> list[str]:
    """Extract enriched magnet URIs from JavBus `/ajax/uncledatoolsbyajax.php` HTML rows."""
    ck = normalize_number(target_canonical_key) or target_canonical_key.strip().upper()
    out: list[str] = []
    for row_m in re.finditer(r"<tr[^>]*>(.*?)</tr>", html or "", re.S | re.I):
        blk = row_m.group(1)
        mag_m = _MAGNET_RE.search(blk)
        if not mag_m:
            continue
        uri = mag_m.group(0).replace("&amp;", "&")
        row_txt = _clean_html_text(blk)
        a_m = re.search(r"<a[^>]+href=[\"']magnet:[^\"']+[\"'][^>]*>(.*?)</a>", blk, re.S | re.I)
        name = _clean_html_text(a_m.group(1)) if a_m else ck
        suffix_tags: list[str] = []
        if "字幕" in row_txt and not re.search(r"(-C|中字|字幕)", name, re.I):
            suffix_tags.append("中字")
        if ("高清" in row_txt or "HD" in row_txt.upper()) and "HD" not in name.upper() and "1080" not in name:
            suffix_tags.append("HD")
        if not code_matches_text(ck, name):
            name = f"{ck} {name}".strip()
        if suffix_tags:
            name = f"{name} [{' '.join(suffix_tags)}]"
        fsize = _parse_size_to_bytes(row_txt)
        if "dn=" not in uri.lower():
            uri += f"&dn={quote_plus(name)}"
        elif suffix_tags:
            uri = re.sub(r"([?&])dn=[^&]*", rf"\1dn={quote_plus(name)}", uri, count=1)
        if fsize > 0 and "xl=" not in uri.lower():
            uri += f"&xl={fsize}"
        out.append(uri)
    return out


def _resource_tags(fname: str) -> list[str]:
    tags = list(extract_version_tags(fname))
    if ("中字" in fname or "字幕" in fname) and "中字" not in tags:
        tags.append("中字")
    if ("破解" in fname or "无码" in fname) and "破解" not in tags:
        tags.append("破解")
    return tags


def parse_resource_links(raw_text: str, target_canonical_key: str, *, minimum: int = MIN_VIDEO_BYTES) -> list[dict[str, Any]]:
    """Extract, validate, denoise, and rank Magnet & ED2K links matching `target_canonical_key`."""
    ck = normalize_number(target_canonical_key)
    compact = ck.replace("-", "").upper()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_btih: set[str] = set()

    position = {}
    for m in _ED2K_RE.finditer(raw_text or ""):
        uri = m.group(0)
        if uri in seen:
            continue
        fname = unquote(m.group(1))
        fsize = int(m.group(2))
        if fsize < minimum or fname.lower().endswith((".exe", ".bat", ".apk", ".scr", ".url")):
            continue
        if compact and not code_matches_text(ck, fname):
            continue
        seen.add(uri)
        position[uri] = m.start()
        vtags = _resource_tags(fname)
        sc, lbl = quality_score_of(vtags, fsize)
        badges = sorted(set(vtags + ["ED2K"]))
        out.append(_format_link_entry({
            "protocol": "ed2k",
            "title": fname,
            "uri": uri,
            "file_size": fsize,
            "badges": badges,
            "quality_score": sc,
            "quality_label": lbl,
        }))

    for m in _MAGNET_RE.finditer(raw_text or ""):
        uri = m.group(0).replace("&amp;", "&")
        btih_m = re.search(r"xt=urn:btih:([A-Za-z0-9]{32,40})", uri, re.I)
        btih = btih_m.group(1).lower() if btih_m else uri
        if uri in seen or btih in seen_btih:
            continue
        dn_m = re.search(r"[?&]dn=([^&]+)", uri)
        fname = unquote(dn_m.group(1)).replace("+", " ") if dn_m else ck
        if fname.lower().endswith((".exe", ".bat", ".apk", ".scr", ".url")):
            continue
        xl_m = re.search(r"[?&]xl=(\d+)", uri)
        fsize = int(xl_m.group(1)) if xl_m else 0
        if fsize and fsize < minimum:
            continue
        if dn_m and compact and not code_matches_text(ck, fname):
            continue
        seen.add(uri)
        seen_btih.add(btih)
        position[uri] = m.start()
        vtags = _resource_tags(fname)
        sc, lbl = quality_score_of(vtags, fsize)
        badges = sorted(set(vtags + ["Magnet"]))
        out.append(_format_link_entry({
            "protocol": "magnet",
            "title": fname,
            "uri": uri,
            "file_size": fsize,
            "badges": badges,
            "quality_score": sc,
            "quality_label": lbl,
        }))

    out.sort(key=lambda x: (-x["quality_score"], -x["file_size"], position[x["uri"]]))
    return out


_CREATOR_SPAM = re.compile(r"澳门|葡京|威尼斯人|直播盒子|美女荷官|广告视频")
_CREATOR_BADGES = {
    "无水印": r"无水印|無水印|watermark[- ]?free", "原画": r"原画|原畫|原版|original",
    "4K": r"4k|2160p", "高清": r"高清|1080p|full[ -]?hd", "合集": r"合集|全套|collection",
    "露脸": r"露脸|露臉", "定制": r"定制|訂製|custom",
}
from server.ingest import creator_public

_PUBLIC_INDEXERS = {
    **creator_public.PROVIDERS,
    "sukebei": "https://sukebei.nyaa.si/?page=rss&q={query}",
    "btdig": "https://btdig.com/search?q={query}",
    "bt4g": "https://bt4gprx.com/search/{query}",
}


def _feed_resources(text: str, *, series_metadata: bool = False) -> list[dict[str, Any]]:
    """RSS/Torznab, including feeds with a torrent enclosure or just an info hash."""
    if "<!ENTITY" in text.upper():
        return []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # HTML search pages may carry magnets directly in result rows.
        rows = re.split(r"(?i)<tr\b|<div[^>]*class=['\"]torrent_name", text)
        return [
            {"uri": m[0], "title": _clean_html_text(row)[:260], "file_size": _parse_size_to_bytes(row)}
            for row in rows[:100] for regex in (_MAGNET_RE, _ED2K_RE) for m in regex.finditer(html.unescape(row))
        ]
    out = []
    for node in root.iter():
        if node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        for child in node:
            tag = child.tag.split("}")[-1].lower()
            if tag == "attr":
                fields[child.get("name", "").lower()] = child.get("value", "")
            elif series_metadata and tag == "link" and child.get("href"):
                # Atom can list its own XML and poster after the episode page.
                rel = child.get("rel", "alternate").lower()
                if child.get("type", "").lower().startswith("image/"):
                    continue
                if rel == "alternate":
                    fields["link"] = child.get("href")
                elif rel == "enclosure":
                    fields.setdefault("link", child.get("href"))
            elif tag == "enclosure":
                if series_metadata and child.get("type", "").lower().startswith("image/"):
                    continue
                fields["url"] = child.get("url", "")
                fields["length"] = child.get("length", "")
            else:
                fields[tag] = child.get("href") or (child.text or "").strip()
        title = fields.get("title", "")
        size = fields.get("size") or fields.get("length") or ""
        uri = fields.get("magneturl") or fields.get("magnet")
        if not uri and fields.get("infohash"):
            uri = "magnet:?xt=urn:btih:" + fields["infohash"]
        body = html.unescape(fields.get("description", ""))
        matches = [m for pattern in (_ED2K_RE, _MAGNET_RE) for m in pattern.finditer(body)]
        resources = [uri, *(m[0] for m in sorted(matches, key=lambda m: m.start())),
                     fields.get("url"), fields.get("link")]
        direct = list(dict.fromkeys(v for v in resources if v and v.lower().startswith(("ed2k:", "magnet:"))))
        for value in direct[:96] or [fields.get("url") or fields.get("link")]:
            item = {"title": title, "uri": value, "size": size if len(direct) <= 1 else ""}
            if series_metadata:
                item.update({k: fields[k] for k in ("series", "rank", "season", "episode") if k in fields})
            out.append(item)
    return out


def _creator_resource(entry: Any, source: str, queries: list[str], *, chart=False, manual=False) -> tuple[str, dict[str, Any]] | None:
    if isinstance(entry, str):
        entry = {"uri": entry}
    if not isinstance(entry, dict):
        return None
    uri = html.unescape(str(entry.get("uri") or entry.get("url") or entry.get("link") or entry.get("magnet") or "")).strip()
    title = str(entry.get("title") or entry.get("name") or "")
    size = str(entry.get("file_size") or entry.get("size_bytes") or entry.get("size") or entry.get("size_text") or "")
    nbytes = int(size) if size.isdigit() else _parse_size_to_bytes(size or title)
    if _MAGNET_RE.fullmatch(uri):
        proto = "magnet"
        args = parse_qs(urlsplit(uri).query)
        key = uri.split("&", 1)[0].lower()
        title = title or args.get("dn", [""])[0]
        if args.get("xl"):
            nbytes = int(args["xl"][0])
    elif m := _ED2K_RE.fullmatch(uri):
        proto, key, nbytes = "ed2k", m[3].lower(), int(m[2])
        title = title or unquote(m[1])
    else:
        parts = urlsplit(uri)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
            return None
        if re.search(r"(?i)[?&](api_?key|token|password|passkey|access_token)=", uri):
            return None
        proto, key = "http", parts._replace(fragment="").geturl()
        title = title or unquote(parts.path.rsplit("/", 1)[-1])
    evidence = f"{title} {unquote(uri)}"
    if not nbytes:
        nbytes = _parse_size_to_bytes(title)
    if (nbytes and nbytes < (2 * 1024**2 if manual else MIN_VIDEO_BYTES)) or _CREATOR_SPAM.search(evidence):
        return None
    if re.search(r"(?i)\.(?:exe|cmd|com|apk|scr|bat|msi|url|lnk|js)(?:$|[\s?#|&])", evidence):
        return None
    # The page URL may simply echo the query. Require evidence in the published title.
    if not chart and not discovery_search.matches(queries, title + " " + str(entry.get("series", ""))):
        return None
    tags = [tag for tag, pat in _CREATOR_BADGES.items() if re.search(pat, evidence, re.I)]
    score = sum({"无水印": 25, "原画": 20, "4K": 20, "高清": 10}.get(t, 8) for t in tags)
    return key, _format_link_entry({
        "title": title or queries[0], "uri": uri, "url": uri, "protocol": proto, "source": source,
        "file_size": nbytes, "tags": tags, "badges": tags, "quality_score": score + (5 if nbytes else 0),
    })


def chart_window(rows, source_key: str, limit: int) -> list[dict[str, Any]]:
    """Give each responding chart a turn before filling the bounded shelf."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row.get(source_key), []).append(row)
    interleaved = (row for group in zip_longest(*grouped.values()) for row in group if row is not None)
    return list(islice(interleaved, limit))


class ResourceSnifferService:
    def __init__(
        self,
        db: DatabaseManager,
        *,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.proxy_router = proxy_router
        self._transport = transport
        self._plugin_sniffers: dict[str, dict[str, Any]] = {}

    def register_plugin_sniffer(self, source_id: str, fn: Any, *, name: str = "") -> None:
        sid = str(source_id or "").strip()
        if not sid or not callable(fn):
            raise ValueError("插件资源嗅探源需要有效的 source_id 和可调用函数")
        self._plugin_sniffers[sid] = {"source_id": sid, "name": name or sid, "fn": fn}

    def unregister_plugin_sniffer(self, source_id: str) -> None:
        self._plugin_sniffers.pop(str(source_id or "").strip(), None)

    def sniff_creator_resources(
        self, creator_name: str, *, aliases: list[str] | None = None, handles: list[str] | None = None,
        kind: str = "cn_selfie", limit: int = 20, plugin_manager: Any = None,
        allow_public_fallback: bool = False, user_id: int | None = None, public_sources: list[str] | None = None,
        live_platform: str = "",
    ) -> dict[str, Any]:
        limit = max(1, min(100, int(limit)))
        unique: dict[str, str] = {}
        for raw in [creator_name, *(aliases or [])[:4], *(handles or [])[:3]]:
            term = str(raw or "").strip().lstrip("@").strip()
            if term:
                unique.setdefault(term.casefold(), term)
        queries = list(unique.values())
        if not queries:
            raise ValueError("请输入创作者名称或账号")
        tried: list[str] = []
        failed: set[str] = set()
        series = kind == "short_drama"
        chart = series and not allow_public_fallback and user_id is None
        stats = defaultdict(Counter)
        # A file can appear on several charts, each with a different rank.
        # Keep that evidence until the series view groups the episodes.
        found: dict[tuple[str, str], dict[str, Any]] = {}

        def collect(source: str, result: Any) -> None:
            if result is None or (isinstance(result, dict) and result.get("ok") is False):
                failed.add(source)
                return
            stats[source]["responded"] += 1
            if isinstance(result, dict):
                result = result.get("items", result.get("links", [result]))
            for entry in result if isinstance(result, list) else [result]:
                try:
                    stats[source]["seen"] += 1
                    parsed = _creator_resource(entry, source, queries, manual=user_id is not None,
                                               chart=chart and source.startswith("plugin:"))
                except (ValueError, TypeError, OverflowError):
                    continue
                if parsed:
                    key, item = parsed
                    if not discovery_search.allowed_listing(item):
                        continue
                    stats[source]["matched"] += 1
                    if series:
                        item.update(discovery_search.coverage(item["title"]))
                    if item["file_size"] and item["file_size"] < MIN_VIDEO_BYTES:
                        item["badges"].append("短文件 · 请确认")
                    identity = (source if chart else "", key)
                    if series and isinstance(entry, dict):
                        for field in ("series", "rank", "season", "episode"):
                            if isinstance(entry.get(field), (str, int)):
                                item[field] = entry[field]
                    if identity not in found:
                        stats[source]["added"] += 1
                    if identity in found and not chart:
                        winner = found[identity]
                        if winner["source"] != source:
                            winner["also_found"] = list(dict.fromkeys([*winner.get("also_found", []), source]))
                        item["also_found"] = [s for s in dict.fromkeys([winner["source"], *winner.get("also_found", [])]) if s != source]
                        if winner["source"] == "saved" or winner["source"] == "chart_archive":
                            continue
                    if identity not in found or item["score"] > found[identity]["score"]:
                        found[identity] = item

        if user_id is not None:
            tried.append("saved")
            hints, incomplete = discovery_search.saved(self.db, user_id, queries, series)
            collect("saved", hints)
            if incomplete:
                failed.add("saved")
        if user_id is not None and allow_public_fallback and not series:
            tried.append("chart_archive")
            collect("chart_archive", creator_public.cached(self.db, queries))
        payload = {"creator_name": creator_name, "aliases": aliases or [], "handles": handles or [],
                   "kind": kind, "queries": queries, "limit": limit}
        hook = "sniff_creator_resources"
        if plugin_manager is not None:
            for pid, mod in list(getattr(plugin_manager, "_loaded_modules", {}).items()):
                fn = getattr(mod, hook, None)
                action = f"{pid}:{hook}" in getattr(plugin_manager, "_action_handlers", {})
                if not action and not callable(fn):
                    continue
                tried.append(f"plugin:{pid}")
                try:
                    result = plugin_manager.invoke_action(pid, hook, payload, is_admin=False).get("result") if action else fn(payload)
                    collect(f"plugin:{pid}", result)
                except Exception:
                    failed.add(f"plugin:{pid}")
                    continue
            if callable(getattr(plugin_manager, "emit_event", None)):
                try:
                    for event in plugin_manager.emit_event(hook, payload):
                        source = f"plugin:{event['plugin_id']}"
                        tried.append(source)
                        collect(source, event.get("result"))
                except Exception:
                    failed.add("plugin")

        # Operators opt into third-party searches with a list of public names or
        # {url, type, enabled} entries. Never send library names to unconfigured hosts.
        with self.db.user_db() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key='creator_sniff_indexers' AND is_secret=0"
            ).fetchone()
        env_raw = os.getenv("AVERA_CREATOR_SNIFF_INDEXERS")
        try:
            if row is not None:
                config = json.loads(row[0])
            elif env_raw is not None:
                config = json.loads(env_raw)
            elif allow_public_fallback:
                # Explicit user-triggered search on a public creator or short-drama title.
                config = (["sukebei", "csv_index", "bay_index"] if public_sources is None else
                          list(dict.fromkeys(k for k in public_sources if k in _PUBLIC_INDEXERS)))
            else:
                config = []
        except (ValueError, TypeError):
            config = []
        view = sites(self.db)
        tasks: list[tuple[str, str]] = []
        for i, spec in enumerate(config[:6] if isinstance(config, list) else []):
            if isinstance(spec, str):
                spec = {"url": spec}
            if not isinstance(spec, dict) or not spec.get("enabled", True):
                continue
            raw = str(spec.get("url") or "").strip()
            template = _PUBLIC_INDEXERS.get(raw, raw)
            if not template.lower().startswith(("http://", "https://")) or "@" in template.split("/", 3)[2]:
                continue
            source = raw if raw in _PUBLIC_INDEXERS else f"indexer:{i + 1}"
            if source in creator_public.PROVIDERS and (user_id is None or not allow_public_fallback):
                continue
            tried.append(source)
            if str(spec.get("type", "")).lower() == "torznab" and "{query}" not in template:
                template += ("&" if "?" in template else "?") + "t=search&q={query}"
            terms = discovery_search.variants(queries) if user_id is not None else queries
            if source in creator_public.PROVIDERS:
                terms = terms[:2]
            for q in terms if "{query}" in template else queries[:1]:
                tasks.append((source, view.url(source, template.replace("{query}", quote_plus(q)))))

        def fetch(task: tuple[str, str]) -> tuple[str, list[dict[str, Any]] | None]:
            source, url = task
            try:
                options = view.client_options(source, url, self._make_client_kw(url, 6.0))
                with httpx.Client(**options) as client, client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    data = bytearray()
                    for chunk in resp.iter_bytes():
                        if len(data) + len(chunk) > 2_000_000:
                            return source, None
                        data.extend(chunk)
                    text = data.decode("utf-8", "replace")
                    if source in creator_public.PROVIDERS:
                        return source, list(creator_public.parse(source, text))
                    resources = _feed_resources(text, series_metadata=series)
                    if not resources:
                        # A login page, truncated response or a provider error
                        # must not count as a successfully empty result.
                        if "<!ENTITY" in text.upper():
                            return source, None
                        root = ET.fromstring(text)
                        if root.tag.split("}")[-1].lower() not in ("rss", "feed", "rdf"):
                            return source, None
                    return source, resources
            except Exception:
                return source, None

        if tasks:
            with ThreadPoolExecutor(max_workers=6) as executor:
                for source, results in executor.map(fetch, tasks):
                    collect(source, results)
        # Some indexers tokenize artist names differently in search and in their charts.
        # Recheck one public feed only on a successful miss, using the same enabled site.
        if (live_platform and allow_public_fallback and user_id is not None and not series
                and not stats["chart_archive"]["matched"] and "sukebei" in tried and "sukebei" not in failed and not stats["sukebei"]["matched"]):
            from server.domains.creator_trends_live import _LIVE_QUERIES
            category = next((q for q, _, label in _LIVE_QUERIES if label == live_platform), "")
            if category:
                url = _PUBLIC_INDEXERS["sukebei"].format(query=quote_plus(category)) + "&c=2_2"
                tried.append("sukebei_recent")
                _, recent = fetch(("sukebei", view.url("sukebei", url)))
                collect("sukebei_recent", recent)
        # Quality/size scores are for creator searches. A chart's explicit
        # ordering must survive even when the link is just a detail page.
        if series:
            items = chart_window(found.values(), "source", limit)
        else:
            items = sorted(found.values(), key=lambda item: (-item["score"], -item["file_size"]))[:limit]
        note = "" if items else ("没有匹配资源，请检查索引源连接或补充别名。" if tried else "请启用创作者嗅探插件或配置索引源。")
        if tried == ["saved"] and not items:
            note = "已查个人收藏，未启用站外来源。可在公开搜索中确认关键词后查询。"
        return {"ok": True, "creator_name": creator_name, "queries": queries, "items": items,
                "source_report": discovery_search.explain(tried, failed, stats),
                "sources_tried": list(dict.fromkeys(tried)), "failed_sources": sorted(failed),
                "note": ("部分个人线索无法读取，已保留可用结果。请核对短剧来源和已存链接。"
                         if failed == {"saved"} else "部分来源未查完，请检查来源连接后重试。" if failed else note)}

    def _lookup_release_date(self, ck: str) -> str:
        with self.db.catalog_db() as cconn:
            row = cconn.execute("SELECT release_date FROM catalog_items WHERE canonical_key = ?", (ck,)).fetchone()
            if row and row["release_date"]:
                return str(row["release_date"])
        return ""

    def _make_client_kw(self, url: str, timeout_sec: float) -> dict[str, Any]:
        kw: dict[str, Any] = {"timeout": timeout_sec, "follow_redirects": True}
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            kw["trust_env"] = False
            if px:
                kw["proxy"] = px
        return kw

    def _sniff_javdb(self, ck: str, headers: dict[str, str], timeout_sec: float) -> tuple[list[str], dict[str, Any]]:
        """Query JavDB search → exact detail page `/v/<id>` → `#magnets-content`."""
        view = sites(self.db)
        origin = view.origin("javdb")
        search_url = view.url("javdb", f"{origin}/search?q={quote_plus(ck)}&f=all")
        compact = ck.replace("-", "").upper()
        jdb_headers = {**headers, "Cookie": "over18=1; locale=zh", "Referer": origin + "/"}
        try:
            opts = view.client_options("javdb", search_url, self._make_client_kw(search_url, timeout_sec))
            with httpx.Client(**opts) as client:
                r = client.get(search_url, headers=jdb_headers)
                if r.status_code != 200 or not r.text:
                    return [], {"url": search_url, "source": "javdb", "status": r.status_code, "empty": not r.text}
                detail_href = ""
                page = view.page("javdb", search_url, r.text)
                for card_m in re.finditer(r'<a[^>]+href=["\'](/v/[A-Za-z0-9]+)["\'][^>]*>(.*?)</a>', page, re.S | re.I):
                    href = card_m.group(1)
                    body_txt = _clean_html_text(card_m.group(2))
                    if compact and code_matches_text(ck, body_txt):
                        detail_href = href
                        break
                if not detail_href:
                    return [], {"url": search_url, "source": "javdb", "status": 200, "matched": False}
                detail_url = view.url("javdb", origin + detail_href)
                dr = client.get(detail_url, headers={**jdb_headers, "Referer": search_url})
                if dr.status_code != 200 or not dr.text:
                    return [], {"url": detail_url, "source": "javdb", "status": dr.status_code, "empty": not dr.text}
                mags = parse_javdb_magnets_html(view.page("javdb", detail_url, dr.text), ck)
                return mags, {"url": detail_url, "source": "javdb", "status": 200, "found": len(mags)}
        except Exception:
            return [], {"url": search_url, "source": "javdb", "status": 0, "error": "暂时连不上这个来源。"}

    def _sniff_javbus(self, ck: str, headers: dict[str, str], timeout_sec: float) -> tuple[list[str], dict[str, Any]]:
        """Query JavBus detail page + `/ajax/uncledatoolsbyajax.php` AJAX magnet table."""
        view = sites(self.db)
        origin = view.origin("javbus")
        detail_url = view.url("javbus", f"{origin}/{quote_plus(ck)}")
        jb_headers = {**headers, "Cookie": "existmag=mag", "Referer": origin + "/"}
        try:
            opts = view.client_options("javbus", detail_url, self._make_client_kw(detail_url, timeout_sec))
            with httpx.Client(**opts) as client:
                r = client.get(detail_url, headers=jb_headers)
                if r.status_code != 200 or not r.text:
                    return [], {"url": detail_url, "source": "javbus", "status": r.status_code, "empty": not r.text}
                mags: list[str] = []
                # Direct magnets if already in HTML
                mags.extend(parse_javbus_ajax_magnets_html(view.page("javbus", detail_url, r.text), ck))
                gid_m = re.search(r"var\s+gid\s*=\s*(\d+)", r.text)
                uc_m = re.search(r"var\s+uc\s*=\s*(\d+)", r.text)
                img_m = re.search(r"var\s+img\s*=\s*['\"]([^'\"]+)['\"]", r.text)
                if gid_m:
                    gid = gid_m.group(1)
                    uc = uc_m.group(1) if uc_m else "0"
                    img = quote_plus(img_m.group(1)) if img_m else ""
                    ajax_url = (
                        f"{origin}/ajax/uncledatoolsbyajax.php"
                        f"?gid={gid}&lang=zh&img={img}&uc={uc}&floor=421"
                    )
                    ar = client.get(
                        view.url("javbus", ajax_url),
                        headers={
                            **jb_headers,
                            "Referer": detail_url,
                            "X-Requested-With": "XMLHttpRequest",
                        },
                    )
                    if ar.status_code == 200 and ar.text:
                        mags.extend(parse_javbus_ajax_magnets_html(view.page("javbus", detail_url, ar.text), ck))
                    else:
                        return mags, {"url": detail_url, "source": "javbus", "status": ar.status_code,
                                      "empty": not ar.text, "found": len(mags)}
                return mags, {"url": detail_url, "source": "javbus", "status": 200, "found": len(mags)}
        except Exception:
            return [], {"url": detail_url, "source": "javbus", "status": 0, "error": "暂时连不上这个来源。"}

    def sniff_for_item(
        self,
        canonical_key: str,
        *,
        release_date: str = "",
        extra_urls: list[str] | None = None,
        source: str = "",
        timeout_sec: float = 10.0,
        user_id: int = 1,
    ) -> dict[str, Any]:
        """Active on-demand Magnet/ED2K sniffer (JavDB + JavBus AJAX + Sukebei RSS) with proxy & unreleased guard."""
        if source and (extra_urls or (source not in {"javdb", "javbus", "sukebei"} and source not in self._plugin_sniffers)):
            raise ValueError("不支持该来源。")
        ck = normalize_number(canonical_key) or canonical_key.strip().upper()
        rel = (release_date or self._lookup_release_date(ck) or "").strip()
        if rel and len(rel) >= 10:
            try:
                if dt.date.fromisoformat(rel[:10]) > dt.date.today():
                    return {
                        "ok": True,
                        "canonical_key": ck,
                        "skipped_unreleased": True,
                        "sources_checked": [],
                        "saved": 0,
                        "top_resources": [],
                        "links": [],
                        "items": [],
                    }
            except ValueError:
                pass

        blobs: list[str] = []
        sources_checked: list[dict[str, Any]] = []
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
            "Accept": "application/rss+xml,text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        view = sites(self.db)

        def feed(url):
            key = "custom" if extra_urls else "sukebei"
            parts = []
            try:
                options = self._make_client_kw(url, timeout_sec)
                if not extra_urls:
                    options = view.client_options("sukebei", url, options)
                with httpx.Client(**options) as client:
                    r = client.get(url, headers=headers)
                if r.status_code == 200 and r.text:
                    if not extra_urls and not re.search(r"<(?:rss|feed|rdf:RDF)\b", r.text, re.I):
                        return [], {"url": url, "source": key, "status": 200, "error": "没有读到索引内容。"}
                    parts.append(r.text)
                    # Convert Sukebei RSS <nyaa:infoHash> + <title> + <nyaa:size> into magnet URIs cleanly!
                    for item_m in re.finditer(r"<item>(.*?)</item>", r.text, re.S):
                        blk = item_m.group(1)
                        ih = re.search(r"<nyaa:infoHash>([A-Fa-f0-9]{40})</nyaa:infoHash>", blk)
                        tt = re.search(r"<title>(.*?)</title>", blk, re.S)
                        if ih and tt:
                            dn = quote_plus(tt.group(1).strip())
                            sz_m = re.search(r"<nyaa:size>([\d.]+)\s*(GiB|MiB|GB|MB)</nyaa:size>", blk, re.I)
                            xl_part = ""
                            if sz_m:
                                val = float(sz_m.group(1))
                                unit = sz_m.group(2).lower()
                                mult = 1024**3 if unit in ("gib", "gb") else 1024**2
                                xl_part = f"&xl={int(val * mult)}"
                            parts.append(f"magnet:?xt=urn:btih:{ih.group(1).lower()}&dn={dn}{xl_part}")
                return parts, {"url": url, "source": key, "status": r.status_code, "empty": not r.text}
            except Exception:
                return [], {"url": url, "source": key, "status": 0, "error": "暂时连不上这个来源。"}

        def lookup(key):
            try:
                variants = code_search_variants(ck, max_variants=2) or [ck]
                if key == "sukebei":
                    all_parts: list[str] = []
                    last_check: dict[str, Any] = {"source": key, "status": 0}
                    for vq in variants:
                        parts, check = feed(view.url(key, f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(vq)}&c=2_2"))
                        all_parts.extend(parts)
                        last_check = check
                        if len(variants) > 1 and parts and parse_resource_links("\n".join(parts), ck):
                            break
                    return all_parts, last_check
                fn = self._sniff_javdb if key == "javdb" else self._sniff_javbus
                mags, check = fn(variants[0], headers, timeout_sec)
                if not mags and len(variants) > 1:
                    alt_mags, alt_check = fn(variants[1], headers, timeout_sec)
                    if alt_mags:
                        return alt_mags, alt_check
                return mags, check
            except Exception:
                return [], {"source": key, "status": 0, "error": "没有读完这个来源。"}

        def lookup_plugin(key: str) -> tuple[list[str], dict[str, Any]]:
            spec = self._plugin_sniffers.get(key)
            if not spec:
                return [], {"source": key, "status": 0, "error": "插件来源未注册。"}
            try:
                raw = spec["fn"](ck)
                lines: list[str] = []
                for entry in (raw or []):
                    if isinstance(entry, str) and entry.strip():
                        lines.append(entry.strip())
                    elif isinstance(entry, dict):
                        link = str(entry.get("link") or entry.get("uri") or entry.get("url") or "").strip()
                        if not link:
                            continue
                        title = str(entry.get("title") or entry.get("name") or "").strip()
                        size = str(entry.get("size") or "").strip()
                        if link.lower().startswith("magnet:?") and title and "dn=" not in link.lower():
                            link = f"{link}&dn={quote_plus(title)}"
                        lines.append(" ".join(p for p in (link, title, size) if p))
                return lines, {"source": key, "status": 200, "found": len(lines)}
            except Exception:
                return [], {"source": key, "status": 0, "error": "插件来源暂时无法读取。"}

        # A slow or unavailable public directory must not consume the full request budget
        # before the other directories even start. Keep the original source order for scoring.
        plugin_keys = list(self._plugin_sniffers.keys())
        if extra_urls:
            responses = [feed(url) for url in extra_urls]
        elif source:
            responses = [lookup_plugin(source) if source in self._plugin_sniffers else lookup(source)]
        else:
            all_keys = [("builtin", k) for k in ("javdb", "javbus", "sukebei")] + [("plugin", k) for k in plugin_keys]
            with ThreadPoolExecutor(max_workers=min(6, max(3, len(all_keys)))) as pool:
                responses = list(
                    pool.map(
                        lambda item: lookup(item[1]) if item[0] == "builtin" else lookup_plugin(item[1]),
                        all_keys,
                    )
                )
        failed = []
        for payload, check in responses:
            blobs.extend(payload)
            sources_checked.append(check)
            if check.get("status") == 404 and check["source"] == "javbus" and "found" not in check:
                continue  # a single title may not be catalogued there
            if check.get("error") or check.get("empty") or check.get("status") != 200:
                failed.append(check["source"])

        saved_res = self.ingest_links_for_item(
            ck,
            "\n".join(blobs),
            source_plugin="active_sniffer",
            release_date=rel, user_id=user_id,
        )
        all_items = self.list_resources(ck, limit=24, user_id=user_id)
        checked_at = utc_now_iso()
        if all_items:
            sniff_status = "found"
        elif sources_checked and len(failed) >= len(sources_checked):
            sniff_status = "error"
        else:
            sniff_status = "empty"
        self.record_sniff_check(user_id, ck, len(all_items), sniff_status, checked_at)
        return {
            **saved_res,
            "links": all_items,
            "items": all_items,
            "sources_checked": sources_checked,
            "failed_sources": failed,
            "sniff_status": sniff_status,
            "sniffed_at": checked_at,
        }

    def record_sniff_check(
        self,
        user_id: int,
        canonical_key: str,
        found_count: int,
        status: str,
        checked_at: str | None = None,
    ) -> None:
        ck = normalize_number(canonical_key) or canonical_key.strip().upper()
        if not ck:
            return
        now = checked_at or utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "CREATE TABLE IF NOT EXISTS pool_sniff_checks("
                "user_id INTEGER NOT NULL, canonical_key TEXT NOT NULL, "
                "checked_at TEXT NOT NULL, found_count INTEGER NOT NULL DEFAULT 0, "
                "status TEXT NOT NULL DEFAULT 'empty', PRIMARY KEY(user_id, canonical_key))"
            )
            uconn.execute(
                "INSERT INTO pool_sniff_checks(user_id, canonical_key, checked_at, found_count, status) "
                "VALUES(?,?,?,?,?) ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                "checked_at=excluded.checked_at, found_count=excluded.found_count, status=excluded.status",
                (user_id, ck, now, max(0, int(found_count)), status),
            )

    def ingest_links_for_item(
        self,
        canonical_key: str,
        raw_text_or_links: str | list[str],
        *,
        source_plugin: str = "manual_or_userscript",
        release_date: str = "",
        user_id: int = 1,
        connection=None,
    ) -> dict[str, Any]:
        ck = normalize_number(canonical_key) or canonical_key
        # Skip unreleased films (anti-empty-request guard)
        if release_date and len(release_date) >= 10:
            try:
                if dt.date.fromisoformat(release_date[:10]) > dt.date.today():
                    return {
                        "ok": True,
                        "canonical_key": ck,
                        "skipped_unreleased": True,
                        "top_resources": [],
                        "links": [],
                        "items": [],
                    }
            except ValueError:
                pass

        blob = "\n".join(raw_text_or_links) if isinstance(raw_text_or_links, list) else str(raw_text_or_links or "")
        parsed = parse_resource_links(blob, ck)
        now = utc_now_iso()
        with (nullcontext(connection) if connection is not None else self.db.user_db()) as uconn:
            for r in parsed:
                uconn.execute(
                    "INSERT INTO sniff_scoped(user_id, canonical_key, protocol, title, uri, file_size, badges_json, quality_score, source_plugin, published_at, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(user_id, canonical_key, uri) DO UPDATE SET quality_score=excluded.quality_score,"
                    " badges_json=excluded.badges_json, file_size=MAX(sniff_scoped.file_size, excluded.file_size)",
                    (
                        user_id, ck,
                        r["protocol"],
                        r["title"],
                        r["uri"],
                        r["file_size"],
                        json.dumps(r["badges"], ensure_ascii=False),
                        r["quality_score"],
                        source_plugin,
                        now,
                        now,
                    ),
                )
        return {
            "ok": True,
            "canonical_key": ck,
            "saved": len(parsed),
            "top_resources": parsed[:3],
            "links": parsed[:8],
            "items": parsed[:8],
        }

    def list_resources(self, canonical_key: str, *, limit: int = 24, user_id: int = 1) -> list[dict[str, Any]]:
        ck = normalize_number(canonical_key) or canonical_key
        variants = list(dict.fromkeys([ck, *code_search_variants(ck, max_variants=3)]))
        ph = ",".join("?" for _ in variants)
        with self.db.user_db() as uconn:
            # Old rows included a protocol bonus. Re-evaluate only this work,
            # before LIMIT, without rewriting saved resources or prior choices.
            uconn.create_function("rank_resource", 2,
                                  lambda name, size: quality_score_of(_resource_tags(name or ""), int(size or 0))[0])
            rows = uconn.execute(
                f"SELECT * FROM sniff_scoped WHERE user_id=? AND canonical_key IN ({ph}) "
                "ORDER BY rank_resource(title,file_size) DESC, file_size DESC, id LIMIT ?",
                (user_id, *variants, limit),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d.pop("user_id", None)
            d["badges"] = json.loads(d.pop("badges_json", "[]") or "[]")
            d["quality_score"], d["quality_label"] = quality_score_of(
                _resource_tags(d["title"] or ""), int(d["file_size"] or 0))
            out.append(_format_link_entry(d))
        return out

    def build_wanted_rss(self, *, base_url: str = "http://127.0.0.1:8780", user_id: int = 1) -> str:
        """Standard Wanted RSS XML (/api/v1/ingest/wanted.xml) for MoviePilot / Whisparr / 115 plugins."""
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, meta_json, ingest_note, channel, updated_at "
                "FROM subscription_pool_items WHERE user_id = ? AND decision IN ('wanted', 'upgrade_available') "
                # A private version watch is not an instruction to an external downloader.
                "AND json_extract(meta_json,'$.wait_target') IS NULL "
                "ORDER BY updated_at DESC LIMIT 100",
                (user_id,),
            ).fetchall()

        xml_items = []
        for r in rows:
            ck = escape(r["canonical_key"])
            meta = json.loads(r["meta_json"] or "{}")
            title_txt = str(meta.get("title") or "")
            title = escape(f"{r['canonical_key']} {title_txt}".strip())
            res_list = self.list_resources(r["canonical_key"], limit=1, user_id=user_id)
            mag = res_list[0]["uri"] if res_list else ""
            desc = escape(r["ingest_note"] or (f"{mag}" if mag else f"来源：{r['channel']}"))
            link = escape(mag or f"{base_url.rstrip('/')}/#/item/{r['canonical_key']}")
            xml_items.append(
                f"    <item>\n"
                f"      <title>{title}</title>\n"
                f"      <guid isPermaLink=\"false\">avera:{ck}</guid>\n"
                f"      <link>{link}</link>\n"
                f"      <description>{desc}</description>\n"
                f"      <pubDate>{escape(r['updated_at'])}</pubDate>\n"
                f"    </item>"
            )

        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0">\n'
            '  <channel>\n'
            '    <title>AVera Wanted &amp; Upgrade Feed</title>\n'
            f'    <link>{escape(base_url)}</link>\n'
            '    <description>AVera 订阅池想看与洗版升级标准 RSS 导出</description>\n'
            + "\n".join(xml_items)
            + "\n  </channel>\n</rss>\n"
        )
