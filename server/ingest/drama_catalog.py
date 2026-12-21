"""Public series metadata. Never execute scripts, infer a player URL or request video."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from html.parser import HTMLParser

from server.ai.vision import public_fetch
from server.plugins.site_adapters import DEFAULTS, origin_allowed, public_path


@dataclass(frozen=True)
class Board:
    name: str
    origin: str
    path: str
    detail: str
    grid: str
    next_path: str
    movable_detail: bool
    rule: dict
    episode: str


def _pattern(template):
    rx = re.escape(template)
    for name, value in (("id", r"[1-9]\d{0,9}"), ("slug", "[a-zA-Z0-9-]{1,210}"),
                        ("episode", r"[1-9]\d{0,3}"), ("index", r"[1-9]\d{0,3}")):
        rx = rx.replace(re.escape("{" + name + "}"), f"(?P<{name}>{value})")
    return rx


def compile_board(spec):
    rule = spec["board"]
    return Board(spec["name"], spec["origin"], rule["path"], _pattern(rule.get("detail", "")),
                 rule.get("grid", ""), rule.get("next", ""), rule["layout"] == "slug", rule,
                 _pattern(rule.get("episode", "")))


BOARDS = {k[6:]: compile_board(v) for k, v in DEFAULTS.items() if k.startswith("drama.")}
_current = ContextVar("catalogue_snapshot", default=None)


def boards():
    view = _current.get()
    return BOARDS if view is None else view


@contextmanager
def using(overrides):
    """A preview, worker or second AVera instance cannot mutate another request's board definitions."""
    view = BOARDS.copy()
    for site, value in overrides.items():
        if site.startswith("drama."):
            if value is None:
                view.pop(site[6:], None)
            else:
                view[site[6:]] = compile_board(value)
    token = _current.set(view)
    try:
        yield
    finally:
        _current.reset(token)


MAX_EPISODES = 500
MAX_PER_BOARD = 60
MAX_PAGES = 8
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIP = frozenset("script style noscript svg iframe video audio template".split())
_UNSUITABLE = re.compile(
    r"未成年|幼[女童儿]|小学生|初中|高中|中学生|高[一二三]|初[一二三]学生|未满.{0,2}18|"
    r"萝莉|正太|儿童|小女孩|小男孩|(?:^|\D)(?:[1-9]|1[0-7])\s*[岁歲]|"
    r"下载|扫码|領取|领取|https?://|www\.|加群|加[微群]|[<>\\\x00-\x1f\u202a-\u202e\u2066-\u2069]", re.I
)


class Unavailable(ValueError):
    """Messages are fixed local text suitable for users."""


class _Node:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def find(self, tag, cls=""):
        for obj in self.children:
            if not isinstance(obj, str):
                if obj.tag == tag and (not cls or cls in obj.attrs.get("class", "").split()):
                    yield obj
                yield from obj.find(tag, cls)

    def first(self, tag, cls=""):
        return next(self.find(tag, cls), None)

    def text(self):
        return " ".join(" ".join(x if isinstance(x, str) else x.text() for x in self.children).split())

    def label(self, tag, cls=""):
        el = self.first(tag, cls)
        return el.text() if el else ""


class _Listing(HTMLParser):
    """A small bounded tree, sufficient for lists, titles and episode selectors."""
    def __init__(self):
        super().__init__()
        self.root = _Node("root")
        self.stack = [self.root]
        self.count = 0

    def handle_starttag(self, tag, attrs):
        if tag in _VOID and tag not in ("img", "source"):
            return
        self.count += 1
        if self.count > 14000 or len(self.stack) >= 60:
            raise Unavailable("来源页面过大，稍后再试。")
        if tag == "img" or (tag == "source" and self.stack[-1].tag == "picture"):
            keep = ("data-src", "data-original", "data-lazy-src", "src", "data-srcset", "srcset")
            self.stack[-1].children.append(_Node("img", ((k, v or "") for k, v in attrs if k in keep)))
            return
        if tag == "source":
            return
        node = _Node(tag, ((k, v or "") for k, v in attrs if k in ("href", "title", "class")))
        if tag not in _SKIP:
            self.stack[-1].children.append(node)
        self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data.strip() and self.stack[-1].tag not in _SKIP:
            self.stack[-1].children.append(data.strip())


