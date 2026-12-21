"""Personal, explicitly refreshed short series. A chart entry never proves ownership."""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
import html
import ipaddress
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote, unquote, urlsplit

from server.ai.vision import public_fetch
from server.ingest.discovery_search import coverage, span
from server.db.connection import utc_now_iso
from server.ingest.sniffer import (
    MIN_VIDEO_BYTES, _CREATOR_SPAM, _ED2K_RE, _MAGNET_RE, _feed_resources,
    _format_size_text, _parse_size_to_bytes, chart_window, parse_resource_links,
)
from server.ingest.source_clues import _safe_label, keep_creator_clue, resource_identity

SOURCE_LIMIT = 6
PER_SOURCE = 100
BODY_LIMIT = 1_000_000
_RANK = re.compile(r"^(?:#|TOP\s*|第\s*)(\d{1,4})(?:\s*名)?[.、:：\s]+", re.I)
_PART = re.compile(
    r"(?:第\s*(?P<season>\d{1,3})\s*季\s*)?第\s*(?P<num>\d{1,4})\s*[集话期]"
    r"|(?<![a-z])(?:s(?P<s>\d{1,3})[ ._-]*)?ep?[ ._-]*(?P<ep>\d{1,4})(?![\da-z])", re.I,
)
_LINK = re.compile(r"(?i)magnet:\?|ed2k://|https?://")
_SECRETS = re.compile(
    r"(?i)(?:[?&#/;\s]|^)(?:x-amz-\w+|(?:api|access|refresh|session)[_\-]?(?:key|token|id)|"
    r"secret|token|key|pw|pwd|password|sign(?:ature)?|sig|jwt|auth(?:orization)?|cookie|passkey|"
    r"session|sessionid|sid|code|expires|credential)\s*[:=/]"
)
_TRIM = " -._—·｜|[]()【】（）:："


class DramaError(ValueError):
    """Only safe display text is allowed as the exception message."""


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _label(raw, limit=120) -> str:
    if not isinstance(raw, str) or _SECRETS.search(unquote(raw)) or "<" in raw or ">" in raw:
        return ""
    return _safe_label(str(raw))[:limit]


def _public_link(url: str) -> str:
    """No resolution for pasted pages. Feed downloads also check DNS and redirects via public_fetch."""
    if (len(url) > 1800 or re.search(r'[\s\\<>"\x00-\x1f]', url) or _SECRETS.search(unquote(url))):
        return ""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").lower()
        if (parts.scheme not in ("http", "https") or parts.username is not None or not host
                or host.endswith((".local", ".internal", ".localhost", ".lan", ".home", ".arpa"))
                or parts.port == 0 or "%" in host):
            return ""
        try:
            if not ipaddress.ip_address(host).is_global:
                return ""
        except ValueError:
            if "." not in host or not re.search(r"[a-z\u0080-\uffff]", host.split(".")[-1]):
                return ""
        # A title is sufficient for navigation. Never return session fragments.
        return parts._replace(fragment="").geturl()
    except (TypeError, ValueError, UnicodeError):
        return ""


def _entries(text: str):
    content = text.strip().lstrip("\ufeff").strip()
    if content.startswith(("[", "{")):
        try:
            doc = json.loads(content)
        except (ValueError, RecursionError):
            doc = None
        if doc is not None:
            rows = doc.get("items", doc.get("results", doc.get("list", [doc]))) if isinstance(doc, dict) else doc
            return rows[:500] if isinstance(rows, list) else []
        if content.startswith("{"):
            return []
    if content.startswith("<"):
        if "<!DOCTYPE" in content.upper() or "<!ENTITY" in content.upper():
            return []
        return _feed_resources(content, series_metadata=True)
    entries = []
    for line in content.splitlines()[:500]:
        match = _LINK.search(line)
        if match:
            entries.append({"title": line[:match.start()].rstrip(_TRIM), "uri": line[match.start():].strip()})
    return entries


def _numeric(value, limit: int) -> int:
    raw = str(value or "").strip()
    return int(raw) if raw.isdecimal() and len(raw) <= 6 and int(raw) <= limit else 0


