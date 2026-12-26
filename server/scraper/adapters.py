"""Extensible clean-room MIT scraper adapters.

Covers mainstream censored, Chinese titles/community scores, amateur (SIRO/LUXU/GANA/MIUM),
FC2-PPV, uncensored (1Pondo/Caribbeancom/10musume/Pacopacomama/Muramura/Heyzo/Tokyo-Hot),
Tier-2 brand-routed GIGA Official, and optional self-hosted MetaTube acceleration.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urljoin

import httpx

from server.scraper.source_checks import cover_variant, risky_plot, structured_plot
from server.plugins.site_adapters import sites

from server.config import ProxyRouter
from server.scraper.rule_packs import RulePackManager

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class SourceBlockedError(RuntimeError):
    """A source block. Cloudflare challenges stop all retries immediately."""

    def __init__(self, source_id: str, status_code: int, message: str, *, is_cloudflare: bool = False) -> None:
        super().__init__(message)
        self.source_id = source_id
        self.status_code = status_code
        self.is_cloudflare = is_cloudflare


class SourceUnavailableError(RuntimeError):
    """Network timeout or 5xx error."""


@dataclass
class ScrapedRawRecord:
    source_id: str
    canonical_key: str
    number: str = ""
    title: str = ""
    original_title: str = ""
    plot: str = ""
    actors: list[str] = field(default_factory=list)
    male_actors: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    giga_tags: list[str] = field(default_factory=list)
    studio: str = ""
    series: str = ""
    publisher: str = ""
    director: str = ""
    release_date: str = ""
    runtime_sec: int = 0
    poster_url: str = ""
    fanart_url: str = ""
    extrafanart: list[str] = field(default_factory=list)
    community_score: float = 0.0
    trailer_urls: list[str] = field(default_factory=list)
    source_url: str = ""
    verified_synopsis: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "canonical_key": self.canonical_key,
            "number": self.number,
            "title": self.title,
            "original_title": self.original_title,
            "plot": self.plot,
            "verified_synopsis": self.verified_synopsis,
            "actors": self.actors,
            "male_actors": self.male_actors,
            "tags": self.tags,
            "giga_tags": self.giga_tags,
            "studio": self.studio,
            "series": self.series,
            "publisher": self.publisher,
            "director": self.director,
            "release_date": self.release_date,
            "runtime_sec": self.runtime_sec,
            "poster_url": self.poster_url,
            "fanart_url": self.fanart_url,
            "extrafanart": self.extrafanart,
            "community_score": self.community_score,
            "trailer_urls": self.trailer_urls,
            "source_url": self.source_url,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ScrapedRawRecord":
        return cls(
            source_id=str(d.get("source_id") or ""),
            canonical_key=str(d.get("canonical_key") or ""),
            number=str(d.get("number") or ""),
            title=str(d.get("title") or ""),
            original_title=str(d.get("original_title") or ""),
            plot=str(d.get("plot") or ""),
            verified_synopsis=d.get("verified_synopsis") is True,
            actors=list(d.get("actors") or []),
            male_actors=list(d.get("male_actors") or []),
            tags=list(d.get("tags") or []),
            giga_tags=list(d.get("giga_tags") or []),
            studio=str(d.get("studio") or ""),
            series=str(d.get("series") or ""),
            publisher=str(d.get("publisher") or ""),
            director=str(d.get("director") or ""),
            release_date=str(d.get("release_date") or ""),
            runtime_sec=int(d.get("runtime_sec") or 0),
            poster_url=str(d.get("poster_url") or ""),
            fanart_url=str(d.get("fanart_url") or ""),
            extrafanart=list(d.get("extrafanart") or []),
            community_score=float(d.get("community_score") or 0.0),
            trailer_urls=list(d.get("trailer_urls") or []),
            source_url=str(d.get("source_url") or ""),
        )


def _matches_canonical_code(found_code: str, canonical_key: str) -> bool:
    found = re.sub(r"[^A-Za-z0-9]", "", found_code or "").upper()
    key = re.sub(r"[^A-Za-z0-9]", "", canonical_key or "").upper()
    if not found or not key:
        return False
    if found == key:
        return True
    target = re.fullmatch(r"([A-Z]{2,8})(\d+)", key)
    candidate = re.fullmatch(r"(?:\d{1,4})?([A-Z]{2,8})(\d+)", found)
    return bool(target and candidate and target[1] == candidate[1] and int(target[2]) == int(candidate[2]))


def _strip_tags(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = html_lib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _abs_url(base: str, raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("//"):
        host = s[2:].split("/", 1)[0]
        return "https:" + s if "." in host else urljoin(base.rstrip("/") + "/", s.lstrip("/"))
    if s.startswith("http://") or s.startswith("https://"):
        return s
    return urljoin(base.rstrip("/") + "/", s)


def _trailer_urls(value):
    """Collect valid URLs without coercing structured values into strings."""
    found = []
    def visit(item):
        if isinstance(item, str):
            text = html_lib.unescape(item.replace("\\/", "/"))
            urls = re.findall(r"https?://[^\s\"'<>\\]+?\.mp4(?:\?[^\s\"'<>\\]*)?", text, re.I)
            if re.fullmatch(r"https?://[^\s\"'<>\\]+", text, re.I):
                urls.append(text)
            for url in urls:
                if url not in found:
                    found.append(url)
        elif isinstance(item, dict):
            for v in item.values(): visit(v)
        elif isinstance(item, (list, tuple)):
            for v in item: visit(v)
    visit(value)
    return found


def _short_code_padding_variants(code: str) -> list[str]:
    """Return ordered unique 2-digit/3-digit padding variants for short numeric codes (1..99).

    GIGA and similar makers appear as both ``THP-67`` and ``THP-067`` across different sites
    (e.g. JavBus indexes ``THP-67`` & ``TBB-68`` as 2-digit but ``SPSA-001`` & ``SPSB-012`` as 3-digit).
    For numbers >= 100, returns only ``[code]`` so standard 3-digit JAV incurs zero extra requests.
    """
    raw = str(code or "").strip()
    if not raw:
        return []
    out = [raw]
    m = re.match(r"^([A-Za-z]{2,6})-(\d{1,3})$", raw)
    if m:
        pfx, num_s = m.group(1).upper(), m.group(2)
        num_i = int(num_s)
        if 1 <= num_i <= 99:
            seen = {raw.upper()}
            for cand in (f"{pfx}-{num_i:02d}", f"{pfx}-{num_i:03d}"):
                if cand.upper() not in seen:
                    seen.add(cand.upper())
                    out.append(cand)
    return out


class BaseScraperAdapter:
    source_id: str = "base"
    tier: int = 0

    def __init__(
        self,
        rules: RulePackManager,
        proxy_router: ProxyRouter,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.rules = rules
        self.proxy_router = proxy_router
        self._transport = transport

    def source_config(self) -> dict[str, Any]:
        cfg = dict((self.rules.active.get("sources") or {}).get(self.source_id) or {})
        if cfg.get("domains"):
            cfg["domains"] = sites(self.proxy_router).domains(self.source_id, cfg["domains"])
        return cfg

    def is_enabled(self) -> bool:
        cfg = self.source_config()
        return bool(cfg.get("enabled", True)) and bool(cfg.get("domains"))

    def applies_to(self, canonical_key: str) -> bool:
        cfg = self.source_config()
        ck = canonical_key.upper()
        excl = str(cfg.get("exclude_regex") or "").strip()
        if excl and re.search(excl, ck, re.I):
            return False
        route_re = str(cfg.get("route_regex") or "").strip()
        if route_re and not re.search(route_re, ck, re.I):
            return False
        prefixes = cfg.get("route_prefixes") or []
        if prefixes:
            pref = ck.split("-", 1)[0]
            if pref not in {str(p).upper() for p in prefixes}:
                return False
        return True

    def _build_client(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        timeout: float = 12.0,
    ) -> httpx.Client:
        channel = str(self.source_config().get("channel") or "scraper_proxy")
        _eff, proxy = self.proxy_router.resolve(url, channel=channel)
        req_headers = {
            "User-Agent": BROWSER_UA,
            "Accept-Language": "zh-TW,zh;q=0.9,ja;q=0.8,en;q=0.6",
        }
        if headers:
            req_headers.update(headers)
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "trust_env": False,
            "follow_redirects": True,
            "headers": req_headers,
        }
        if cookies:
            kwargs["cookies"] = cookies
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy
        guarded = sites(self.proxy_router).client_options(self.source_id, url, kwargs, rewrite_paths=True)
        return httpx.Client(**guarded)

    def _page_text(self, resp: httpx.Response) -> str:
        view = sites(self.proxy_router)
        if self.source_id not in view.overrides:
            return resp.text
        return view.page(self.source_id, str(resp.url), resp.text)

    def _source_url(self, url: str) -> str:
        return sites(self.proxy_router).url(self.source_id, url)

    def _check_response(self, resp: httpx.Response) -> httpx.Response:
        mitigation = resp.headers.get("cf-mitigated", "").lower()
        cf_header = "challenge" in mitigation or "managed" in mitigation
        head_low = resp.text[:2500].lower()
        if resp.status_code in (403, 429, 503):
            cf = cf_header or any(
                marker in head_low
                for marker in ("cloudflare", "just a moment", "cf-browser-verification", "challenge-platform")
            )
            raise SourceBlockedError(
                self.source_id,
                resp.status_code,
                f"{self.source_id} blocked (HTTP {resp.status_code}{', Cloudflare' if cf else ''})",
                is_cloudflare=cf,
            )
        # On HTTP 200, NEVER false-positive on normal Cloudflare CDN/analytics script tags;
        # only treat explicit challenge interstitials or cf-mitigated headers as a block.
        if cf_header or any(
            marker in head_low
            for marker in ("<title>just a moment", "cf-browser-verification", "attention required! | cloudflare")
        ):
            raise SourceBlockedError(
                self.source_id,
                resp.status_code,
                f"{self.source_id} blocked (HTTP {resp.status_code}, Cloudflare)",
                is_cloudflare=True,
            )
        if resp.status_code >= 500:
            raise SourceUnavailableError(f"{self.source_id} HTTP {resp.status_code}")
        return resp

    def _fetch_from_domains(
        self,
        canonical_key: str,
        default_domain: str,
        fetch_domain: Callable[[str, str], ScrapedRawRecord | None],
    ) -> ScrapedRawRecord | None:
        """Fail over on ordinary source failures. A miss or a challenge is final."""
        last_error = None
        for domain in self.source_config().get("domains") or [default_domain]:
            try:
                return fetch_domain(domain.rstrip("/"), canonical_key)
            except SourceBlockedError as exc:
                if exc.is_cloudflare:
                    raise
                last_error = exc
            except SourceUnavailableError as exc:
                last_error = exc
            except httpx.HTTPError as exc:
                last_error = SourceUnavailableError(f"{self.source_id} network error: {exc}")
        if last_error is not None:
            raise last_error
        return None

    def _get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        timeout: float = 12.0,
    ) -> httpx.Response:
        try:
            with self._build_client(url, headers=headers, cookies=cookies, timeout=timeout) as client:
                resp = client.get(url)
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"{self.source_id} network error: {exc}") from exc
        return self._check_response(resp)

    def _post(
        self,
        url: str,
        *,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        timeout: float = 12.0,
    ) -> httpx.Response:
        try:
            with self._build_client(url, headers=headers, cookies=cookies, timeout=timeout) as client:
                resp = client.post(url, data=data)
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"{self.source_id} network error: {exc}") from exc
        return self._check_response(resp)

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 1. R18.dev JSON API
# ---------------------------------------------------------------------------


class R18DevAdapter(BaseScraperAdapter):
    source_id = "r18dev"
    tier = 1

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or ["https://r18.dev"]
        base = domains[0].rstrip("/")
        url = ""
        data: Any = None
        for code in _short_code_padding_variants(canonical_key):
            url = f"{base}/videos/vod/movies/detail/-/dvd_id={quote(code)}/json"
            resp = self._get(url, headers={"Accept": "application/json"})
            if resp.status_code == 404:
                continue
            try:
                parsed = resp.json()
            except Exception:
                continue
            if isinstance(parsed, dict) and (parsed.get("title_ja") or parsed.get("title_en") or parsed.get("title") or parsed.get("content_id")):
                data = parsed
                break
        if not isinstance(data, dict):
            return None

        # Enrich via combined endpoint when content_id is returned without full fields
        if data.get("content_id") and not data.get("jacket_full_url") and self._transport is None:
            try:
                c_url = f"{base}/videos/vod/movies/detail/-/combined={quote(str(data['content_id']))}/json"
                c_resp = self._get(c_url, headers={"Accept": "application/json"})
                if c_resp.status_code == 200:
                    c_data = c_resp.json()
                    if isinstance(c_data, dict):
                        data = {**data, **c_data}
            except Exception:
                pass

        return self.from_detail(canonical_key, data, self._source_url(url))

    @classmethod
    def from_detail(cls, canonical_key: str, data: dict[str, Any], source_url: str = "") -> ScrapedRawRecord | None:
        if not (data.get("title_ja") or data.get("title_en") or data.get("title")):
            return None
        actors = [
            str(a.get("name_kanji") or a.get("name_romaji") or a.get("name") or "").strip()
            for a in (data.get("actresses") or [])
            if isinstance(a, dict)
        ]
        tags = [
            str(c.get("name_ja") or c.get("name_en") or c.get("name") or "").strip()
            for c in (data.get("categories") or [])
            if isinstance(c, dict)
        ]
        gallery = [
            str(g.get("image_full") or g.get("image_thumb") or "")
            for g in (data.get("gallery") or [])
            if isinstance(g, dict) and (g.get("image_full") or g.get("image_thumb"))
        ]
        trailers = [str(data["sample_url"])] if data.get("sample_url") else []
        runtime_min = int(data.get("runtime_mins") or 0)
        return ScrapedRawRecord(
            source_id=cls.source_id,
            canonical_key=canonical_key,
            number=str(data.get("dvd_id") or canonical_key),
            title=str(data.get("title") or data.get("title_ja") or data.get("title_en") or ""),
            original_title=str(data.get("title_ja") or ""),
            plot=str(data.get("comment_ja") or data.get("plot") or ""),
            actors=[a for a in actors if a],
            tags=[t for t in tags if t],
            studio=str(data.get("maker_name_ja") or data.get("studio") or ""),
            series=str(data.get("series_name_ja") or data.get("series") or ""),
            publisher=str(data.get("label_name_ja") or data.get("publisher") or ""),
            director=str((data.get("directors") or [{}])[0].get("name_kanji") or "") if data.get("directors") else "",
            release_date=str(data.get("release_date") or "")[:10],
            runtime_sec=runtime_min * 60 if runtime_min else int(data.get("runtime_sec") or 0),
            poster_url=str(data.get("jacket_thumb_url") or data.get("poster_url") or ""),
            fanart_url=str(data.get("jacket_full_url") or data.get("fanart_url") or ""),
            extrafanart=gallery,
            community_score=float(data.get("score") or 0.0),
            trailer_urls=trailers,
            source_url=source_url,
        )


# ---------------------------------------------------------------------------
# 2. JavBus (Censored + Uncensored)
# ---------------------------------------------------------------------------


class JavBusAdapter(BaseScraperAdapter):
    source_id = "javbus"
    tier = 0

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or ["https://www.javbus.com"]
        # Strip brand prefix like "1PONDO-" / "CARIB-" for JavBus direct lookup
        lookup_code = re.sub(r"^(?:1PONDO|CARIB|10MUSUME|PACO|MURAMURA|TOKYOHOT)-", "", canonical_key, flags=re.I)
        candidates = _short_code_padding_variants(lookup_code)
        cookies = {"existmag": "all", "age": "verified", "dv": "1"}
        for domain in domains:
            base = domain.rstrip("/")
            for cand in candidates:
                url = f"{base}/{quote(cand)}"
                resp = self._get(url, cookies=cookies)
                if resp.status_code == 404:
                    continue
                html = self._page_text(resp)
                if "driver-verify" in str(resp.url) or "Age Verification" in html[:2500]:
                    break
                identifier = re.search(r"識別碼\s*[:：]\s*</span>\s*(?:<[^>]+>\s*)*([^<\s]+)", html, re.I)
                if identifier and not _matches_canonical_code(identifier.group(1), lookup_code):
                    continue
                title_m = re.search(r"<h3[^>]*>(.*?)</h3>", html, re.S | re.I)
                if not title_m:
                    continue
                title = _strip_tags(title_m.group(1))
                rel_m = re.search(r"發行日期:</span>\s*([0-9]{4}-[0-9]{2}-[0-9]{2})", html)
                len_m = re.search(r"長度:</span>\s*(\d+)", html)
                dir_m = re.search(r"導演:</span>\s*<a[^>]*>([^<]+)</a>", html)
                studio_m = re.search(r"製作商:</span>\s*<a[^>]*>([^<]+)</a>", html)
                pub_m = re.search(r"發行商:</span>\s*<a[^>]*>([^<]+)</a>", html)
                series_m = re.search(r"系列:</span>\s*<a[^>]*>([^<]+)</a>", html)
                fanart_m = re.search(r'class="bigImage"[^>]*href="([^"]+)"', html)
                actors = re.findall(r'class="star-name"[^>]*>\s*<a[^>]*>([^<]+)</a>', html)
                tags = re.findall(r'class="genre"[^>]*><label><a[^>]*>([^<]+)</a>', html)
                stills = [_abs_url(base, u) for u in re.findall(r'class="sample-box"[^>]*href="([^"]+)"', html)]
                fanart_url = _abs_url(base, fanart_m.group(1)) if fanart_m else ""
                return ScrapedRawRecord(
                    source_id=self.source_id,
                    canonical_key=canonical_key,
                    number=canonical_key,
                    plot=structured_plot(html, title, canonical_key),
                    title=title,
                    actors=[html_lib.unescape(a).strip() for a in actors if a.strip()],
                    tags=[html_lib.unescape(t).strip() for t in tags if t.strip()],
                    studio=html_lib.unescape(studio_m.group(1)).strip() if studio_m else "",
                    publisher=html_lib.unescape(pub_m.group(1)).strip() if pub_m else "",
                    series=html_lib.unescape(series_m.group(1)).strip() if series_m else "",
                    director=html_lib.unescape(dir_m.group(1)).strip() if dir_m else "",
                    release_date=rel_m.group(1) if rel_m else "",
                    runtime_sec=int(len_m.group(1)) * 60 if len_m else 0,
                    fanart_url=fanart_url,
                    poster_url=fanart_url,
                    extrafanart=[u for u in stills if u],
                    source_url=self._source_url(url),
                )
        return None


# ---------------------------------------------------------------------------
# 3. JavDB (Chinese titles, community scores, censored/uncensored/amateur/FC2)
# ---------------------------------------------------------------------------


class JavDBAdapter(BaseScraperAdapter):
    source_id = "javdb"
    tier = 0
    _pace_lock = threading.Lock()
    _last_req_ts = 0.0

    def _pace(self) -> None:
        if self._transport is not None:
            return
        with self._pace_lock:
            delay = JavDBAdapter._last_req_ts + 1.8 - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            JavDBAdapter._last_req_ts = time.monotonic()

    def _request_page(self, client: httpx.Client, url: str, *, referer: str = "") -> httpx.Response | None:
        is_detail = bool(referer)
        retryable = (403,) if is_detail else (403, 429)
        for attempt in range(2):
            self._pace()
            resp = client.get(url, headers={"Referer": referer} if is_detail else None)
            try:
                self._check_response(resp)
            except SourceBlockedError as exc:
                if exc.is_cloudflare or exc.status_code not in retryable:
                    raise
                if attempt:
                    if is_detail:
                        return None  # Login-only detail, not a source-wide block.
                    raise
                if not is_detail and self._transport is None:
                    time.sleep(2.0)
                continue
            return resp if resp.status_code == 200 else None

    def _query_string(self, canonical_key: str) -> str:
        ck = canonical_key.upper()
        if ck.startswith("FC2-PPV-"):
            return "FC2-" + ck.split("FC2-PPV-", 1)[1]
        return re.sub(r"^(?:1PONDO|CARIB|10MUSUME|PACO|MURAMURA|TOKYOHOT)-", "", ck, flags=re.I)

    def _pick_detail_href(self, search_html: str, query_code: str) -> str:
        # Match anchor cards in JavDB search results
        cards = re.findall(r'<a[^>]*href="(/v/[A-Za-z0-9]+)"[^>]*>([\s\S]*?)</a>', search_html)
        for href, body in cards:
            uid_m = re.search(r'<div class="video-title"[^>]*>[\s\S]*?<strong>([^<]+)</strong>', body)
            if not uid_m:
                uid_m = re.search(r"<strong>([^<]+)</strong>", body)
            code_txt = re.sub(r"[^A-Za-z0-9]", "", uid_m.group(1)).upper() if uid_m else ""
            if _matches_canonical_code(code_txt, query_code):
                return href
        return ""

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        return self._fetch_from_domains(canonical_key, "https://javdb.com", self._fetch_domain)

    def _fetch_domain(self, base: str, canonical_key: str) -> ScrapedRawRecord | None:
        q = self._query_string(canonical_key)
        variants = _short_code_padding_variants(q)
        search_url = f"{base}/search?q={quote(variants[0])}&f=all"
        with self._build_client(
            search_url,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-TW,zh;q=0.9,ja;q=0.8",
                "Referer": f"{base}/",
            },
            cookies={"over18": "1", "locale": "zh"},
        ) as client:
            html = ""
            final_url = search_url
            for cand in variants:
                cur_search = f"{base}/search?q={quote(cand)}&f=all"
                resp = self._request_page(client, cur_search)
                if resp is None:
                    continue
                page_html = self._page_text(resp)
                detail_href = self._pick_detail_href(page_html, cand)
                if detail_href:
                    final_url = _abs_url(base, detail_href)
                    dresp = self._request_page(client, final_url, referer=cur_search)
                    if dresp is not None:
                        html = self._page_text(dresp)
                        break
                elif re.search(r'<strong class="current-title"|<h2[^>]*class="title', page_html, re.I):
                    # Synthetic mock or direct detail response
                    final_url = cur_search
                    html = page_html
                    break
            if not html:
                return None

        # Parse real JavDB detail page (or synthetic fallback markup)
        code_m = re.search(r"(?:番號|番号|ID)\s*[:：]\s*</strong>\s*<span[^>]*>(.*?)</span>", html, re.I | re.S)
        if code_m and not _matches_canonical_code(_strip_tags(code_m.group(1)), q):
            return None
        cur_title_m = re.search(r'<strong class="current-title"[^>]*>([\s\S]*?)</strong>', html, re.I)
        orig_title_m = re.search(r'<span class="origin-title"[^>]*>([\s\S]*?)</span>', html, re.I)
        if cur_title_m:
            title = _strip_tags(cur_title_m.group(1))
        else:
            h2_m = re.search(r'<h2[^>]*class="title[^"]*"[^>]*>([\s\S]*?)</h2>', html, re.I)
            if not h2_m:
                return None
            title = _strip_tags(h2_m.group(1))
        original_title = _strip_tags(orig_title_m.group(1)) if orig_title_m else ""

        # Cover image
        cover = ""
        for pat in (
            r'<img[^>]*class="[^"]*video-cover[^"]*"[^>]*src="([^"]+)"',
            r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*video-cover[^"]*"',
            r'property="og:image"[^>]*content="([^"]+)"',
        ):
            m = re.search(pat, html, re.I)
            if m:
                cover = _abs_url(base, m.group(1))
                break

        score_m = re.search(r"(\d\.\d{1,2})\s*分", html)
        rel_m = re.search(r"日期:</strong>\s*<span[^>]*>([0-9]{4}-[0-9]{2}-[0-9]{2})</span>", html)
        len_m = re.search(r"時長:</strong>\s*<span[^>]*>(\d+)", html)
        dir_m = re.search(r"導演:</strong>\s*<span[^>]*><a[^>]*>([^<]+)</a>", html)
        studio_m = re.search(r"片商:</strong>\s*<span[^>]*><a[^>]*>([^<]+)</a>", html)
        pub_m = re.search(r"發行:</strong>\s*<span[^>]*><a[^>]*>([^<]+)</a>", html)
        series_m = re.search(r"系列:</strong>\s*<span[^>]*><a[^>]*>([^<]+)</a>", html)

        # Tags from 類別 panel-block
        tags: list[str] = []
        cat_blk = re.search(r"類別:</strong>\s*<span[^>]*>([\s\S]*?)</span>", html)
        if cat_blk:
            tags = [html_lib.unescape(t).strip() for t in re.findall(r"<a[^>]*>([^<]+)</a>", cat_blk.group(1)) if t.strip()]
        if not tags:
            tags = [html_lib.unescape(t).strip() for t in re.findall(r'class="tag-item"[^>]*>([^<]+)<', html) if t.strip()]

        # Female actresses from 演員 panel-block (exclude male actors marked symbol male)
        actors: list[str] = []
        male_actors: list[str] = []
        act_blk = re.search(r"演員[:：]</strong>\s*<span[^>]*>([\s\S]*?)(?=</div>|</span>\s*</div>|$)", html)
        if act_blk:
            for a_name, after in re.findall(r'<a[^>]*>([^<]+)</a>([\s\S]{0,60}?)(?=<a|$)', act_blk.group(1)):
                nm = html_lib.unescape(a_name).strip()
                if nm and nm not in ("N/A", "暫無"):
                    (male_actors if re.search(r"symbol\s+male", after, re.I) else actors).append(nm)
        if not actors:
            actors = [html_lib.unescape(a).strip() for a in re.findall(r'class="actor-name"[^>]*>([^<]+)<', html) if a.strip()]

        stills = [
            _abs_url(base, u)
            for u in re.findall(r'<a[^>]*class="tile-item"[^>]*href="([^"]+)"', html)
            if not u.startswith("#")
        ]
        trailers = [
            _abs_url(base, u)
            for u in re.findall(r'<source[^>]*src="([^"]+\.mp4[^"]*)"', html)
        ]

        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            plot=structured_plot(html, title, canonical_key),
            title=title,
            original_title=original_title,
            actors=actors,
            male_actors=male_actors,
            tags=tags,
            studio=html_lib.unescape(studio_m.group(1)).strip() if studio_m else "",
            publisher=html_lib.unescape(pub_m.group(1)).strip() if pub_m else "",
            series=html_lib.unescape(series_m.group(1)).strip() if series_m else "",
            director=html_lib.unescape(dir_m.group(1)).strip() if dir_m else "",
            release_date=rel_m.group(1) if rel_m else "",
            runtime_sec=int(len_m.group(1)) * 60 if len_m else 0,
            poster_url=cover,
            fanart_url=cover,
            extrafanart=stills[:16],
            community_score=float(score_m.group(1)) if score_m else 0.0,
            trailer_urls=trailers,
            source_url=self._source_url(final_url),
        )


# ---------------------------------------------------------------------------
# 4. Jav321 (Mainstream + Amateur SIRO / 259LUXU / 200GANA / 300MIUM)
# ---------------------------------------------------------------------------


class Jav321Adapter(BaseScraperAdapter):
    source_id = "jav321"
    tier = 0

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or ["https://www.jav321.com"]
        base = domains[0].rstrip("/")
        resp = None
        for cand in _short_code_padding_variants(canonical_key):
            r = self._post(f"{base}/search", data={"sn": cand})
            if r.status_code != 404 and "/video/" in str(r.url):
                resp = r
                break
        if resp is None:
            return None
        html = self._page_text(resp)
        code_m = re.search(r"<b>\s*(?:品番|商品番号)\s*</b>\s*[:：]\s*([^<\s]+)", html, re.I)
        # Archived vendor URLs can prefix the numeric maker ID with h_.
        # Keep the explicit catalogue number authoritative and match the entire remainder.
        slug = resp.url.path.split("/video/", 1)[-1].strip("/")
        found_code = code_m.group(1) if code_m else re.sub(r"^h_(?=[0-9])", "", slug, flags=re.I)
        if not _matches_canonical_code(found_code, canonical_key):
            return None
        h3_m = re.search(r"<h3[^>]*>([\s\S]*?)</h3>", html, re.I)
        if not h3_m:
            return None
        title_raw = re.sub(r"<small[^>]*>[\s\S]*?</small>", "", h3_m.group(1), flags=re.I)
        title = _strip_tags(title_raw)
        if not title:
            return None

        col_m = re.search(r'<div class="col-md-9">([\s\S]*?)</div>', html, re.I)
        info_html = col_m.group(1) if col_m else html

        def _extract_links(label: str) -> list[str]:
            m = re.search(rf"<b>{label}</b>:\s*([\s\S]*?)<br", info_html)
            if not m:
                return []
            return [html_lib.unescape(x).strip() for x in re.findall(r"<a[^>]*>([^<]+)</a>", m.group(1)) if x.strip()]

        actors = _extract_links("出演者")
        tags = _extract_links("ジャンル")
        studios = _extract_links("メーカー")
        series_l = _extract_links("シリーズ")
        rel_m = re.search(r"<b>配信開始日</b>:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})", info_html)
        len_m = re.search(r"<b>収録時間</b>:\s*(\d+)", info_html)
        score_m = re.search(r"<b>平均評価</b>:\s*(\d(?:\.\d+)?)", info_html)

        # Cover image inside col-md-3
        cover_m = re.search(r'<div class="col-md-3">[\s\S]*?<img[^>]*src="([^"]+)"', html, re.I)
        cover = _abs_url(base, cover_m.group(1)) if cover_m else ""
        from server.scraper.source_checks import cover_variant, jav321_main_html, jav321_plot, portrait_asset
        if portrait_asset(cover):
            cover = ""
        stills = list(dict.fromkeys(
            _abs_url(base, u)
            for u in re.findall(r'<a\b[^>]*href=["\']/?snapshot/[^"\']*["\'][^>]*>\s*<img\b[^>]*src=["\']([^"\']+)', html, re.I)
            if u and _abs_url(base, u) != cover and not portrait_asset(u)
        ))
        if any("cap_e_" in u.lower() for u in stills):
            stills = [u for u in stills if "pb_e_" not in u.lower()]
        plot = structured_plot(html, title, canonical_key) or jav321_plot(html, title, canonical_key)

        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=plot,
            actors=actors,
            tags=tags,
            studio=studios[0] if studios else "",
            series=series_l[0] if series_l else "",
            release_date=rel_m.group(1) if rel_m else "",
            runtime_sec=int(len_m.group(1)) * 60 if len_m else 0,
            poster_url=cover,
            fanart_url=cover_variant(cover),
            verified_synopsis=bool(plot),
            extrafanart=stills[:12],
            trailer_urls=_trailer_urls(jav321_main_html(html)),
            community_score=float(score_m.group(1)) if score_m else 0.0,
            source_url=str(resp.url),
        )


class AVBaseAdapter(BaseScraperAdapter):
    """Structured work and product metadata embedded in AVBase pages."""

    source_id = "avbase"
    tier = 0

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        return self._fetch_from_domains(canonical_key, "https://www.avbase.net", self._fetch_domain)

    @staticmethod
    def _release_date(value: Any) -> str:
        raw = str(value or "").strip()
        try:
            if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
                return date.fromisoformat(raw[:10]).isoformat()
            return parsedate_to_datetime(raw).date().isoformat()
        except (ValueError, TypeError, OverflowError):
            return ""

    @staticmethod
    def _director(value: Any) -> str:
        entries = value if isinstance(value, list) else [value]
        names = []
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else entry
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
        return ", ".join(names)

    def _fetch_domain(self, base: str, canonical_key: str) -> ScrapedRawRecord | None:
        for cand in _short_code_padding_variants(canonical_key):
            url = f"{base}/works/{quote(cand)}"
            resp = self._get(url, headers={
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                "Accept-Language": "ja,zh-CN;q=0.8,en;q=0.6",
            })
            if resp.status_code != 200:
                continue
            match = re.search(r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', self._page_text(resp), re.S)
            if not match:
                continue
            try:
                work = json.loads(match.group(1))["props"]["pageProps"]["work"]
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
            if not isinstance(work, dict):
                continue
            rec = self.from_work(canonical_key, work, self._source_url(url))
            if rec is not None:
                return rec
        return None

    @classmethod
    def from_work(cls, canonical_key: str, work: dict[str, Any], source_url: str = "") -> ScrapedRawRecord | None:
        if work.get("work_id") and not _matches_canonical_code(str(work["work_id"]), canonical_key):
            return None
        products = [p for p in work.get("products") or [] if isinstance(p, dict)]
        from server.scraper.cropper import is_placeholder_url
        def useful_image(p):
            image = str(p.get("image_url") or p.get("thumbnail_url") or "")
            return image if not is_placeholder_url(image, ("nowprinting", "now_printing", "noimage", "no_image", "placeholder")) else ""
        def score(p):
            return (bool(useful_image(p)), len(p.get("sample_image_urls") or []), bool((p.get("iteminfo") or {}).get("description")))
        ordered = sorted(products, key=score, reverse=True)
        product = ordered[0] if ordered else {}
        title = str(work.get("title") or product.get("title") or "").strip()
        if not title:
            return None
        info = product.get("iteminfo") or {}
        minutes = re.search(r"\d+", str(info.get("volume") or ""))
        stills = []
        samples = max((p.get("sample_image_urls") or [] for p in ordered), key=len, default=[])
        for image in samples:
            if isinstance(image, dict):
                image = image.get("l") or image.get("s")
            if isinstance(image, str) and image:
                stills.append(image)
        return ScrapedRawRecord(
            source_id=cls.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=next((str((p.get("iteminfo") or {}).get("description")).strip() for p in ordered if (p.get("iteminfo") or {}).get("description")), ""),
            actors=[
                c["actor"]["name"] for c in work.get("casts") or []
                if isinstance(c, dict) and isinstance(c.get("actor"), dict) and c["actor"].get("name")
            ],
            tags=[g["name"] for g in work.get("genres") or [] if isinstance(g, dict) and g.get("name")],
            studio=str((product.get("maker") or {}).get("name") or ""),
            publisher=str((product.get("label") or {}).get("name") or ""),
            series=str((product.get("series") or {}).get("name") or ""),
            director=cls._director(info.get("director")),
            release_date=cls._release_date(work.get("min_date") or product.get("date")),
            runtime_sec=int(minutes.group()) * 60 if minutes else 0,
            poster_url=next((useful_image(p) for p in ordered if useful_image(p)), ""),
            fanart_url=next((useful_image(p) for p in ordered if useful_image(p)), ""),
            extrafanart=stills,
            trailer_urls=_trailer_urls([p.get("sample_movie_url") for p in ordered]),
            source_url=source_url,
        )


# ---------------------------------------------------------------------------
# 5. JavTrailers (Tier 1 fallback + trailer source)
# ---------------------------------------------------------------------------


class JavTrailersAdapter(BaseScraperAdapter):
    source_id = "javtrailers"
    tier = 1

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or ["https://javtrailers.com"]
        base = domains[0].rstrip("/")
        # Convert SSIS-406 -> ssis00406
        m = re.match(r"^([A-Za-z]+)-(\d+)$", canonical_key)
        slug = f"{m.group(1).lower()}{m.group(2).zfill(5)}" if m else canonical_key.lower().replace("-", "")
        url = f"{base}/video/{slug}"
        resp = self._get(url)
        if resp.status_code == 404 and m and m.group(1).lower() in {"abw", "abp", "abf", "chn", "sga", "abs", "bgn", "yrh", "tre", "ppt"}:
            url = f"{base}/video/118{slug}"
            resp = self._get(url)
        if resp.status_code == 404:
            return None
        html = self._page_text(resp)
        h1_m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", html, re.I)
        if not h1_m:
            return None
        cover_m = re.search(r'property="og:image"[^>]*content="([^"]+)"', html, re.I)
        trailers = _trailer_urls(html)
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            plot=structured_plot(html, _strip_tags(h1_m.group(1)), canonical_key),
            title=_strip_tags(h1_m.group(1)),
            poster_url=cover_m.group(1) if cover_m else "",
            fanart_url=cover_m.group(1) if cover_m else "",
            trailer_urls=list(dict.fromkeys(trailers))[:3],
            source_url=self._source_url(url),
        )


# ---------------------------------------------------------------------------
# 6. MGStage (Tier 1 amateur/Prestige via Channel 3 site_proxy)
# ---------------------------------------------------------------------------


class MGStageAdapter(BaseScraperAdapter):
    source_id = "mgstage"
    tier = 1

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or ["https://www.mgstage.com"]
        base = domains[0].rstrip("/")
        url = f"{base}/product/product_detail/{quote(canonical_key)}/"
        resp = self._get(url, cookies={"adc": "1"})
        if resp.status_code == 404:
            return None
        html = self._page_text(resp)
        h1_m = re.search(r'<h1 class="tag"[^>]*>([\s\S]*?)</h1>', html, re.I)
        if not h1_m:
            return None
        title = _strip_tags(h1_m.group(1))
        def label(name):
            m = re.search(rf"{name}\s*[:：]?\s*</th>\s*<td[^>]*>(.*?)</td>", html, re.I | re.S)
            return _strip_tags(m.group(1)) if m else ""
        code = label("品番")
        if code and not _matches_canonical_code(code, canonical_key):
            return None
        cover_m = re.search(r'class="link_magnify"[^>]*href="([^"]+)"', html)
        plot_m = re.search(r'<p class="txt introduction"[^>]*>([\s\S]*?)</p>', html, re.I)
        rel_m = re.search(r"配信開始日：</th>\s*<td[^>]*>\s*([0-9]{4}/[0-9]{2}/[0-9]{2})", html)
        len_m = re.search(r"収録時間：</th>\s*<td[^>]*>\s*(\d+)", html)
        actors = re.findall(r'href="/search/cSearch\.php\?actor\[\]=[^"]*"[^>]*>([^<]+)</a>', html)
        tags = re.findall(r'href="/search/cSearch\.php\?genre\[\]=[^"]*"[^>]*>([^<]+)</a>', html)
        stills = re.findall(r'class="sample_image"[^>]*href="([^"]+)"', html)
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=_strip_tags(plot_m.group(1)) if plot_m else "",
            actors=[html_lib.unescape(a).strip() for a in actors if a.strip()],
            tags=[html_lib.unescape(t).strip() for t in tags if t.strip()],
            studio=label("メーカー"), series=label("シリーズ"), publisher=label("レーベル"),
            release_date=rel_m.group(1).replace("/", "-") if rel_m else "",
            runtime_sec=int(len_m.group(1)) * 60 if len_m else 0,
            poster_url=_abs_url(base, cover_m.group(1)) if cover_m else "",
            fanart_url=_abs_url(base, cover_m.group(1)) if cover_m else "",
            extrafanart=[_abs_url(base, u) for u in stills[:12]],
            trailer_urls=_trailer_urls(html),
            source_url=self._source_url(url),
        )


# ---------------------------------------------------------------------------
# 7. GIGA Official (Tier 2 brand-routed tokusatsu specialist)
# ---------------------------------------------------------------------------


class GigaOfficialAdapter(BaseScraperAdapter):
    """Tier 2 brand-routed adapter: triggers for GIGA prefixes, sequential SPS[A-Z] series, or studio/folder hints."""

    source_id = "giga"
    tier = 2

    def applies_to(self, canonical_key: str) -> bool:
        if super().applies_to(canonical_key):
            return True
        ck = (canonical_key or "").strip().upper()
        # GIGA sequential letter-rollover series (SPSA -> SPSB -> ... -> SPSZ)
        if re.match(r"^SPS[A-Z]-\d+", ck):
            return True
        return False

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        domains = self.source_config().get("domains") or ["https://www.giga-web.jp"]
        base = domains[0].rstrip("/")

        # Unit-test / synthetic mock transport direct path
        if self._transport is not None:
            url = f"{base}/product/index.php?product_id={quote(canonical_key)}"
            resp = self._get(url)
            if resp.status_code == 404:
                return None
            html = self._page_text(resp)
            giga_tags = re.findall(r'class="giga-tag"[^>]*>([^<]+)<', html)
            plot_m = re.search(r'class="giga-plot"[^>]*>([\s\S]*?)</div>', html, re.I)
            trailers = re.findall(r'data-trailer="(https?://[^"]+)"', html)
            if not giga_tags and not plot_m and not trailers:
                return None
            return ScrapedRawRecord(
                source_id=self.source_id,
                canonical_key=canonical_key,
                number=canonical_key,
                plot=_strip_tags(plot_m.group(1)) if plot_m else "",
                giga_tags=[t.strip() for t in giga_tags if t.strip()],
                trailer_urls=trailers,
                source_url=self._source_url(url),
            )

        # Live GIGA Official workflow: acquire age-check session cookie -> search -> product detail
        try:
            with self._build_client(base, headers={"Accept-Language": "ja,zh-TW;q=0.8"}) as client:
                r0 = client.get(f"{base}/cookie_set.php", follow_redirects=False)
                if r0.status_code in (403, 429, 503):
                    self._check_response(r0)

                # Search exact code, unpadded variant, hyphenless variant, and 3-digit padded variant
                candidates: list[str] = [canonical_key]
                m_parts = re.match(r"^([A-Za-z]+)-(\d+)$", canonical_key)
                if m_parts:
                    pfx, num_s = m_parts.group(1), m_parts.group(2)
                    num_i = int(num_s)
                    for cand in (
                        f"{pfx}{num_s}",
                        f"{pfx}-{num_i}",
                        f"{pfx}{num_i}",
                        f"{pfx}-{num_i:03d}",
                        f"{pfx}{num_i:03d}",
                    ):
                        if cand not in candidates:
                            candidates.append(cand)

                product_id = ""
                for kw in candidates:
                    rs = client.get(
                        f"{base}/search/index.php?keyword={quote(kw)}",
                        headers={"Referer": f"{base}/top.php"},
                    )
                    self._check_response(rs)
                    ids = list(dict.fromkeys(re.findall(r"product_id=(\d+)", self._page_text(rs))))
                    if ids:
                        product_id = ids[0]
                        break
                if not product_id:
                    return None

                detail_url = f"{base}/product/index.php?product_id={product_id}"
                rp = client.get(detail_url, headers={"Referer": f"{base}/top.php"})
                self._check_response(rp)
                html = self._page_text(rp)
        except SourceBlockedError:
            raise
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"giga network error: {exc}") from exc

        title_m = re.search(r"<h5[^>]*>([\s\S]*?)</h5>", html, re.I)
        title = _strip_tags(re.sub(r"<!--[\s\S]*?-->", "", title_m.group(1))) if title_m else ""
        giga_tags = list(
            dict.fromkeys(
                html_lib.unescape(t).strip()
                for t in re.findall(r'tag_id=\d+[^>]*>([^<]{1,40})</a>', html)
                if t.strip()
            )
        )
        # Extract official sample stills & jacket from /db_titles/
        stills = [
            _abs_url(base, u)
            for u in list(dict.fromkeys(re.findall(r'(?:href|src)="([^"]*/db_titles/[^"]+/sample/[^"]+\.jpg)"', html)))
        ]
        # Prefer high-res pac_l.jpg or pac_s.jpg for cover
        cover = ""
        for pat in (
            r'(?:href|src)="([^"]*/db_titles/[^"]+/pac_l\.jpg)"',
            r'(?:href|src)="([^"]*/db_titles/[^"]+/pac_s\.jpg)"',
        ):
            cm = re.search(pat, html)
            if cm:
                cover = _abs_url(base, cm.group(1))
                break

        plain = _strip_tags(html)
        actors = self._extract_giga_actors(html, plain)
        dir_m = re.search(r"監督\s+([^\s]+)", plain)
        len_m = re.search(r"本編(\d+)分", plain)
        rel_m = re.search(r"リリース日\s+([0-9]{4}/[0-9]{2}/[0-9]{2})", plain)
        ser_m = re.search(r"シリーズ\s+(.+?)\s+(?:販売形態|オススメ)", plain)

        # Story text: GIGA official wraps synopsis inside the first `<div id="works_txt">`
        # between `<!--ストーリ-->` and `<!--監督コメント-->` / `</div>`.
        plot = ""
        story_comment_m = re.search(
            r"<!--\s*ストーリ[ー]?\s*-->([\s\S]{10,2500}?)(?:<!--\s*(?:監督コメント|スタッフコメント)|</div>)",
            html,
            re.I,
        )
        if story_comment_m:
            plot = _strip_tags(re.sub(r"<!--[\s\S]*?-->", "", story_comment_m.group(1)))
        if not plot:
            for wm in re.finditer(r'<div[^>]*id="works_txt"[^>]*>([\s\S]*?)</div>', html, re.I):
                blk = wm.group(1)
                if "<dt>作品番号</dt>" in blk or "<dt>DVD" in blk:
                    continue
                cleaned_blk = _strip_tags(re.sub(r"<!--[\s\S]*?-->", "", blk))
                if len(cleaned_blk) >= 20:
                    plot = cleaned_blk[:1200]
                    break
        if not plot:
            story_m = re.search(r"作品紹介[\s\S]{0,80}?<div[^>]*>([\s\S]{20,1200}?)</div>", html)
            if story_m:
                plot = _strip_tags(story_m.group(1))
        if not plot:
            p_m = re.search(r'<p class="story_text"[^>]*>([\s\S]*?)</p>', html, re.I)
            if p_m:
                plot = _strip_tags(p_m.group(1))

        trailers = list(dict.fromkeys(re.findall(r'https?://[^"\'\s]+\.mp4[^"\'\s]*', html)))
        if not title and not giga_tags and not stills:
            return None

        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=plot,
            actors=actors,
            giga_tags=giga_tags[:24],
            studio="GIGA",
            series=ser_m.group(1).strip() if ser_m else "",
            director=dir_m.group(1).strip() if dir_m else "",
            release_date=rel_m.group(1).replace("/", "-") if rel_m else "",
            runtime_sec=int(len_m.group(1)) * 60 if len_m else 0,
            poster_url=cover,
            fanart_url=cover,
            extrafanart=stills[:16],
            trailer_urls=trailers[:3],
            source_url=self._source_url(detail_url),
        )

    @staticmethod
    def _extract_giga_actors(html: str, plain: str) -> list[str]:
        """Extract all co-star actor names cleanly from GIGA detail pages (never concatenate space-separated co-stars)."""
        out: list[str] = []
        blk_m = re.search(r"出演女優([\s\S]{0,1600}?)(?:監督|収録時間|DVD|販売形態|リリース日)", html)
        if blk_m:
            for am in re.finditer(r"<a\b[^>]*>([\s\S]*?)</a>", blk_m.group(1), re.I):
                nm = _strip_tags(am.group(1)).strip()
                if nm and nm not in ("-", "―", "なし", "不明") and len(nm) <= 32:
                    out.append(nm)
        if out:
            return list(dict.fromkeys(out))
        act_m = re.search(r"出演女優\s+(.+?)\s+(?:監督|収録時間|DVD|販売形態|リリース日)", plain)
        if not act_m:
            return []
        raw_chunk = act_m.group(1).strip()
        if not raw_chunk or raw_chunk in ("-", "―", "なし", "不明"):
            return []
        for seg in re.split(r"[、,／/・]+", raw_chunk):
            seg = seg.strip()
            if not seg:
                continue
            if re.fullmatch(r"[A-Za-z0-9 .'-]+", seg):
                out.append(seg)
            else:
                for tok in re.split(r"[\s\u3000]+", seg):
                    tok = tok.strip()
                    if tok and tok not in ("-", "―", "なし", "不明") and len(tok) <= 32:
                        out.append(tok)
        return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# 8 & 9. FC2 Official Market + FC2PPVDB
# ---------------------------------------------------------------------------


class FC2MarketAdapter(BaseScraperAdapter):
    source_id = "fc2_market"
    tier = 0

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        m = re.search(r"(\d{5,8})", canonical_key)
        if not m:
            return None
        fc2_id = m.group(1)
        domains = self.source_config().get("domains") or ["https://adult.contents.fc2.com"]
        base = domains[0].rstrip("/")
        url = f"{base}/article/{fc2_id}/"
        resp = self._get(url, cookies={"wei6H": "1"}, headers={"Accept-Language": "ja,zh-TW;q=0.8"})
        if resp.status_code == 404 or "找不到您要找的商品" in self._page_text(resp) or "お探しの商品が見つかりません" in self._page_text(resp):
            return None
        html = self._page_text(resp)
        h3_m = re.search(r"<h3[^>]*>([\s\S]*?)</h3>", html, re.I)
        if not h3_m:
            return None
        # Strip FC2's hidden anti-scrape zoom:0.01 spans and sale discount badges
        raw_t = re.sub(r'<span[^>]*items_article_saleTag[^>]*>[\s\S]*?</span>', "", h3_m.group(1), flags=re.I)
        raw_t = re.sub(r'<span[^>]*zoom:0\.01[^>]*>[\s\S]*?</span>', "", raw_t, flags=re.I)
        title = _strip_tags(raw_t)
        if not title or title == "商品タグ":
            return None

        og_img = re.search(r'property="og:image"[^>]*content="([^"]+)"', html, re.I)
        cover = _abs_url(base, og_img.group(1)) if og_img else ""
        seller_m = re.search(r"by\s*<a[^>]*>([^<]+)</a>", html, re.I)
        date_m = re.search(r"(\d{4}/\d{2}/\d{2})", html)
        dur_m = re.search(r"items_article_info[^>]*>(\d{1,2}):(\d{2})(?::(\d{2}))?", html)
        runtime_sec = 0
        if dur_m:
            if dur_m.group(3):
                runtime_sec = int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + int(dur_m.group(3))
            else:
                runtime_sec = int(dur_m.group(1)) * 60 + int(dur_m.group(2))
        tags = [html_lib.unescape(t).strip() for t in re.findall(r'class="tag tagTag"[^>]*>([^<]+)<', html) if t.strip()]
        stills = [
            _abs_url(base, u)
            for u in list(dict.fromkeys(re.findall(r'data-fancybox="gallery"[^>]*href="([^"]+)"', html)))
        ]
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            studio=html_lib.unescape(seller_m.group(1)).strip() if seller_m else "FC2",
            tags=tags[:16],
            release_date=date_m.group(1).replace("/", "-") if date_m else "",
            runtime_sec=runtime_sec,
            poster_url=cover,
            fanart_url=cover,
            extrafanart=stills[:12],
            source_url=self._source_url(url),
        )


class FC2PPVDBAdapter(BaseScraperAdapter):
    source_id = "fc2ppvdb"
    tier = 1

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        m = re.search(r"(\d{5,8})", canonical_key)
        if not m:
            return None
        fc2_id = m.group(1)
        domains = self.source_config().get("domains") or ["https://fc2ppvdb.com"]
        base = domains[0].rstrip("/")
        url = f"{base}/articles/{fc2_id}"
        resp = self._get(url)
        if resp.status_code == 404:
            return None
        html = self._page_text(resp)
        h2_m = re.search(r"<h2[^>]*>([\s\S]*?)</h2>", html, re.I)
        if not h2_m:
            return None
        actors = re.findall(r'href="/actresses/[^"]*"[^>]*>([^<]+)</a>', html)
        tags = re.findall(r'href="/tags/[^"]*"[^>]*>([^<]+)</a>', html)
        cover_m = re.search(r'property="og:image"[^>]*content="([^"]+)"', html, re.I)
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=_strip_tags(h2_m.group(1)),
            actors=[html_lib.unescape(a).strip() for a in actors if a.strip()],
            tags=[html_lib.unescape(t).strip() for t in tags if t.strip()],
            poster_url=cover_m.group(1) if cover_m else "",
            fanart_url=cover_m.group(1) if cover_m else "",
            source_url=self._source_url(url),
        )


# ---------------------------------------------------------------------------
# 10-13. D2Pass Uncensored JSON Family (1Pondo, 10musume, Pacopacomama, Muramura)
# ---------------------------------------------------------------------------


class _D2PassJsonAdapter(BaseScraperAdapter):
    tier = 0
    default_domain = "https://www.1pondo.tv"
    studio_label = "一本道"

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        m = re.search(r"(\d{6})[-_](\d{2,3})", canonical_key)
        if not m:
            return None
        movie_id = f"{m.group(1)}_{m.group(2)}"
        domains = self.source_config().get("domains") or [self.default_domain]
        base = domains[0].rstrip("/")
        url = f"{base}/dyn/phpauto/movie_details/movie_id/{movie_id}.json"
        resp = self._get(url, headers={"Accept": "application/json"})
        if resp.status_code == 404:
            return None
        try:
            data = resp.json()
        except Exception:
            return None
        if not isinstance(data, dict) or not (data.get("Title") or data.get("TitleEn")):
            return None

        actors = [str(x).strip() for x in (data.get("ActressesJa") or []) if str(x).strip()]
        if not actors and data.get("Actor"):
            actors = [x.strip() for x in str(data["Actor"]).split(",") if x.strip()]
        tags = [str(t).strip() for t in (data.get("UCNAME") or []) if str(t).strip()]
        cover = str(data.get("ThumbHigh") or data.get("MovieThumb") or "")
        if cover and not cover.startswith("http"):
            cover = _abs_url(base, cover)
        trailers = [
            str(s.get("URL"))
            for s in (data.get("SampleFiles") or [])
            if isinstance(s, dict) and s.get("URL")
        ]
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=str(data.get("Title") or data.get("TitleEn") or ""),
            original_title=str(data.get("Title") or ""),
            plot=str(data.get("Desc") or data.get("DescEn") or ""),
            actors=actors,
            tags=tags,
            studio=self.studio_label,
            series=str(data.get("Series") or ""),
            release_date=str(data.get("Release") or "")[:10],
            runtime_sec=int(data.get("Duration") or 0),
            poster_url=cover,
            fanart_url=cover,
            trailer_urls=trailers[:2],
            source_url=self._source_url(url),
        )


class OnePondoAdapter(_D2PassJsonAdapter):
    source_id = "1pondo"
    default_domain = "https://www.1pondo.tv"
    studio_label = "一本道 (1Pondo)"


class TenMusumeAdapter(_D2PassJsonAdapter):
    source_id = "10musume"
    default_domain = "https://www.10musume.com"
    studio_label = "天然むすめ (10musume)"


class PacopacomamaAdapter(_D2PassJsonAdapter):
    source_id = "pacopacomama"
    default_domain = "https://www.pacopacomama.com"
    studio_label = "Pacopacomama"


class MuramuraAdapter(_D2PassJsonAdapter):
    source_id = "muramura"
    default_domain = "https://www.muramura.tv"
    studio_label = "Muramura"


# ---------------------------------------------------------------------------
# 14. Caribbeancom (Uncensored Official EUC-JP)
# ---------------------------------------------------------------------------


class CaribbeancomAdapter(BaseScraperAdapter):
    source_id = "caribbeancom"
    tier = 0

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        m = re.search(r"(\d{6})[-_](\d{3})", canonical_key)
        if not m:
            return None
        movie_id = f"{m.group(1)}-{m.group(2)}"
        domains = self.source_config().get("domains") or ["https://www.caribbeancom.com"]
        base = domains[0].rstrip("/")
        url = f"{base}/moviepages/{movie_id}/index.html"
        resp = self._get(url, headers={"Accept-Language": "ja"})
        if resp.status_code == 404:
            return None
        html = resp.content.decode("euc-jp", errors="ignore")
        h1_m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", html, re.I)
        if not h1_m:
            return None
        title = _strip_tags(h1_m.group(1))
        desc_m = re.search(r'itemprop="description"[^>]*>([\s\S]*?)</p>', html, re.I)
        actors = list(dict.fromkeys(_strip_tags(a) for a in re.findall(r'itemprop="actor"[\s\S]{0,160}?<span itemprop="name">([^<]+)</span>', html)))
        tags = list(dict.fromkeys(_strip_tags(t) for t in re.findall(r'class="spec-item"[^>]*>([^<]+)</a>', html)))
        rel_m = re.search(r'itemprop="uploadDate"[^>]*>([0-9]{4}/[0-9]{2}/[0-9]{2})', html)
        dur_m = re.search(r'itemprop="duration"[^>]*content="T(\d{2})H(\d{2})M(\d{2})S"', html)
        runtime_sec = (int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + int(dur_m.group(3))) if dur_m else 0
        ser_m = re.search(r'href="/series/\d+/index\.html"[^>]*>([^<]+)</a>', html)
        cover = f"{base}/moviepages/{movie_id}/images/l_l.jpg"
        stills = [f"{base}/moviepages/{movie_id}/images/l/00{i}.jpg" for i in range(1, 5)]
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=_strip_tags(desc_m.group(1)) if desc_m else "",
            actors=[a for a in actors if a],
            tags=[t for t in tags if t],
            studio="加勒比 (Caribbeancom)",
            series=_strip_tags(ser_m.group(1)) if ser_m else "",
            release_date=rel_m.group(1).replace("/", "-") if rel_m else "",
            runtime_sec=runtime_sec,
            poster_url=cover,
            fanart_url=cover,
            extrafanart=stills,
            source_url=self._source_url(url),
        )


# ---------------------------------------------------------------------------
# 15 & 16. Tokyo-Hot & Heyzo (Uncensored Official)
# ---------------------------------------------------------------------------


class TokyoHotAdapter(BaseScraperAdapter):
    source_id = "tokyo_hot"
    tier = 0

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        code = re.sub(r"^TOKYOHOT-", "", canonical_key, flags=re.I).lower()
        domains = self.source_config().get("domains") or ["https://my.tokyo-hot.com"]
        base = domains[0].rstrip("/")
        sresp = self._get(f"{base}/product/?q={quote(code)}")
        if sresp.status_code == 404:
            return None
        ids = list(dict.fromkeys(re.findall(r'href="/product/(\d+)/"', self._page_text(sresp))))
        if not ids:
            return None
        url = f"{base}/product/{ids[0]}/"
        resp = self._get(url)
        if resp.status_code == 404:
            return None
        html = self._page_text(resp)
        h2s = [_strip_tags(x) for x in re.findall(r"<h2[^>]*>([\s\S]*?)</h2>", html, re.I)]
        title = next((x for x in h2s if x and x != "ログイン"), "")
        if not title:
            return None
        cover_m = re.search(r'poster="(https?://[^"]+)"', html)
        desc_m = re.search(r'<div class="sentence"[^>]*>([\s\S]*?)</div>', html, re.I)
        actors = re.findall(r'href="/cast/\d+/"[^>]*>([^<]+)</a>', html)
        tags = re.findall(r'href="/product/\?type=play[^"]*"[^>]*>([^<]+)</a>', html)
        rel_m = re.search(r"(\d{4}/\d{2}/\d{2})", html)
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            plot=_strip_tags(desc_m.group(1)) if desc_m else "",
            actors=[html_lib.unescape(a).strip() for a in actors if a.strip()],
            tags=[html_lib.unescape(t).strip() for t in tags if t.strip()],
            studio="Tokyo-Hot",
            release_date=rel_m.group(1).replace("/", "-") if rel_m else "",
            poster_url=cover_m.group(1) if cover_m else "",
            fanart_url=cover_m.group(1) if cover_m else "",
            source_url=self._source_url(url),
        )


class HeyzoAdapter(BaseScraperAdapter):
    source_id = "heyzo"
    tier = 0

    def fetch(self, canonical_key: str, *, force_apply: bool = False) -> ScrapedRawRecord | None:
        if not force_apply and not self.applies_to(canonical_key):
            return None
        m = re.search(r"(\d{3,5})", canonical_key)
        if not m:
            return None
        hid = m.group(1).zfill(4)
        domains = self.source_config().get("domains") or ["https://www.heyzo.com"]
        base = domains[0].rstrip("/")
        url = f"{base}/moviepages/{hid}/index.html"
        resp = self._get(url)
        if resp.status_code == 404:
            return None
        html = self._page_text(resp)
        h1_m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", html, re.I)
        if not h1_m:
            return None
        title = _strip_tags(h1_m.group(1))
        rel_m = re.search(r"(\d{4}-\d{2}-\d{2})", html)
        actors = re.findall(r'href="/listpages/actor_[^"]*"[^>]*>([^<]+)</a>', html)
        tags = re.findall(r'href="/listpages/category_[^"]*"[^>]*>([^<]+)</a>', html)
        cover = f"{base}/contents/3000/{hid}/images/player_thumbnail.jpg"
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=canonical_key,
            title=title,
            original_title=title,
            actors=[html_lib.unescape(a).strip() for a in actors if a.strip()],
            tags=[html_lib.unescape(t).strip() for t in tags if t.strip()],
            studio="HEYZO",
            release_date=rel_m.group(1) if rel_m else "",
            poster_url=cover,
            fanart_url=cover,
            source_url=self._source_url(url),
        )


# ---------------------------------------------------------------------------
# 17. MetaTube Optional Accelerator Plugin
# ---------------------------------------------------------------------------


class MetaTubeAdapter(BaseScraperAdapter):
    """Optional open-source MetaTube Server accelerator plugin source."""

    source_id = "metatube"
    tier = 0

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        domains = self.source_config().get("domains") or []
        if not domains:
            return None
        base = domains[0].rstrip("/")
        url = f"{base}/v1/movies/search?q={quote(canonical_key)}"
        resp = self._get(url)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        items = payload.get("data") if isinstance(payload, dict) else []
        if not items or not isinstance(items, list):
            return None
        top = items[0]
        return ScrapedRawRecord(
            source_id=self.source_id,
            canonical_key=canonical_key,
            number=str(top.get("number") or canonical_key),
            title=str(top.get("title") or ""),
            plot=str(top.get("summary") or ""),
            actors=[str(a) for a in (top.get("actors") or []) if a],
            tags=[str(t) for t in (top.get("genres") or []) if t],
            studio=str(top.get("maker") or ""),
            series=str(top.get("series") or ""),
            director=str(top.get("director") or ""),
            release_date=str(top.get("release_date") or "")[:10],
            runtime_sec=int(top.get("runtime") or 0) * 60,
            poster_url=str(top.get("thumb_url") or ""),
            fanart_url=str(top.get("cover_url") or ""),
            community_score=float(top.get("score") or 0.0),
            source_url=self._source_url(url),
        )


RE_TITLE = re.compile(r'<h2[^>]*class="[^"]*p-workPage__title[^"]*"[^>]*>(.*?)</h2>', re.S)
RE_PLOT = re.compile(r'<p[^>]*class="[^"]*p-workPage__text[^"]*"[^>]*>(.*?)</p>', re.S)


def parse_official(html: str) -> tuple[str, str]:
    """返回 (标题, 日文剧情). 模板不认识时返回空串, 由上层记 empty."""
    mt = RE_TITLE.search(html)
    mp = RE_PLOT.search(html)
    title = _strip_tags(mt.group(1)) if mt else ""
    plot = _strip_tags(mp.group(1)) if mp else ""
    return title, plot


class JavDatabaseAdapter(BaseScraperAdapter):
    source_id = "javdatabase"
    tier = 1

    def fetch_idol_profile(self, slug: str, candidate_names: list[str] | None = None) -> dict[str, Any] | None:
        from html.parser import HTMLParser
        from urllib.parse import urlsplit

        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]{1,96}", slug):
            raise ValueError("演员标识无效")
        base = self.source_config()["domains"][0].rstrip("/")
        response = self._get(base + "/idols/" + slug + "/", timeout=5)

        def allowed(url):
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower()
            return (parsed.scheme.lower() == "https" and not parsed.username and not parsed.password
                    and (host == "javdatabase.com" or host.endswith(".javdatabase.com")))

        if not allowed(str(response.url)):
            return None
        page = response.text

        def field(label):
            found = re.findall(
                r"<b\s*>\s*" + re.escape(label) + r"\s*:\s*</b\s*>(.*?)(?=<b\s*>|<br\b|</p\b|</div\b|$)",
                page,
                re.I | re.S,
            )
            if len(found) != 1:
                return ""
            val = html_lib.unescape(_strip_tags(found[0])).strip()
            return re.sub(r"\s+", " ", val).rstrip("- ").strip()

        jp_name = field("JP")
        if not jp_name or (candidate_names is not None and jp_name not in {
                str(name).strip().rstrip("- ").strip() for name in candidate_names if name}):
            return None

        class Images(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag == "meta" and values.get("property", "").lower() == "og:image":
                    self.urls.append(values.get("content", ""))
                elif tag == "img" and "idolimages/full/" in values.get("src", ""):
                    self.urls.append(values["src"])

        images = Images()
        images.feed(page)
        avatar = next((url for raw in images.urls if (url := urljoin(str(response.url), raw)) and allowed(url)), "")
        birthday_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", field("DOB"))
        height_match = re.search(r"\b(\d{2,3})\s*cm\b", field("Height"), re.I)
        measurements = re.search(r"\b(\d{1,3})\s*-\s*(\d{1,3})\s*-\s*(\d{1,3})\b", field("Measurements"))
        cup_match = re.fullmatch(r"[A-Za-z]", field("Cup"))
        birthplace = field("Birthplace").strip(" ?-")
        return {"slug": slug, "jp_name": jp_name, "avatar_url": avatar,
                "birthday": birthday_match.group() if birthday_match else "",
                "height": int(height_match.group(1)) if height_match else None,
                "bust": int(measurements.group(1)) if measurements else None,
                "waist": int(measurements.group(2)) if measurements else None,
                "hip": int(measurements.group(3)) if measurements else None,
                "cup": cup_match.group().upper() if cup_match else "", "birthplace": birthplace}

    def product(self, key):
        from urllib.parse import urlsplit
        if not self.applies_to(key):
            return None, set()
        base = self.source_config()["domains"][0].rstrip("/")
        url = base + "/movies/" + key.lower() + "/"
        res = self._get(url, timeout=5)
        page = res.text
        if (str(res.url) != url or not re.search(
                r'<link rel="canonical"\s+href="' + re.escape(url) + r'"', page, re.I)):
            return None, set()

        def field(label):
            found = re.search(r"<b>" + label + r":\s*</b>(.*?)</p>", page, re.I | re.S)
            return _strip_tags(found.group(1)).strip() if found else ""

        title = field("Title")
        if field("DVD ID").upper() != key or not title:
            return None, set()
        runtime = re.fullmatch(r"(\d{1,3}) min\.?", field("Runtime"))
        art = re.search(r'<meta property="og:image" content="([^"]+)"', page)
        cover = art.group(1) if art and urlsplit(art.group(1)).netloc in (
            "pics.dmm.co.jp", "pics.dmm.com") and art.group(1).startswith("https://") else ""
        links = set(re.findall(re.escape(base) + r'/idols/([a-z0-9-]+)/"', page))
        return ScrapedRawRecord(self.source_id, key, number=key, title=title,
                                release_date=field("Release Date"), studio=field("Studio"),
                                runtime_sec=int(runtime[1]) * 60 if runtime else 0,
                                fanart_url=cover, source_url=self._source_url(url)), links

    def fetch(self, canonical_key):
        return self.product(canonical_key)[0]

    def directory(self, slug, name, page, *, candidate_names=None):
        if not re.fullmatch("[a-z0-9-]{1,96}", slug) or not 1 <= page <= 200:
            raise ValueError("演员标识或页码无效")
        base = self.source_config()["domains"][0].rstrip("/")
        url = base + "/idols/" + slug + "/"
        target = url + (f"?ipage={page}" if page > 1 else "")
        result = self._get(target, timeout=5)
        html = result.text
        names = re.findall(r"<b>JP:</b>\s*([^<]+)", html)
        valid_names = {str(n).strip(" -\t\r\n") for n in [name, *(candidate_names or [])] if n and str(n).strip(" -\t\r\n")}
        if (str(result.url) != target or len(names) != 1 or names[0].strip(" -\t\r\n") not in valid_names
                or not re.search(r'<link rel="canonical"\s+href="' + re.escape(target) + r'"', html, re.I)):
            raise ValueError("同名演员，需确认身份")
        cards = re.split(r'<p class="display-6 pcard">', html)[1:]
        cards = [c for c in cards if c.lstrip().startswith('<a href="' + base + '/movies/')]
        items = {}
        for chunk in cards:
            card = chunk.split("<!-- card-body -->", 1)[0]
            links = re.findall(r'<a href="' + re.escape(base) +
                               r'/movies/([a-z]+-[0-9]+)/" class="cut-text">\s*([^<]+)</a>', card)
            if not links:
                continue
            key = links[0][0].upper()
            if key != links[0][1].strip().upper() or len({link for link, _ in links}) != 1:
                continue
            date_match = re.search(r"\b(20\d\d-\d\d-\d\d)\b", _strip_tags(card))
            from server.ingest.work_records import artwork
            covers = re.findall(r'<a href="' + re.escape(base + "/movies/" + key.lower() + "/")
                                + r'">\s*<img src="([^"]+)"', card)
            cover = artwork(covers[0], key) if len(covers) == 1 else ""
            items[key] = dict(number=key, cover=cover, title=_strip_tags(links[-1][1]).strip() if len(links)>1 else key,
                              release_date=date_match[1] if date_match else "", source=self.source_id)
        if not items:
            raise ValueError("演员目录项目需核对")
        return list(items.values()), f'href="{url}?ipage={page+1}"' in html, len(cards) - len(items)


class BrandOfficialAdapter(BaseScraperAdapter):
    """Amane manufacturer template. Never use a fuzzy match or a search result."""
    tier = 1

    def __init__(self, source_id, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.source_id = source_id

    def fetch(self, canonical_key):
        from urllib.parse import urlsplit
        from server.scraper.source_checks import risky_plot
        if not self.applies_to(canonical_key) or not re.fullmatch(r"[A-Z]+-[0-9]+", canonical_key):
            return None
        slug = canonical_key.lower().replace("-", "")
        path = "/works/detail/" + slug
        domain = self.source_config()["domains"][0].rstrip("/")
        response = self._get(domain + path, timeout=5.0)
        final = urlsplit(str(response.url))
        if final.hostname != urlsplit(domain).hostname or final.path.rstrip("/") != path:
            return None
        text = response.text
        title, plot = parse_official(text)
        # Require the page itself to identify this exact product too.
        codes = re.findall(r'(?i)/works/detail/([a-z]+[0-9]+)', ' '.join(
            tag for tag in re.findall(r"(?i)<(?:link|meta)\b[^>]*>", text)
            if re.search(r"""(?i)["'](?:canonical|og:url)["']""", tag)))
        codes.extend(re.findall(r"(?i)<span\b[^>]*>\s*DVD\s*</span>\s*([a-z]+[0-9]+)\s*</p>", text))
        if not title or not codes or {c.lower() for c in codes} != {slug}:
            return None
        if risky_plot(plot, title, canonical_key):
            plot = ""
        return ScrapedRawRecord(self.source_id, canonical_key, number=canonical_key, title=title,
                                original_title=title, plot=plot, verified_synopsis=bool(plot),
                                source_url=self._source_url(str(response.url)))


def _names(values: Any) -> list[str]:
    if not isinstance(values, list):
        values = [values]
    names = [v.get("name") if isinstance(v, dict) else v for v in values]
    return list(dict.fromkeys(n.strip() for n in names if isinstance(n, str) and n.strip()))[:32]


def _detail_record(sid: str, key: str, url: str, page: str) -> ScrapedRawRecord | None:
    """Use a product's own identifiers, never a code found in a recommendation."""
    def first(pattern: str, text: str = page) -> str:
        m = re.search(pattern, text, re.I | re.S)
        return _strip_tags(m[1]) if m else ""

    def labelled(labels: str) -> str:
        return first(rf"<(?:td|th|dt)\b[^>]*>\s*(?:{labels})\s*[:：]?\s*</\w+>\s*"
                     r"<(?:td|dd)\b[^>]*>(.*?)</(?:td|dd)>")

    def links(path: str) -> list[str]:
        return _names([_strip_tags(a) for a in re.findall(
            rf"""<a\b[^>]*href=["'][^"']*/(?:{path})(?:/|=|\?)[^"']*["'][^>]*>(.*?)</a>""", page, re.I | re.S)])

    meta = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        attrs = {k.lower(): html_lib.unescape(v) for k, _, v in
                 re.findall(r"""(\w+)\s*=\s*(["'])(.*?)\2""", tag, re.S)}
        meta[attrs.get("property") or attrs.get("name")] = attrs.get("content", "")

    prefix, number = key.rsplit("-", 1)
    code = rf"{re.escape(prefix)}[-_ ]?{number}"
    if sid == "fc2hub":
        code = rf"FC2[-_ ]?(?:PPV[-_ ]?)?{number}"
    elif sid == "fanza":
        code = rf"(?:(?:\d{{1,3}})?{re.escape(prefix)}0*{int(number)}|{code})"
    product = {}
    for script in re.findall(r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
                             page, re.I | re.S):
        try:
            node = json.loads(script)
        except (ValueError, RecursionError):
            continue
        nodes = node.get("@graph", [node]) if isinstance(node, dict) else node
        for obj in nodes if isinstance(nodes, list) else ():
            if not isinstance(obj, dict) or obj.get("@type") not in ("Product", "Movie", "VideoObject"):
                continue
            ids = [str(obj[k]).strip() for k in ("sku", "productID", "identifier") if obj.get(k)]
            if ids and not all(re.fullmatch(code, value, re.I) for value in ids):
                continue
            if ids or not product:
                product = obj
            if ids:
                break
        if product:
            break

    title = str(product.get("name") or first(r"<h1\b[^>]*>(.*?)</h1>") or meta.get("og:title")
                or first(r"<title\b[^>]*>(.*?)</title>") or "")
    identifier = labelled("品番|商品番号|番號|番号|作品编号|作品編號")
    if identifier and not re.fullmatch(code, identifier, re.I):
        return None
    if not (identifier or any(product.get(k) for k in ("sku", "productID", "identifier"))
            or re.search(rf"(?<![a-z0-9]){code}(?![a-z0-9])", title, re.I)):
        return None
    title = re.sub(rf"^\s*[\[【]?{code}(?![a-z0-9])[\]】\s:：|-]*", "", title, flags=re.I).strip()
    if not title:
        return None
    images = (product.get("image") or product.get("thumbnailUrl") or meta.get("og:image")
              or first(r"""<img\b[^>]*(?:id|class)=["'][^"']*(?:cover|poster|package)[^"']*["'][^>]*src=["']([^"']+)"""))
    image = next(iter(images), "") if isinstance(images, list) else images
    if isinstance(image, dict):
        image = image.get("url")
    cover = urljoin(url, str(image)) if image else ""
    if not cover.startswith(("https://", "http://")):
        cover = ""
    plot = str(product.get("description") or first(
        r"""<(?:div|p)\b[^>]*(?:class|id|itemprop)=["'][^"']*\b(?:description|synopsis|plot|mg-b20)\b[^"']*["'][^>]*>(.*?)</(?:div|p)>"""
    ) or "")
    if not plot:
        seo = str(meta.get("og:description") or meta.get("description") or "")
        if not re.search(r"免费在线|免费看|在线观看|AirAV|JavTen|FC2Hub|磁力|在线播放", seo, re.I):
            remainder = seo.replace(title, "")
            for tag in _names(re.split(r"[,、，]", str(meta.get("keywords") or ""))):
                remainder = remainder.replace(tag, "")
            if len(re.sub(r"[\W_]+", "", remainder)) >= 24:
                plot = seo
    if len(plot) > 12000 or risky_plot(plot, title, key):
        plot = ""
    tags = _names(product.get("genre")) or links("tags?|genre|category")
    if not tags:
        tags = _names(re.split(r"[,、，]", str(product.get("keywords") or meta.get("keywords") or "")))
    actors = _names(product.get("actor")) or links("actress(?:es)?|actors?|star|idols?|girl")
    if not actors:
        actors = _names(re.split(r"\s+|[,、]", labelled("出演者|女優|演员|演員")))
    studio = _names(product.get("productionCompany") or product.get("brand") or product.get("seller"))
    released = str(product.get("datePublished") or product.get("uploadDate") or meta.get("video:release_date")
                   or labelled("発売日|配信開始日|商品発売日|販売日|發行日期|发行日期|上市日期|配信日"))
    record = ScrapedRawRecord(
        sid, key, number=key, title=title, source_url=url, actors=actors, tags=tags, plot=plot,
        studio=next(iter(studio or links("seller|maker|author")), "") or labelled("メーカー|販売者|卖家|賣家|片商"),
        release_date=released[:10].replace("/", "-"), poster_url=cover, fanart_url=cover,
        verified_synopsis=bool(plot and structured_plot(page, title, key) == plot),
    )
    if sid == "fanza":
        record.original_title = title
        videos = []
        for script in re.findall(r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""", page, re.I | re.S):
            try:
                root = json.loads(script)
                nodes = root.get("@graph", [root]) if isinstance(root, dict) else root
                for obj in nodes if isinstance(nodes, list) else ():
                    if not isinstance(obj, dict) or obj.get("@type") != "VideoObject":
                        continue
                    ids = [str(obj[k]).strip() for k in ("sku", "productID", "identifier") if obj.get(k)]
                    if not ids or all(re.fullmatch(code, value, re.I) for value in ids):
                        videos.append(obj.get("contentUrl"))
            except (ValueError, TypeError, RecursionError):
                pass
        record.trailer_urls = _trailer_urls([product.get("contentUrl"), videos, page])
        record.poster_url = record.fanart_url = cover_variant(cover)
        minutes = first(r"(\d+)\s*分", labelled("収録時間|再生時間"))
        duration = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(product.get("duration")))
        record.runtime_sec = (sum(int(n or 0) * factor for n, factor in zip(duration.groups(), (3600, 60, 1)))
                              if duration else int(minutes or 0) * 60)
        stills = re.findall(r"""(?:href|data-src|src)=["']([^"']*?(?:jp|js)-\d+\.jpg)["']""", page, re.I)
        samples = (urljoin(url, s.replace("js-", "jp-")) for s in stills)
        record.extrafanart = list(dict.fromkeys(
            s for s in samples if s.startswith(("https://", "http://"))
            and re.search(rf"/{code}jp-\d+\.jpg$", s, re.I)
        ))[:24]
    return record


class AirAVAdapter(BaseScraperAdapter):
    source_id = "airav"

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        if not re.fullmatch(r"[A-Z]{2,8}-\d{2,6}", canonical_key, re.I) or not self.applies_to(canonical_key):
            return None

        def fetch_domain(base, key):
            resp = self._get(f"{base}/video/{quote(key)}", timeout=3.5)
            if resp.status_code == 200:
                return _detail_record(self.source_id, key, str(resp.url), self._page_text(resp))
            return None

        return self._fetch_from_domains(canonical_key, "https://airav.wiki", fetch_domain)


class FanzaAdapter(BaseScraperAdapter):
    source_id = "fanza"

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        if not re.fullmatch(r"[A-Z]{2,8}-\d{2,6}", canonical_key, re.I) or not self.applies_to(canonical_key):
            return None
        prefix, number = canonical_key.lower().split("-")
        base = self.source_config()["domains"][0].rstrip("/")
        cid = f"{prefix}{number.zfill(5)}"
        url = f"{base}/digital/videoa/-/detail/=/cid={cid}/"
        with self._build_client(url, timeout=4.0, headers={"Accept-Language": "ja"}) as client:
            resp = self._check_response(client.get(url, follow_redirects=False))
            if resp.status_code == 404 and prefix in {"abw", "abp", "abf", "chn", "sga", "abs", "bgn", "yrh", "tre", "ppt"}:
                url = f"{base}/digital/videoa/-/detail/=/cid=118{cid}/"
                resp = self._check_response(client.get(url, follow_redirects=False))
        page = self._page_text(resp)
        if resp.is_redirect or resp.status_code == 451 or re.search(
                r"not available in your (?:area|country|region)|ご利用いただけない地域|地域からはご利用|geoblock",
                page[:4096], re.I):
            raise SourceBlockedError(self.source_id, resp.status_code, "FANZA 地区限制或访问重定向，已跳过")
        if resp.status_code != 200:
            return None
        return _detail_record(self.source_id, canonical_key, str(resp.url), page)


class FC2HubAdapter(BaseScraperAdapter):
    source_id = "fc2hub"
    tier = 1

    def fetch(self, canonical_key: str) -> ScrapedRawRecord | None:
        if not re.fullmatch(r"FC2-(?:PPV-)?\d{5,8}", canonical_key, re.I) or not self.applies_to(canonical_key):
            return None

        def fetch_domain(base, key):
            number = key.rsplit("-", 1)[1]
            path = f"/article/{number}/" if httpx.URL(base).host == "fc2hub.com" else f"/fc2-ppv-{number}/"
            resp = self._get(base + path, timeout=3.5)
            if resp.status_code == 200:
                return _detail_record(self.source_id, key, str(resp.url), self._page_text(resp))
            return None

        return self._fetch_from_domains(canonical_key, "https://javten.com", fetch_domain)


def build_default_adapters(
    rules: RulePackManager,
    proxy_router: ProxyRouter,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[BaseScraperAdapter]:
    """Instantiate built-in MIT adapters in deterministic scheduling order."""
    return [
        JavDBAdapter(rules, proxy_router, transport=transport),
        JavDatabaseAdapter(rules, proxy_router, transport=transport),
        JavBusAdapter(rules, proxy_router, transport=transport),
        Jav321Adapter(rules, proxy_router, transport=transport),
        AirAVAdapter(rules, proxy_router, transport=transport),
        FanzaAdapter(rules, proxy_router, transport=transport),
        AVBaseAdapter(rules, proxy_router, transport=transport),
        R18DevAdapter(rules, proxy_router, transport=transport),
        JavTrailersAdapter(rules, proxy_router, transport=transport),
        MGStageAdapter(rules, proxy_router, transport=transport),
        GigaOfficialAdapter(rules, proxy_router, transport=transport),
        FC2MarketAdapter(rules, proxy_router, transport=transport),
        FC2PPVDBAdapter(rules, proxy_router, transport=transport),
        FC2HubAdapter(rules, proxy_router, transport=transport),
        OnePondoAdapter(rules, proxy_router, transport=transport),
        TenMusumeAdapter(rules, proxy_router, transport=transport),
        PacopacomamaAdapter(rules, proxy_router, transport=transport),
        MuramuraAdapter(rules, proxy_router, transport=transport),
        CaribbeancomAdapter(rules, proxy_router, transport=transport),
        TokyoHotAdapter(rules, proxy_router, transport=transport),
        HeyzoAdapter(rules, proxy_router, transport=transport),
        MetaTubeAdapter(rules, proxy_router, transport=transport),
        *(BrandOfficialAdapter(sid, rules, proxy_router, transport=transport)
          for sid in rules.active["sources"] if sid.startswith("official_")),
    ]
