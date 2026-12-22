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
# Legacy mappings remain usable during directory outages. New accounts use the public index.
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


def _catalog(raw, name, *, indexed=False, subjects=(), require_distinct=False):
    """Only a repeated, single-subject editorial cover, never a cast credit."""
    if (not indexed and name not in TAGS) or b"<!DOCTYPE" in raw.upper() or b"\x00" in raw:
        return ""
    root = ET.fromstring(raw)
    uses = defaultdict(dict)
    other_subjects = set(TAGS).union(subjects) - {name}
    for item in root.findall("./channel/item")[:12]:
        title = html.unescape(item.findtext("title") or "")
        link = item.findtext("link") or ""
        categories = {node.text or "" for node in item.findall("category")}
        if (not link.startswith(SITE) or name not in categories or name not in title or not eligible(title)
                or re.search(r"多人|多位|合集群|联动|合拍|合作|同框|[、&＋+]|私购|换脸|未成年|偷拍|泄露", title)
                or any(s in categories or s in title for s in other_subjects)
                or (require_distinct and (not re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", title)
                                          or re.search(r"双人|雙人|搭档|同演|合影|[＆×@]|\b(?:duo|collab)\b", title, re.I)))):
            continue
        page = _Tags()
        page.feed(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        for src, caption in page.images:
            if not caption.startswith(title) or not src.startswith(MEDIA):
                continue
            path = unquote(src[len(MEDIA):])
            match = re.fullmatch(r"([^/]+)/([A-Za-z0-9_-]{1,100}\.(?:webp|jpe?g|png))", path, re.I)
            if match and match[1].casefold() == name.casefold():
                article = urlsplit(link).path.rstrip("/")
                if article:
                    uses[MEDIA + quote(path)][article] = _title_key(title)
    return next((url for url, pages in sorted(uses.items()) if len(pages) >= 2
                 and (not require_distinct or len(set(pages.values())) >= 2)), "")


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


def _public_tags(raw):
    """Only exact links from the fixed public index. No local names go into URLs."""
    indexed = {}
    for slug, label, count in re.findall(
            r'href="https://gdemot\.com/tag/([^"/?#]{1,240})/">([^<>]{2,40}) \((\d{1,6})\)',
            raw.decode("utf-8")):
        label = html.unescape(label)
        if (int(count) < 2 or not re.fullmatch(r"[\w-]{3,36}", label)
                or slug.lower() != quote(label).lower() or not eligible(label)):
            continue
        indexed[label] = SITE + "tag/" + slug + "/feed/"
    return indexed


def _title_key(title):
    return re.sub(r"[\W_]+", "", title.casefold())


def _release_authors(conn):
    from server.domains.creator_trends_live import _extract_creator_from_release
    from server.ingest.creator_public import recent
    evidence = defaultdict(dict)
    for item in recent(conn):
        title = item["title"]
        if not eligible(title) or re.search(r"多人|合集|联动|同框|[、&＋+]", title):
            continue
        name, _, kind, _ = _extract_creator_from_release(title, "cn_selfie", "")
        if (kind == "cn_selfie" and name and len(name) >= 3
                and re.findall(r"【([^】]+)】", title) == [name]):
            evidence[name][item["hash"].lower()] = _title_key(title)
    return {name for name, works in evidence.items() if len(set(works.values())) >= 2}


def _targets(conn):
    from server.domains.creators import load_cn_creators_seed
    seeds = {s["canonical_name"]: s for s in load_cn_creators_seed() if s["kind"] != "cn_studio"}
    authors = _release_authors(conn)
    for row in conn.execute("SELECT * FROM creator_discover_entries WHERE dismissed=0 "
                            "AND source_kind IN ('curated','live_trend') AND kind!='cn_studio'"):
        name = row["canonical_name"]
        seed = seeds.get(name)
        if (row["source_kind"] == "curated" and not row["source_plugin"]
                and seed and row["platform"] == seed["platform"] and row["kind"] == seed["kind"]
                and json.loads(row["handles_json"]) == seed["handles"]):
            if name in GALLERY and GALLERY[name][1] not in {v.casefold() for v in (name, *seed["aliases"])}:
                continue
            yield row, "cover", name
        elif (row["source_kind"] == "live_trend" and row["source_plugin"] == "builtin_live_trends"
              and row["kind"] == "cn_selfie" and name in authors and not seed
              and not json.loads(row["handles_json"])):
            yield row, "indexed", name
    for row, (handle, xid, fan, _) in cn_identity._candidates(conn):
        if not xid and not fan:
            yield row, "avatar", handle


def _resolve(service, kind, subject, owner, check, index, subjects):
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
    elif kind in ("cover", "indexed"):
        link = index.get(subject)
        if not link and kind == "cover" and subject in TAGS:
            link = SITE + "tag/" + quote(subject).lower() + "/feed/"
        if not link:
            return ""
        raw = body(link)
        urls = [_catalog(raw, subject, indexed=subject in index, subjects=subjects,
                         require_distinct=kind == "indexed") if raw else ""]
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
    authors = None
    for entry in get(conn, INDEX, {}).get("entries", []):
        key = entry["key"]
        if key not in allowed or entry["checked"] < time.time() - 7 * DAY:
            continue
        row = conn.execute("SELECT * FROM creator_discover_entries WHERE canonical_key=? AND dismissed=0",
                           (key,)).fetchone()
        if row and row["source_kind"] == "live_trend" and entry["kind"] == "cover":
            if authors is None:
                authors = _release_authors(conn)
            if row["canonical_name"] not in authors or not entry.get("distinct"):
                continue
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
    blocked = {digest: expiry for digest, expiry in old.get("conflicts", {}).items() if expiry > now}
    index = {}
    subjects = {s for _, k, s in targets.values() if k != "avatar"}
    if any(s not in TAGS and s not in GALLERY and k not in primary
           and attempts.get(k, 0) <= now - DAY for k, (_, kind, s) in targets.items() if kind != "avatar"):
        try:
            check()
            status, _, raw = service._fetch(SITE + "tags/", 1024 * 1024)
            if status == 200:
                index = _public_tags(raw)
        except InterruptedError:
            return {"state": "paused"}
        except (ValueError, OSError, httpx.HTTPError):
            pass  # independent directories and previously qualified sources still run
    budget = 14
    # Previously supported accounts keep their first pass when the index is large.
    def order(key):
        _, kind, name = targets[key]
        return attempts.get(key, 0), kind != "avatar" and name not in TAGS and name not in GALLERY

    for key in sorted(targets, key=order):
        if not budget:
            break
        if key in primary or attempts.get(key, 0) > now - DAY:
            continue
        row, kind, subject = targets[key]
        if kind != "avatar" and subject not in index and (
                kind == "indexed" or (subject not in TAGS and subject not in GALLERY)):
            if index:
                attempts[key] = now
                cached.pop(key, None)
            continue
        budget -= 1
        attempts[key] = now
        try:
            url = _resolve(service, kind, subject, "directory:" + key, check, index, subjects)
            if url:
                cached[key] = dict(key=key, revision=cn_identity._rev(row),
                                   kind="avatar" if kind == "avatar" else "cover", image=url, checked=now,
                                   distinct=kind == "indexed")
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
        # A repeated site logo must not become the portrait of several different accounts.
        owners = defaultdict(set)
        for k, e in cached.items():
            owners[e["image"][-29:]].add(k)
        blocked.update({digest: now + 7 * DAY for digest, keys in owners.items() if len(keys) > 1})
        entries = [e for k, e in cached.items() if current.get(k) == e["revision"]
                   and e["image"][-29:] not in blocked][:200]
        put(conn, INDEX, dict(attempt=now, checks=attempts, entries=entries,
                              conflicts=dict(list(blocked.items())[-200:])))
    return {"state": "updated", "confirmed": len(entries)}