def _series(entry, title, uri):
    """Only an explicit episode marker or the source's own series field can group titles."""
    match = _RANK.match(title)
    rank = _numeric(entry.get("rank"), 9999)
    if match:
        rank = rank or int(match[1])
        title = title[match.end():].strip()
    marker = _PART.search(title)
    series = _label(entry.get("series")) or (title[:marker.start()].strip(_TRIM) if marker else title)
    episode = _numeric(entry.get("episode"), 9999)
    season = _numeric(entry.get("season"), 999)
    if marker:
        episode = episode or int(marker["num"] or marker["ep"])
        season = season or int(marker["season"] or marker["s"] or 0)
    extent = span(title)
    if extent:
        season = season or extent["season"]
        episode = 0
        series = _label(entry.get("series")) or title[:extent["start"]].strip(_TRIM)
    if not series:
        series = title
    if not series:
        return None
    title = title or series
    if series.casefold() not in title.casefold():
        title = f"{series} · {title}"
    ep = (f"第{season}季 " if season else "") + f"第{episode}集" if episode else "未标集数"
    if episode and not marker:
        title = f"{title} {ep}"
    key = _hash(unicodedata.normalize("NFKC", series).casefold())[:24]
    if extent:
        ep = coverage(title)["coverage_label"]
    identity = resource_identity(uri) or ("page:" + uri)
    return dict(id=int(_hash(identity)[:13], 16) or 1, key=key, title=title, series=series,
                label=ep, season=season, number=episode, rank=rank, uri=uri)


def _entry(entry):
    if not isinstance(entry, dict):
        return None
    uri = next((entry.get(k) for k in ("magnet", "uri", "link", "url") if entry.get(k)), "")
    if not isinstance(uri, str) or len(uri) > 3000:
        return None
    uri = html.unescape(uri.strip())
    title = _label(entry.get("title") or entry.get("name") or "")
    size = str(entry.get("file_size") or entry.get("size_bytes") or entry.get("size") or "")[:48]
    nbytes = int(size) if size.isdecimal() and len(size) < 17 else _parse_size_to_bytes(size)
    kind = "page"
    if _MAGNET_RE.fullmatch(uri) or _ED2K_RE.fullmatch(uri):
        # Keep the file descriptor only. Extra trackers, web seeds and credentials
        # are unnecessary to match this lead with a previous one.
        if not resource_identity(uri) or _SECRETS.search(unquote(uri)):
            return None
        if uri.lower().startswith("magnet:"):
            kind = "magnet"
            args = parse_qs(urlsplit(uri).query)
            if len(args.get("xt", [])) != 1:
                return None
            uri = uri.split("&", 1)[0]
            if args.get("xl"):
                size = args["xl"][0]
                if not size.isdecimal() or len(size) > 16:
                    return None
                nbytes = int(size)
            original = _label(args.get("dn", [""])[0])
            if original:
                uri += "&dn=" + quote(original)
            if nbytes:
                uri += f"&xl={nbytes}"
        else:
            kind = "ed2k"
        verified = parse_resource_links(uri, "", minimum=2 * 1024**2)
        if not verified or not resource_identity(uri):
            return None
        nbytes = verified[0].get("file_size") or nbytes
        title = title or _label(verified[0].get("title"))
    else:
        uri = _public_link(uri)
        if not uri or re.search(r"(?i)\.(?:png|jpe?g|gif|webp|avif|svg|exe|cmd|apk|bat|scr)$", urlsplit(uri).path):
            return None
    if ((nbytes and nbytes < 2 * 1024**2) or _CREATOR_SPAM.search(title)
            or re.search(r"(?i)\.(exe|bat|apk|scr|url|cmd|msi|com)$", title)):
        return None
    result = _series(entry, title, uri)
    return dict(result, kind=kind, size_text=_format_size_text(nbytes)) if result else None


def _parse(entries, *, providers=None):
    items = {}
    for entry in entries:
        try:
            row = _entry(entry)
        except (ValueError, TypeError, OverflowError, UnicodeError):
            continue
        if row:
            if providers and (provider := providers.get(entry.get("source"))):
                row["provider"], row["provider_name"] = provider
            items.setdefault((row.get("provider"), row["id"]), row)
            if len(items) == PER_SOURCE:
                break
    return list(items.values())


