"""Secondary public evidence. Keep publication covers separate from personal avatars."""
import html
import json
import re
import time
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

import httpx
from PIL import Image, ImageChops, ImageStat

from server.ingest import cn_identity
from server.ingest.cn_directory import eligible, get, put

ENABLED = "cn_public_portraits_enabled"
INDEX = "cn_public_portraits_v1"
DAY = 86400
# Only editorially reviewed tags of bundled subjects. Never interpolate a library
# name, a user alias, or a search term into a request to a gallery.
TAGS = frozenset(("小桃酱", "白菜妹妹", "米胡桃", "鸡教练", "小鸟酱", "冉冉学姐", "Cola酱",
                  "柚子猫", "nana_taipei", "锅锅酱"))
GALLERY = {
    "娜美妖姬": ("na-mei-yao-ji", "娜美妖姬", "nameiyaoji"),
    "鱼子酱": ("yu-zi-jiang-fish", "鱼子酱fish", "yu-zi-jiang-fish"),
}
ALBUM = "https://www.tujianshe.com/"
ART = "https://tujianshe.com"
SITE = "https://gdemot.com/"
MEDIA = "https://www.loloimg.space/"
DIRECTORIES = (
    ("https://onlyfinds.com/", "https://pub-211cb22c313f45c68a987771d555b671.r2.dev/creators/{}/avatar.webp"),
    ("https://www.onlyseeka.com/creators/", "https://rfxhboazizatwgiu.public.blob.vercel-storage.com/avatars/{}.jpg"),
)

FIXED_HOSTS = frozenset(urlsplit(u).netloc for u in (SITE, MEDIA, ALBUM, ART, *(url for pair in DIRECTORIES for url in pair)))


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = set()
        self.meta = set()
        self.captions = set()
        self.titles = set()
        self.people = []
        self.json_ld = False

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "img":
            self.images.add((d.get("src") or "", d.get("title") or ""))
            self.captions.add((d.get("src") or "", d.get("alt") or ""))
        if tag == "meta" and d.get("property") == "og:title":
            self.titles.add(d.get("content") or "")
        if tag == "meta" and d.get("property") == "og:image":
            self.meta.add(d.get("content") or "")
        if tag == "script":
            self.json_ld = d.get("type") == "application/ld+json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.json_ld = False

    def handle_data(self, data):
        if not self.json_ld or len(data) > 131072:
            return
        try:
            nodes = [json.loads(data)]
        except (ValueError, RecursionError):
            return
        while nodes:
            obj = nodes.pop()
            if isinstance(obj, list):
                nodes.extend(obj)
            elif isinstance(obj, dict):
                if obj.get("@type") == "Person":
                    self.people.append(obj)
                nodes.extend(obj.get(k) for k in ("@graph", "mainEntity"))


