"""Read an optional admin-provided FANZA ItemList snapshot without any account or network access."""
from collections import defaultdict
import json
import os
from pathlib import Path
import re


def from_snapshot(name, known):
    path = os.environ.get("AVERA_FANZA_ITEMLIST")
    if not path or len(known) < 2:
        return [], ""
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            return [], "limited"
        pages = json.loads(raw)
        return match(pages if isinstance(pages, list) else [pages], name, known)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return [], "unavailable"


def match(pages, name, known):
    # Only explicit hyphenated product numbers. Never derive a number from
    # content_id prefixes, release dates, title, or a guessed padding width.
    candidates = defaultdict(dict)
    for page in pages:
        for product in page["result"]["items"]:
            if product.get("service_code") not in (None, "digital", "mono"):
                continue
            code = str(product.get("product_id", "")).upper()
            if not re.fullmatch(r"[A-Z]{2,8}-[0-9]{2,6}", code):
                continue
            cast = product.get("iteminfo", {}).get("actress", [])
            for actor in cast:
                aid = str(actor.get("id", ""))
                if actor.get("name") != name or not aid.isdecimal():
                    continue
                row = dict(number=code, title=str(product.get("title") or "")[:320],
                           release_date=str(product.get("date") or "")[:10], source="fanza",
                           cast_count=len(cast))
                bucket = candidates[aid]
                if code in bucket and bucket[code] != row:
                    return [], "identity"
                bucket[code] = row
    if not candidates:
        return [], ""
    if len(candidates) != 1:
        return [], "identity"
    films = next(iter(candidates.values()))
    if len(set(films).intersection(known)) < 2:
        return [], "identity"
    return list(films.values()), ""


def read_directory(service, name, anchors, cursor, first, sample, continuations, *, candidate_names=None):
    """Only follow a unique profile link repeated on two known works. No name searches."""
    import httpx
    site = "javdatabase"
    adapter = getattr(getattr(service, "scraper", None), "_adapters", {}).get(site)
    pos = cursor.get(site) or {}
    if not adapter or not adapter.is_enabled():
        cursor.pop(site, None)
        return []
    if not first and not pos:
        return []
    if not service._provider_ok(site):
        sample["problems"][site] = "cooldown"
        sample["statuses"][site] = "unavailable"
        return []
    try:
        slug = pos.get("slug")
        if not slug:
            choices = sorted((k for k in anchors if k and adapter.applies_to(k)),
                             key=lambda k: (bool(re.fullmatch(r"[A-Z]{2,5}-\d{3,4}", k)), k), reverse=True)
            if len(choices) < 2:
                sample["statuses"][site] = "no_link"
                return []
            profiles = []
            joint = set()
            for code in choices[:6]:
                try:
                    found = set(adapter.product(code)[1] or ())
                except (OSError, ValueError, TypeError, RuntimeError, httpx.HTTPError):
                    continue
                if not found:
                    continue
                for previous in profiles:
                    overlap = previous & found
                    if len(overlap) == 1:
                        joint = overlap
                        break
                if joint:
                    break
                profiles.append(found)
            if len(joint) != 1:
                sample["statuses"][site] = "no_link"
                return []
            slug = next(iter(joint))
        page = int(pos.get("page", 1))
        works, more, skipped = (adapter.directory(slug, name, page, candidate_names=candidate_names)
                                if candidate_names else adapter.directory(slug, name, page))
        incomplete = bool(skipped or pos.get("incomplete"))
        head = works[0]["number"]
        if pos.get("head") == head:
            raise ValueError("目录重复")
        if more and page < 200:
            cursor[site] = dict(slug=slug, page=page+1, head=head, incomplete=incomplete)
            continuations.add(site)
            sample["statuses"][site] = "pending"
        else:
            cursor.pop(site, None)
            sample["statuses"][site] = "partial" if more or incomplete else "checked"
            if more or incomplete:
                sample["problems"][site] = "limited" if more else "changed"
        service._provider_mark(site, True)
        return works
    except (OSError, ValueError, TypeError, RuntimeError, httpx.HTTPError) as exc:
        sample["statuses"][site] = "unavailable"
        sample["problems"][site] = ("identity" if "同名演员" in str(exc) else "changed") if isinstance(
            exc, ValueError) else "unavailable"
        service._provider_mark(site, False, "目录暂不可核实")
        return []