def _pull(ctx, url):
    try:
        status, _, data = public_fetch(ctx.proxy_router, url, timeout=5, limit=BODY_LIMIT)
        if status == 200:
            return _parse(_entries(data.decode("utf-8-sig")))
    except Exception:
        # Do not propagate the requested address or a provider's error page.
        pass
    return []


def _sources(conn, uid):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM short_drama_sources WHERE user_id=? ORDER BY id", (uid,),
    )]


def _snapshot(conn, uid, *, key, name, mode, items, url="", warning=""):
    conn.execute(
        "INSERT INTO short_drama_sources(user_id,source_key,name,mode,url,items_json,updated_at,warning) "
        "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,source_key) DO UPDATE SET "
        "name=excluded.name,items_json=excluded.items_json,updated_at=excluded.updated_at,"
        "warning=excluded.warning,revision=revision+1",
        (uid, key, name, mode, url, json.dumps(items, ensure_ascii=False), utc_now_iso(), warning),
    )


def _check_capacity(existing, new_keys):
    keys = {s["source_key"] for s in existing if s["mode"] != "index"}
    if len(keys.union(new_keys)) > SOURCE_LIMIT:
        raise DramaError(f"最多保留 {SOURCE_LIMIT} 份来源。移除不用的来源后再添加，已留在订阅池的内容不受影响。")


def add(ctx, user, name: str, content: str):
    if len(content.encode("utf-8")) > BODY_LIMIT:
        raise DramaError("内容过长，请分批粘贴。")
    uid = user.user_id
    lines = list(dict.fromkeys(line.strip() for line in content.splitlines() if line.strip()))
    if not lines:
        raise DramaError("请粘贴剧目与链接，或一份公开榜单。")
    label = _label(name, 48)
    if name.strip() and not label:
        raise DramaError("请使用简短的来源名称，勿填写网址或登录信息。")
    if all(re.match("(?i)^https?://", line) for line in lines):
        if not user.is_admin:
            raise PermissionError
        if len(lines) > SOURCE_LIMIT:
            raise DramaError(f"一次最多接入 {SOURCE_LIMIT} 份公开榜单。")
        urls = list(dict.fromkeys(_public_link(line) for line in lines))
        if not all(urls):
            raise DramaError("请使用无需登录的公开 RSS 或 JSON 地址，每行一条，勿携带密钥。")
        keys = ["feed:" + _hash(url) for url in urls]
        with ctx.db.user_db() as conn:
            _check_capacity(_sources(conn, uid), keys)
        with ThreadPoolExecutor(max_workers=3) as workers:
            batches = list(workers.map(lambda url: _pull(ctx, url), urls))
        with ctx.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = {s["source_key"]: s for s in _sources(conn, uid)}
            _check_capacity(old.values(), keys)
            for pos, (key, url, batch) in enumerate(zip(keys, urls, batches), 1):
                default = old[key]["name"] if key in old else urlsplit(url).hostname
                display = (f"{label} {pos}" if len(urls) > 1 else label) if label else default
                if not batch and key in old:
                    _failed(conn, uid, old[key])
                else:
                    _snapshot(conn, uid, key=key, name=display, mode="feed", url=url, items=batch,
                              warning="" if batch else "暂未读到剧目，请核对公开地址或稍后重试。")
        success = sum(bool(batch) for batch in batches)
        if success < len(urls):
            return f"{success} 份来源可用，另有 {len(urls)-success} 份暂未读到剧目，已保留原结果。"
        return f"已读取 {success} 份公开来源。"

    batch = _parse(_entries(content))
    if not batch:
        raise DramaError("没找到可用的剧目。请粘贴每行一组的剧名和链接，或包含剧名和链接的 RSS、JSON。")
    # Named lists are replaced on re-import. Pasting an identical unnamed list is idempotent.
    key = "paste:" + _hash(label or json.dumps([i["id"] for i in batch]))
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = _sources(conn, uid)
        _check_capacity(existing, [key])
        names = {s["name"] for s in existing}
        existing_name = next((s["name"] for s in existing if s["source_key"] == key), "")
        display = label or existing_name or next(f"摘录 {i}" for i in range(1, SOURCE_LIMIT + 3) if f"摘录 {i}" not in names)
        _snapshot(conn, uid, key=key, name=display, mode="paste", items=batch)
    suffix = "（每份最多保留 100 条）" if len(batch) == PER_SOURCE else ""
    return f"已读取 {len(batch)} 条线索{suffix}，只保留你点选的剧集到订阅池。"


