"""Read-only provenance for source-less cards. Project stable labels, never provider URLs."""
from __future__ import annotations

import json
from typing import Any

_SITES = {
    "javbus": "JavBus", "javdb": "JavDB", "jav321": "JAV321", "avbase": "AVBASE",
    "official": "片商官网", "giga": "GIGA", "fc2": "FC2", "fc2_market": "FC2",
    "freejavbt": "FreeJavBT", "avsox": "AVSOX", "javtrailers": "JAVTrailers",
    "r18dev": "R18.dev", "mgstage": "MGS", "fc2ppvdb": "FC2PPVDB",
    "1pondo": "一本道", "10musume": "天然むすめ", "pacopacomama": "PACOPACOMAMA",
    "muramura": "Muramura", "caribbeancom": "加勒比", "tokyo_hot": "Tokyo Hot",
    "heyzo": "HEYZO", "dmm": "DMM", "fanza": "FANZA", "javlibrary": "JAVLibrary",
    "tmdb": "TMDB", "bangumi": "Bangumi", "tpdb": "ThePornDB", "stashdb": "StashDB",
    "anilist": "AniList", "dlsite": "DLsite",
}


def _site(value: Any) -> str:
    return _SITES.get(value.strip().lower(), "") if isinstance(value, str) else ""


def _mapping(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
    return raw if isinstance(raw, dict) else {}


def attach_origins(conn, cards: list[dict]) -> None:
    # The caller has already checked the user's library scope. Do not join
    # by display number, which can refer to another item, or return raw JSON.
    wanted = {int(c["id"]): c for c in cards if c.get("source_count") == 0}
    if not wanted:
        return
    # Only the current page's rows. Never load the raw scraper response into a card.
    rows = conn.execute(
        """SELECT i.id, i.legacy_metadata_id, r.source_id,
                  CASE WHEN r.source_id = 'legacy_amane' AND json_valid(r.payload_json)
                       THEN json_extract(r.payload_json, '$.field_sources') END,
                  CASE WHEN r.source_id = 'legacy_amane' AND json_valid(r.payload_json)
                       THEN json_extract(r.payload_json, '$.source_urls') END
           FROM catalog_items i LEFT JOIN scrape_raw_cache r ON r.canonical_key = i.canonical_key
           WHERE i.id IN (SELECT value FROM json_each(?))
           ORDER BY i.id, r.source_id""", (json.dumps(list(wanted)),),
    )
    for iid, legacy, provider, fields, urls in rows:
        origin = wanted[iid].setdefault("metadata_origin", {"via": "", "title_source": "", "sites": []})
        if legacy is not None or provider == "legacy_amane":
            origin["via"] = "旧 Amane 迁入"
        field_sites = _mapping(fields)
        primary = _site(field_sites.get("title"))
        if primary:
            origin["title_source"] = primary
        # Dictionary insertion order in legacy JSON is not an authority ranking.
        credits = sorted(filter(None, map(_site, field_sites.values())))
        secondary = sorted(filter(None, map(_site, [*_mapping(urls), provider])))
        sites = [origin["title_source"], *credits, *origin["sites"], *secondary]
        origin["sites"] = list(dict.fromkeys(site for site in sites if site))
    if conn.execute("SELECT 1 FROM sqlite_temp_master WHERE type='view' AND name='work_provenance'").fetchone():
        for iid, source, fields in conn.execute(
            "SELECT item_id,origin,credits_json FROM work_provenance "
            "WHERE item_id IN (SELECT value FROM json_each(?))", (json.dumps(list(wanted)),),
        ):
            origin = wanted[iid].setdefault("metadata_origin", {"via": "", "title_source": "", "sites": []})
            origin["subscription"] = source
            if not origin["via"] and not origin["sites"]:
                origin["via"] = source
                origin["title_source"] = _mapping(fields).get("title", "")
    for card in wanted.values():
        origin = card.get("metadata_origin")
        if not origin:
            continue
        main = origin["title_source"] or next(iter(origin["sites"]), "")
        via = origin["via"]
        origin["label"] = f"旧 Amane · {main}" if via == "旧 Amane 迁入" and main else via or main or "来源未记录"
