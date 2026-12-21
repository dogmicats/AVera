"""AVSubtitles public form flow. Verify each relationship before requesting the next page."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import io
import math
from pathlib import PurePosixPath
import re
import stat
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit
import zipfile

import httpx

from server.db.canonical import code_search_variants, codes_equivalent
from server.plugins.site_adapters import sites


_LANGUAGE = {"zh": "中文", "ja": "日语", "en": "英语", "zh-cn": "简体中文", "zh-tw": "繁体中文"}
_ORIGIN = "https://avsubtitles.com"
_WWW = "https://www.avsubtitles.com"
_MOVIE = re.compile(r"/movie[0-9]{1,12}/([a-zA-Z0-9_.%+-]{1,440})/?")
_NUMBER = re.compile(r"(?i)[a-z0-9]{1,14}(?:[-_ ][a-z0-9]{1,14}){0,4}")
_TRACK = re.compile(r"/subtitles/(zh|ja|en|zh-cn|zh-tw)/([1-9]\d{0,13})/?")
_EXTENSIONS = {".ass", ".ssa", ".srt", ".vtt"}


class SiteIssue(ValueError):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state


def _delay(value):
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is not None:
            return max(0, math.ceil((until - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError, TypeError, IndexError):
        pass
    return 0


def _limited(*, daily=False, delay=0):
    # The site may not say when its daily allowance resets. No scheduled retries.
    issue = SiteIssue("limited", "该站今天的字幕下载次数已用完。可以换个来源，或稍后再试。"
                      if daily else "该站暂时限制了请求，可以换个来源或稍后再试。")
    issue.daily = daily
    issue.retry_after = max(delay, 0 if delay else (86400 if daily else 90))
    return issue


def _download_notice(text, delay=0):
    """Only interpret a failed download, not a title, advert or a normal countdown page."""
    text = " ".join(text.casefold().split())[:16384]
    daily = re.search(r"\b(?:daily|today|day|24 hours?)\b|每天|每日|当天|今天|今日", text)
    capped = re.search(r"\b(?:limit|quota|exceeded|maximum|too many|no more|only \d+)\b|上限|限制|用完", text)
    if daily and capped and re.search(r"\b(?:downloads?|downloaded|subtitles?|quota)\b|下载|字幕", text):
        raise _limited(daily=True, delay=delay)
    if re.search(r"\btoo many (?:downloads|requests)\b|\brate limit exceeded\b|下载过于频繁", text):
        raise _limited(delay=delay)


def _changed():
    return SiteIssue("changed", "站点页面已变化，没能核实影片或字幕。可稍后重试这个来源。")


def _id(value: str):
    return re.sub("[^A-Z0-9]", "", value.upper())


def _match_slug(slug, number):
    # Match a whole code (or leading-zero equivalent) at the start of the movie path, never a title substring.
    for variant in (code_search_variants(number, max_variants=3) or [number]):
        parts = re.split(r"[-_ ]", variant)
        if len(parts) == 1:
            parts = re.findall(r"\d+|[a-zA-Z]+", variant)
        if re.match("[-_]?".join(map(re.escape, parts)) + r"(?:--|[._-]|$)", slug, re.I) is not None:
            return True
    return False


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.links, self.forms, self.headings = [], [], []
        self._form = self._heading = None
        self._ignore = 0
        self.lines = []
        self.feed(text)
        self.close()
        self.text = " ".join(self.lines)
        if re.search(r"(?i)verify you are human|confirm you are human|captcha required|just a moment\.\.\.", self.text):
            raise SiteIssue("captcha", "该站需要人工验证，请到来源网站完成验证后再试。")

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "template"):
            self._ignore += 1
        if self._ignore:
            return
        if tag == "a" and attrs.get("href"):
            self.links.append((attrs["href"].strip(), attrs.get("id") or ""))
        elif tag in ("h1", "h2"):
            self._heading = []
        elif tag == "form":
            self._form = (attrs.get("action") or "", (attrs.get("method") or "get").lower(), [])
        elif tag == "input" and self._form and attrs.get("name") in {"subid", "revid"}:
            self._form[2].append((attrs["name"], attrs.get("value") or ""))

    def handle_data(self, data):
        if self._ignore:
            return
        if self._heading is not None:
            self._heading.append(data)
        if data.strip():
            self.lines.append(data.strip())

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template"):
            self._ignore = max(0, self._ignore - 1)
        if tag == "form" and self._form:
            self.forms.append(self._form)
            self._form = None
        elif tag in ("h1", "h2") and self._heading is not None:
            self.headings.append("".join(self._heading).strip())
            self._heading = None


def _path_safe(origin, raw):
    if len(raw) > 1200 or "\\" in raw or any(ord(c) < 32 for c in raw):
        raise _changed()
    parts = urlsplit(raw)
    if (parts.scheme != "https" or origin != "https://" + parts.netloc or parts.fragment
            or re.search(r"%(?:2e|2f|5c|00|25)", parts.path, re.I)
            or ".." in parts.path.split("/") or "//" in parts.path):
        raise _changed()
    return parts


def _address(origin, relative, referer=None):
    if not relative or relative.startswith("//") or "\\" in relative or ".." in relative.split("/"):
        raise _changed()
    addr = urljoin(referer or origin, relative)
    _path_safe(origin, addr)
    return addr


def _args(pairs, track):
    if (len(pairs) != 2 or {k for k, _ in pairs} != {"subid", "revid"}
            or any(not re.fullmatch(r"[0-9]{1,15}", value) for _, value in pairs)
            or dict(pairs)["subid"] != track):
        raise _changed()
    return dict(pairs)


def _read(client, origin, address, referrer, *, limit, binary=False):
    _path_safe(origin, address)
    _path_safe(origin, referrer)
    current = address
    for _ in range(3):
        with client.stream("GET", current, headers={"Referer": referrer}, follow_redirects=False) as response:
            if response.is_redirect:
                location = _address(origin, response.headers.get("location", ""), current)
                prev, new = urlsplit(current), urlsplit(location)
                if (new.path.rstrip("/") != prev.path.rstrip("/")
                        or sorted(parse_qsl(new.query)) != sorted(parse_qsl(prev.query))):
                    raise _changed()
                referrer, current = current, location
                continue
            delay = _delay(response.headers.get("retry-after", ""))
            if response.status_code == 429 or (response.status_code == 503 and delay):
                raise _limited(delay=delay)
            if response.status_code in (401, 403):
                raise SiteIssue("captcha", "该站要求验证或登录，暂时无法读取。")
            if response.status_code == 404:
                raise _changed()
            if response.status_code != 200:
                raise SiteIssue("error", "该站暂时没有正常响应，可稍后重试。")
            data = bytearray()
            for chunk in response.iter_bytes(65536):
                if len(data) + len(chunk) > limit:
                    raise SiteIssue("error", "文件超出大小限制，已停止读取。")
                data.extend(chunk)
            mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if binary:
                if not data or "html" in mime or bytes(data[:512]).lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
                    _download_notice(Page(data[:65536].decode("utf-8", "replace")).text, delay)
                    raise SiteIssue("changed", "下载返回的是网页或空文件，未保存。")
                if mime == "text/plain" and not data.startswith(b"PK") and len(data) < 2048 and b"-->" not in data:
                    _download_notice(data.decode("utf-8", "replace"), delay)
                return bytes(data)
            if mime and mime not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise _changed()
            return data.decode("utf-8", "replace")
    raise _changed()


def _wait_seconds(text):
    # The public form enables the link only when its counter reaches the specified threshold.
    values = set(re.findall(r"\b(?:var|let|const)\s+countdown\s*=\s*(\d+)\s*;", text, re.I))
    if len(values) != 1 or "setInterval" not in text:
        raise _changed()
    wait = int(values.pop())
    if not 0 <= wait <= 90 or not re.search(r"}\s*,\s*1000\s*\)", text):
        raise _changed()
    if re.search(r"countdown\s*<\s*0", text):
        return wait + 1
    if re.search(r"countdown\s*(?:<=|===?)\s*0", text):
        return max(1, wait)
    raise _changed()


def unpack(raw, number, language, limit):
    """Never extract to disk. Accept one unambiguous member belonging to this film."""
    if not 0 < len(raw) <= limit or not raw.startswith(b"PK\x03\x04"):
        raise SiteIssue("error", "没收到有效的字幕压缩包。")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as arc:
            if len(arc.infolist()) > 24 or sum(x.file_size for x in arc.infolist()) > 2 * limit:
                raise _changed()
            valid = []
            for item in arc.infolist():
                path = PurePosixPath(item.filename)
                if (item.orig_filename != item.filename or "\\" in item.filename or path.is_absolute()
                        or ":" in item.filename or ".." in path.parts or item.flag_bits & 1
                        or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise _changed()
                if (item.is_dir() or path.suffix.lower() not in _EXTENSIONS
                        or "__MACOSX" in path.parts or path.name.startswith(".")):
                    continue
                if not 0 < item.file_size <= limit or not _match_slug(path.stem, number):
                    continue
                tags = re.findall(r"(?i)(?:^|[._-])(en|eng|chs|cht|zh|jpn|jp|ja)(?=[._-]|$)", path.stem)
                family = {"eng": "en", "chs": "zh", "cht": "zh", "jp": "ja", "jpn": "ja"}
                if tags and family.get(tags[-1].lower(), tags[-1].lower()) != language[:2]:
                    continue
                valid.append(item)
            if len(valid) != 1:
                raise SiteIssue("error", "字幕包内没有唯一匹配本片、该语言的文件。")
            with arc.open(valid[0]) as stream:
                body = stream.read(limit + 1)
            if not body or len(body) > limit or len(body) != valid[0].file_size or body.startswith(b"PK\x03\x04"):
                raise _changed()
            return body
    except (zipfile.BadZipFile, NotImplementedError, OSError, RuntimeError) as exc:
        raise SiteIssue("error", "字幕压缩包损坏或格式不支持。") from exc

def _origin(view):
    base = view.origin("avsubtitles")
    return _WWW if base == _ORIGIN else base


def _canonical_number(value):
    if not _NUMBER.fullmatch(value) or not re.search(r"[0-9]", value):
        raise SiteIssue("unsupported", "这个来源只按影片编号查找。可用准确编号重试。")
    return value.upper()


def _own_path(base, href):
    try:
        parts = _path_safe(base, _address(base, href))
    except ValueError:
        return ""
    if parts.query:
        return ""
    return parts.path


def search(provider, query, candidate, timeout):
    view = sites(provider.proxy_router)
    base = _origin(view)
    number = _canonical_number(query)
    address = view.url("avsubtitles", base + "/search_results.php?search=" + quote(query, safe=""))
    with provider._client(address, timeout=timeout) as client:
        result = _read(client, base, address, base + "/", limit=1024 * 1024)
        page = Page(result)
        if not any(re.match(r"(?i)search results\b", h) for h in page.headings):
            # Keep the explicit, administrator-installed direct-file adapter.
            # A home page or search form on the public site is never an empty result.
            if base not in {_WWW, _ORIGIN}:
                legacy = [c for c in provider._extract_links_from_html(result, query, base=base)
                          if _own_path(base, c.ref_payload["url"]).lower().endswith(tuple(_EXTENSIONS))]
                if legacy:
                    return legacy
            raise _changed()
        films = set()
        for href, _ in page.links:
            path = _own_path(base, href)
            matched = _MOVIE.fullmatch(path)
            if matched and _match_slug(matched[1], number):
                films.add(path.rstrip("/"))
        if not films:
            if (any(_MOVIE.fullmatch(_own_path(base, href)) for href, _ in page.links)
                    or re.search(r"\b(?:no (?:matching )?(?:movies?|results?|subtitles?)|nothing found|0 results?)\b",
                                 page.text, re.I)):
                return []
            raise _changed()
        if len(films) != 1:
            raise SiteIssue("changed", "同一编号对应多个影片页面，请到来源核对版本。")
        film = films.pop()
        movie = _address(base, film)
        page = Page(_read(client, base, movie, address, limit=1024 * 1024))
        keys = {_id(m[1]) for heading in page.headings for m in [re.match(r"^\[([^\]]+)\]", heading)] if m}
        if len(keys) != 1 or not codes_equivalent(next(iter(keys)), number):
            raise _changed()
        seen, items = set(), []
        for href, _ in page.links:
            path = _own_path(base, href)
            match = _TRACK.fullmatch(path[len(film):]) if path.startswith(film + "/") else None
            if not match or path in seen:
                continue
            seen.add(path)
            language, track = match.groups()
            display = _LANGUAGE[language]
            items.append(candidate(provider=provider.provider_id, name=f"{number}.{track}.{language}.srt",
                                   lang=display, ext="srt", note=f"AVSubtitles · 版本 {track} · 制作方式未核实",
                                   ref_payload={"origin": base, "number": number, "movie": film,
                                                "language": language, "track": track}))
            if len(items) >= 32:
                break
        if not items:
            if re.search(r"\bno subtitles (?:available|found)\b", page.text, re.I):
                return []
            if not any(_own_path(base, href).startswith(film + "/subtitles/") for href, _ in page.links):
                raise _changed()
        return items


def download(provider, ref, limit, timeout, progress=None):
    view = sites(provider.proxy_router)
    base = _origin(view)
    if "url" in ref:
        link = str(ref["url"])
        if (base in (_WWW, _ORIGIN) or
                not _own_path(base, link).lower().endswith(tuple(_EXTENSIONS))):
            raise _changed()
        with provider._client(link, timeout=timeout) as client:
            return _read(client, base, link, base + "/", limit=limit, binary=True)
    number = _canonical_number(str(ref.get("number") or ""))
    film = str(ref.get("movie") or "")
    language, track = str(ref.get("language") or ""), str(ref.get("track") or "")
    parsed = _MOVIE.fullmatch(film)
    if (ref.get("origin") != base or not parsed or not _match_slug(parsed[1], number)
            or not _TRACK.fullmatch(f"/subtitles/{language}/{track}")):
        raise _changed()
    movie = _address(base, film)
    url = _address(base, f"{film}/subtitles/{language}/{track}")
    with provider._client(url, timeout=timeout) as client:
        page = Page(_read(client, base, url, movie, limit=1024 * 1024))
        forms = [pairs for action, method, pairs in page.forms if method == "get"
                 and _own_path(base, action) == "/download_page.php"]
        if len(forms) != 1:
            _download_notice(page.text)
            raise _changed()
        pair = _args(forms[0], track)
        intermediate = _address(base, "/download_page.php?" + urlencode(pair))
        source = _read(client, base, intermediate, url, limit=1024 * 1024)
        page = Page(source)
        buttons = [href for href, name in page.links if name == "bigbutton"]
        if len(buttons) != 1:
            _download_notice(page.text)
            raise _changed()
        target = _address(base, buttons[0], intermediate)
        parsed = _path_safe(base, target)
        if (parsed.path != "/download_sub.php"
                or _args(parse_qsl(parsed.query, keep_blank_values=True), track) != pair):
            raise _changed()
        for left in range(_wait_seconds(source), 0, -1):
            if progress:
                progress("waiting", left)
            time.sleep(1)
        if progress:
            progress("downloading", 0)
        raw = _read(client, base, target, intermediate, limit=limit, binary=True)
        return unpack(raw, number, language, limit)