def _failed(conn, uid, source):
    conn.execute(
        "UPDATE short_drama_sources SET warning=?,revision=revision+1 WHERE user_id=? AND id=? AND revision=?",
        ("这次未读到剧目，已保留上次结果。请核对来源或稍后重试。" if source["items_json"] != "[]" else
         "暂未读到剧目，请核对公开地址或稍后重试。", uid, source["id"], source["revision"]),
    )


def _index_providers(db, sources):
    if not sources:
        return {}
    # Only use local registry names, never a URL or a label from a result.
    with db.user_db() as conn:
        plugins = {"plugin:" + pid: _label(name, 48) for pid, name in conn.execute(
            "SELECT plugin_id,name FROM plugin_registry WHERE enabled=1"
        )}
    providers, used = {}, set()
    for pos, source in enumerate(sources, 1):
        name = plugins.get(source) or f"站外索引 {pos}"
        if name in used:
            name = f"{name} · {pos}"
        used.add(name)
        providers[source] = (_hash(source)[:24], name)
    return providers


def _save_charts(conn, uid, before, fresh, failures):
    """Keep bounded, independently removable snapshots, including pre-split results."""
    failed = {_hash(source)[:24] for source in failures}
    received = {(r.get("provider"), r["id"]) for r in fresh}
    if failed:
        # A partial refresh has no authority to remove the unavailable chart.
        previous = [r for source in before for r in json.loads(source["items_json"])
                    if (r.get("provider") in failed or not r.get("provider"))
                    and (r.get("provider"), r["id"]) not in received]
        fresh = chart_window(fresh + previous, "provider", PER_SOURCE)
    batches = {}
    for item in fresh:
        key = "index:" + item["provider"] if item.get("provider") else "index"
        batches.setdefault(key, []).append(item)
    previous_by_key = {s["source_key"]: s for s in before}
    changed = 0
    for key, batch in batches.items():
        first = batch[0]
        provider = first.get("provider")
        incomplete = provider in failed or (not provider and bool(failures))
        if incomplete and key in previous_by_key and not any((provider, it["id"]) in received for it in batch):
            # Preserve the original successful timestamp when no new rows arrived.
            conn.execute(
                "UPDATE short_drama_sources SET items_json=?,warning=?,revision=revision+1 WHERE user_id=? AND id=?",
                (json.dumps(batch, ensure_ascii=False), "这次未查完，已保留上次结果，可稍后重试。",
                 uid, previous_by_key[key]["id"]),
            )
        else:
            _snapshot(conn, uid, key=key, name=first.get("provider_name") or "站外索引",
                      mode="index", items=batch, warning="部分条目未查完，可稍后重试。" if incomplete else "")
            changed += 1
    for key in previous_by_key.keys() - batches.keys():
        conn.execute("DELETE FROM short_drama_sources WHERE user_id=? AND id=?", (uid, previous_by_key[key]["id"]))
    return changed