def _catalog(raw, name):
    """Only a repeated, single-subject editorial cover, never a cast credit."""
    if name not in TAGS or b"<!DOCTYPE" in raw.upper() or b"\x00" in raw:
        return ""
    root = ET.fromstring(raw)
    uses = defaultdict(set)
    for item in root.findall("./channel/item")[:12]:
        title = html.unescape(item.findtext("title") or "")
        link = item.findtext("link") or ""
        categories = {node.text or "" for node in item.findall("category")}
        if (not link.startswith(SITE) or name not in categories or name not in title or not eligible(title)
                or re.search(r"多人|多位|合集群|联动|合拍|合作|同框|[、&＋+]|私购|换脸|未成年|偷拍|泄露", title)
                or any(s != name and (s in categories or s in title) for s in TAGS)):
            continue
        page = _Tags()
        page.feed(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        for src, caption in page.images:
            if not caption.startswith(title) or not src.startswith(MEDIA):
                continue
            path = unquote(src[len(MEDIA):])
            match = re.fullmatch(r"([^/]+)/([A-Za-z0-9_-]{1,100}\.(?:webp|jpe?g|png))", path, re.I)
            if match and match[1].casefold() == name.casefold():
                uses[MEDIA + quote(path)].add(link.split("?")[0])
    return next((url for url in sorted(uses) if len(uses[url]) >= 2), "")


def _album(raw, subject):
    # Only an explicitly captioned lead image from the named collection.
    _, credit, prefix = GALLERY[subject]
    page = _Tags()
    page.feed(raw.decode("utf-8"))
    if len(page.titles) != 1 or len(page.meta) != 1:
        return ""
    title = next(iter(page.titles))
    url = next(iter(page.meta))
    if not url.startswith(ART + "/") or not eligible(title):
        return ""
    path = url[len(ART):]
    if not re.fullmatch(r"/wp-content/uploads/20\d\d/\d\d/" + re.escape(prefix)
                        + r"_[a-zA-Z0-9_-]{1,90}\.(?:jpg|jpeg|webp|png)", path):
        return ""
    captions = {c for src, c in page.captions if src in (path, url)}
    if len(captions) != 1:
        return ""
    for s in (title, next(iter(captions))):
        if (not re.match(re.escape(credit) + r"\s*(?:写真|角色|cosplay)", s, re.I)
                or re.search(r"合作|同框|联动|换脸|多人|[、&＋+]", s)):
            return ""
    return url


def _profile(raw, handle, template):
    if not re.fullmatch("[a-z0-9_]{4,30}", handle):
        return ""
    page = _Tags()
    text = raw.decode("utf-8")
    page.feed(text)
    title = re.search(r"<title[^>]*>([^<]{1,240})</title>", text, re.I)
    url = template.format(handle)
    if (not title or not re.search(r"@" + handle + r"(?![a-z0-9_])", title[1], re.I)
            or not eligible(title[1]) or page.meta != {url}):
        return ""
    if len(page.people) != 1:
        return ""
    person = page.people[0]
    image = person.get("image")
    if isinstance(image, dict):
        image = image.get("url")
    links = person.get("sameAs")
    if image != url or not isinstance(links, list):
        return ""
    accounts = {s.lower().rstrip("/").replace("https://www.", "https://") for s in links
                if isinstance(s, str) and re.match(r"https://(?:www\.)?onlyfans\.com/", s, re.I)}
    return url if accounts == {"https://onlyfans.com/" + handle} else ""


def _same_picture(a, b):
    # Compare the actual artwork across re-encodes. Never use face similarity.
    from server.domains.creator_visuals import _dhash
    with Image.open(a) as left, Image.open(b) as right:
        if abs(left.width * right.height / (left.height * right.width) - 1) > .02:
            return False
        left, right = (im.convert("RGB").resize((64, 64), Image.Resampling.LANCZOS) for im in (left, right))
        return (max(ImageStat.Stat(left).stddev) > 18 and (_dhash(left) ^ _dhash(right)).bit_count() <= 3
                and max(ImageStat.Stat(ImageChops.difference(left, right)).mean) <= 6)


def _targets(conn):
    from server.domains.creators import load_cn_creators_seed
    seeds = {s["canonical_name"]: s for s in load_cn_creators_seed() if s["canonical_name"] in TAGS or s["canonical_name"] in GALLERY}
    for row in conn.execute("SELECT * FROM creator_discover_entries WHERE source_kind='curated' "
                            "AND source_plugin='' AND dismissed=0 AND kind!='cn_studio'"):
        seed = seeds.get(row["canonical_name"])
        if (seed and row["platform"] == seed["platform"] and row["kind"] == seed["kind"]
                and json.loads(row["handles_json"]) == seed["handles"]):
            name = seed["canonical_name"]
            if name in GALLERY and GALLERY[name][1] not in {v.casefold() for v in (name, *seed["aliases"])}:
                continue
            yield row, "cover", name
    for row, (handle, xid, fan, _) in cn_identity._candidates(conn):
        if not xid and not fan:
            yield row, "avatar", handle


def _resolve(service, kind, subject, owner, check):
    def body(url):
        check()
        status, _, raw = service._fetch(url, 1024 * 1024)
        if status in (404, 410):
            return b""
        if status != 200:
            raise OSError()
        return raw

    if kind == "cover" and subject in GALLERY:
        urls = [_album(body(ALBUM + GALLERY[subject][0] + "/"), subject)]
    elif kind == "cover":
        raw = body(SITE + "tag/" + quote(subject).lower() + "/feed/")
        urls = [_catalog(raw, subject) if raw else ""]
    else:
        urls = []
        for site, template in DIRECTORIES:
            url = _profile(body(site + subject), subject, template)
            if not url:
                return ""
            urls.append(url)
    if not all(urls):
        return ""
    photos = []
    for url in urls:
        check()
        photo = service._cache_candidate(url, False, set(), owner=owner)
        if not photo:
            raise OSError()
        photos.append(photo[0])
    if kind == "avatar" and not _same_picture(*(service.cached_path(p) for p in photos)):
        return ""
    return photos[0]


def pictures(conn, service, profiles):
    from server.domains.creator_visuals import qualified_image
    if not service or not get(conn, ENABLED, False):
        return {}
    allowed = {p["canonical_key"] for p in profiles}
    results = {}
    for entry in get(conn, INDEX, {}).get("entries", []):
        key = entry["key"]
        if key not in allowed or entry["checked"] < time.time() - 7 * DAY:
            continue
        row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                           (key,)).fetchone()
        if (row and not service._locked(row) and cn_identity._rev(row) == entry["revision"]
                and qualified_image(entry["image"], "directory:" + key) and service.cached_path(entry["image"])):
            results[key] = (entry["kind"], entry["image"])
    return results


