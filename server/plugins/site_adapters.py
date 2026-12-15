"""Data-only site plugins. Each application owns its own immutable routing snapshot.

Only built-in public adapters use this dispatch. Account connections, arbitrary URLs,
authorization headers and signed media locators do not participate in migrations.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit

DEFAULTS = json.loads(Path(__file__).with_name("site_defaults.json").read_text("utf-8"))
SITE_ID = r"(?:drama\.[a-z][a-z0-9_]{0,31}|[a-z0-9][a-z0-9_]{0,39})"
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")
_PART = re.compile(r"[a-zA-Z0-9._~/-]+")
_NODE = re.compile(r"(?:h[1-6]|a|div|section|article|span|li|ul|ol|strong|small|em|label|b|i|p|time|header)(?:\.[a-zA-Z0-9_-]{1,64})?")
_PLACEHOLDER = re.compile(r"\{([a-z]+)\}")
_MARK = re.compile(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069<>\u200b\ufeff]')
_MAX_ROUTING = 12
_HTML_SITES = frozenset(("javdb", "javbus", "jav321", "avbase", "javtrailers", "mgstage", "giga",
                         "fc2_market", "fc2ppvdb", "caribbeancom", "tokyo_hot", "heyzo"))
_TOKEN = re.compile("[a-zA-Z0-9_-]{1,60}")
# The reader only translates existing markup tokens, never user-provided patterns or page text.
_TAG = re.compile(r"<[a-zA-Z][^<>]{0,4096}>")
_ATTR = re.compile(r"""(?P<prefix>\s(?P<name>id|class|href)\s*=\s*)(?P<q>["'])(?P<value>[^"'<>]{1,640})(?P=q)""", re.I)


class SiteError(ValueError):
    """Messages contain instructions, never remote data, credentials or transport exceptions."""


def expect(condition, message="规则格式不兼容，请向维护者索取适用的版本。"):
    if not condition:
        raise SiteError(message)


def bounded(text, limit):
    return isinstance(text, str) and 0 < len(text) <= limit and text.strip() == text and not _MARK.search(text)


def origin_allowed(origin):
    if not isinstance(origin, str) or not origin.startswith("https://"):
        return False
    host = origin[8:]
    return (len(host) <= 253 and bool(_HOST.fullmatch(host))
            and host.rsplit(".", 1)[1] not in {"local", "lan", "home", "internal", "localhost", "onion", "arpa"})


def public_path(path):
    return (isinstance(path, str) and 1 <= len(path) <= 420 and path.startswith("/") and "//" not in path
            and not {".", ".."}.intersection(path.split("/")) and bool(_PART.fullmatch(path)))


def template(value, fields):
    expect(isinstance(value, str) and len(value) < 200)
    expect(sorted(_PLACEHOLDER.findall(value)) == sorted(fields) and public_path(_PLACEHOLDER.sub("1", value)),
           "页面路径不完整，未改动原站点。")
    # A plugin is never allowed to provide a regular expression or attribute access.
    expect(not re.search(r"\}\{", value))


def _board(board):
    expect(isinstance(board, dict))
    layout = board.get("layout")
    expect(layout in ("slug", "recent", "category", "column", "calendar", "charts"))
    fields = {"layout", "path", "card", "title", "progress"}
    if "cover_origins" in board:
        fields.add("cover_origins")
        origins = board["cover_origins"]
        expect(isinstance(origins, list) and len(origins) <= 4 and all(map(origin_allowed, origins))
               and len(set(origins)) == len(origins), "封面来源只接受最多四个不重复的公开 HTTPS 域名。")
    selectors = {"card", "title", "progress"}
    if layout in ("slug", "recent", "category", "column"):
        fields.update({"grid", "heading", "detail", "episode", "category"})
        selectors.update({"grid", "category"})
        if "absolute_links" in board:
            fields.add("absolute_links")
            expect(type(board["absolute_links"]) is bool)
        expect(bounded(board.get("heading"), 80))
        if layout != "category":
            fields.add("label")
            expect(bounded(board.get("label"), 36))
        if layout in ("recent", "category"):
            fields.add("anchor")
            selectors.add("anchor")
        template(board.get("detail"), ("id", "slug") if layout == "slug" else ("id",))
        template(board.get("episode"), ("id", "slug", "episode") if layout == "slug" else ("id", "index"))
        if "next" in board:
            fields.add("next")
            template(board["next"], ("page",))
    if layout == "charts":
        fields.update({"group", "rank"})
        selectors.update({"group", "rank"})
    for selector in ("grid", "progress", "title"):
        fallback = selector + "_fallback"
        if selector in selectors and fallback in board:
            fields.add(fallback)
            selectors.add(fallback)
    expect(public_path(board.get("path")) and set(board) == fields)
    for field in selectors:
        expect(isinstance(board.get(field), str) and _NODE.fullmatch(board[field]), "页面标记不兼容，请更新这份规则。")


def builtin(site):
    entry = DEFAULTS[site]
    data = dict(id=site, name=entry["name"], origin=entry["origin"], version=1, note="随 AVera 提供")
    if "board" in entry:
        data["board"] = entry["board"].copy()
    else:
        data["routes"] = {}
    return data


def validate(plugin):
    """Validate the whole declaration before any outbound I/O. No arbitrary request bodies."""
    expect(isinstance(plugin, dict))
    site = plugin.get("id")
    expect(isinstance(site, str) and re.fullmatch(SITE_ID, site))
    expect(site in DEFAULTS or site.startswith("drama."), "当前版本不支持这种站点。请先核对规则类型。")
    fields = {"id", "name", "origin", "version", "note"}
    expect(origin_allowed(plugin.get("origin")), "只接受不带端口或账号的公开 HTTPS 域名。")
    expect(type(plugin.get("version")) is int and 1 <= plugin["version"] <= 2_147_483_647)
    expect(bounded(plugin.get("name"), 48) and bounded(plugin.get("note"), 160))
    if site in DEFAULTS:
        expect(plugin["name"] == DEFAULTS[site]["name"], "站点标识和名称不符，已保留原版。")
    if site.startswith("drama."):
        fields.add("board")
        _board(plugin.get("board"))
        if site in DEFAULTS:
            expect(plugin["board"]["layout"] == DEFAULTS[site]["board"]["layout"],
                   "来源的分集标识方式有变化，请改用独立站点。")
    else:
        fields.update({"routes", "probe"})
        routes = plugin.get("routes")
        expect(isinstance(routes, dict) and len(routes) <= _MAX_ROUTING)
        for old, new in routes.items():
            expect(public_path(old) and public_path(new) and old.endswith("/") == new.endswith("/"),
                   "请检查站点路径对应关系。")
        expect(len(set(routes.values())) == len(routes), "访问路径对应关系不唯一，请核对。")
        if "markers" in plugin:
            fields.add("markers")
            markers = plugin["markers"]
            expect(site in _HTML_SITES and isinstance(markers, dict) and len(markers) <= _MAX_ROUTING)
            expect(all(isinstance(x, str) and _TOKEN.fullmatch(x) for x in (*markers.keys(), *markers.values()))
                   and len(set(markers.values())) == len(markers), "页面标记不兼容，请检查对应关系。")
        probe = plugin.get("probe")
        expect(isinstance(probe, dict) and set(probe) == {"path", "contains"} and public_path(probe["path"])
               and bounded(probe["contains"], 120) and len(probe["contains"]) >= 3,
               "缺少可供试读的公开页面和识别文字。")
    expect(set(plugin) == fields, "这份规则含有不能识别的指令，请检查规则版本。")
    return plugin


@dataclass(frozen=True)
class SiteSnapshot:
    """Published in one assignment. Local user overrides take precedence over shipped hosts."""
    overrides: dict
    generation: int

    def origin(self, site):
        return self.overrides.get(site, DEFAULTS[site])["origin"]

    def match(self, url, allowed):
        """Use only on URLs composed by a specific built-in adapter."""
        if not self.overrides:
            return ""
        for site in allowed:
            if site in self.overrides and site in DEFAULTS and not site.startswith("drama."):
                for origin in (DEFAULTS[site]["origin"], self.origin(site)):
                    if url == origin or url.startswith(origin + "/"):
                        return site
        return ""

    def url(self, site, url):
        """One pass over a generated URL, before it is used or signed. Never follow an arbitrary origin."""
        if not self.match(url, (site,)):
            return url
        record = self.overrides[site]
        parsed = urlsplit(url)
        if parsed.fragment or "\\" in url or any(ord(c) < 32 for c in url):
            raise SiteError("无法核对站点路径，请检查该站点的规则。")
        path = parsed.path
        for prefix in sorted(record["routes"], key=len, reverse=True):
            if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
                path = record["routes"][prefix] + path[len(prefix):]
                break
        return record["origin"] + path + ("?" + parsed.query if parsed.query else "")

    def page(self, site, url, content):
        """Normalize known public HTML for existing parsers. No script, wildcard or free-form replace."""
        if site not in _HTML_SITES or site not in self.overrides or not url.startswith(self.origin(site) + "/"):
            return content
        data = self.overrides[site]
        markers = {new: old for old, new in data.get("markers", {}).items()}
        inbound = {new: old for old, new in data["routes"].items()}
        if not markers and not inbound:
            return content
        prefixes = sorted(inbound, key=len, reverse=True)

        def attr(match):
            raw = match["value"]
            if match["name"].lower() == "href":
                path = raw.removeprefix(data["origin"]) if raw.startswith(data["origin"] + "/") else raw
                if not public_path(path):
                    return match[0]
                for prefix in prefixes:
                    if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
                        value = inbound[prefix] + path[len(prefix):]
                        break
                else:
                    return match[0]
            else:
                value = " ".join(markers.get(token, token) for token in raw.split(" "))
                if raw == value:
                    return match[0]
            return match["prefix"] + match["q"] + value + match["q"]

        return _TAG.sub(lambda tag: _ATTR.sub(attr, tag[0]), content)

    def generated(self, url, allowed):
        site = self.match(url, allowed)
        return self.url(site, url) if site else url

    def asset(self, url):
        """Only stable public artwork. Do not transplant signed or account-bound media."""
        if not self.overrides or "?" in url or "#" in url or not url.lower().endswith(
                (".webp", ".jpg", ".jpeg", ".png", ".avif", ".gif")):
            return url
        site = self.match(url, self.overrides)
        if (not site or not url.startswith(DEFAULTS[site]["origin"] + "/")
                or site.startswith("gfriends") and "/gfriends/" not in url):
            return url
        return self.url(site, url)

    def client_options(self, site, url, options, *, rewrite_paths=False):
        """Bind a new public client to the reviewed host, without carrying a previous cookie jar."""
        if not self.match(url, (site,)):
            return options
        import httpx
        from server.media import image_proxy
        target = self.origin(site)

        def guard(request):
            raw = str(request.url)
            if ((raw != target and not raw.startswith(target + "/")) or request.url.userinfo or
                    any(k in request.headers for k in ("authorization", "x-api-key", "api-key", "x-emby-token"))):
                raise httpx.RequestError("站点目标已变化，请重新核对。", request=request)
            if rewrite_paths:
                request.url = httpx.URL(self.url(site, raw))
            if not image_proxy.is_safe_public_url(str(request.url), fail_closed_on_dns=True)[0]:
                raise httpx.RequestError("未能核对公开站点。", request=request)

        result = dict(options, follow_redirects=False, trust_env=False, event_hooks={"request": [guard]})
        if "cookies" in result and not isinstance(result["cookies"], dict):
            result.pop("cookies")
        return result

    def domains(self, site, values):
        if site not in self.overrides or site not in DEFAULTS:
            return values
        old = DEFAULTS[site]["origin"]
        return list(dict.fromkeys(self.origin(site) if url.rstrip("/") == old else url for url in values))


EMPTY = SiteSnapshot(MappingProxyType({}), 0)


def sites(owner=None) -> SiteSnapshot:
    """Bindings live on the application DB and its shared proxy router, never on process globals."""
    return getattr(getattr(owner, "site_rules", None), "snapshot", EMPTY)