def sniff(ctx, user):
    if not user.is_admin:
        raise PermissionError
    uid = user.user_id
    with ctx.db.user_db() as conn:
        sources = _sources(conn, uid)
    feeds = [s for s in sources if s["mode"] == "feed"]
    indexes = [s for s in sources if s["mode"] == "index"]

    # Operators' existing search providers receive these fixed topic terms only.
    # Never forward a follow, title, library name or pasted lead as a search query.
    with ThreadPoolExecutor(max_workers=3) as workers:
        futures = [(s, workers.submit(_pull, ctx, s["url"])) for s in feeds]
        try:
            lookup = ctx.sniffer.sniff_creator_resources(
                "成人短剧", aliases=["黄果短剧", "短剧"], kind="short_drama",
                limit=PER_SOURCE, plugin_manager=ctx.plugins,
            )
        except Exception:
            lookup = {"failed_sources": ["index"]}
        results = [(s, future.result()) for s, future in futures]
    providers = _index_providers(ctx.db, lookup.get("sources_tried", []))
    index_rows = _parse(lookup.get("items", []), providers=providers)
    partial = bool(lookup.get("failed_sources"))
    skipped = 0
    changed = 0
    failures = 0
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = {s["id"]: s for s in _sources(conn, uid)}
        for s, batch in results:
            # Do not resurrect a removed feed or overwrite a more recent refresh.
            if current.get(s["id"], {}).get("revision") != s["revision"]:
                skipped += 1
            elif not batch:
                _failed(conn, uid, s)
                failures += 1
            else:
                _snapshot(conn, uid, key=s["source_key"], name=s["name"], mode="feed", url=s["url"], items=batch)
                changed += 1
        latest = [s for s in current.values() if s["mode"] == "index"]
        if latest != indexes:
            skipped += 1
        elif index_rows:
            changed += _save_charts(conn, uid, indexes, index_rows, lookup.get("failed_sources", ()))
            failures += int(partial)
        elif indexes or partial:
            for index in indexes:
                _failed(conn, uid, index)
            failures += 1
    if skipped:
        return "来源已变更，保留了更新的选择。"
    if failures:
        return f"已更新 {changed} 份来源，部分来源未查完，已保留原结果。"
    if not changed:
        return ("这次没有匹配的短剧，可稍后再试。" if lookup.get("sources_tried")
                else "还没有可刷新的来源。可以添加公开 RSS、JSON 地址，或启用现有的站外索引。")
    return f"已更新 {changed} 份来源。"


def _saved(conn, uid):
    """Consult this account's actual pool. Similar names/episode numbers are not evidence."""
    found = set()
    for row in conn.execute(
        "SELECT meta_json FROM subscription_pool_items WHERE user_id=? "
        "AND decision NOT IN ('tombstoned','deferred') AND json_array_length(meta_json,'$.links')>0", (uid,),
    ):
        for link in json.loads(row[0]).get("links", []):
            if isinstance(link, str) and (key := resource_identity(link)):
                found.add(key)
    return found


def _follows(conn, uid):
    return {r[0] for r in conn.execute("SELECT series_key FROM short_drama_follows WHERE user_id=?", (uid,))}


def _preferred(matches, follows):
    # Repeated links are the same file. Respect an explicit follow when
    # titles disagree, then prefer a numbered episode over a bare title.
    return max(matches, default=None, key=lambda it: (
        it["key"] in follows, bool(it["number"]), bool(it["season"]),
    ))


def _group(rows, follows, saved):
    feeds, by_key, by_episode = [], {}, {}
    for row in rows:
        items = json.loads(row["items_json"])
        feeds.append({k: row[k] for k in ("id", "name", "mode", "warning", "updated_at")} | {"count": len(items)})
        for item in items:
            source = item.get("provider_name") or row["name"]
            by_episode.setdefault(item["id"], []).append((item, source))
    for matches in by_episode.values():
        it = _preferred((item for item, _ in matches), follows)
        key = it["key"]
        group = by_key.setdefault(key, {
            "key": key, "title": it["series"], "following": key in follows, "rank": 0,
            "ranked": False, "sources": [], "episodes": [],
        })
        ep = {k: it[k] for k in ("id", "title", "label", "kind", "size_text", "season", "number")}
        ep.update(coverage(it["title"]))
        if ep.get("format"):
            ep.update(number=0, label=ep["coverage_label"])
        ep.update(sources=[], saved=resource_identity(it["uri"]) in saved,
                  page_url=it["uri"] if it["kind"] == "page" else "")
        group["episodes"].append(ep)
        for item, source in matches:
            if item["rank"] and (not group["ranked"] or item["rank"] < group["rank"]):
                group.update(rank=item["rank"], ranked=True, rank_source=source)
            for obj in (group, ep):
                if source not in obj["sources"]:
                    obj["sources"].append(source)
    for group in by_key.values():
        group["episodes"].sort(key=lambda ep: (ep["season"], ep["number"] or 10000))
        group["episode_count"] = len({(ep["season"], ep["number"]) for ep in group["episodes"] if ep["number"]})
    ordered = sorted(by_key.values(), key=lambda g: (
        not g["following"], not g["ranked"], g["rank"], -len(g["sources"]),
    ))
    return feeds, ordered


