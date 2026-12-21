"""Validate source evidence before selecting fields, including legacy cache hits."""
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
    if not text or text.strip() == title.strip() or re.search(r"(?:…|\.{3})\s*$", text):
        return True
    if "VR" in text.upper() and "VR" not in title.upper():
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


def jav321_plot(html, title, key):
    parser = Synopsis()
    parser.feed(html)
    parser.close()
    blocks = [" ".join(filter(None, block)) for block in parser.blocks]
    return next((v for v in blocks if len(v) >= 18 and not risky_plot(v, title, key)), "")



def structured_plot(html, title, key):
    """A related movie's description must not become this movie's synopsis."""
    import json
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
