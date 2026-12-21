"""Validate an owner's subscribed works independently of any download service."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Callable

from server.downloads.links import filename
from server.downloads.queue import resource_identity, resource_key
from server.ingest import work_records as works

# A reader either supplies a complete bounded snapshot or names the previous
# committed cursor and includes the overlap. A page of search hits is neither.
MAX_ROWS = 50000
MAX_PAGES = 512
PAGE_SIZE = 500
MAX_BYTES = 64 * 1024 * 1024
OVERLAP = 7200
_HEX = re.compile(r"[0-9a-f]{64}")
ERRORS = {"verification_required", "offline", "rate_limited", "blocked", "partial", "stale", "cache_only"}


def hash_data(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                     allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Source:
    plugin: str
    job: str
    owner: int
    origin: str
    scope: str
    revision: str
    reader: Callable
    max_age: int
    recovery: str


def declaration(plugin, job, version, code, config, spec):
    if not isinstance(spec, dict):
        raise ValueError("请声明完整的作品来源。")
    owner, read = spec.get("owner"), spec.get("read")
    identity, name = spec.get("identity"), spec.get("name")
    age, recovery = spec.get("max_age", 86400), spec.get("recovery", "settings")
    if (type(owner) != int or owner <= 0 or not callable(read) or not version
            or not isinstance(name, str) or not name or name != works.text(name, 80)
            or "<" in name or ">" in name or recovery not in ("settings", "original")
            or not isinstance(identity, str) or not _HEX.fullmatch(identity)
            or type(age) != int or not 300 <= age <= 7 * 86400):
        raise ValueError("请核对来源名称、本人授权和订阅范围。")
    scope = hash_data([plugin, job, owner, identity])
    revision = hash_data([scope, version, code, config])
    return Source(plugin, job, owner, name, scope, revision, read, age, recovery)


class Incomplete(ValueError):
    def __init__(self, status="partial", retry_at=0):
        self.status = status if status in ERRORS else "partial"
        self.retry_at = retry_at
        super().__init__(self.status)


def _stamp(value, now):
    if type(value) is not int or not 0 < value <= now + 60:
        raise Incomplete()
    return value


def _resource(key, raw):
    data = {"uri": raw} if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        return "", "invalid"
    status = data.get("state", "available")
    if status != "available":
        return "", status if status in ("pending", "withdrawn", "missing") else "invalid"
    link = data.get("uri")
    if not isinstance(link, str) or not resource_identity(link):
        return "", "invalid"
    try:
        leaf = filename(link)
        if leaf.lower().endswith((".apk", ".exe", ".scr", ".bat", ".url", ".lnk", ".cmd")):
            return "", "invalid"
        if not works.checked_links([link], key):
            return "", "mismatch"
        return link, ""
    except (TypeError, IndexError, ValueError, UnicodeError):
        return "", "invalid"


def _add(links, blocked, held, key, offer):
    uri, issue = _resource(key, offer)
    raw = offer.get("uri") if isinstance(offer, dict) else offer
    rid = resource_key(raw) if resource_identity(raw) else None
    if issue:
        held[issue] = held.get(issue, 0) + 1
        if rid:
            blocked.add(rid)
            links.pop(rid, None)
    elif rid not in blocked:
        old = links.get(rid)
        if old and filename(old) and filename(uri) and filename(uri) != filename(old):
            held["mismatch"] = held.get("mismatch", 0) + 1
            blocked.add(rid)
            del links[rid]
        elif not old or not filename(old):
            links[rid] = uri


def _work(raw, at):
    if not isinstance(raw, dict):
        raise Incomplete()
    # Never let a truncated number, an unlabelled picture or a multi-work
    # article give its resources to the first matching film.
    raw_id = raw.get("number") or raw.get("canonical_key")
    if not isinstance(raw_id, str) or len(raw_id) > 180 or not raw_id.strip():
        raise Incomplete()
    if len(works.dumps(raw).encode()) > 128 * 1024:
        raise Incomplete()
    keys, mixed = works.split_entry(raw)
    if len(keys) != 1 or mixed or not works.valid_key(keys[0]) or raw.get("ambiguous"):
        return dict(key="?" + hash_data(raw_id), title=works.text(raw.get("title"), 180), fields={},
                    links=[], blocked=[], held={}, changed=0)
    key = keys[0]
    if raw.get("canonical_key") and raw.get("number"):
        alternate, amb = works.split_entry({"number": raw["canonical_key"]})
        if amb or alternate != keys:
            raise Incomplete()
    fields = works.normalized_fields(raw, key)
    links, held, blocked = {}, {}, set()
    offers = raw.get("links", [])
    if not isinstance(offers, list) or len(offers) > 96:
        raise Incomplete()
    for offer in offers:
        _add(links, blocked, held, key, offer)
    return dict(key=key, fields=fields, links=list(links.values()), held=held, blocked=sorted(blocked),
                changed=_stamp(raw["changed_at"], at) if raw.get("changed_at") else 0)


def _join(a, b):
    # Merge a repeated identity across pages, never combine two releases
    # into a synthetic version. Only individual resource fields carry marks.
    if a["key"].startswith("?"):
        return
    left, right = a["fields"], b["fields"]
    if any(left.get(k) and right.get(k) and left[k] != right[k] for k in ("release_date", "studio")):
        a.update(ambiguous=True, fields={}, links=[], blocked=[], held={})
        return
    if a.get("ambiguous"):
        return
    for k, v in right.items():
        left.setdefault(k, v)
    if len(a["links"]) + len(b["links"]) > 192:
        raise Incomplete()
    blocked = set(a["blocked"]) | set(b["blocked"])
    links = {}
    for uri in a["links"] + b["links"]:
        _add(links, blocked, a["held"], a["key"], uri)
    a.update(links=list(links.values()), blocked=sorted(blocked))
    if len(links) + len(blocked) > 96:
        raise Incomplete()
    for issue, count in b["held"].items():
        a["held"][issue] = a["held"].get(issue, 0) + count
    a["changed"] = max(a["changed"], b["changed"])


def request(state, now):
    last = json.loads(state.get("receipt") or "{}")
    cursor = last.get("cursor") if now - last.get("full_at", 0) < 86400 else ""
    if state.get("health") not in ("ok", "expiring"):
        cursor = ""
    return dict(mode="delta" if cursor else "full", cursor=cursor or "", overlap_seconds=OVERLAP,
                max_pages=MAX_PAGES, max_rows=MAX_ROWS, max_bytes=MAX_BYTES, page_size=PAGE_SIZE)


def validate(source, raw, state, asked, now):
    if not isinstance(raw, dict):
        raise Incomplete()
    status = raw.get("status")
    if status in ERRORS:
        retry = raw.get("retry_at")
        raise Incomplete(status, retry if type(retry) is int and now < retry <= now + 86400 else 0)
    if status != "ok" or raw.get("complete") is not True:
        raise Incomplete()
    checked = _stamp(raw.get("observed_at"), now)
    at = _stamp(raw.get("source_ok_at"), now)
    if checked < at or at < state.get("upstream", 0) or now - at > source.max_age:
        raise Incomplete("stale")
    # A newly opened connection to a stale mirror is not evidence of recovery.
    if at <= state.get("refresh_after", 0):
        raise Incomplete("cache_only")
    delta = raw.get("mode") == "delta"
    if raw.get("mode", "full") not in ("delta", "full"):
        raise Incomplete()
    cursor = raw.get("cursor", "")
    if not isinstance(cursor, str) or (cursor and not _HEX.fullmatch(cursor)):
        raise Incomplete()
    if delta and (asked["mode"] != "delta" or not cursor or raw.get("base") != asked["cursor"]
                  or raw.get("overlap_seconds") != OVERLAP):
        raise Incomplete()
    pages, total = raw.get("pages"), raw.get("total")
    if (not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES
            or type(raw.get("page_count")) != int or len(pages) != raw["page_count"]
            or type(total) is not int or not 0 <= total <= MAX_ROWS):
        raise Incomplete()
    if not total and not (raw.get("empty_confirmed") is True and (delta or not state.get("total"))):
        raise Incomplete()
    result, seen = {}, set()
    n = size = 0
    for i, page in enumerate(pages, 1):
        if not isinstance(page, dict) or type(page.get("number")) != int or page["number"] != i:
            raise Incomplete()
        items = page.get("items")
        if not isinstance(items, list) or len(items) > PAGE_SIZE or (not items and total):
            raise Incomplete()
        n += len(items)
        if n > total:
            raise Incomplete()
        data = json.dumps(items, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
        size += len(data)
        fingerprint = hashlib.sha256(data).digest()
        if size > MAX_BYTES or fingerprint in seen:
            raise Incomplete()
        seen.add(fingerprint)
        for item in items:
            row = _work(item, at)
            key = row["key"]
            if key in result:
                _join(result[key], row)
            else:
                result[key] = row
    if (n != total or (raw.get("unique") is not None and len(result) != raw["unique"])
            or (not delta and len(result) * 4 < state.get("total", 0) * 3)):
        raise Incomplete()
    for row in result.values():
        row["fingerprint"] = hash_data(dict(row, links=sorted(row["links"])))
    version = hash_data(sorted((k, v["fingerprint"]) for k, v in result.items()))
    expires = raw.get("expires_at")
    receipt = json.loads(state.get("receipt") or "{}")
    return result, dict(snapshot=version, source_ok_at=at, observed_at=checked, total=len(result),
                        raw_count=n, cursor=cursor, full_at=receipt.get("full_at", 0) if delta else at,
                        delta=delta, expires=expires if type(expires) is int and expires > 0 else 0)
