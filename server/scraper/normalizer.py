"""Six-Stage Canonical Normalizer (DESIGN_DATA_SCRAPER.md §4)."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from server.scraper.adapters import ScrapedRawRecord
from server.scraper.cropper import select_best_image_url
from server.scraper.rule_packs import RulePackManager
from server.scraper.translator import HAN_RE, needs_translation

_ISO_DATE_RE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")


@dataclass
class NormalizedMetadata:
    canonical_key: str
    number: str
    title: str = ""
    original_title: str = ""
    plot: str = ""
    actors: list[str] = field(default_factory=list)
    male_actors: list[str] = field(default_factory=list)
    actor_aliases_used: dict[str, str] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    studio: str = ""
    series: str = ""
    publisher: str = ""
    director: str = ""
    release_date: str = ""
    runtime_sec: int = 0
    poster_url: str = ""
    fanart_url: str = ""
    extrafanart: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    trailer_urls: list[str] = field(default_factory=list)
    field_sources: dict[str, str] = field(default_factory=dict)
    fallback_substituted: dict[str, dict[str, str]] = field(default_factory=dict)


def normalize_iso_date(raw: str) -> str:
    """Parse and strictly validate YYYY-MM-DD (rejects placeholders like 0000-00-00 and out-of-range years)."""
    m = _ISO_DATE_RE.search(raw or "")
    if not m:
        return ""
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1970 <= y <= 2100):
            return ""
        valid = dt.date(y, mo, d)
        return valid.isoformat()
    except ValueError:
        return ""


def clean_title(raw_title: str, canonical_key: str, actors: list[str]) -> str:
    """Strip duplicated leading number and trailing actor-name piles from scraped titles."""
    t = re.sub(r"\s+", " ", (raw_title or "").strip())
    if not t:
        return ""
    # Strip duplicated leading code (e.g. "SSIS-406 Title..." -> "Title...")
    compact = canonical_key.replace("-", "")
    t = re.sub(rf"^(?:{re.escape(canonical_key)}|{re.escape(compact)})[\s\-:：]+", "", t, flags=re.I).strip()
    from server.scraper.source_checks import retail_title
    t = retail_title(t)
    # Strip duplicated trailing actor name if appended at very end after whitespace
    for act in actors:
        if act and len(t) > len(act) + 4 and t.endswith(" " + act):
            t = t[: -(len(act) + 1)].strip()
    return t


class CanonicalNormalizer:
    """Applies stages 2-5 deterministically using the active hot-reload rule pack."""

    def __init__(self, rules: RulePackManager) -> None:
        self.rules = rules

    def canonicalize_actors(self, raw_actors: list[str]) -> tuple[list[str], dict[str, str]]:
        amap = self.rules.actor_alias_map()
        canonical_list: list[str] = []
        mapping_used: dict[str, str] = {}
        for a in raw_actors:
            s = str(a or "").strip()
            if not s:
                continue
            canon = amap.get(s.lower(), s)
            if canon != s:
                mapping_used[s] = canon
            if canon not in canonical_list:
                canonical_list.append(canon)
        return canonical_list, mapping_used

    def clean_tags(self, raw_tags: list[str]) -> list[str]:
        noise = self.rules.tag_noise_set()
        syn = self.rules.tag_synonym_map()
        cleaned: list[str] = []
        for t in raw_tags:
            s = str(t or "").strip()
            if not s or s.lower() in noise:
                continue
            mapped = syn.get(s.lower(), s)
            if mapped.lower() in noise:
                continue
            if mapped not in cleaned:
                cleaned.append(mapped)
        return cleaned

    def merge_records(
        self,
        canonical_key: str,
        records_by_source: dict[str, ScrapedRawRecord],
    ) -> NormalizedMetadata:
        records_by_source = {sid: rec for sid, rec in records_by_source.items()
                             if rec.canonical_key == canonical_key and rec.number in ("", canonical_key)
                             and rec.source_id == sid}
        from server.scraper.source_policy import corroborated
        prio = self.rules.active.get("field_priority") or {}
        placeholders = self.rules.active.get("placeholder_image_patterns") or []

        field_sources: dict[str, str] = {}
        fallback_sub: dict[str, dict[str, str]] = {}

        def source_chain(field_name: str) -> list[str]:
            # Always append dynamically registered/plugin sources not listed in default_rules.json.
            return list(dict.fromkeys([*(prio.get(field_name) or []), *records_by_source.keys()]))

        def pick_scalar(
            field_name: str,
            default: Any = "",
            *,
            transform: Callable[[Any], Any] | None = None,
        ) -> Any:
            chain = source_chain(field_name)
            preferred_head = chain[0] if chain else ""
            candidates = []
            for src_id in chain:
                rec = records_by_source.get(src_id)
                if not rec:
                    continue
                val = getattr(rec, field_name, None)
                if transform is not None:
                    val = transform(val)
                if val not in (None, "", 0, []):
                    candidates.append((src_id, val))
            if not candidates:
                return default
            src_id, val = corroborated(candidates)[0]
            field_sources[field_name] = src_id
            if preferred_head and src_id != preferred_head:
                fallback_sub[field_name] = {"preferred": preferred_head, "used": src_id}
            return val

        raw_actors = pick_scalar("actors", [])
        actors, actor_map = self.canonicalize_actors(raw_actors)
        male_actors, _ = self.canonicalize_actors([name for rec in records_by_source.values() for name in rec.male_actors])

        def text_candidates(field_name: str) -> list[tuple[str, str]]:
            chain = dict.fromkeys([*prio.get(field_name, []), *records_by_source])
            values = []
            for src in chain:
                if src not in records_by_source:
                    continue
                value = (getattr(records_by_source[src], field_name) or "").strip()
                if field_name == "plot":
                    from server.scraper.source_checks import risky_plot
                    rec = records_by_source[src]
                    if (src == "jav321" and not rec.verified_synopsis) or risky_plot(
                            value, rec.title if "VR" not in (rec.original_title or "").upper() else rec.original_title,
                            canonical_key):
                        continue
                if field_name == "title":
                    value = clean_title(value, canonical_key, actors)
                if value:
                    values.append((src, value))
            return corroborated(values)

        def pick_text(field_name: str, values: list[tuple[str, str]]) -> str:
            if not values:
                return ""
            # Among corroborated candidates, prefer the pitch-free title and
            # a verified maker synopsis. Explicit source ordering breaks ties.
            if field_name == "plot":
                values = sorted(values, key=lambda pair: not (
                    pair[0].startswith("official_") and records_by_source[pair[0]].verified_synopsis))
            # Stable selection keeps the rule-pack order within each language.
            if field_name == "original_title":
                preferred = ((s, v) for s, v in values if needs_translation(v, "title"))
            else:
                preferred = ((s, v) for s, v in values if HAN_RE.search(v) and not needs_translation(v, field_name))
            src, value = (values[0] if field_name == "plot" and values[0][0].startswith("official_")
                          else next(preferred, values[0]))
            field_sources[field_name] = src
            head = (prio.get(field_name) or list(records_by_source))[0]
            if src != head:
                fallback_sub[field_name] = {"preferred": head, "used": src}
            return value

        titles = text_candidates("title")
        title = pick_text("title", titles)
        originals = text_candidates("original_title")
        original_title = pick_text("original_title", originals + [(s, v) for s, v in titles if needs_translation(v)])
        plot = pick_text("plot", text_candidates("plot"))
        studio = str(pick_scalar("studio", "")).strip()
        series = str(pick_scalar("series", "")).strip()
        publisher = str(pick_scalar("publisher", "")).strip()
        director = str(pick_scalar("director", "")).strip()
        release_date = str(
            pick_scalar("release_date", "", transform=lambda v: normalize_iso_date(str(v or "")))
        )
        runtime_sec = int(pick_scalar("runtime_sec", 0) or 0)

        # Stage 3: High-res image selection excluding placeholder/now_printing images
        poster_candidates = [
            records_by_source[s].poster_url
            for s in source_chain("poster_url")
            if s in records_by_source and records_by_source[s].poster_url
        ]
        fanart_candidates = [
            records_by_source[s].fanart_url
            for s in source_chain("fanart_url")
            if s in records_by_source and records_by_source[s].fanart_url
        ]
        poster_url = select_best_image_url(poster_candidates, placeholders)
        fanart_url = select_best_image_url(fanart_candidates, placeholders)
        for kind, url in (("poster_url", poster_url), ("fanart_url", fanart_url)):
            if url:
                for sid in source_chain(kind):
                    record = records_by_source.get(sid)
                    if record and getattr(record, kind) == url:
                        field_sources[kind] = sid
                        break

        # Single-best-source extrafanart selection: keeps ALL unique stills from the best source
        # (ZERO count cap, ZERO 3x multi-site bloat!).
        stills_all: list[str] = []
        best_still_lists: list[list[str]] = []
        still_sites = []
        for s in source_chain("extrafanart"):
            rec = records_by_source.get(s)
            if not rec or not rec.extrafanart:
                continue
            cleaned_src: list[str] = []
            https_keys = {u[8:] for u in rec.extrafanart if u and u.startswith("https://")}
            for u in rec.extrafanart:
                if not u:
                    continue
                if u.startswith("http://") and u[7:] in https_keys:
                    continue
                if u not in cleaned_src and select_best_image_url([u], placeholders):
                    cleaned_src.append(u)
            if cleaned_src:
                best_still_lists.append(cleaned_src)
                still_sites.append(s)
        if best_still_lists:
            chosen = best_still_lists[0]
            if len(chosen) <= 2:
                richest = max(best_still_lists, key=len)
                if len(richest) >= 4:
                    chosen = richest
            stills_all = chosen
            field_sources["extrafanart"] = still_sites[best_still_lists.index(chosen)]

        # Stage 5: Combine and denoise tags + Tier 2 brand-specific giga_tags
        raw_tags: list[str] = []
        for s in source_chain("tags"):
            rec = records_by_source.get(s)
            if rec:
                raw_tags.extend(rec.tags)
                raw_tags.extend(rec.giga_tags)
        tags = self.clean_tags(raw_tags)

        scores: dict[str, float] = {}
        for s_id, rec in records_by_source.items():
            if rec.community_score and rec.community_score > 0:
                scores[s_id] = round(float(rec.community_score), 2)

        # Trailers: non-geo-blocked sources prioritized over DMM
        trailers: list[str] = []
        for s in source_chain("trailer_urls"):
            rec = records_by_source.get(s)
            if not rec:
                continue
            for u in rec.trailer_urls:
                if u and u not in trailers:
                    trailers.append(u)
        trailers.sort(key=lambda u: (1 if "dmm.co.jp" in u.lower() else 0))

        return NormalizedMetadata(
            canonical_key=canonical_key,
            number=canonical_key,
            title=title or canonical_key,
            original_title=original_title,
            plot=plot,
            actors=actors,
            male_actors=male_actors,
            actor_aliases_used=actor_map,
            tags=tags,
            studio=studio,
            series=series,
            publisher=publisher,
            director=director,
            release_date=release_date,
            runtime_sec=runtime_sec,
            poster_url=poster_url,
            fanart_url=fanart_url,
            extrafanart=stills_all,
            scores=scores,
            trailer_urls=trailers,
            field_sources=field_sources,
            fallback_substituted=fallback_sub,
        )
