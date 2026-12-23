"""JAV & GIGA actor deduplication, cross-language identity bridging, and profile enrichment.

Strict invariants:
- Never modifies `actor_merge.py` contracts: all unattended catalog merges execute through
  `actor_merge.merge()` so `actor_identity_merges` audit logs and single-DB `actor_merge.undo()`
  remain 100% intact. Retiring profiles with `user.db` personal references or short names are
  reported in `review_required` rather than bypassed.
- Zero guessing: cross-language Chinese <-> Japanese bridges require verifiable evidence
  (solo-film official cast credit from GIGA/JAV321/AVBase/r18.dev, or verified Wikidata Q5
  human entity + Chinese Wikipedia performer article).
- Respects `locked_fields_json` and `profile_mismatch` on every write; never overwrites
  existing non-empty fields.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from server.db import actor_identity as names
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains import actor_merge
from server.domains.local_metadata import refresh_local_fts
from server.media.cn_parser import to_simplified_zh
from server.plugins.site_adapters import sites

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_BRACKET_ALIAS_RE = re.compile(r"^(.+?)\s*[（(]([^（）()]+)[）)]\s*$")
_DANGLING_PUNCT_RE = re.compile(r"[\s（(【\[]+$")
_PERFORMER_HINT_RE = re.compile(
    r"(AV|女优|女優|男优|男優|演员|演員|写真|寫真|偶像|グラビア|adult|actress|pornographic|gravure|モデル)",
    re.I,
)
_WIKI_DISAMBIG_RE = re.compile(r"\s*[（(][^()（）]+[）)]\s*$")
_GENERIC_SKIP_NAMES = frozenset({
    "未知男优", "未知女优", "未知", "佚名", "其他", "素人", "多人", "男优", "女优",
    "unknown", "anonymous", "various",
})
_GFRIENDS_RAW_ROOT = "https://raw.githubusercontent.com/gfriends/gfriends/master/Content"
_GFRIENDS_CDN_ROOT = "https://cdn.jsdelivr.net/gh/gfriends/gfriends@master/Content"


def _compact_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    return re.sub(r"[\s\u3000・･\-_（）()]+", "", s).casefold()


def _parse_json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(str(raw))
        return [str(x).strip() for x in val if isinstance(x, str) and x.strip()] if isinstance(val, list) else []
    except (ValueError, TypeError):
        return []


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(str(raw))
        return val if isinstance(val, dict) else {}
    except (ValueError, TypeError):
        return {}


def _names_related_cjk(cn_name: str, jp_name: str) -> bool:
    """Check whether a Chinese translated name and Japanese stage name share surname/kanji roots."""
    a = to_simplified_zh(_compact_key(cn_name))
    b = to_simplified_zh(_compact_key(jp_name))
    if len(a) < 2 or len(b) < 2:
        return False
    if a == b:
        return True
    # Common Japanese kanji -> simplified Chinese surname equivalences missed by basic char maps
    if a[0] == b[0]:
        return True
    if a[:2] == b[:2]:
        return True
    # Check any shared kanji of length >= 2 (e.g. 皆瀬/皆濑, 宇流木, 有加里, 加贺美/加賀美)
    common = set(a) & set(b)
    return len(common) >= 2


def _profile_score(row: dict[str, Any], *, is_followed: bool = False, work_count: int = 0) -> tuple[int, int, int, int]:
    bio = _parse_json_dict(row.get("bio_json"))
    ext = _parse_json_dict(row.get("external_ids_json"))
    aliases = _parse_json_list(row.get("aliases_json"))
    score = 0
    if str(row.get("avatar_path") or "").strip():
        score += 4
    if str(row.get("birthday") or "").strip():
        score += 2
    if bio:
        score += 3
    if str(bio.get("overview") or bio.get("bio") or "").strip():
        score += 2
    if bio.get("height") or bio.get("bust"):
        score += 2
    if aliases:
        score += 1
    if ext or bio.get("provider_ids"):
        score += 2
    if _KANA_RE.search(str(row.get("canonical_name") or "")):
        score += 1
    return (score, 1 if is_followed else 0, int(work_count), -int(row["id"]))


def _romaji_slugs(aliases: list[str]) -> list[str]:
    """Generate candidate JavDatabase URL slugs from Romaji aliases (both word orders)."""
    slugs: list[str] = []
    seen: set[str] = set()
    for raw in aliases:
        s = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii").strip()
        if not s or not re.fullmatch(r"[A-Za-z\s\-']{3,48}", s):
            continue
        parts = [re.sub(r"[^a-z]", "", p.lower()) for p in re.split(r"[\s\-]+", s) if re.sub(r"[^a-z]", "", p.lower())]
        if not parts:
            continue
        cands = ["-".join(parts)]
        if len(parts) == 2:
            cands.append(f"{parts[1]}-{parts[0]}")
        for cand in cands:
            if re.fullmatch(r"[a-z0-9-]{3,96}", cand) and cand not in seen:
                seen.add(cand)
                slugs.append(cand)
    return slugs


def _parse_gfriends_tree(raw_text: str, *, use_cdn: bool = False) -> dict[str, str]:
    """Parse gfriends Filetree.json into `{norm_key: avatar_url}` covering both original and simplified keys."""
    try:
        data = json.loads(raw_text)
    except (ValueError, TypeError):
        return {}
    content = data.get("Content") if isinstance(data, dict) else None
    if not isinstance(content, dict):
        return {}
    root = _GFRIENDS_CDN_ROOT if use_cdn else _GFRIENDS_RAW_ROOT
    index: dict[str, str] = {}
    for folder, entries in content.items():
        if not isinstance(entries, dict):
            continue
        for raw_key, rel_file in entries.items():
            if not isinstance(raw_key, str) or not isinstance(rel_file, str):
                continue
            stem = Path(raw_key).stem.strip()
            if len(stem) < 2:
                continue
            rel_path = rel_file.split("?", 1)[0].lstrip("/")
            url = f"{root}/{quote(str(folder), safe='')}/{quote(rel_path, safe='/')}"
            k1 = _compact_key(stem)
            k2 = to_simplified_zh(k1)
            if k1 and k1 not in index:
                index[k1] = url
            if k2 and k2 not in index:
                index[k2] = url
    return index


class JavActorEnrichmentService:
    """Bounded, verifiable JAV/GIGA actor deduplication, cross-language bridging, and enrichment."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        scraper: Any | None = None,
        creator_enrichment: Any | None = None,
        creator_packs: Any | None = None,
        assets_dir: Path | None = None,
        proxy_router: Any | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.scraper = scraper
        self.creator_enrichment = creator_enrichment
        self.creator_packs = creator_packs
        self.assets_dir = Path(assets_dir) if assets_dir is not None else db.backups_dir.parent / "assets"
        self.proxy_router = proxy_router
        self._transport = transport
        self._gfriends_cache: tuple[float, dict[str, str]] | None = None
        self._bg_cooldowns: dict[int, float] = {}

    def _http_get_json(self, url: str, *, params: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any] | None:
        kw: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "headers": {"User-Agent": "AVera/1.0 (https://github.com/dogmicats/AVera; actor enrichment)"},
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        try:
            with httpx.Client(**kw) as client:
                resp = client.get(url, params=params)
                if resp.status_code != 200:
                    return None
                data = resp.json()
                return data if isinstance(data, dict) else None
        except (httpx.HTTPError, OSError, ValueError, TypeError):
            return None

    def _lookup_zhwiki_wikidata(self, query_name: str, *, existing_birthday: str = "") -> dict[str, Any] | None:
        """Query zh.wikipedia + Wikidata for a verified human JAV/performer entity."""
        nm = str(query_name or "").strip()
        if not nm or nm.casefold() in _GENERIC_SKIP_NAMES:
            return None
        wdata = self._http_get_json(
            "https://zh.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "titles": nm,
                "redirects": "1",
                "converttitles": "1",
                "prop": "pageprops|extracts|langlinks",
                "lllang": "ja",
                "exintro": "1",
                "explaintext": "1",
                "format": "json",
            },
        )
        if not wdata:
            return None
        pages = (wdata.get("query") or {}).get("pages") or {}
        page = next((p for p in pages.values() if isinstance(p, dict) and not p.get("missing")), None)
        if not page:
            return None
        qid = str((page.get("pageprops") or {}).get("wikibase_item") or "").strip().upper()
        if not re.fullmatch(r"Q[1-9][0-9]{0,13}", qid):
            return None
        overview = str(page.get("extract") or "").strip()
        ja_title = ""
        for ll in page.get("langlinks") or []:
            if isinstance(ll, dict) and ll.get("lang") == "ja":
                raw_ja = str(ll.get("*") or ll.get("title") or "").strip()
                ja_title = _WIKI_DISAMBIG_RE.sub("", raw_ja).strip()
                break

        wd = self._http_get_json(
            "https://www.wikidata.org/w/api.php",
            params={
                "action": "wbgetentities",
                "ids": qid,
                "props": "labels|claims|descriptions",
                "languages": "ja|en|zh|zh-hans|zh-hant",
                "format": "json",
                "maxlag": "5",
            },
        )
        if not wd:
            return None
        ent = ((wd.get("entities") or {}).get(qid)) or {}
        if ent.get("id") != qid:
            return None
        claims = ent.get("claims") or {}
        is_human = any(
            c.get("rank") != "deprecated"
            and ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value", {}).get("id") == "Q5"
            for c in claims.get("P31") or []
            if isinstance(c, dict)
        )
        if not is_human:
            return None

        descs = " ".join(
            str(v.get("value") or "")
            for v in (ent.get("descriptions") or {}).values()
            if isinstance(v, dict)
        )
        if not _PERFORMER_HINT_RE.search(f"{overview} {descs}"):
            return None

        labels = {
            lang: str(v.get("value") or "").strip()
            for lang, v in (ent.get("labels") or {}).items()
            if isinstance(v, dict) and isinstance(v.get("value"), str) and v.get("value").strip()
        }
        zh_title = _WIKI_DISAMBIG_RE.sub("", str(page.get("title") or "").strip()).strip()
        redirects = [
            str(r.get("from") or "").strip()
            for r in ((wdata.get("query") or {}).get("redirects") or [])
            if isinstance(r, dict)
        ]
        normalized_from = [
            str(r.get("from") or "").strip()
            for r in ((wdata.get("query") or {}).get("normalized") or [])
            if isinstance(r, dict)
        ]
        known_q = to_simplified_zh(_compact_key(nm))
        returned_keys = {
            to_simplified_zh(_compact_key(v))
            for v in [zh_title, ja_title, *labels.values(), *redirects, *normalized_from]
            if v
        }
        if known_q and known_q not in returned_keys:
            return None

        birthday = ""
        for c in claims.get("P569") or []:
            if not isinstance(c, dict) or c.get("rank") == "deprecated":
                continue
            when = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
            if isinstance(when, dict) and int(when.get("precision") or 0) >= 11:
                cand_bd = str(when.get("time") or "").lstrip("+")[:10]
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cand_bd):
                    birthday = cand_bd
                    break
        if existing_birthday and birthday and existing_birthday != birthday:
            return None

        ja_name = ja_title or labels.get("ja", "")
        if ja_name:
            ja_name = _WIKI_DISAMBIG_RE.sub("", ja_name).strip()
        alias_pool = [ja_name, labels.get("ja", ""), labels.get("en", ""), zh_title,
                      labels.get("zh", ""), labels.get("zh-hans", ""), labels.get("zh-hant", "")]
        valid_aliases = list(dict.fromkeys(a for a in alias_pool if a and names.valid_alias(a)))
        return {
            "wikidata": qid,
            "ja_name": ja_name if names.valid_alias(ja_name) else "",
            "aliases": valid_aliases,
            "birthday": birthday,
            "overview": overview[:1200] if overview else "",
        }

    def _probe_solo_film_jp_name(
        self,
        cconn: Any,
        actor: dict[str, Any],
        *,
        allow_network: bool,
        film_budget_ref: list[int],
    ) -> tuple[str, str]:
        """Use solo-cast films (`len(actors_json)==1`) to prove an official Japanese actor name."""
        aid = int(actor["id"])
        cn_name = str(actor["canonical_name"] or "").strip()
        rows = cconn.execute(
            "SELECT ci.canonical_key, ci.number, ci.studio "
            "FROM catalog_items ci JOIN item_actors ia ON ia.item_id = ci.id "
            "WHERE ia.actor_id = ? AND json_valid(ci.actors_json) AND json_array_length(ci.actors_json) = 1 "
            "ORDER BY ci.id DESC LIMIT 6",
            (aid,),
        ).fetchall()
        if not rows:
            return "", ""

        votes: Counter[str] = Counter()
        direct_giga: str = ""
        offline = getattr(self.scraper, "r18", None) if self.scraper else None
        offline_ready = bool(offline and getattr(offline, "ready", False))
        adapters = getattr(self.scraper, "_adapters", {}) if self.scraper else {}
        probed_online = 0

        for r in rows:
            ck = str(r["canonical_key"] or r["number"] or "").strip().upper()
            studio = str(r["studio"] or "").strip()
            if not ck:
                continue
            found_actors: list[tuple[str, list[str]]] = []

            # 1) Zero-network: existing scrape_raw_cache from authoritative Japanese sources
            for cr in cconn.execute(
                "SELECT source_id, payload_json FROM scrape_raw_cache "
                "WHERE canonical_key = ? AND source_id IN ('giga','jav321','avbase','javbus','javdb')",
                (ck,),
            ).fetchall():
                try:
                    payload = json.loads(cr["payload_json"] or "{}")
                except (ValueError, TypeError):
                    continue
                acts = [str(x).strip() for x in (payload.get("actors") or []) if isinstance(x, str) and x.strip()]
                if len(acts) == 1:
                    found_actors.append((str(cr["source_id"]), acts))

            # 2) Zero-network: local offline r18.dev index
            if not found_actors and offline_ready and hasattr(offline, "lookup_code"):
                try:
                    rec = offline.lookup_code(ck)
                    acts = [str(x).strip() for x in (rec.get("actors") or []) if isinstance(x, str) and x.strip()] if isinstance(rec, dict) else []
                    if len(acts) == 1:
                        found_actors.append(("r18dev_local", acts))
                except Exception:
                    pass

            # 3) Bounded online fetch (max 2 solo films per actor)
            if not found_actors and allow_network and probed_online < 2 and film_budget_ref[0] > 0 and adapters:
                is_giga = ("giga" in studio.lower()) or ("ギガ" in studio)
                order = ("giga", "jav321", "avbase") if is_giga else ("jav321", "avbase", "giga")
                probed_online += 1
                film_budget_ref[0] -= 1
                for sid in order:
                    ad = adapters.get(sid)
                    if ad is None:
                        continue
                    try:
                        if hasattr(ad, "applies_to") and not ad.applies_to(ck):
                            continue
                        raw = ad.fetch(ck)
                    except Exception:
                        continue
                    acts = [str(x).strip() for x in (getattr(raw, "actors", None) or []) if isinstance(x, str) and x.strip()] if raw else []
                    if len(acts) == 1:
                        found_actors.append((sid, acts))
                        break

            for sid, acts in found_actors:
                cand = acts[0]
                if not names.valid_alias(cand) or _compact_key(cand) == _compact_key(cn_name):
                    continue
                if sid == "giga":
                    direct_giga = cand
                votes[cand] += 1

            if direct_giga:
                return direct_giga, "solo_film_giga"
            if votes:
                top_name, top_n = votes.most_common(1)[0]
                if top_n >= 2:
                    return top_name, "solo_film_multi"

        if votes:
            top_name, top_n = votes.most_common(1)[0]
            if top_n >= 2:
                return top_name, "solo_film_multi"
            if _names_related_cjk(cn_name, top_name):
                return top_name, "solo_film_cjk_corroborated"
        return "", ""

    def _apply_profile_fields(
        self,
        cconn: Any,
        actor_id: int,
        *,
        aliases: list[str] | None = None,
        avatar_url: str = "",
        birthday: str = "",
        overview: str = "",
        bio_patch: dict[str, Any] | None = None,
        ext_patch: dict[str, str] | None = None,
        now: str = "",
    ) -> bool:
        """Fill ONLY unlocked empty fields on an actor profile while checking `profile_mismatch`."""
        row = cconn.execute("SELECT * FROM actors WHERE id = ?", (actor_id,)).fetchone()
        if not row or not row["auto_match_enabled"] or row["creator_kind"] != "jav_actor":
            return False
        if actor_merge.profile_mismatch(row, birthday or "", "", ext_patch or {}):
            return False
        now = now or utc_now_iso()
        locks = set(_parse_json_list(row["locked_fields_json"]))
        changed = False

        if aliases and not (locks & {"aliases", "aliases_json"}):
            added = names.remember(cconn, actor_id, aliases, now)
            if added:
                changed = True

        new_avatar = str(row["avatar_path"] or "")
        if avatar_url and not new_avatar and "avatar_path" not in locks:
            new_avatar = avatar_url
            changed = True

        new_birthday = str(row["birthday"] or "")
        if birthday and not new_birthday and "birthday" not in locks:
            new_birthday = birthday
            changed = True

        bio = _parse_json_dict(row["bio_json"])
        bio_changed = False
        if not (locks & {"bio", "bio_json"}):
            if overview and not str(bio.get("overview") or bio.get("bio") or "").strip():
                bio["overview"] = overview
                bio_changed = True
            for k, v in (bio_patch or {}).items():
                if v is not None and v != "" and not bio.get(k):
                    bio[k] = v
                    bio_changed = True
            if ext_patch:
                pids = bio.get("provider_ids") if isinstance(bio.get("provider_ids"), dict) else {}
                pids = dict(pids)
                for ek, ev in ext_patch.items():
                    if ev and not pids.get(ek):
                        pids[ek] = ev
                        bio_changed = True
                if pids:
                    bio["provider_ids"] = pids
        if bio_changed:
            changed = True

        ext = _parse_json_dict(row["external_ids_json"])
        ext_changed = False
        if ext_patch and not (locks & {"external_ids", "external_ids_json"}):
            for ek, ev in ext_patch.items():
                if ev and not ext.get(ek):
                    ext[ek] = ev
                    ext_changed = True
        if ext_changed:
            changed = True

        if new_avatar != str(row["avatar_path"] or "") or new_birthday != str(row["birthday"] or "") or bio_changed or ext_changed:
            cconn.execute(
                "UPDATE actors SET avatar_path=?, birthday=?, bio_json=?, external_ids_json=?, updated_at=? WHERE id=?",
                (
                    new_avatar,
                    new_birthday,
                    json.dumps(bio, ensure_ascii=False, sort_keys=True) if bio_changed else row["bio_json"],
                    json.dumps(ext, ensure_ascii=False, sort_keys=True) if ext_changed else row["external_ids_json"],
                    now,
                    actor_id,
                ),
            )
        return changed

    def _rename_actor_inplace(self, cconn: Any, actor_id: int, old_name: str, new_name: str, extra_aliases: list[str], now: str) -> bool:
        """Cleanly rename a dirty canonical_name in-place when new_name is unused."""
        if not new_name or new_name == old_name:
            return False
        if cconn.execute("SELECT 1 FROM actors WHERE canonical_name = ? AND id != ?", (new_name, actor_id)).fetchone():
            return False
        row = cconn.execute("SELECT aliases_json, locked_fields_json FROM actors WHERE id = ?", (actor_id,)).fetchone()
        if not row:
            return False
        locks = set(_parse_json_list(row["locked_fields_json"]))
        if locks & {"canonical_name", "name"}:
            return False
        aliases = _parse_json_list(row["aliases_json"])
        if not (locks & {"aliases", "aliases_json"}):
            seen = {names.spelling(n) for n in [new_name, *aliases]}
            for cand in extra_aliases:
                if names.valid_alias(cand) and names.spelling(cand) not in seen:
                    aliases.append(cand.strip())
                    seen.add(names.spelling(cand))
        cconn.execute(
            "UPDATE actors SET canonical_name=?, aliases_json=?, updated_at=? WHERE id=?",
            (new_name, json.dumps(aliases, ensure_ascii=False), now, actor_id),
        )
        for item in cconn.execute(
            "SELECT ci.id, ci.actors_json, ci.locked_fields_json FROM catalog_items ci "
            "JOIN item_actors ia ON ia.item_id = ci.id WHERE ia.actor_id = ?",
            (actor_id,),
        ).fetchall():
            if {"actors", "actors_json"} & set(_parse_json_list(item["locked_fields_json"])):
                continue
            cast = _parse_json_list(item["actors_json"])
            new_cast = list(dict.fromkeys(new_name if n == old_name else n for n in cast))
            if new_cast != cast:
                cconn.execute(
                    "UPDATE catalog_items SET actors_json=?, updated_at=? WHERE id=?",
                    (json.dumps(new_cast, ensure_ascii=False), now, int(item["id"])),
                )
                refresh_local_fts(cconn, int(item["id"]))
        return True

    def _clean_dirty_names(self, cconn: Any, *, dry_run: bool, now: str) -> list[dict[str, Any]]:
        """Normalize parenthesized alias strings and dangling brackets on jav_actor rows."""
        actions: list[dict[str, Any]] = []
        rows = [
            dict(r)
            for r in cconn.execute(
                "SELECT * FROM actors WHERE creator_kind='jav_actor' AND auto_match_enabled=1 ORDER BY id ASC"
            ).fetchall()
        ]
        for row in rows:
            raw = str(row["canonical_name"] or "").strip()
            aid = int(row["id"])
            primary = ""
            extra: list[str] = []

            m = _BRACKET_ALIAS_RE.match(raw)
            if m:
                primary = m.group(1).strip()
                extra = [p.strip() for p in re.split(r"[、,，/]+", m.group(2)) if p.strip()]
            elif _DANGLING_PUNCT_RE.search(raw):
                cleaned = _DANGLING_PUNCT_RE.sub("", raw).strip()
                if cleaned and cleaned != raw:
                    primary = cleaned

            if not primary or primary == raw:
                continue

            # Check if primary or any extracted alias already maps to another unambiguous jav_actor
            target = None
            for cand in [primary, *extra]:
                if not names.valid_alias(cand):
                    continue
                hits = [r for r in names.candidates(cconn, cand) if int(r["id"]) != aid and r["creator_kind"] == "jav_actor"]
                if len(hits) == 1:
                    target = hits[0]
                    break

            if target is not None:
                # Try to rename dirty row to a clean unused alias if raw contains banned separator chars (e.g. '、'),
                # otherwise remember raw directly on target so Phase 3 merges via actor_merge.merge().
                action = {
                    "actor_id": aid,
                    "old_name": raw,
                    "action": "link_to_existing",
                    "target_id": int(target["id"]),
                    "target_name": str(target["canonical_name"]),
                    "extracted_aliases": [primary, *extra],
                }
                actions.append(action)
                if not dry_run:
                    usable = raw
                    if not names.valid_alias(raw):
                        # Pick a clean temporary spelling that passes valid_alias so actor_merge can fold it cleanly
                        clean_candidates = [primary, *extra]
                        picked = next(
                            (
                                c for c in clean_candidates
                                if names.valid_alias(c)
                                and len(names.key(c)) >= 3
                                and not cconn.execute("SELECT 1 FROM actors WHERE canonical_name=? AND id!=?", (c, aid)).fetchone()
                            ),
                            "",
                        )
                        if picked and self._rename_actor_inplace(cconn, aid, raw, picked, [], now):
                            usable = picked
                    names.remember(cconn, int(target["id"]), [usable, primary, *extra], now)
                    names.refresh(cconn)
            else:
                # Rename in-place to clean primary and preserve inner aliases
                if not cconn.execute("SELECT 1 FROM actors WHERE canonical_name=? AND id!=?", (primary, aid)).fetchone():
                    actions.append({
                        "actor_id": aid,
                        "old_name": raw,
                        "new_name": primary,
                        "action": "rename_inplace",
                        "extracted_aliases": extra,
                    })
                    if not dry_run:
                        self._rename_actor_inplace(cconn, aid, raw, primary, extra, now)
                        names.refresh(cconn)
        return actions

    def reconcile_jav_actors(
        self,
        *,
        dry_run: bool = False,
        allow_network: bool = True,
        bridge_limit: int = 120,
        film_budget: int = 80,
    ) -> dict[str, Any]:
        """Clean dirty actor spellings, bridge Chinese/GIGA actors to Japanese names, and safely merge duplicates."""
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            followed_names = {
                str(r[0]).casefold()
                for r in uconn.execute("SELECT actor_key FROM radar_follows").fetchall()
            }

        # Track merges already recorded before this run so hook-triggered merges in Phase 1/2 are reported too
        with self.db.catalog_db() as cconn:
            prior_merges = {
                int(r[0]) for r in cconn.execute("SELECT old_id FROM actor_identity_merges").fetchall()
            } if names.available(cconn) else set()

        # Phase 1: Clean parenthesized / dangling dirty names
        with self.db.catalog_db() as cconn:
            cconn.execute("BEGIN IMMEDIATE")
            if names.available(cconn):
                names.refresh(cconn)
            cleaned_names = self._clean_dirty_names(cconn, dry_run=dry_run, now=now)
            if dry_run:
                cconn.rollback()

        # Phase 2: Cross-language identity bridge (solo-film ground truth + zhwiki/Wikidata)
        bridged: list[dict[str, Any]] = []
        film_budget_ref = [max(0, int(film_budget))]
        with self.db.catalog_db() as cconn:
            candidates_sql = (
                "SELECT a.*, COUNT(DISTINCT ia.item_id) AS work_count "
                "FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                "WHERE a.creator_kind='jav_actor' AND a.auto_match_enabled=1 "
                "GROUP BY a.id ORDER BY work_count DESC, a.id ASC"
            )
            bridge_targets = []
            for r in cconn.execute(candidates_sql).fetchall():
                d = dict(r)
                nm = str(d["canonical_name"] or "").strip()
                if not nm or nm.casefold() in _GENERIC_SKIP_NAMES:
                    continue
                all_spellings = [nm, *_parse_json_list(d["aliases_json"])]
                has_kana = any(_KANA_RE.search(s) for s in all_spellings)
                is_empty_shell = (not str(d["avatar_path"] or "").strip()) and (str(d["bio_json"] or "{}") in ("", "{}"))
                if (not has_kana) or is_empty_shell:
                    bridge_targets.append(d)
                if len(bridge_targets) >= max(0, int(bridge_limit)):
                    break

        for actor in bridge_targets:
            aid = int(actor["id"])
            cn_name = str(actor["canonical_name"] or "").strip()
            with self.db.catalog_db() as cconn:
                jp_name, proof = self._probe_solo_film_jp_name(
                    cconn, actor, allow_network=allow_network, film_budget_ref=film_budget_ref
                )
            wiki_info = None
            if not jp_name and allow_network and not _KANA_RE.search(cn_name):
                wiki_info = self._lookup_zhwiki_wikidata(cn_name, existing_birthday=str(actor.get("birthday") or ""))
                if wiki_info and wiki_info.get("ja_name"):
                    jp_name = wiki_info["ja_name"]
                    proof = "zhwiki_wikidata"

            if not jp_name and not wiki_info:
                continue

            with self.db.catalog_db() as cconn:
                cconn.execute("BEGIN IMMEDIATE")
                if names.available(cconn):
                    names.refresh(cconn)
                cur_actor = cconn.execute("SELECT * FROM actors WHERE id = ?", (aid,)).fetchone()
                if not cur_actor:
                    cconn.rollback()
                    continue
                existing_target = None
                if jp_name:
                    hits = [
                        r for r in names.candidates(cconn, jp_name)
                        if int(r["id"]) != aid and r["creator_kind"] == "jav_actor" and r["auto_match_enabled"]
                    ]
                    if len(hits) == 1:
                        cand_target = hits[0]
                        co_cast = cconn.execute(
                            "SELECT 1 FROM item_actors a JOIN item_actors b ON a.item_id = b.item_id "
                            "WHERE a.actor_id = ? AND b.actor_id = ? LIMIT 1",
                            (aid, int(cand_target["id"])),
                        ).fetchone()
                        if not co_cast:
                            existing_target = cand_target

                if existing_target is not None:
                    # Prefer recording the retiring Chinese name on the richer/target actor
                    # so `actor_merge.merge()` can cleanly fold `aid` -> `target` with full undo!
                    bridged.append({
                        "actor_id": aid,
                        "name": cn_name,
                        "jp_name": jp_name,
                        "proof": proof,
                        "matched_target_id": int(existing_target["id"]),
                        "matched_target_name": str(existing_target["canonical_name"]),
                    })
                    if not dry_run:
                        extra_al = [cn_name, jp_name, *((wiki_info or {}).get("aliases") or [])]
                        self._apply_profile_fields(
                            cconn,
                            int(existing_target["id"]),
                            aliases=extra_al,
                            birthday=(wiki_info or {}).get("birthday", ""),
                            overview=(wiki_info or {}).get("overview", ""),
                            ext_patch={"wikidata": wiki_info["wikidata"]} if wiki_info and wiki_info.get("wikidata") else None,
                            now=now,
                        )
                        if names.available(cconn):
                            names.refresh(cconn)
                    else:
                        cconn.rollback()
                else:
                    bridged.append({
                        "actor_id": aid,
                        "name": cn_name,
                        "jp_name": jp_name,
                        "proof": proof or "zhwiki_wikidata",
                        "matched_target_id": 0,
                        "matched_target_name": "",
                    })
                    if not dry_run:
                        extra_al = ([jp_name] if jp_name else []) + ((wiki_info or {}).get("aliases") or [])
                        self._apply_profile_fields(
                            cconn,
                            aid,
                            aliases=extra_al,
                            birthday=(wiki_info or {}).get("birthday", ""),
                            overview=(wiki_info or {}).get("overview", ""),
                            ext_patch={"wikidata": wiki_info["wikidata"]} if wiki_info and wiki_info.get("wikidata") else None,
                            now=now,
                        )
                        if names.available(cconn):
                            names.refresh(cconn)
                    else:
                        cconn.rollback()

        # Phase 3: Deterministic safe merges strictly via `actor_merge.merge()`
        merged: list[dict[str, Any]] = []
        review_required: list[dict[str, Any]] = []
        assets_root = self.assets_dir.parent if self.assets_dir.name == "assets" else self.db.backups_dir.parent

        with actor_merge.AccountCheck(self.db.user_path, assets=assets_root, readonly=dry_run) as check, self.db.catalog_db() as cconn:
            cconn.execute("BEGIN IMMEDIATE")
            if not names.available(cconn):
                cconn.rollback()
                return {
                    "ok": True,
                    "dry_run": dry_run,
                    "cleaned_names": cleaned_names,
                    "bridged": bridged,
                    "merged": merged,
                    "review_required": review_required,
                }
            names.refresh(cconn)
            work_counts = dict(
                cconn.execute("SELECT actor_id, COUNT(DISTINCT item_id) FROM item_actors GROUP BY actor_id").fetchall()
            )
            jav_rows = [
                dict(r)
                for r in cconn.execute(
                    "SELECT * FROM actors WHERE creator_kind='jav_actor' AND auto_match_enabled=1 ORDER BY id ASC"
                ).fetchall()
            ]
            by_id = {int(r["id"]): r for r in jav_rows}

            candidate_pairs: dict[tuple[int, int], str] = {}

            # 3a) Space/punctuation/NFKC exact canonical collision
            compact_groups: dict[str, list[int]] = defaultdict(list)
            for r in jav_rows:
                ck = _compact_key(r["canonical_name"])
                if ck and len(ck) >= 2:
                    compact_groups[ck].append(int(r["id"]))
            for aids in compact_groups.values():
                if len(aids) == 2:
                    pair = (min(aids), max(aids))
                    candidate_pairs.setdefault(pair, "space_punct_match")

            # 3b) Unambiguous direct canonical-to-alias link (ONLY when `actor_name_keys` matches exactly {A, B})
            for r in jav_rows:
                aid = int(r["id"])
                cname = str(r["canonical_name"] or "").strip()
                if not names.valid_alias(cname):
                    continue
                hits = [
                    int(h["id"])
                    for h in names.candidates(cconn, cname)
                    if h["creator_kind"] == "jav_actor" and h["auto_match_enabled"]
                ]
                if len(hits) == 2 and aid in hits:
                    other_id = hits[0] if hits[1] == aid else hits[1]
                    if other_id in by_id:
                        # Ensure canonical_name actually appears in other's aliases or normalized canonical_name
                        other_row = by_id[other_id]
                        other_keys = {names.key(s) for s in [other_row["canonical_name"], *names.words(other_row["aliases_json"])]}
                        if names.key(cname) in other_keys:
                            pair = (min(aid, other_id), max(aid, other_id))
                            candidate_pairs.setdefault(pair, "unambiguous_alias")

            # 3c) Shared verified authoritative external ID (`wikidata` / `javdatabase`)
            ext_groups: dict[tuple[str, str], list[int]] = defaultdict(list)
            for r in jav_rows:
                aid = int(r["id"])
                eids = _parse_json_dict(r["external_ids_json"])
                bio_pids = _parse_json_dict(r["bio_json"]).get("provider_ids") or {}
                merged_ids = {**(bio_pids if isinstance(bio_pids, dict) else {}), **eids}
                for prov in ("wikidata", "javdatabase"):
                    val = str(merged_ids.get(prov) or "").strip()
                    if val and val.casefold() not in {"0", "-1", "unknown", "null", "none"}:
                        ext_groups[(prov, val.casefold())].append(aid)
            for aids in ext_groups.values():
                if len(aids) == 2:
                    pair = (min(aids), max(aids))
                    candidate_pairs.setdefault(pair, "shared_provider_id")

            retired: set[int] = set()
            for (id_a, id_b), pair_reason in sorted(candidate_pairs.items()):
                if id_a in retired or id_b in retired:
                    continue
                row_a = actor_merge._profile(cconn, id_a)
                row_b = actor_merge._profile(cconn, id_b)
                if not row_a or not row_b:
                    continue
                score_a = _profile_score(
                    row_a,
                    is_followed=str(row_a["canonical_name"]).casefold() in followed_names,
                    work_count=work_counts.get(id_a, 0),
                )
                score_b = _profile_score(
                    row_b,
                    is_followed=str(row_b["canonical_name"]).casefold() in followed_names,
                    work_count=work_counts.get(id_b, 0),
                )
                keep, source = (row_a, row_b) if score_a >= score_b else (row_b, row_a)

                # Ensure direct alias link on keep (and reciprocal if source has its own aliases) so
                # `actor_merge.merge()` evaluates the exact verified pair cleanly.
                keep_aliases = names.words(keep["aliases_json"])
                src_aliases = names.words(source["aliases_json"])
                merge_reason = "added_alias"
                if source["canonical_name"] not in keep_aliases and names.key(source["canonical_name"]) != names.key(keep["canonical_name"]):
                    names.remember(cconn, keep["id"], [source["canonical_name"]], now)
                    names.refresh(cconn)
                    keep = actor_merge._profile(cconn, keep["id"]) or keep
                    keep_aliases = names.words(keep["aliases_json"])
                if src_aliases:
                    if keep["canonical_name"] not in src_aliases:
                        names.remember(cconn, source["id"], [keep["canonical_name"]], now)
                        names.refresh(cconn)
                        source = actor_merge._profile(cconn, source["id"]) or source
                    merge_reason = "confirmed_pair"

                blocked = actor_merge.merge(cconn, check, keep["id"], source["id"], merge_reason)
                if not blocked:
                    names.refresh(cconn)
                    cconn.execute("DELETE FROM actor_name_changes WHERE actor_id = ?", (keep["id"],))
                    retired.add(source["id"])
                    merged.append({
                        "keep_id": keep["id"],
                        "keep_name": keep["canonical_name"],
                        "source_id": source["id"],
                        "source_name": source["canonical_name"],
                        "reason": pair_reason,
                        "source_works": work_counts.get(source["id"], 0),
                    })
                else:
                    review_required.append({
                        "keep_id": keep["id"],
                        "keep_name": keep["canonical_name"],
                        "source_id": source["id"],
                        "source_name": source["canonical_name"],
                        "pair_reason": pair_reason,
                        "blocked_reason": blocked,
                    })

            if dry_run:
                cconn.rollback()
            else:
                names.refresh(cconn)
                cconn.execute("DELETE FROM actor_name_changes")
                # Also include any merges performed automatically by `catalog_db()`'s reconcile hook during Phase 1/2
                seen_old = {int(m["source_id"]) for m in merged}
                for mr in cconn.execute(
                    "SELECT old_id, keep_id, reason, old_profile, credits FROM actor_identity_merges"
                ).fetchall():
                    oid = int(mr["old_id"])
                    if oid in prior_merges or oid in seen_old:
                        continue
                    kid = int(mr["keep_id"])
                    old_prof = _parse_json_dict(mr["old_profile"])
                    keep_row = cconn.execute("SELECT canonical_name FROM actors WHERE id = ?", (kid,)).fetchone()
                    credits_list = _parse_json_list(mr["credits"]) if False else (json.loads(mr["credits"] or "[]") if mr["credits"] else [])
                    merged.append({
                        "keep_id": kid,
                        "keep_name": str(keep_row["canonical_name"]) if keep_row else str(kid),
                        "source_id": oid,
                        "source_name": str(old_prof.get("canonical_name") or oid),
                        "reason": str(mr["reason"] or "reconciled"),
                        "source_works": len(credits_list) if isinstance(credits_list, list) else 0,
                    })
                    seen_old.add(oid)

        return {
            "ok": True,
            "dry_run": dry_run,
            "cleaned_names": cleaned_names,
            "bridged": bridged,
            "merged": merged,
            "review_required": review_required,
            "summary": {
                "cleaned": len(cleaned_names),
                "bridged": len(bridged),
                "merged": len(merged),
                "review_required": len(review_required),
            },
        }

    def _load_gfriends_index(self, *, force: bool = False, max_age_hours: int = 168) -> dict[str, str]:
        """Load or refresh the gfriends avatar index, cached locally on disk for 7 days."""
        now_ts = time.time()
        if not force and self._gfriends_cache and (now_ts - self._gfriends_cache[0]) < 3600:
            return self._gfriends_cache[1]

        cache_path = self.assets_dir / "gfriends_avatar_index.json"
        if not force and cache_path.is_file():
            try:
                age_h = (now_ts - cache_path.stat().st_mtime) / 3600.0
                if age_h < max_age_hours:
                    loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict) and loaded:
                        self._gfriends_cache = (now_ts, loaded)
                        return loaded
            except (OSError, ValueError, TypeError):
                pass

        # Fetch Filetree.json directly (with CDN fallback) and also keep creator_packs metadata updated
        from server.domains.creator_enrichment import GFRIENDS_DEFAULT_URLS

        view = sites(self.db)
        for idx, url in enumerate(GFRIENDS_DEFAULT_URLS):
            key = view.match(url, ("gfriends", "gfriends_raw"))
            eff_url = view.url(key, url)
            kw: dict[str, Any] = {
                "timeout": 20.0,
                "follow_redirects": True,
                "headers": {"User-Agent": "AVera-gfriends/1.0"},
            }
            if self._transport is not None:
                kw["transport"] = self._transport
            elif self.proxy_router is not None:
                kw["trust_env"] = False
                _, px = self.proxy_router.resolve(eff_url, channel="scraper_proxy")
                if px:
                    kw["proxy"] = px
            try:
                with httpx.Client(**view.client_options(key, eff_url, kw)) as hc:
                    resp = hc.get(eff_url)
                if resp.status_code == 200 and resp.text.strip():
                    parsed = _parse_gfriends_tree(resp.text, use_cdn=(idx > 0))
                    if parsed:
                        try:
                            cache_path.parent.mkdir(parents=True, exist_ok=True)
                            cache_path.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
                        except OSError:
                            pass
                        # Record sync timestamp in creator_packs for visibility
                        try:
                            now = utc_now_iso()
                            with self.db.catalog_db() as cconn:
                                cconn.execute(
                                    "INSERT INTO creator_packs(pack_id, name, source_url, pack_format, entry_count, enabled, last_synced_at, created_at, updated_at) "
                                    "VALUES('gfriends_official','gfriends 内置开源演员头像库',?,'gfriends_json',?,1,?,?,?) "
                                    "ON CONFLICT(pack_id) DO UPDATE SET source_url=excluded.source_url, entry_count=excluded.entry_count, "
                                    "last_synced_at=excluded.last_synced_at, updated_at=excluded.updated_at",
                                    (eff_url, len(parsed), now, now, now),
                                )
                        except Exception:
                            pass
                        self._gfriends_cache = (now_ts, parsed)
                        return parsed
            except (httpx.HTTPError, OSError, ValueError):
                continue
        return {}

    def _enrich_via_javdatabase(self, cconn: Any, actor: dict[str, Any], *, now: str) -> bool:
        adapters = getattr(self.scraper, "_adapters", {}) if self.scraper else {}
        jdb = adapters.get("javdatabase")
        if jdb is None or not hasattr(jdb, "fetch_idol_profile"):
            return False
        aid = int(actor["id"])
        cname = str(actor["canonical_name"] or "").strip()
        aliases = _parse_json_list(actor["aliases_json"])
        cand_names = list(dict.fromkeys([cname, *aliases]))
        slugs = _romaji_slugs(cand_names)

        # If no Romaji alias yet, try 1 non-GIGA work on JavDatabase to discover idol slug
        if not slugs:
            work = cconn.execute(
                "SELECT ci.canonical_key FROM catalog_items ci "
                "JOIN item_actors ia ON ia.item_id = ci.id "
                "WHERE ia.actor_id = ? AND lower(coalesce(ci.studio,'')) NOT LIKE '%giga%' "
                "AND lower(coalesce(ci.studio,'')) NOT LIKE '%ギガ%' "
                "ORDER BY ci.id DESC LIMIT 1",
                (aid,),
            ).fetchone()
            if work:
                try:
                    _, found_slugs = jdb.product(str(work["canonical_key"]))
                    slugs.extend(sorted(found_slugs)[:3])
                except Exception:
                    pass

        for slug in slugs[:3]:
            try:
                profile = jdb.fetch_idol_profile(slug, candidate_names=cand_names)
            except Exception:
                continue
            if not profile:
                continue
            bio_patch = {
                k: profile[k]
                for k in ("height", "bust", "waist", "hip", "cup", "birthplace")
                if profile.get(k) not in (None, "")
            }
            return self._apply_profile_fields(
                cconn,
                aid,
                aliases=[profile["jp_name"]] if profile.get("jp_name") else [],
                avatar_url=str(profile.get("avatar_url") or ""),
                birthday=str(profile.get("birthday") or ""),
                bio_patch=bio_patch,
                ext_patch={"javdatabase": str(profile.get("slug") or slug)},
                now=now,
            )
        return False

    def enrich_jav_actors(
        self,
        *,
        limit: int = 200,
        include_gfriends: bool = True,
        include_javdatabase: bool = True,
        include_wiki: bool = True,
        include_yunet: bool = True,
        giga_first: bool = True,
        gfriends_index: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Fill missing avatar, birthday, measurements, overview, and aliases for JAV & GIGA actors."""
        now = utc_now_iso()
        gfriends_filled = 0
        javdb_filled = 0
        wiki_filled = 0
        yunet_filled = 0

        # Step 1: Zero-per-actor-request bulk avatar backfill via gfriends index (matches canonical + all aliases!)
        if include_gfriends:
            gf_idx = gfriends_index if gfriends_index is not None else self._load_gfriends_index()
            if gf_idx:
                with self.db.catalog_db() as cconn:
                    cconn.execute("BEGIN IMMEDIATE")
                    missing_av = cconn.execute(
                        "SELECT DISTINCT a.id, a.canonical_name, a.aliases_json, a.locked_fields_json "
                        "FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                        "WHERE a.creator_kind='jav_actor' AND a.auto_match_enabled=1 "
                        "AND coalesce(trim(a.avatar_path), '') = ''"
                    ).fetchall()
                    for r in missing_av:
                        locks = set(_parse_json_list(r["locked_fields_json"]))
                        if "avatar_path" in locks:
                            continue
                        all_names = [str(r["canonical_name"] or ""), *_parse_json_list(r["aliases_json"])]
                        hit_url = ""
                        for nm in all_names:
                            k1 = _compact_key(nm)
                            k2 = to_simplified_zh(k1)
                            hit_url = gf_idx.get(k1) or gf_idx.get(k2) or ""
                            if hit_url:
                                break
                        if hit_url:
                            cconn.execute(
                                "UPDATE actors SET avatar_path=?, updated_at=? WHERE id=?",
                                (hit_url, now, int(r["id"])),
                            )
                            gfriends_filled += 1

        # Select top actors still missing avatar, birthday, measurements, or overview
        with self.db.catalog_db() as cconn:
            order_sql = (
                "SUM(CASE WHEN lower(coalesce(ci.studio,'')) LIKE '%giga%' OR lower(coalesce(ci.studio,'')) LIKE '%ギガ%' THEN 1 ELSE 0 END) > 0 DESC, "
                if giga_first
                else ""
            )
            rows = [
                dict(r)
                for r in cconn.execute(
                    f"SELECT a.*, COUNT(DISTINCT ia.item_id) AS work_count "
                    f"FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                    f"JOIN catalog_items ci ON ci.id = ia.item_id "
                    f"WHERE a.creator_kind='jav_actor' AND a.auto_match_enabled=1 "
                    f"GROUP BY a.id ORDER BY {order_sql} work_count DESC, a.id ASC"
                ).fetchall()
            ]

        targets: list[dict[str, Any]] = []
        for r in rows:
            nm = str(r["canonical_name"] or "").strip()
            if not nm or nm.casefold() in _GENERIC_SKIP_NAMES:
                continue
            bio = _parse_json_dict(r["bio_json"])
            need_av = not str(r["avatar_path"] or "").strip()
            need_bd = not str(r["birthday"] or "").strip()
            need_meas = not (bio.get("height") or bio.get("bust"))
            need_ov = not str(bio.get("overview") or bio.get("bio") or "").strip()
            if need_av or need_bd or need_meas or need_ov:
                targets.append(r)
            if len(targets) >= max(0, int(limit)):
                break

        # Step 2: JavDatabase profile enrichment (avatar, DOB, height, BWH, cup, birthplace)
        if include_javdatabase and targets:
            for actor in targets:
                bio = _parse_json_dict(actor["bio_json"])
                need_jdb = (
                    not str(actor["avatar_path"] or "").strip()
                    or not str(actor["birthday"] or "").strip()
                    or not (bio.get("height") or bio.get("bust"))
                )
                if not need_jdb:
                    continue
                with self.db.catalog_db() as cconn:
                    cconn.execute("BEGIN IMMEDIATE")
                    if self._enrich_via_javdatabase(cconn, actor, now=now):
                        javdb_filled += 1

        # Step 3: zh.wikipedia + Wikidata enrichment (overview, birthday, aliases, wikidata QID)
        if include_wiki and targets:
            for actor in targets:
                aid = int(actor["id"])
                with self.db.catalog_db() as cconn:
                    fresh = cconn.execute("SELECT * FROM actors WHERE id = ?", (aid,)).fetchone()
                if not fresh:
                    continue
                bio = _parse_json_dict(fresh["bio_json"])
                if str(bio.get("overview") or bio.get("bio") or "").strip() and str(fresh["birthday"] or "").strip():
                    continue
                query_candidates = [str(fresh["canonical_name"] or "").strip(), *_parse_json_list(fresh["aliases_json"])]
                # Prefer CJK spellings for zh.wikipedia lookup
                cjk_queries = [q for q in query_candidates if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", q)]
                info = None
                for q in cjk_queries[:2]:
                    info = self._lookup_zhwiki_wikidata(q, existing_birthday=str(fresh["birthday"] or ""))
                    if info:
                        break
                if info:
                    with self.db.catalog_db() as cconn:
                        cconn.execute("BEGIN IMMEDIATE")
                        if self._apply_profile_fields(
                            cconn,
                            aid,
                            aliases=info.get("aliases") or [],
                            birthday=info.get("birthday") or "",
                            overview=info.get("overview") or "",
                            ext_patch={"wikidata": info["wikidata"]} if info.get("wikidata") else None,
                            now=now,
                        ):
                            wiki_filled += 1

        # Step 4: Local cover/still YuNet face avatar fallback for actors still missing avatar
        if include_yunet and self.creator_enrichment is not None and hasattr(self.creator_enrichment, "auto_extract_creator_avatar"):
            for actor in targets:
                aid = int(actor["id"])
                with self.db.catalog_db() as cconn:
                    fresh = cconn.execute("SELECT avatar_path, locked_fields_json FROM actors WHERE id = ?", (aid,)).fetchone()
                if not fresh or str(fresh["avatar_path"] or "").strip() or "avatar_path" in _parse_json_list(fresh["locked_fields_json"]):
                    continue
                try:
                    res = self.creator_enrichment.auto_extract_creator_avatar(aid)
                    if isinstance(res, dict) and res.get("ok") and not res.get("skipped") and res.get("avatar_path"):
                        yunet_filled += 1
                except Exception:
                    continue

        return {
            "ok": True,
            "examined": len(targets),
            "gfriends_filled": gfriends_filled,
            "javdatabase_filled": javdb_filled,
            "wiki_filled": wiki_filled,
            "yunet_filled": yunet_filled,
        }

    def run_background_maintenance(self, *, limit: int = 6, cooldown_sec: float = 86400.0) -> dict[str, Any]:
        """Bounded periodic caretaker pass: clean/reconcile new duplicates & enrich a small batch of JAV actors."""
        now_ts = time.time()
        # Filter cooled-down actor IDs only for expensive network enrichment
        rec = self.reconcile_jav_actors(dry_run=False, allow_network=False, bridge_limit=20, film_budget=0)
        with self.db.catalog_db() as cconn:
            pending = [
                int(r[0])
                for r in cconn.execute(
                    "SELECT a.id FROM actors a JOIN item_actors ia ON ia.actor_id = a.id "
                    "WHERE a.creator_kind='jav_actor' AND a.auto_match_enabled=1 "
                    "AND (coalesce(trim(a.avatar_path),'')='' OR coalesce(trim(a.birthday),'')='') "
                    "GROUP BY a.id ORDER BY COUNT(DISTINCT ia.item_id) DESC LIMIT 40"
                ).fetchall()
            ]
        eligible = [aid for aid in pending if (now_ts - self._bg_cooldowns.get(aid, 0.0)) >= cooldown_sec][:max(1, int(limit))]
        if not eligible:
            return {"ok": True, "reconcile": rec["summary"], "enriched": 0}
        for aid in eligible:
            self._bg_cooldowns[aid] = now_ts
        enr = self.enrich_jav_actors(limit=len(eligible), include_gfriends=True, include_javdatabase=True, include_wiki=True, include_yunet=False)
        return {
            "ok": True,
            "reconcile": rec["summary"],
            "enriched": enr["gfriends_filled"] + enr["javdatabase_filled"] + enr["wiki_filled"],
        }