def read(ctx, user, message=""):
    with ctx.db.user_db() as conn:
        uid = user.user_id
        conn.execute("BEGIN")
        rows = _sources(conn, uid)
        follows = _follows(conn, uid)
        feeds, items = _group(rows, follows, _saved(conn, uid) if rows else set())
    return dict(can_fetch=user.is_admin, catalog_available=True, feed_tools=user.is_admin, feeds=feeds, items=items, message=message)


class FeedRepair:
    """One private feed, one bounded preview or undo per user and source. Never persist an expired URL."""

    def __init__(self):
        self._lock = threading.Lock()
        self._receipts = {}

    def _issue(self, row, mode, url, items, warning=""):
        now = time.monotonic()
        identifier = row["user_id"], row["id"]
        value = secrets.token_hex(16)
        with self._lock:
            self._receipts = {k: v for k, v in self._receipts.items() if v[0] > now and k != identifier}
            if len(self._receipts) >= 24:
                self._receipts.pop(next(iter(self._receipts)))
            self._receipts[identifier] = (now + 600, value, row["revision"], mode, url, items, warning)
        return value

    def _take(self, row, action, receipt):
        with self._lock:
            key = (row["user_id"], row["id"])
            data = self._receipts.get(key)
            if (not data or data[0] < time.monotonic() or data[2] != row["revision"]
                    or data[3] != action or not secrets.compare_digest(receipt, data[1])):
                raise DramaError("来源已变化或试读已过期。请重新试读，原记录未变。")
            del self._receipts[key]
            return data[4:]

    def forget(self, uid, source_id):
        with self._lock:
            self._receipts.pop((uid, source_id), None)

    @staticmethod
    def _row(conn, uid, source_id):
        row = conn.execute("SELECT * FROM short_drama_sources WHERE user_id=? AND id=? AND mode='feed'",
                           (uid, source_id)).fetchone()
        if not row:
            raise DramaError("这份来源已不可用。请刷新列表。")
        return dict(row)

    def run(self, ctx, user, *, id, action, address="", receipt=""):
        if not user.is_admin:
            raise PermissionError
        uid = user.user_id
        with ctx.db.user_db() as conn:
            row = self._row(conn, uid, id)
        warning = ""
        if action == "preview":
            url = _public_link(address.strip())
            if not url or url != address.strip() or not url.startswith("https://"):
                raise DramaError("请填写不含登录信息的公开 HTTPS 榜单地址。")
            if row["url"] == url:
                raise DramaError("地址没有变化，可直接点「重试」。")
            try:
                code, _, data = public_fetch(ctx.proxy_router, url, timeout=5.0, limit=BODY_LIMIT, follow_redirects=False)
                items = _parse(_entries(data.decode("utf-8-sig"))) if code == 200 else []
            except Exception:
                items = []
            if not items:
                raise DramaError("新地址没有读到剧目。请核对地址，原来源未变。")
        elif action == "retry":
            url = row["url"]
            items = _pull(ctx, url)
        else:
            url, items, warning = self._take(row, action, receipt)
        key = "feed:" + _hash(url)
        note = ""
        result = {}
        with ctx.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self._row(conn, uid, id)["revision"] != row["revision"]:
                raise DramaError("这份来源刚有变化，请刷新后重试。")
            if conn.execute("SELECT 1 FROM short_drama_sources WHERE user_id=? AND source_key=? AND id<>?",
                            (uid, key, id)).fetchone():
                raise DramaError("这个地址已经在你的列表里，原来源未变。")
            if action == "preview":
                old = {it["key"] for it in json.loads(row["items_json"])}
                current = {it["key"] for it in items}
                token = self._issue(row, "replace", url, items)
                result["feed_preview"] = dict(id=id, host=urlsplit(url).hostname, count=len(items),
                                              overlap=len(old & current), previous=len(old), receipt=token,
                                              titles=[it["title"] for it in items[:3]])
            elif not items and action == "retry":
                _failed(conn, uid, row)
                note = "这份来源仍未响应，之前的结果保留。"
            else:
                conn.execute("UPDATE short_drama_sources SET url=?,source_key=?,items_json=?,warning=?,"
                             "updated_at=?,revision=revision+1 WHERE id=? AND user_id=?",
                             (url, key, json.dumps(items, ensure_ascii=False), warning, utc_now_iso(), id, uid))
                note = f"已重新读到 {len(items)} 条。" if action == "retry" else "已撤回换址，原记录已恢复。"
                if action == "replace":
                    token = self._issue(dict(row, revision=row["revision"] + 1), "undo", row["url"],
                                        json.loads(row["items_json"]), row["warning"])
                    result["feed_undo"] = dict(id=id, receipt=token)
                    note = "已更新来源地址，原追更保留。"
        return dict(read(ctx, user, note), **result)


