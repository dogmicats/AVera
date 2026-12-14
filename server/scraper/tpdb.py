"""Clean-room MIT ThePornDB (TPDB / MetadataAPI) REST Client.

Covers:
  - Western mainstream & independent scenes (`/scenes`)
  - JAV & Chinese studio productions indexed by TPDB (`/jav` — includes Madou/MD/91CM entries!)
  - Performers & release calendars (`/performers`, `/scenes?performers=...`)
  - Optional OSHash fingerprint lookup (`hash` query param)
"""

from __future__ import annotations

from typing import Any

import httpx

from server.config import ProxyRouter

TPDB_DEFAULT_BASE_URL = "https://api.theporndb.net"


def _normalize_tpdb_performer(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    pid = str(raw.get("id") or raw.get("_id") or raw.get("slug") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not name:
        return {}
    aliases: list[str] = []
    for a in raw.get("aliases") or []:
        s = str(a or "").strip()
        if s and s.lower() != name.lower() and s not in aliases:
            aliases.append(s)
    extras = raw.get("extras") if isinstance(raw.get("extras"), dict) else {}
    g_raw = str(extras.get("gender") or raw.get("gender") or "").strip().lower()
    gender = "male" if g_raw in ("male", "m") else ("female" if g_raw in ("female", "f") else "unknown")
    avatar = str(raw.get("image") or raw.get("thumbnail") or "").strip()
    return {
        "external_id": pid,
        "source": "tpdb",
        "name": name,
        "aliases": aliases,
        "gender": gender,
        "birthday": str(extras.get("birthday") or raw.get("birthday") or "").strip()[:10],
        "social_handle": "",
        "platform": "",
        "avatar_url": avatar,
        "bio": str(raw.get("bio") or "").strip()[:400],
        "creator_kind": "western_performer",
    }


def _normalize_tpdb_scene(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    sid = str(raw.get("id") or raw.get("_id") or raw.get("slug") or "").strip()
    title = str(raw.get("title") or "").strip()
    site_obj = raw.get("site") if isinstance(raw.get("site"), dict) else {}
    studio = str(site_obj.get("name") or raw.get("studio") or "").strip()
    rel_date = str(raw.get("date") or raw.get("release_date") or "").strip()[:10]
    dur = int(raw.get("duration") or 0)
    tags = []
    for t in raw.get("tags") or []:
        nm = str(t.get("name") if isinstance(t, dict) else t).strip()
        if nm and nm not in tags:
            tags.append(nm)
    perfs = []
    perf_names = []
    for p in raw.get("performers") or []:
        p_obj = p.get("parent") if isinstance(p, dict) and isinstance(p.get("parent"), dict) else p
        norm_p = _normalize_tpdb_performer(p_obj if isinstance(p_obj, dict) else {})
        if norm_p:
            perfs.append(norm_p)
            perf_names.append(norm_p["name"])
    cover = str(raw.get("poster") or raw.get("image") or (raw.get("background") or {}).get("full") or "").strip()
    q_parts = [studio, rel_date, (perf_names[0] if perf_names else ""), title[:48]]
    return {
        "source": "tpdb",
        "scene_id": sid,
        "title": title,
        "plot": str(raw.get("description") or "").strip(),
        "studio": studio,
        "release_date": rel_date,
        "runtime_sec": dur,
        "code": str(raw.get("external_id") or raw.get("slug") or "").strip(),
        "cover_url": cover,
        "tags": tags[:24],
        "actors": list(dict.fromkeys(perf_names)),
        "performers": perfs,
        "search_query": " ".join(p for p in q_parts if p).strip(),
    }


class ThePornDBClient:
    """REST client for ThePornDB (`api.theporndb.net`)."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = TPDB_DEFAULT_BASE_URL,
        proxy_router: ProxyRouter | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or TPDB_DEFAULT_BASE_URL).strip().rstrip("/")
        self.proxy_router = proxy_router
        self._transport = transport
        self.last_network_error = False
        self.last_response_invalid = False
        self.timeout = max(3.0, min(30.0, float(timeout)))

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.last_network_error = False
        self.last_response_invalid = False
        if not self.configured:
            return {}
        url = f"{self.base_url}{path}"
        kw: dict[str, Any] = {
            "timeout": self.timeout,
            "follow_redirects": True,
            "headers": {
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
                "User-Agent": "AVera-Metadata/1.0",
            },
        }
        if self._transport is not None:
            kw["transport"] = self._transport
        elif self.proxy_router is not None:
            kw["trust_env"] = False
            _ch, px = self.proxy_router.resolve(url, channel="scraper_proxy")
            if px:
                kw["proxy"] = px
        try:
            with httpx.Client(**kw) as hc:
                resp = hc.get(url, params=params or {})
            if resp.status_code != 200:
                self.last_network_error = True
                return {}
            body = resp.json()
            self.last_response_invalid = not isinstance(body, dict) or not isinstance(body.get("data"), list)
            return body if isinstance(body, dict) else {}
        except (httpx.HTTPError, OSError):
            self.last_network_error = True
            return {}
        except Exception:
            self.last_response_invalid = True
            return {}

    def search_scenes(self, query: str = "", *, oshash: str = "", limit: int = 8) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        params: dict[str, Any] = {"per_page": max(1, min(25, int(limit)))}
        if (oshash or "").strip():
            params["hash"] = oshash.strip().lower()
        elif (query or "").strip():
            params["q"] = query.strip()
        else:
            return []
        body = self._get("/scenes", params)
        rows = body.get("data") if isinstance(body.get("data"), list) else []
        return [n for n in (_normalize_tpdb_scene(r) for r in rows) if n and n.get("scene_id")]

    def search_jav(self, code: str, *, limit: int = 5) -> list[dict[str, Any]]:
        q = (code or "").strip()
        if not q or not self.configured:
            return []
        body = self._get("/jav", {"q": q, "per_page": max(1, min(15, int(limit)))})
        rows = body.get("data") if isinstance(body.get("data"), list) else []
        return [n for n in (_normalize_tpdb_scene(r) for r in rows) if n and n.get("scene_id")]

    def search_performers(self, name: str, *, limit: int = 10) -> list[dict[str, Any]]:
        q = (name or "").strip()
        if not q or not self.configured:
            return []
        body = self._get("/performers", {"q": q, "per_page": max(1, min(25, int(limit)))})
        rows = body.get("data") if isinstance(body.get("data"), list) else []
        return [n for n in (_normalize_tpdb_performer(r) for r in rows) if n and n.get("external_id")]

    def get_performer_scenes(self, performer_id: str, *, limit: int = 25, page: int = 1) -> list[dict[str, Any]]:
        pid = (performer_id or "").strip()
        if not pid or not self.configured:
            return []
        body = self._get("/scenes", {"performers": pid, "orderBy": "date", "page": max(1, page), "per_page": max(1, min(50, int(limit)))})
        rows = body.get("data") if isinstance(body.get("data"), list) else []
        return [n for n in (_normalize_tpdb_scene(r) for r in rows) if n and n.get("scene_id")]