def _page(data):
    doc = _Listing()
    doc.feed(data.decode("utf-8-sig"))
    doc.close()
    return doc.root


def _fetch(router, url):
    code, headers, data = public_fetch(
        router, url, limit=1_000_000, timeout=6.0, follow_redirects=False,
        headers={"User-Agent": "AVera/0.3 (+https://github.com/dogmicats/AVera)", "Accept": "text/html"},
    )
    if code in (404, 410):
        raise Unavailable("原站找不到这个页面，地址可能已变。")
    if 300 <= code < 400:
        raise Unavailable("原站要求跳转，尚未确认新地址。")
    if code == 429:
        raise Unavailable("原站暂时限制访问，请稍后再试。")
    if code != 200 or "text/html" not in headers.get("content-type", "").lower():
        raise Unavailable("暂时读不到公开页面，稍后可再查。")
    return data


def _name(text):
    return unicodedata.normalize("NFKC", text.strip().strip("《》").strip())


def _total(text):
    n = re.search(r"(?<!\d)0{0,3}([1-9]\d{0,3})\s*集", text)
    return int(n[1]) if n else 0


def _node(selector):
    tag, _, cls = selector.partition(".")
    return tag, cls


def _href(board, anchor):
    raw = anchor.attrs.get("href") or ""
    if board.rule.get("absolute_links") and raw.startswith(board.origin + "/"):
        raw = raw[len(board.origin):]
    return raw if public_path(raw) else ""


def _select(element, rule, field):
    found = element.first(*_node(rule[field]))
    secondary = rule.get(field + "_fallback")
    return element.first(*_node(secondary)) if found is None and secondary else found


def _image_candidates(image):
    for name in ("data-src", "data-original", "data-lazy-src", "src"):
        yield image.attrs.get(name, "").strip()
    for name in ("data-srcset", "srcset"):
        variants = []
        for option in image.attrs.get(name, "")[:8192].split(",")[:10]:
            parts = option.strip().split()
            if len(parts) == 2 and re.fullmatch(r"[1-9][0-9]{0,3}w", parts[1]):
                variants.append((abs(int(parts[1][:-1]) - 512), parts[0]))
            elif len(parts) == 2 and re.fullmatch(r"[123]x", parts[1]):
                variants.append((int(parts[1][0]), parts[0]))
        for _, candidate in sorted(variants):
            yield candidate


def _cover_options(board, card, unlisted=None):
    # Only images in this exact card are candidates. An expiring query stays in memory.
    allowed = (board.origin, *board.rule.get("cover_origins", ()))
    for image in card.find("img"):
        options = []
        for raw in _image_candidates(image):
            if not raw or len(raw) > 2048 or re.search(r"[\\\s\x00-\x1f\x7f]", raw):
                continue
            try:
                url = urlsplit(urljoin(board.origin + board.path, raw))
            except ValueError:
                continue
            origin = "https://" + url.netloc
            if (url.scheme == "https" and not url.fragment and re.search(r"\.(?:jpe?g|png|webp)$", url.path, re.I)
                    and not re.search(r"(?:^|/)(?:logo|icon|placeholder|loading|default|no[-_]?image)\.", url.path, re.I)):
                if origin not in allowed:
                    # Suggestions are for a separate, explicit administrator check.
                    # An embedded URL by itself never authorizes network access.
                    if (unlisted is not None and not url.query and origin_allowed(origin)
                            and public_path(url.path) and len(unlisted) < 4):
                        unlisted.setdefault(origin, url.geturl())
                    continue
                if url.geturl() not in options:
                    options.append(url.geturl())
                if len(options) == 2:
                    break
        # A lazy poster and its own responsive image can substitute for
        # each other. Never take a badge, actor or a neighbouring card.
        if options:
            return tuple(options)
    return ()


