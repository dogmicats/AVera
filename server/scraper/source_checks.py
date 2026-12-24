"""Validate source evidence before selecting fields, including legacy cache hits."""
import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit


def portrait_asset(url):
    return bool(re.search(r"/(?:actjpgs|actors?|actress(?:es)?|avatars?|profile|portrait|icons?)/",
                          unquote(str(url or "")).lower()))


def cover_variant(url):
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return url
    if host.endswith((".dmm.co.jp", ".dmm.com")):
        return re.sub(r"(?<=\d)ps\.jpg(?=[?#]|$)", "pl.jpg", url, flags=re.I)
    return url


def risky_plot(text, title, key):
    if not text or text.strip() == title.strip() or (len(text.strip()) < 60 and re.search(r"(?:…|\.{3})\s*$", text)):
        return True
    # Retail title cards are sometimes extracted as a synopsis from related items.
    # Require both the distinctive bonus marker and title-like, short text.
    if (len(text.strip()) <= 180 and text.strip() != title.strip()
            and not re.search(r"[。！？\n]", text)
            and re.search(r"(?:附赠仅限\s*MGS|MGS\s*だけのおまけ映像)", text, re.I)):
        return True
    if "VR" not in title.upper() and (re.search(r"(?:【\s*VR\s*】|\[\s*VR\s*\]|\bVR\s*(?:版|専用|作品|対応|動画))", text, re.I) or text.lstrip().upper().startswith("VR")):
        return True
    return any(x.replace("-", "") != key.upper().replace("-", "") for x in
               re.findall(r"(?<![A-Z0-9])[A-Z]{2,8}-[0-9]{2,6}(?![A-Z0-9])", text.upper()))