def remove(ctx, user, source_id):
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        uid = user.user_id
        row = conn.execute("SELECT items_json,mode FROM short_drama_sources WHERE user_id=? AND id=?",
                           (uid, source_id)).fetchone()
        if row:
            conn.execute("DELETE FROM short_drama_sources WHERE user_id=? AND id=?", (uid, source_id))
            # Explicit removal forgets the user's preference for orphaned series.
            # A chart rotating out on a refresh, in contrast, keeps follows intact.
            retained = {i["key"] for s in _sources(conn, uid) for i in json.loads(s["items_json"])}
            orphaned = {i["key"] for i in json.loads(row[0])} - retained
            conn.executemany("DELETE FROM short_drama_follows WHERE user_id=? AND series_key=?",
                             ((uid, key) for key in orphaned))
    ctx.feed_repair.forget(uid, source_id)
    if row and row["mode"] == "index":
        return "已移除这份结果，订阅池不受影响。再次手动嗅探会查询仍启用的索引。"
    return "已移除来源。留进订阅池的剧集不受影响。"


def follow(ctx, user, key, enabled):
    with ctx.db.user_db() as conn:
        uid = user.user_id
        conn.execute("BEGIN IMMEDIATE")
        if enabled:
            if not any(i["key"] == key for s in _sources(conn, uid) for i in json.loads(s["items_json"])):
                raise DramaError("这部短剧已不在当前列表，请刷新后再选。")
            conn.execute("INSERT OR IGNORE INTO short_drama_follows(user_id,series_key,created_at) VALUES(?,?,?)",
                         (uid, key, utc_now_iso()))
            if conn.execute("SELECT count(*) FROM short_drama_follows WHERE user_id=?", (uid,)).fetchone()[0] > 700:
                raise DramaError("关注已满，请先取消不再追的短剧。")
        else:
            conn.execute("DELETE FROM short_drama_follows WHERE user_id=? AND series_key=?", (uid, key))
    return "已关注，下次优先显示这部剧。" if enabled else "已取消关注。"


def keep(ctx, user, episode_id):
    with ctx.db.user_db() as conn:
        conn.execute("BEGIN")
        entries = (i for s in _sources(conn, user.user_id) for i in json.loads(s["items_json"]))
        ep = _preferred((i for i in entries if i["id"] == episode_id), _follows(conn, user.user_id))
    if not ep:
        raise DramaError("这一集已不在当前来源中，请刷新后再选。")
    if ep["kind"] == "page":
        raise DramaError("这条线索只有来源页，暂时没有可核对的文件。")
    try:
        result = keep_creator_clue(ctx.pool, user.user_id, ep["title"], ep["uri"], origin="drama")
    except ValueError as exc:
        raise DramaError("未留在订阅池，请检查手动录入开关和过滤条件。") from exc
    return result["message"]