def _cards(doc, source):
    board = boards()[source]
    r = board.rule
    layout = r["layout"]
    heading = doc.label("h1")
    expected = r.get("heading")
    if expected and (expected not in heading if layout in ("slug", "recent") else expected != heading):
        return
    groups = doc.find(*_node(r["group"])) if "group" in r else (doc,)
    for listing in groups:
        for el in listing.find(*_node(r["card"])):
            title = _select(el, r, "title")
            if not title:
                continue
            marker = _select(el, r, "progress")
            progress = marker.text() if marker else ""
            if layout == "charts":
                rank = el.label(*_node(r["rank"]))
                if re.fullmatch(r"\d{1,3}", rank):
                    yield title.text(), "", progress, int(rank), el
                continue
            if layout == "calendar":
                yield title.text(), "", progress, 0, el
                continue
            meta = el.first(*_node(r["category"]))
            if not meta:
                continue
            if layout == "slug" and not meta.text().startswith(r["label"]):
                continue
            if layout == "column" and r["label"] not in meta.text():
                continue
            if layout == "recent":
                parts = meta.text().split("·")
                if r["label"] not in parts[0]:
                    continue
                if r["progress"] == r["category"]:
                    if len(parts) < 2:
                        continue
                    progress = parts[1].strip()
            if layout == "category" and not any(_href(board, a) == board.path for a in meta.find("a")):
                continue
            anchor = title.first(*_node(r["anchor"])) if "anchor" in r else el
            if anchor:
                yield (anchor.text() if "anchor" in r else title.text()), _href(board, anchor), progress, 0, el


class DirectoryPage(list):
    """Only a verified next-page link may extend the fixed public directory."""
    def __init__(self, records, next_page, covers=None, alternates=None):
        super().__init__(records)
        self.next_page = next_page
        self.alternates = alternates or {}
        self.covers = covers or {}  # list serialization deliberately excludes temporary URLs


def _older_path(source, page):
    template = boards()[source].next_path
    if not template or type(page) is not int or not 2 <= page <= MAX_PAGES:
        raise Unavailable("这个来源暂时没有更多可查的页面。")
    return template.format(page=page)


def parse_board(source, data, *, page=1, suggestions=None):
    board = boards()[source]
    items = {}
    doc = _page(data)
    from server.ingest.discovery_search import theme
    covers, alternates = {}, {}
    for name, path, progress, rank, card in _cards(doc, source):
        title = _name(name)
        if not title or len(title) > 96 or _UNSUITABLE.search(title):
            continue
        identity = ""
        if board.detail:
            match = re.fullmatch(board.detail, path)
            if not match or not public_path(path):
                continue
            identity = match["id"]
        # A reused ID or a similarly named work in another season/source must not steal a follow.
        key = hashlib.sha256(f"{source}:{identity}:{title.casefold()}".encode()).hexdigest()[:24]
        count = _total(progress)
        if not count and not board.detail:
            continue
        items.setdefault(key, dict(key=key, source=source, title=title, path=path, reported=count,
                                   rank=rank, complete=bool(re.search(r"已完结|全\s*\d+\s*集|全集", progress))))
        if theme(card.text()) == "male_romance":
            items[key]["theme"] = "male_romance"
        if key not in covers:
            unlisted = {} if suggestions is not None else None
            if images := _cover_options(board, card, unlisted):
                covers[key] = images[0]
                if len(images) > 1:
                    alternates[key] = images[1]
            elif unlisted:
                for origin, url in unlisted.items():
                    if origin in suggestions or len(suggestions) < 12:
                        suggestions.setdefault(origin, {})[key] = url
        if len(items) == MAX_PER_BOARD:
            break
    if not items:
        raise Unavailable("这次没有读到可核对的短剧，稍后可再查。")
    next_page = 0
    if board.next_path and page < MAX_PAGES:
        expected = _older_path(source, page + 1)
        if any(_href(board, el) == expected and "下一页" in el.text() for el in doc.find("a")):
            next_page = page + 1
    return DirectoryPage((remember(item) for item in items.values()), next_page, covers, alternates)


def fetch_older(router, source, page):
    path = _older_path(source, page)
    return parse_board(source, _fetch(router, boards()[source].origin + path), page=page)


def fetch_board(router, source):
    board = boards()[source]
    return parse_board(source, _fetch(router, board.origin + board.path))


def _slot(board, detail, href, number):
    if not board.episode or not public_path(href):
        return ""
    series = re.fullmatch(board.detail, detail)
    episode = re.fullmatch(board.episode, href)
    if not series or not episode or series.groupdict() != {k: episode.groupdict().get(k) for k in series.groupdict()}:
        return ""
    if board.movable_detail:
        return str(number) if episode["episode"] == str(number) else ""
    return episode["index"]


