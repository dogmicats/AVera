"""Clean-room MIT Stash-Box GraphQL Client (StashDB / FansDB / Any Self-Hosted Stash-Box Instance).

Supports:
  1. `find_scenes_by_fingerprints(oshash, duration)` — match local Western/OF/Fansly videos even when totally renamed!
  2. `search_scenes(query)` — text search fallback by cleaned title/studio/date.
  3. `find_performers(name)` — fetch official performer/creator profiles (canonical name, aliases, gender,
     birthdate, social URLs, bio/disambiguation, high-res avatar).
  4. `get_performer_scenes(performer_id, per_page=25)` — Western/Creator Release Radar calendar sorted by DATE DESC!

All network traffic flows through AVera's `ProxyRouter` (`scraper_proxy`) and optional `httpx.BaseTransport`
for deterministic testing.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from server.config import ProxyRouter

STASHDB_DEFAULT_URL = "https://stashdb.org/graphql"
FANSDB_DEFAULT_URL = "https://fansdb.cc/graphql"

_Q_SCENES_BY_FP = """
query FindScenesByFingerprints($fingerprints: [FingerprintQueryInput!]!) {
  findScenesByFingerprints(fingerprints: $fingerprints) {
    id
    title
    details
    release_date
    duration
    code
    urls { url site { name } }
    studio { id name }
    images { id url width height }
    tags { id name }
    performers {
      as
      performer {
        id
        name
        aliases
        gender
        birth_date
        country
        disambiguation
        urls { url site { name } }
        images { id url width height }
      }
    }
  }
}
"""

_Q_SEARCH_SCENES = """
query SearchScene($term: String!, $limit: Int!) {
  searchScene(term: $term, limit: $limit) {
    id
    title
    details
    release_date
    duration
    code
    studio { id name }
    images { id url width height }
    tags { id name }
    performers {
      as
      performer {
        id
        name
        aliases
        gender
        birth_date
        country
        disambiguation
        urls { url site { name } }
        images { id url width height }
      }
    }
  }
}
"""

_Q_FIND_PERFORMERS = """
query QueryPerformers($input: PerformerQueryInput!) {
  queryPerformers(input: $input) {
    count
    performers {
      id
      name
      aliases
      gender
      birth_date
      country
      disambiguation
      urls { url site { name } }
      images { id url width height }
    }
  }
}
"""

_Q_PERFORMER_SCENES = """
query QueryScenes($input: SceneQueryInput!) {
  queryScenes(input: $input) {
    count
    scenes {
      id
      title
      details
      release_date
      duration
      code
      studio { id name }
      images { id url width height }
      tags { id name }
      performers {
        as
        performer { id name }
      }
    }
  }
}
"""


def _pick_best_image(images: list[dict[str, Any]] | None) -> str:
    if not images:
        return ""
    # Prefer highest pixel count image with valid URL
    best_url = ""
    best_area = -1
    for im in images:
        u = str(im.get("url") or "").strip()
        if not u:
            continue
        area = int(im.get("width") or 0) * int(im.get("height") or 0)
        if area > best_area:
            best_area = area
            best_url = u
    return best_url


def _extract_social_from_urls(urls: list[dict[str, Any]] | None) -> tuple[str, str]:
    """Return `(social_handle, platform)` from Stash-Box performer URLs."""
    for uobj in urls or []:
        u = str(uobj.get("url") or "").strip()
        low = u.lower()
        for host, plat in (
            ("twitter.com/", "twitter"),
            ("x.com/", "twitter"),
            ("onlyfans.com/", "onlyfans"),
            ("fansly.com/", "fansly"),
            ("instagram.com/", "instagram"),
            ("manyvids.com/", "manyvids"),
        ):
            if host in low:
                tail = u.split(host, 1)[-1].split("?", 1)[0].strip("/").split("/")[0]
                if tail and re.match(r"^[a-zA-Z0-9_.-]{2,40}$", tail):
                    return f"@{tail.lstrip('@')}", plat
    return "", ""


def normalize_stashbox_performer(raw: dict[str, Any], *, source_name: str = "stashdb") -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    pid = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not name:
        return {}
    aliases = [str(a).strip() for a in (raw.get("aliases") or []) if str(a).strip() and str(a).strip().lower() != name.lower()]
    g_raw = str(raw.get("gender") or "").strip().upper()
    gender = "male" if g_raw in ("MALE", "TRANSGENDER_MALE") else ("female" if g_raw in ("FEMALE", "TRANSGENDER_FEMALE") else "unknown")
    handle, plat = _extract_social_from_urls(raw.get("urls"))
    avatar = _pick_best_image(raw.get("images"))
    bio_parts = []
    if raw.get("country"):
        bio_parts.append(f"国家/地区: {raw['country']}")
    if raw.get("disambiguation"):
        bio_parts.append(str(raw["disambiguation"]))
    creator_kind = "onlyfans_creator" if (source_name == "fansdb" or plat in ("onlyfans", "fansly")) else "western_performer"
    return {
        "external_id": pid,
        "source": source_name,
        "name": name,
        "aliases": list(dict.fromkeys(aliases)),
        "gender": gender,
        "birthday": str(raw.get("birth_date") or "").strip(),
        "social_handle": handle,
        "platform": plat,
        "avatar_url": avatar,
        "bio": " · ".join(bio_parts),
        "creator_kind": creator_kind,
    }


def normalize_stashbox_scene(raw: dict[str, Any], *, source_name: str = "stashdb") -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    sid = str(raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    studio = str((raw.get("studio") or {}).get("name") or "").strip()
    rel_date = str(raw.get("release_date") or raw.get("date") or "").strip()[:10]
    dur = int(raw.get("duration") or 0)
    tags = [str(t.get("name") or "").strip() for t in (raw.get("tags") or []) if isinstance(t, dict) and t.get("name")]
    perfs = []
    perf_names = []
    for pwrap in raw.get("performers") or []:
        p = pwrap.get("performer") if isinstance(pwrap, dict) else None
        if isinstance(p, dict) and p.get("name"):
            norm_p = normalize_stashbox_performer(p, source_name=source_name)
            if norm_p:
                perfs.append(norm_p)
                perf_names.append(norm_p["name"])
    cover = _pick_best_image(raw.get("images"))
    # Pre-formatted standard Western magnet search query (`Studio YYYY-MM-DD Performer Title`)
    q_parts = [studio, rel_date, (perf_names[0] if perf_names else ""), title[:48]]
    search_query = " ".join(p for p in q_parts if p).strip()
    return {
        "source": source_name,
        "scene_id": sid,
        "title": title,
        "plot": str(raw.get("details") or "").strip(),
        "studio": studio,
        "release_date": rel_date,
        "runtime_sec": dur,
        "code": str(raw.get("code") or "").strip(),
        "cover_url": cover,
        "tags": list(dict.fromkeys(tags))[:24],
        "actors": list(dict.fromkeys(perf_names)),
        "performers": perfs,
        "search_query": search_query,
    }


class StashBoxClient:
    """Generic Stash-Box GraphQL client (works with StashDB, FansDB, and any self-hosted Stash-Box)."""

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        *,
        source_name: str = "stashdb",
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.endpoint = (endpoint or "").strip()
        self.api_key = (api_key or "").strip()
        self.source_name = (source_name or "stashdb").strip().lower()
        self.proxy_router = proxy_router
        self._transport = transport
        self.last_network_error = False
        self.last_response_invalid = False
        self.timeout = max(3.0, min(30.0, float(timeout)))

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.api_key)

    def _gql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.last_network_error = False
        self.last_response_invalid = False
        if not self.configured:
            return {}
        kw: dict[str, Any] = {
            "timeout": self.timeout,
            "follow_redirects": True,
            "headers": {
                "ApiKey": self.api_key,
                "Content-Type": "application/json",
                "User-Agent": "AVera-Metadata/1.0",
            },
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _ch, px = self.proxy_router.resolve(self.endpoint, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        try:
            with httpx.Client(**kw) as hc:
                resp = hc.post(self.endpoint, json={"query": query, "variables": variables})
            if resp.status_code != 200:
                self.last_network_error = True
                return {}
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("data"), dict):
                self.last_response_invalid = bool(body.get("errors"))
                return body["data"]
        except (httpx.HTTPError, OSError):
            self.last_network_error = True
            return {}
        except Exception:
            pass
        self.last_response_invalid = True
        return {}

    def find_scenes_by_fingerprints(self, oshash: str, *, duration_sec: int = 0) -> list[dict[str, Any]]:
        h = (oshash or "").strip().lower()
        if not h or not self.configured:
            return []
        fp_item: dict[str, Any] = {"hash": h, "algorithm": "OSHASH"}
        if duration_sec > 0:
            fp_item["duration"] = int(duration_sec)
        data = self._gql(_Q_SCENES_BY_FP, {"fingerprints": [fp_item]})
        raw_list = data.get("findScenesByFingerprints") or []
        out = []
        for row in raw_list:
            sc = row.get("scene") if isinstance(row, dict) and "scene" in row else row
            norm = normalize_stashbox_scene(sc, source_name=self.source_name)
            if norm and norm.get("scene_id"):
                out.append(norm)
        return out

    def search_scenes(self, term: str, *, limit: int = 5) -> list[dict[str, Any]]:
        q = (term or "").strip()
        if not q or not self.configured:
            return []
        data = self._gql(_Q_SEARCH_SCENES, {"term": q, "limit": max(1, min(20, int(limit)))})
        self.last_response_invalid |= not isinstance(data.get("searchScene"), list)
        return [
            n
            for n in (normalize_stashbox_scene(r, source_name=self.source_name) for r in (data.get("searchScene") or []))
            if n and n.get("scene_id")
        ]

    def find_performers(self, name: str, *, per_page: int = 10) -> list[dict[str, Any]]:
        q = (name or "").strip()
        if not q or not self.configured:
            return []
        data = self._gql(
            _Q_FIND_PERFORMERS,
            {"input": {"names": q, "page": 1, "per_page": max(1, min(25, int(per_page)))}},
        )
        block = data.get("queryPerformers") or {}
        self.last_response_invalid |= not isinstance(block.get("performers"), list)
        return [
            n
            for n in (normalize_stashbox_performer(r, source_name=self.source_name) for r in (block.get("performers") or []))
            if n and n.get("external_id")
        ]

    def get_performer_scenes(self, performer_id: str, *, per_page: int = 25, page: int = 1) -> list[dict[str, Any]]:
        pid = (performer_id or "").strip()
        if not pid or not self.configured:
            return []
        data = self._gql(
            _Q_PERFORMER_SCENES,
            {
                "input": {
                    "performers": {"value": [pid], "modifier": "INCLUDES"},
                    "sort": "DATE",
                    "direction": "DESC",
                    "page": max(1, page),
                    "per_page": max(1, min(50, int(per_page))),
                }
            },
        )
        block = data.get("queryScenes") or {}
        self.last_response_invalid |= not isinstance(block.get("scenes"), list)
        return [
            n
            for n in (normalize_stashbox_scene(r, source_name=self.source_name) for r in (block.get("scenes") or []))
            if n and n.get("scene_id")
        ]
