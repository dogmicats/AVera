"""Public series metadata. Never execute page scripts, infer a player URL or fetch media."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser

from server.ai.vision import public_fetch


@dataclass(frozen=True)
class Board:
    name: str
    origin: str
    path: str
    detail: str = ""
    grid: str = ""
    next_path: str = ""
    movable_detail: bool = False


_VOD_DETAIL = r"/vod/detail/id/([1-9]\d{0,9})\.html"

# Keep site-specific markup and URL patterns here. No site address comes from a client.
BOARDS = {
    "ai": Board("91 成人短剧", "https://www.ysttv.com", "/biaoqian/aichengrenduanju/",
                r"/duanju/([1-9]\d{0,9})-[a-zA-Z0-9-]{1,210}/", "ep-grid",
                "/biaoqian/aichengrenduanju/page/{page}/", movable_detail=True),
    # This site's next link repeats page one. Do not advertise it.
    "recent": Board("红果成人短剧", "https://hongguopian.com", "/label/recent.html",
                    _VOD_DETAIL, "wk-ep-grid"),
    "net": Board("Netflav 短剧", "https://appnetflav.com", "/vod/type/id/2.html",
                 _VOD_DETAIL, "episode-list", "/vod/show/id/2/page/{page}.html"),
    "happ": Board("红果 AI 专栏", "https://apphongguo.com", "/vod/type/id/25.html",
                  _VOD_DETAIL, "play-episode-grid", "/vod/show/id/25/page/{page}.html"),
    "calendar": Board("黄果更新表", "https://www.hgdjweb.com.cn", "/schedule/"),
    "charts": Board("黄果推荐榜", "https://www.hgdjweb.com.cn", "/charts/"),
}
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
        if tag in _VOID:
            return
        self.count += 1
        if self.count > 14000 or len(self.stack) >= 60:
            raise Unavailable("来源页面过大，稍后再试。")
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


def _cards(doc, source):
    if source == "ai":
        if "AI成人短剧" not in doc.label("h1"):
            return
        for el in doc.find("a", "card"):
            if not el.label("div", "meta").startswith("成人短剧"):
                continue
            yield el.label("h3"), el.attrs.get("href", ""), el.label("span", "eps-flag"), 0
    elif source == "recent":
        if "最近更新" not in doc.label("h1"):
            return
        for el in doc.find("article", "film-card"):
            heading = el.first("h3")
            anchor = heading.first("a") if heading else None
            meta = el.label("p", "wk-wide-m").split("·")
            if anchor and len(meta) > 1 and "AI短" in meta[0]:
                yield anchor.text(), anchor.attrs.get("href", ""), meta[1].strip(), 0
    elif source == "net":
        if doc.label("h1") != "NetflavAI成人短剧":
            return
        for el in doc.find("article", "film-card"):
            heading = el.first("h3", "film-title")
            anchor = heading.first("a") if heading else None
            meta = el.first("div", "film-meta")
            if anchor and meta and any(a.attrs.get("href") == BOARDS[source].path for a in meta.find("a")):
                yield anchor.text(), anchor.attrs.get("href", ""), el.label("span", "poster-label"), 0
    elif source == "happ":
        if doc.label("h1") != "红果AI成人短剧":
            return
        for el in doc.find("a", "drama-data-card"):
            if "AI短" in el.label("span", "drama-tags"):
                yield el.label("h3"), el.attrs.get("href", ""), el.label("span", "drama-episodes"), 0
    elif source == "calendar":
        for el in doc.find("article", "poster"):
            yield el.label("h3"), "", el.label("span", "episode"), 0
    elif source == "charts":
        for listing in doc.find("ol", "ranking-board"):
            for el in listing.find("li"):
                rank = el.label("strong")
                if re.fullmatch(r"\d{1,3}", rank):
                    yield el.label("h3"), "", el.label("small"), int(rank)


class DirectoryPage(list):
    """Only a verified next-page link may extend the fixed public directory."""
    def __init__(self, records, next_page):
        super().__init__(records)
        self.next_page = next_page


def _older_path(source, page):
    template = BOARDS[source].next_path
    if not template or type(page) is not int or not 2 <= page <= MAX_PAGES:
        raise Unavailable("这个来源暂时没有更多可查的页面。")
    return template.format(page=page)


def parse_board(source, data, *, page=1):
    board = BOARDS[source]
    items = {}
    doc = _page(data)
    for name, path, progress, rank in _cards(doc, source):
        title = _name(name)
        if not title or len(title) > 96 or _UNSUITABLE.search(title):
            continue
        identity = ""
        if board.detail:
            match = re.fullmatch(board.detail, path)
            if not match:
                continue
            identity = match[1]
        # A reused ID or a similarly named work in another season/source must not steal a follow.
        key = hashlib.sha256(f"{source}:{identity}:{title.casefold()}".encode()).hexdigest()[:24]
        count = _total(progress)
        if not count and not board.detail:
            continue
        items.setdefault(key, dict(key=key, source=source, title=title, path=path, reported=count,
                                   rank=rank, complete=bool(re.search(r"已完结|全\s*\d+\s*集|全集", progress))))
        if len(items) == MAX_PER_BOARD:
            break
    if not items:
        raise Unavailable("这次没有读到可核对的短剧，稍后可再查。")
    next_page = 0
    if board.next_path and page < MAX_PAGES:
        expected = _older_path(source, page + 1)
        if any(el.attrs.get("href") == expected and "下一页" in el.text() for el in doc.find("a")):
            next_page = page + 1
    return DirectoryPage(items.values(), next_page)


def fetch_older(router, source, page):
    path = _older_path(source, page)
    return parse_board(source, _fetch(router, BOARDS[source].origin + path), page=page)


def fetch_board(router, source):
    board = BOARDS[source]
    return parse_board(source, _fetch(router, board.origin + board.path))


def parse_episodes(series, data):
    source, path = series["source"], series["path"]
    board = BOARDS[source]
    match = re.fullmatch(board.detail, path) if board.detail else None
    if not match:
        raise Unavailable("这个来源只提供榜单。")
    doc = _page(data)
    if _name(doc.label("h1")).casefold() != _name(series["title"]).casefold():
        raise Unavailable("剧目名称有变化，暂不合并，请到来源页核对。")
    grid = doc.first("div", board.grid)
    numbered = {}
    paths = set()
    if grid:
        for anchor in grid.find("a"):
            # The player index is often an ordinal. After a missing episode it differs from the label.
            label = re.fullmatch(r"(?:第\s*)?0{0,3}([1-9]\d{0,3})(?:\s*集)?", anchor.text())
            href = anchor.attrs.get("href", "")
            if not label:
                continue
            number = int(label[1])
            advertised = _total(anchor.attrs.get("title", ""))
            if advertised and advertised != number:
                continue
            if source == "ai":
                if href != f"{path}{number}/":
                    continue
            elif not re.fullmatch(rf"/vod/play/id/{match[1]}/sid/1/nid/[1-9]\d{{0,3}}\.html", href):
                continue
            if number in numbered and numbered[number] == href:
                continue
            if number in numbered or href in paths or len(numbered) >= MAX_EPISODES:
                raise Unavailable("分集标记不完整，请到来源页核对。")
            numbered[number] = href
            paths.add(href)
    if not numbered:
        raise Unavailable("来源暂未列出可核对的分集，稍后可再查。")
    return [{"number": n, "page_url": board.origin + numbered[n]} for n in sorted(numbered)]


def detail_board(series):
    """A historical follow can outlive its provider or its permitted URL format."""
    board = BOARDS.get(series["source"])
    if board and board.detail and re.fullmatch(board.detail, series["path"]):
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
                and re.fullmatch(board.detail, fresh["path"])[1] == re.fullmatch(board.detail, series["path"])[1]):
            return fresh
    return series