def remember(series, episodes=()):
    """Persist the source's identity and slot separately, never infer a slot from episode order."""
    board = detail_board(series)
    if not board:
        return series
    match = re.fullmatch(board.detail, series["path"])
    slots = {}
    for ep in episodes:
        path = urlsplit(ep["page_url"]).path
        if slot := _slot(board, series["path"], path, ep["number"]):
            slots[str(ep["number"])] = slot
    return dict(series, locator=match.groupdict(), slots=slots)


def relocate(series):
    """Render a previous locator with the current template, including after an undo."""
    src = series["source"]
    board = boards().get(src)
    if not board or not board.detail:
        return series
    locator = series.get("locator")
    if not locator:
        original = BOARDS.get(src)
        match = original and original.detail and re.fullmatch(original.detail, series["path"])
        if not match:
            return series
        locator = match.groupdict()
    if set(locator) != ({"id", "slug"} if board.movable_detail else {"id"}):
        return series
    path = board.rule["detail"].format_map(locator)
    if public_path(path) and re.fullmatch(board.detail, path):
        return dict(series, path=path)
    return series


def verified_links(series, saved, episodes):
    """The active host is authoritative. Legacy cached absolute URLs never authorize a host."""
    board = detail_board(series)
    if not board:
        return []
    original = BOARDS.get(series["source"])
    detail = re.fullmatch(board.detail, series["path"]).groupdict()
    results = []
    for ep in episodes:
        number = ep["number"]
        slot = saved.get("slots", {}).get(str(number), "")
        if not slot and original:
            try:
                slot = _slot(original, saved["path"], urlsplit(ep["page_url"]).path, number)
            except ValueError:
                slot = ""
        url = ""
        if slot:
            path = board.rule["episode"].format(**detail, index=slot, episode=number)
            if _slot(board, series["path"], path, number):
                url = board.origin + path
        results.append(dict(number=number, page_url=url))
    return results


def parse_episodes(series, data):
    source, path = series["source"], series["path"]
    board = boards()[source]
    match = re.fullmatch(board.detail, path) if board.detail else None
    if not match:
        raise Unavailable("这个来源只提供榜单。")
    doc = _page(data)
    if _name(doc.label("h1")).casefold() != _name(series["title"]).casefold():
        raise Unavailable("剧目名称有变化，已保留上次记录。稍后可重新核对。")
    grid = _select(doc, board.rule, "grid")
    numbered = {}
    paths = set()
    if grid:
        for anchor in grid.find("a"):
            # The player index is often an ordinal. After a missing episode it differs from the label.
            label = re.fullmatch(r"(?:第\s*)?0{0,3}([1-9]\d{0,3})(?:\s*集)?", anchor.text())
            href = _href(board, anchor)
            if not label:
                continue
            number = int(label[1])
            advertised = _total(anchor.attrs.get("title", ""))
            if advertised and advertised != number:
                continue
            if not _slot(board, path, href, number):
                continue
            if number in numbered and numbered[number] == href:
                continue
            if number in numbered or href in paths or len(numbered) >= MAX_EPISODES:
                raise Unavailable("分集标记有冲突，已保留上次记录。稍后可重新核对。")
            numbered[number] = href
            paths.add(href)
    if not numbered:
        raise Unavailable("来源暂未列出可核对的分集，稍后可再查。")
    return [{"number": n, "page_url": board.origin + numbered[n]} for n in sorted(numbered)]


def detail_board(series):
    """A historical follow can outlive its provider or its permitted URL format."""
    board = boards().get(series["source"])
    if board and board.detail and public_path(series["path"]) and re.fullmatch(board.detail, series["path"]):
        return board
    return None


def fetch_episodes(router, series):
    board = detail_board(series)
    if not board:
        raise Unavailable("没有可核对的选集页。")
    return parse_episodes(series, _fetch(router, board.origin + series["path"]))


def refreshed_series(router, series):
    """Resolve a moving slug inside one directory. Never search by title or follow a redirect."""
    board = detail_board(series)
    if not board or not board.movable_detail:
        return series
    try:
        candidates = fetch_board(router, series["source"])
    except Exception:
        # An off-chart title or an unavailable index can still have a working detail page.
        return series
    for fresh in candidates:
        if (fresh["key"] == series["key"] and fresh["source"] == series["source"]
                and _name(fresh["title"]).casefold() == _name(series["title"]).casefold()
                and detail_board(fresh) == board
                and re.fullmatch(board.detail, fresh["path"])["id"] == re.fullmatch(board.detail, series["path"])["id"]):
            return fresh
    return series
