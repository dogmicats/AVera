"""Magnet / ED2K Light Sniffer, Fake-Torrent Denoiser & Standard Wanted RSS Export (DESIGN_CARETAKER_ECOSYSTEM.md §3)."""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any
from urllib.parse import quote_plus, unquote
from xml.sax.saxutils import escape

import httpx

from server.config import ProxyRouter
from server.db.canonical import extract_version_tags, normalize_number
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
        if ck.replace("-", "").upper() not in re.sub(r"[^A-Za-z0-9]", "", name).upper():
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
        if ck.replace("-", "").upper() not in re.sub(r"[^A-Za-z0-9]", "", name).upper():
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


def parse_resource_links(raw_text: str, target_canonical_key: str) -> list[dict[str, Any]]:
    """Extract, validate, denoise, and rank Magnet & ED2K links matching `target_canonical_key`."""
    ck = normalize_number(target_canonical_key)
    compact = ck.replace("-", "").upper()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_btih: set[str] = set()

    for m in _ED2K_RE.finditer(raw_text or ""):
        uri = m.group(0)
        if uri in seen:
            continue
        fname = unquote(m.group(1))
        fsize = int(m.group(2))
        if fsize < MIN_VIDEO_BYTES:
            continue
        if compact and compact not in re.sub(r"[^A-Za-z0-9]", "", fname).upper():
            continue
        seen.add(uri)
        vtags = extract_version_tags(fname)
        sc, lbl = quality_score_of(vtags, fsize)
        badges = sorted(set(vtags + ["ED2K"]))
        out.append(_format_link_entry({
            "protocol": "ed2k",
            "title": fname,
            "uri": uri,
            "file_size": fsize,
            "badges": badges,
            "quality_score": sc + 20,  # Slight tie-break for direct ED2K 115-friendly links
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
        if fsize and fsize < MIN_VIDEO_BYTES:
            continue
        if dn_m and compact and compact not in re.sub(r"[^A-Za-z0-9]", "", fname).upper():
            continue
        seen.add(uri)
        seen_btih.add(btih)
        vtags = extract_version_tags(fname)
        if ("中字" in fname or "字幕" in fname) and "中字" not in vtags:
            vtags.append("中字")
        if ("破解" in fname or "无码" in fname) and "破解" not in vtags:
            vtags.append("破解")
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

    out.sort(key=lambda x: (-x["quality_score"], -x["file_size"]))
    return out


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
        search_url = f"https://javdb.com/search?q={quote_plus(ck)}&f=all"
        compact = ck.replace("-", "").upper()
        jdb_headers = {**headers, "Cookie": "over18=1; locale=zh", "Referer": "https://javdb.com/"}
        try:
            with httpx.Client(**self._make_client_kw(search_url, timeout_sec)) as client:
                r = client.get(search_url, headers=jdb_headers)
                if r.status_code != 200 or not r.text:
                    return [], {"url": search_url, "source": "javdb", "status": r.status_code}
                detail_href = ""
                for card_m in re.finditer(r'<a[^>]+href=["\'](/v/[A-Za-z0-9]+)["\'][^>]*>(.*?)</a>', r.text, re.S | re.I):
                    href = card_m.group(1)
                    body_txt = _clean_html_text(card_m.group(2))
                    if compact and compact in re.sub(r"[^A-Za-z0-9]", "", body_txt).upper():
                        detail_href = href
                        break
                if not detail_href:
                    return [], {"url": search_url, "source": "javdb", "status": 200, "matched": False}
                detail_url = f"https://javdb.com{detail_href}"
                dr = client.get(detail_url, headers={**jdb_headers, "Referer": search_url})
                if dr.status_code != 200 or not dr.text:
                    return [], {"url": detail_url, "source": "javdb", "status": dr.status_code}
                mags = parse_javdb_magnets_html(dr.text, ck)
                return mags, {"url": detail_url, "source": "javdb", "status": 200, "found": len(mags)}
        except Exception as exc:
            return [], {"url": search_url, "source": "javdb", "status": 0, "error": str(exc)[:120]}

    def _sniff_javbus(self, ck: str, headers: dict[str, str], timeout_sec: float) -> tuple[list[str], dict[str, Any]]:
        """Query JavBus detail page + `/ajax/uncledatoolsbyajax.php` AJAX magnet table."""
        detail_url = f"https://www.javbus.com/{quote_plus(ck)}"
        jb_headers = {**headers, "Cookie": "existmag=mag", "Referer": "https://www.javbus.com/"}
        try:
            with httpx.Client(**self._make_client_kw(detail_url, timeout_sec)) as client:
                r = client.get(detail_url, headers=jb_headers)
                if r.status_code != 200 or not r.text:
                    return [], {"url": detail_url, "source": "javbus", "status": r.status_code}
                mags: list[str] = []
                # Direct magnets if already in HTML
                mags.extend(parse_javbus_ajax_magnets_html(r.text, ck))
                gid_m = re.search(r"var\s+gid\s*=\s*(\d+)", r.text)
                uc_m = re.search(r"var\s+uc\s*=\s*(\d+)", r.text)
                img_m = re.search(r"var\s+img\s*=\s*['\"]([^'\"]+)['\"]", r.text)
                if gid_m:
                    gid = gid_m.group(1)
                    uc = uc_m.group(1) if uc_m else "0"
                    img = quote_plus(img_m.group(1)) if img_m else ""
                    ajax_url = (
                        f"https://www.javbus.com/ajax/uncledatoolsbyajax.php"
                        f"?gid={gid}&lang=zh&img={img}&uc={uc}&floor=421"
                    )
                    ar = client.get(
                        ajax_url,
                        headers={
                            **jb_headers,
                            "Referer": detail_url,
                            "X-Requested-With": "XMLHttpRequest",
                        },
                    )
                    if ar.status_code == 200 and ar.text:
                        mags.extend(parse_javbus_ajax_magnets_html(ar.text, ck))
                return mags, {"url": detail_url, "source": "javbus", "status": 200, "found": len(mags)}
        except Exception as exc:
            return [], {"url": detail_url, "source": "javbus", "status": 0, "error": str(exc)[:120]}

    def sniff_for_item(
        self,
        canonical_key: str,
        *,
        release_date: str = "",
        extra_urls: list[str] | None = None,
        timeout_sec: float = 10.0,
    ) -> dict[str, Any]:
        """Active on-demand Magnet/ED2K sniffer (JavDB + JavBus AJAX + Sukebei RSS) with proxy & unreleased guard."""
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
        if extra_urls:
            targets = list(extra_urls)
        else:
            # 1) JavDB direct detail `#magnets-content`
            jdb_mags, jdb_st = self._sniff_javdb(ck, headers, timeout_sec)
            sources_checked.append(jdb_st)
            blobs.extend(jdb_mags)
            # 2) JavBus detail + AJAX magnet table
            jb_mags, jb_st = self._sniff_javbus(ck, headers, timeout_sec)
            sources_checked.append(jb_st)
            blobs.extend(jb_mags)
            # 3) Sukebei Nyaa RSS
            targets = [f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(ck)}&c=2_2"]

        for url in targets:
            try:
                with httpx.Client(**self._make_client_kw(url, timeout_sec)) as client:
                    r = client.get(url, headers=headers)
                sources_checked.append({"url": url, "source": "sukebei" if "nyaa.si" in url else "custom", "status": r.status_code})
                if r.status_code == 200 and r.text:
                    blobs.append(r.text)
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
                            blobs.append(f"magnet:?xt=urn:btih:{ih.group(1).lower()}&dn={dn}{xl_part}")
            except Exception as exc:
                sources_checked.append({"url": url, "status": 0, "error": str(exc)[:120]})

        saved_res = self.ingest_links_for_item(
            ck,
            "\n".join(blobs),
            source_plugin="active_sniffer",
            release_date=rel,
        )
        all_items = self.list_resources(ck, limit=8)
        return {
            **saved_res,
            "links": all_items,
            "items": all_items,
            "sources_checked": sources_checked,
        }

    def ingest_links_for_item(
        self,
        canonical_key: str,
        raw_text_or_links: str | list[str],
        *,
        source_plugin: str = "manual_or_userscript",
        release_date: str = "",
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
        with self.db.user_db() as uconn:
            for r in parsed:
                uconn.execute(
                    "INSERT INTO sniff_resources(canonical_key, protocol, title, uri, file_size, badges_json, quality_score, source_plugin, published_at, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(canonical_key, uri) DO UPDATE SET quality_score=excluded.quality_score, badges_json=excluded.badges_json, file_size=MAX(sniff_resources.file_size, excluded.file_size)",
                    (
                        ck,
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

    def list_resources(self, canonical_key: str, *, limit: int = 8) -> list[dict[str, Any]]:
        ck = normalize_number(canonical_key) or canonical_key
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT * FROM sniff_resources WHERE canonical_key = ? ORDER BY quality_score DESC, file_size DESC LIMIT ?",
                (ck, limit),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["badges"] = json.loads(d.pop("badges_json", "[]") or "[]")
            out.append(_format_link_entry(d))
        return out

    def build_wanted_rss(self, *, base_url: str = "http://127.0.0.1:8780", user_id: int = 1) -> str:
        """Standard Wanted RSS XML (/api/v1/ingest/wanted.xml) for MoviePilot / Whisparr / 115 plugins."""
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT canonical_key, meta_json, ingest_note, channel, updated_at "
                "FROM subscription_pool_items WHERE user_id = ? AND decision IN ('wanted', 'upgrade_available') "
                "ORDER BY updated_at DESC LIMIT 100",
                (user_id,),
            ).fetchall()

        xml_items = []
        for r in rows:
            ck = escape(r["canonical_key"])
            meta = json.loads(r["meta_json"] or "{}")
            title_txt = str(meta.get("title") or "")
            title = escape(f"{r['canonical_key']} {title_txt}".strip())
            res_list = self.list_resources(r["canonical_key"], limit=1)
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
