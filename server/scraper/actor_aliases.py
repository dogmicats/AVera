"""Learn public performer spellings from complete, matching credits or a bound Wikidata item."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

import httpx

from server.db import actor_identity as names
from server.db.canonical import normalize_number
from server.domains.actor_merge import conflict, same_provider_identity


def _credit(c, raw):
    if not names.valid_alias(raw):
        return None
    rows = names.candidates(c, raw)
    if len(rows) > 1:
        return None
    if rows:
        if not rows[0]["auto_match_enabled"] or rows[0]["creator_kind"] != "jav_actor":
            return None
        return ("id", rows[0]["id"])
    return ("name", names.key(raw))


def _consistent(left, right):
    """Do not invent a pairing between similarly numbered editions."""
    if left.release_date and right.release_date and left.release_date != right.release_date:
        return False
    if left.runtime_sec and right.runtime_sec:
        try:
            if abs(int(left.runtime_sec) - int(right.runtime_sec)) > 180:
                return False
        except (ValueError, TypeError, OverflowError):
            return False
    if left.studio and right.studio and names.key(left.studio) != names.key(right.studio):
        return False
    if left.source_url and right.source_url:
        try:
            a, b = (urlsplit(t).hostname for t in (left.source_url, right.source_url))
        except (AttributeError, TypeError, UnicodeError, ValueError):
            return False
        if a and b and a.removeprefix("www.") == b.removeprefix("www."):
            return False
    return True


def _cross_language(left, right):
    a, b = names.key(left), names.key(right)
    kana = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
    return (3 <= len(a) <= 24 and 3 <= len(b) <= 24 and a[:2] == b[:2]
            and bool(kana.search(a)) != bool(kana.search(b))
            and all(re.fullmatch(r"[\u3041-\u3096\u30a1-\u30fa\u3400-\u9fff々ー]+", s) for s in (a, b)))


def _supported(c, item_id, owner, alias, proof):
    """A spelling without a linguistic link needs independent corroboration."""
    aid = owner["id"]
    primary, alternate = names.key(owner["canonical_name"]), names.key(alias)
    if min(len(primary), len(alternate)) < 3:
        return False
    # One observation per actual work, even on repeated imports and replays.
    # Replacing the cast or deleting a film also removes the old observation.
    c.execute("INSERT INTO actor_credit_evidence VALUES(?,?,?,?)", (item_id, aid, primary, alternate))
    matches = c.execute(
        "SELECT e.actor_id,e.owner_key,e.item_id,t.locked_fields_json FROM actor_credit_evidence e "
        "JOIN item_actors l ON l.actor_id=e.actor_id AND l.item_id=e.item_id "
        "JOIN catalog_items t ON t.id=e.item_id WHERE e.alternate_key=?", (alternate,)).fetchall()
    # Even a plausible transliteration cannot overrule an existing credit
    # pointing to a different person. Keep both observations for review.
    if any(r[0] != aid or r[1] != primary for r in matches):
        return False
    return (proof or _cross_language(primary, alternate) or
            any(r[2] != item_id and not set(names.words(r[3])) & {"actors", "actors_json"}
                for r in matches))


def learn(c, item_id, merged, records, now):
    """Only persist a unique mapping with no third-source contradiction."""
    if not names.available(c):
        return 0
    c.execute("DELETE FROM actor_credit_evidence WHERE item_id=?", (item_id,))
    item = c.execute("SELECT canonical_key,locked_fields_json FROM catalog_items WHERE id=?", (item_id,)).fetchone()
    if not item or item[0] != merged.canonical_key or set(names.words(item[1])) & {"actors", "actors_json"}:
        return 0
    names.refresh(c)
    owners = {r["id"]: r for r in c.execute(
        "SELECT a.* FROM actors a JOIN item_actors i ON a.id=i.actor_id "
        "WHERE i.item_id=? AND a.creator_kind='jav_actor' AND a.auto_match_enabled=1", (item_id,))}
    chosen = merged.field_sources.get("actors")
    reference = records.get(chosen)
    if (not owners or not reference or chosen != reference.source_id
            or reference.canonical_key != merged.canonical_key or not isinstance(reference.actors, list)
            or len(owners) != len(merged.actors) or len(reference.actors) != len(owners)
            or not all(names.valid_alias(n) for n in reference.actors)):
        return 0
    cast = {("id", i) for i in owners}
    if ({_credit(c, n) for n in merged.actors} != cast or
            {_credit(c, merged.actor_aliases_used.get(n.strip(), n.strip())) for n in reference.actors} != cast):
        return 0
    saved = 0
    for raw, normalized in merged.actor_aliases_used.items():
        if raw not in {n.strip() for n in reference.actors}:
            continue
        matches = [r for r in owners.values() if names.key(r["canonical_name"]) == names.key(normalized)]
        if len(matches) == 1 and not any(r["id"] != matches[0]["id"] for r in names.candidates(c, raw)):
            saved += names.remember(c, matches[0]["id"], [raw], now)
    if len(records) < 2:
        return saved
    names.refresh(c)
    proposals = {}
    for provider, record in records.items():
        if not record.actors:
            continue
        if (not isinstance(record.actors, list) or provider != record.source_id
                or record.canonical_key != merged.canonical_key
                or (record.number and (not isinstance(record.number, str)
                                       or normalize_number(record.number) != merged.canonical_key))
                or len(record.actors) != len(cast)):
            return saved
        if provider == chosen:
            continue
        if not _consistent(reference, record):
            return saved
        other = {_credit(c, raw): raw for raw in record.actors}
        if None in other or len(other) != len(cast):
            return saved
        missing = cast - other.keys()
        extra = other.keys() - cast
        if not missing and not extra:
            continue
        if len(missing) != 1 or len(extra) != 1:
            return saved
        aid = next(iter(missing))[1]
        alias_id = next(iter(extra))
        raw = other[alias_id]
        proof = False
        if alias_id[0] == "id":
            other_row = names.candidates(c, raw)[0]
            if (conflict(owners[aid], other_row) or c.execute(
                    "SELECT 1 FROM item_actors a JOIN item_actors b ON a.item_id=b.item_id "
                    "WHERE a.actor_id=? AND b.actor_id=? LIMIT 1", (aid, other_row["id"])).fetchone()):
                return saved
            proof = same_provider_identity(owners[aid], other_row)
        if proposals and (aid not in proposals or names.key(proposals[aid][0]) != names.key(raw)):
            return saved
        proposals[aid] = (raw, proof)
    for aid, (alias, proof) in proposals.items():
        if _supported(c, item_id, owners[aid], alias, proof):
            saved += names.remember(c, aid, [alias], now)
    return saved


def replay_saved(c):
    """Only replay multi-source cast evidence. Do not rescrape or overwrite work metadata."""
    from collections import defaultdict
    from server.db.connection import utc_now_iso
    from server.scraper.adapters import ScrapedRawRecord
    from server.scraper.normalizer import NormalizedMetadata

    groups = defaultdict(dict)
    invalid = set()
    for ck, provider, raw in c.execute(
            "SELECT canonical_key,source_id,payload_json FROM scrape_raw_cache "
            "WHERE canonical_key IN (SELECT canonical_key FROM scrape_raw_cache "
            "GROUP BY canonical_key HAVING count(*)>1) ORDER BY canonical_key,source_id"):
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            if provider == "legacy_amane":
                if isinstance(data.get("actors"), str):
                    data["actors"] = json.loads(data["actors"] or "[]")
                data.update(source_id=provider, canonical_key=ck)
                data.setdefault("release_date", data.get("release") or "")
            if not data.get("actors"):
                continue
            if not isinstance(data["actors"], list) or not all(isinstance(n, str) for n in data["actors"]):
                raise ValueError
            groups[ck][provider] = ScrapedRawRecord.from_dict(data)
        except (ValueError, OverflowError, TypeError):
            invalid.add(ck)
    learned = 0
    for ck, records in groups.items():
        if len(records) < 2 or ck in invalid:
            continue
        item = c.execute("SELECT id,actors_json FROM catalog_items WHERE canonical_key=?", (ck,)).fetchone()
        if not item:
            continue
        cast = names.words(item["actors_json"])
        ids = {names.key(t) for t in cast}
        reference = next((k for k, r in records.items() if {names.key(n) for n in r.actors} == ids), "")
        if reference and ids:
            merged = NormalizedMetadata(canonical_key=ck, number=ck, actors=cast, field_sources={"actors": reference})
            learned += learn(c, item["id"], merged, records, utc_now_iso())
    return learned


def bound_entity(row):
    try:
        data = json.loads(row["bio_json"])
        providers = [json.loads(row["external_ids_json"]), data.get("provider_ids", {})]
        values = {str(v).strip().upper() for p in providers for k, v in p.items()
                  if k.casefold() in {"wikidata", "wikidata_id", "wikidataid"} and v}
    except (TypeError, AttributeError, ValueError):
        return ""
    if len(values) == 1:
        value = values.pop()
        if re.fullmatch(r"Q[1-9][0-9]{0,13}", value):
            return value
    return ""


_CHINESE = ("zh", "zh-hans", "zh-hant", "zh-cn", "zh-sg", "zh-tw", "zh-hk", "zh-mo")


def wikidata_aliases(row, router, transport=None):
    """Explicit profile enrichment only. Send the bound public ID, never a local name."""
    entity = bound_entity(row)
    if not entity or not row["auto_match_enabled"] or {"aliases", "aliases_json"} & set(names.words(row["locked_fields_json"])):
        return [], "not_requested"
    url = "https://www.wikidata.org/w/api.php"
    params = {"action": "wbgetentities", "ids": entity, "format": "json", "props": "labels|claims",
              "languages": "|".join((*_CHINESE, "ja", "en")), "maxlag": "5"}
    headers = {"User-Agent": "AVera/1.0 (https://github.com/dogmicats/AVera; profile enrichment)"}
    try:
        proxy = router.resolve(url)[1] if router and transport is None else None
        with httpx.Client(proxy=proxy, transport=transport, timeout=6.0, follow_redirects=False,
                          trust_env=False, headers=headers) as client:
            with client.stream("GET", url, params=params) as response:
                response.raise_for_status()
                buf = bytearray()
                for part in response.iter_bytes():
                    if len(buf) + len(part) > 2_000_000:
                        return [], "too_large"
                    buf.extend(part)
        obj = json.loads(buf)["entities"][entity]
        if obj.get("id") != entity or not any(
                claim.get("rank") != "deprecated" and
                claim.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") == "Q5"
                for claim in obj["claims"]["P31"]):
            return [], "unconfirmed"
        if row["birthday"]:
            for claim in obj["claims"].get("P569", []):
                if claim.get("rank") == "deprecated":
                    continue
                when = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
                if when.get("precision", 0) >= 11 and when.get("time", "").lstrip("+")[:10] != row["birthday"]:
                    return [], "unconfirmed"
        labels = {lang: v["value"].strip() for lang, v in obj["labels"].items()
                  if lang == v.get("language") and isinstance(v.get("value"), str)}
        known = {names.key(v) for v in [row["canonical_name"], *names.words(row["aliases_json"])]}
        if not known.intersection(names.key(v) for v in labels.values()):
            return [], "unconfirmed"
        return list(dict.fromkeys(labels[k] for k in _CHINESE if names.valid_alias(labels.get(k)))), "confirmed"
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return [], "unavailable"