def refresh(db, service, *, clock=time.time, stop=lambda: False):
    now = int(clock())
    with db.user_db() as conn:
        if not get(conn, ENABLED, False):
            return {"state": "off"}
        old = get(conn, INDEX, {})
        if now - old.get("attempt", 0) < 3600:
            return {"state": "cooldown"}
        targets = {r["canonical_key"]: (r, k, s) for r, k, s in _targets(conn) if not service._locked(r)}
        primary = cn_identity.image_map(conn, service, [v[0] for v in targets.values()])

    def check():
        if stop():
            raise InterruptedError()
        with db.user_db() as conn:
            if not get(conn, ENABLED, False):
                raise InterruptedError()

    cached = {e["key"]: e for e in old.get("entries", []) if e["key"] in targets
              and cn_identity._rev(targets[e["key"]][0]) == e["revision"] and e["checked"] >= now - 7 * DAY}
    attempts = {k: v for k, v in old.get("checks", {}).items() if k in targets}
    budget = 14
    for key in sorted(targets, key=lambda k: attempts.get(k, 0)):
        if not budget:
            break
        if key in primary or attempts.get(key, 0) > now - DAY:
            continue
        row, kind, subject = targets[key]
        budget -= 1
        attempts[key] = now
        try:
            url = _resolve(service, kind, subject, "directory:" + key, check)
            if url:
                cached[key] = dict(key=key, revision=cn_identity._rev(row), kind=kind, image=url, checked=now)
            else:
                cached.pop(key, None)
        except InterruptedError:
            return {"state": "paused"}
        except (ValueError, OSError, LookupError, ET.ParseError, httpx.HTTPError):
            continue
    if stop():
        return {"state": "paused"}
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not get(conn, ENABLED, False) or get(conn, INDEX, {}) != old:
            return {"state": "superseded"}
        current = {r["canonical_key"]: cn_identity._rev(r) for r, _, _ in _targets(conn) if not service._locked(r)}
        entries = [e for k, e in cached.items() if current.get(k) == e["revision"]][:200]
        put(conn, INDEX, dict(attempt=now, checks=attempts, entries=entries))
    return {"state": "updated", "confirmed": len(entries)}
