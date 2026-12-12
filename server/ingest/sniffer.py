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
MIN_VIDEO_BYTES = 50 * 1024 * 1024  # Filter out <50MB fake/ad spam files


def parse_resource_links(raw_text: str, target_canonical_key: str) -> list[dict[str, Any]]:
    """Extract, validate, denoise, and rank Magnet & ED2K links matching `target_canonical_key`."""
    ck = normalize_number(target_canonical_key)
    compact = ck.replace("-", "").upper()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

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
        out.append({
            "protocol": "ed2k",
            "title": fname,
            "uri": uri,
            "file_size": fsize,
            "badges": badges,
            "quality_score": sc + 20,  # Slight tie-break for direct ED2K 115-friendly links
            "quality_label": lbl,
        })

    for m in _MAGNET_RE.finditer(raw_text or ""):
        uri = m.group(0)
        if uri in seen:
            continue
        dn_m = re.search(r"[?&]dn=([^&]+)", uri)
        fname = unquote(dn_m.group(1)) if dn_m else ck
        if fname.lower().endswith((".exe", ".bat", ".apk", ".scr", ".url")):
            continue
        xl_m = re.search(r"[?&]xl=(\d+)", uri)
        fsize = int(xl_m.group(1)) if xl_m else 0
        if fsize and fsize < MIN_VIDEO_BYTES:
            continue
        if dn_m and compact and compact not in re.sub(r"[^A-Za-z0-9]", "", fname).upper():
            continue
        seen.add(uri)
        vtags = extract_version_tags(fname)
        sc, lbl = quality_score_of(vtags, fsize)
        badges = sorted(set(vtags + ["Magnet"]))
        out.append({
            "protocol": "magnet",
            "title": fname,
            "uri": uri,
            "file_size": fsize,
            "badges": badges,
            "quality_score": sc,
            "quality_label": lbl,
        })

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

    def sniff_for_item(
        self,
        canonical_key: str,
        *,
        release_date: str = "",
        extra_urls: list[str] | None = None,
        timeout_sec: float = 10.0,
    ) -> dict[str, Any]:
        """Active on-demand Magnet/ED2K sniffer respecting unreleased-film guard & scraper proxy."""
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
                    }
            except ValueError:
                pass

        targets = list(extra_urls) if extra_urls else [
            f"https://sukebei.nyaa.si/?page=rss&q={quote_plus(ck)}&c=2_2",
            f"https://www.javbus.com/{quote_plus(ck)}",
        ]
        blobs: list[str] = []
        sources_checked: list[dict[str, Any]] = []
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
            "Accept": "application/rss+xml,text/html,application/xhtml+xml,*/*;q=0.8",
        }
        for url in targets:
            kw: dict[str, Any] = {"timeout": timeout_sec, "follow_redirects": True}
            if self._transport is not None:
                kw["transport"] = self._transport
            elif self.proxy_router is not None:
                _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
                kw["trust_env"] = False
                if px:
                    kw["proxy"] = px
            try:
                with httpx.Client(**kw) as client:
                    r = client.get(url, headers=headers)
                sources_checked.append({"url": url, "status": r.status_code})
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
        return {
            **saved_res,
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
                    return {"ok": True, "canonical_key": ck, "skipped_unreleased": True, "top_resources": []}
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
                    "ON CONFLICT(canonical_key, uri) DO UPDATE SET quality_score=excluded.quality_score, badges_json=excluded.badges_json",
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
        return {"ok": True, "canonical_key": ck, "saved": len(parsed), "top_resources": parsed[:3]}

    def list_resources(self, canonical_key: str, *, limit: int = 5) -> list[dict[str, Any]]:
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
            out.append(d)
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