class Synopsis(HTMLParser):
    """Only a labelled synopsis block can supply the description. Never guess from grid order."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        name = " ".join(props.get(k) or "" for k in ("id", "class", "itemprop")).lower()
        parent = self.stack[-1][1] if self.stack else None
        if tag in ("script", "style", "nav", "aside", "footer") or re.search(
                r"related|recommend|adsby|comment|sidebar|advert|similar|suggest", name):
            parent = False
        elif parent is None and re.search(r"(?:^|[\s_-])(description|synopsis|plot|story)(?:$|[\s_-])", name):
            parent = []
            self.blocks.append(parent)
        if tag not in ("img", "br", "meta", "input", "link", "hr", "source", "wbr", "area", "embed"):
            self.stack.append((tag, parent))

    def handle_endtag(self, tag):
        for idx in range(len(self.stack)-1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                break

    def handle_data(self, data):
        if self.stack and isinstance(self.stack[-1][1], list):
            self.stack[-1][1].append(data.strip())


class _Jav321Main(HTMLParser):
    """Collect only full-width rows from the first movie panel body."""
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.panel = None
        self.finished = False
        self.capture = None
        self.ignored = 0
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "div":
            self.depth += 1
            if self.panel is None and not self.finished and "panel-body" in classes:
                self.panel = self.depth
            elif self.panel is not None and "col-md-12" in classes and self.depth == self.panel + 2:
                self.capture = self.depth
                self.blocks.append([])
        if self.capture is not None and tag in ("script", "video", "ins", "style"):
            self.ignored += 1

    def handle_endtag(self, tag):
        if self.capture is not None and tag in ("script", "video", "ins", "style") and self.ignored:
            self.ignored -= 1
        if tag == "div":
            if self.capture == self.depth:
                self.capture = None
            if self.panel == self.depth:
                self.panel = None
                self.finished = True
            self.depth -= 1

    def handle_data(self, text):
        if self.capture is not None and not self.ignored:
            self.blocks[-1].append(text)


class _FirstPanel(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.depth = 0
        self.panel = None
        self.finished = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            self.depth += 1
            if not self.finished and self.panel is None and "panel-body" in (dict(attrs).get("class") or "").split():
                self.panel = self.depth
        if self.panel is not None:
            self.parts.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        if self.panel is not None:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.panel is not None:
            self.parts.append(f"</{tag}>")
        if tag == "div":
            if self.panel == self.depth:
                self.panel = None
                self.finished = True
            self.depth -= 1

    def handle_data(self, data):
        if self.panel is not None:
            self.parts.append(data)

    def handle_entityref(self, name):
        if self.panel is not None:
            self.parts.append(f"&{name};")


def jav321_main_html(html):
    parser = _FirstPanel()
    parser.feed(html)
    return "".join(parser.parts)


def jav321_plot(html, title, key):
    main = jav321_main_html(html)
    parser = _Jav321Main()
    parser.feed(main)
    blocks = [" ".join(" ".join(b).split()) for b in parser.blocks]
    labelled = Synopsis()
    labelled.feed(main or html)
    blocks.extend(" ".join(filter(None, b)) for b in labelled.blocks)
    for value in blocks:
        value = re.split(r"\u203b\s*\u914d\u4fe1\u65b9\u6cd5\u306b\u3088\u3063\u3066|\u7279\u96c6\s*[\uff1a:]", value, maxsplit=1)[0].strip()
        if len(value) >= 18 and not risky_plot(value, title, key):
            return value
    return ""



def structured_plot(html, title, key):
    """A related movie's description must not become this movie's synopsis."""
    compact = lambda x: re.sub(r"[-\s_]", "", str(x)).upper()
    for script in re.findall(r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
                             html, re.I | re.S):
        try:
            root = json.loads(script)
        except (ValueError, RecursionError):
            continue
        nodes = root if isinstance(root, list) else [root]
        if isinstance(root, dict) and isinstance(root.get("@graph"), list):
            nodes = root["@graph"]
        for node in nodes:
            if not isinstance(node, dict) or node.get("@type") not in ("Movie", "VideoObject", "Product"):
                continue
            ids = [compact(node[k]) for k in ("sku", "identifier", "productID") if isinstance(node.get(k), str)]
            text = node.get("description")
            if (set(ids) == {compact(key)} and isinstance(text, str) and 24 <= len(text) <= 12000
                    and "<" not in text and not risky_plot(text.strip(), title, key)):
                return text.strip()
    return ""


def retail_title(title):
    """Keep the untouched sale title in raw evidence. Never strip edition/VR markers."""
    text = re.sub(r"^【FANZA限定】\s*", "", title, flags=re.I)
    if text == title:
        return title
    text = re.sub(r"(?<=[。！!？?])\s*(?:生写真(?:与|和|＆|&|と)(?:内裤套装|パンティーセット))\s*$", "", text)
    return text.strip() or title


def safe_facts(data, key):
    """Only automatic evidence passes here, never manual overrides."""
    if not data:
        return data
    data = dict(data)
    title = str(data.get("title") or "")
    original = str(data.get("original_title") or "")
    if data.get("plot") and risky_plot(str(data["plot"]), original if "VR" in original.upper() else title, key):
        data.pop("plot")
    if title:
        data["title"] = retail_title(title)
    return data


def review_display(data, row, key):
    """Read-only correction, before personal overrides. Keep disputed text for review."""
    try:
        locked = json.loads(row.get("locked_fields_json") or "[]")
    except (ValueError, TypeError):
        return
    if not isinstance(locked, list) or not all(isinstance(k, str) for k in locked):
        return
    title = row.get("title") or ""
    if "title" not in locked and retail_title(title) != title:
        for field in ("title", "display_title"):
            if data.get(field) == title:
                data[field] = retail_title(title)
    plot = row.get("plot") or ""
    if ("plot" not in locked and plot.startswith("【VR】")
            and "VR" not in (title + (row.get("original_title") or "")).upper()):
        data["plot_review"] = {"reason": "简介标注 VR，与标题不符，需核对版本。", "original": plot}
        data["plot"] = ""
