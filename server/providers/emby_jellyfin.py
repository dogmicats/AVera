"""Emby / Jellyfin read-only bridge provider.

Inherits battle-tested path-prefix + canonical_key fallback matching from legacy import_emby.py,
and respects ProxyRouter's local_direct channel so LAN Emby/Jellyfin never gets broken by proxies.
"""

from __future__ import annotations

from typing import Any

import httpx

from server.config import PathMapper, ProxyRouter
from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source


class EmbyJellyfinProvider:
    def __init__(
        self,
        db: DatabaseManager,
        proxy_router: ProxyRouter,
        path_mapper: PathMapper,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self.proxy_router = proxy_router
        self.path_mapper = path_mapper
        self._transport = transport

    def _client(self, base_url: str) -> httpx.Client:
        _channel, proxy = self.proxy_router.resolve(base_url, channel="local_direct")
        kwargs: dict[str, Any] = {"timeout": 30.0}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy
        return httpx.Client(**kwargs)

    def sync_library(
        self,
        *,
        library_key: str,
        base_url: str,
        api_key: str,
        username: str = "",
        provider_name: str = "emby",
        import_user_state: bool = True,
        user_id: int = 1,
        limit: int = 0,
    ) -> dict[str, Any]:
        base = base_url.rstrip("/")
        headers = {"X-Emby-Token": api_key}

        with self._client(base) as client:
            users_resp = client.get(f"{base}/Users", headers=headers)
            users_resp.raise_for_status()
            users = users_resp.json()
            if not users:
                raise RuntimeError("No users returned by Emby/Jellyfin server")
            chosen = users[0]
            if username:
                for u in users:
                    if (u.get("Name") or "").lower() == username.lower():
                        chosen = u
                        break
            emby_uid = chosen["Id"]

            fetched: list[dict[str, Any]] = []
            start = 0
            page_size = 200
            while True:
                params = {
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie",
                    "Fields": "Path,Overview,People,Genres,Tags,Studios,PremiereDate,RunTimeTicks,OriginalTitle,CommunityRating,UserData",
                    "Limit": page_size,
                    "StartIndex": start,
                }
                resp = client.get(f"{base}/Users/{emby_uid}/Items", headers=headers, params=params)
                resp.raise_for_status()
                payload = resp.json()
                batch = payload.get("Items") or []
                fetched.extend(batch)
                if limit > 0 and len(fetched) >= limit:
                    fetched = fetched[:limit]
                    break
                start += page_size
                if not batch or start >= int(payload.get("TotalRecordCount") or 0):
                    break

        now = utc_now_iso()
        items_synced = 0
        favs_imported = 0
        hist_imported = 0

        with self.db.catalog_db() as cconn, self.db.user_db() as uconn:
            for it in fetched:
                raw_path = str(it.get("Path") or "")
                mapped_path = self.path_mapper.to_local(raw_path) if raw_path else ""
                name = str(it.get("Name") or "")
                ident = parse_media_identity(mapped_path or name, explicit_number=name)

                actors = [
                    p.get("Name", "").strip()
                    for p in (it.get("People") or [])
                    if p.get("Type") in ("Actor", None, "") and p.get("Name")
                ]
                tags = list(dict.fromkeys([*(it.get("Tags") or []), *(it.get("Genres") or [])]))
                studios = [s.get("Name", "") for s in (it.get("Studios") or []) if isinstance(s, dict) and s.get("Name")]
                studio = studios[0] if studios else ""
                release = str(it.get("PremiereDate") or "")[:10]
                run_ticks = int(it.get("RunTimeTicks") or 0)
                runtime_sec = int(run_ticks // 10_000_000) if run_ticks else 0
                scores = {}
                if it.get("CommunityRating"):
                    scores[provider_name] = round(float(it["CommunityRating"]), 2)
                ext_id = str(it.get("Id") or "")
                poster_ref = f"{base}/Items/{ext_id}/Images/Primary" if ext_id else ""
                fanart_ref = f"{base}/Items/{ext_id}/Images/Backdrop" if ext_id else ""

                item_id = upsert_catalog_item(
                    cconn,
                    canonical_key=ident.canonical_key,
                    number=ident.number,
                    title=name,
                    original_title=str(it.get("OriginalTitle") or ""),
                    plot=str(it.get("Overview") or ""),
                    actors=actors,
                    tags=tags,
                    studio=studio,
                    release_date=release,
                    runtime_sec=runtime_sec,
                    poster_path=poster_ref,
                    fanart_path=fanart_ref,
                    scores=scores,
                    is_non_standard=ident.is_non_standard,
                )

                upsert_catalog_source(
                    cconn,
                    item_id=item_id,
                    provider=provider_name,
                    external_id=ext_id,
                    library_key=library_key,
                    file_path=mapped_path or raw_path,
                    stream_ref=f"{base}/Videos/{ext_id}/stream?static=true" if ext_id else "",
                    is_online=True,
                    is_strm=(raw_path.lower().endswith(".strm")),
                    disc_part=ident.disc_part,
                    duration_sec=runtime_sec,
                    version_tags=ident.version_tags,
                    media_info={"emby_raw_path": raw_path},
                )
                items_synced += 1

                if import_user_state:
                    ud = it.get("UserData") or {}
                    if ud.get("IsFavorite"):
                        uconn.execute(
                            "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, ident.canonical_key, now),
                        )
                        favs_imported += 1
                    pos_ticks = int(ud.get("PlaybackPositionTicks") or 0)
                    pos_sec = pos_ticks / 10_000_000.0
                    played = 1 if ud.get("Played") else 0
                    if pos_sec > 30 or played:
                        uconn.execute(
                            "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
                            "VALUES(?,?,?,?,?,0,?,1) "
                            "ON CONFLICT(user_id, canonical_key) DO UPDATE SET "
                            "position=MAX(history.position, excluded.position), "
                            "duration=MAX(history.duration, excluded.duration), "
                            "finished=MAX(history.finished, excluded.finished)",
                            (user_id, ident.canonical_key, pos_sec, float(runtime_sec), now, played),
                        )
                        hist_imported += 1

            cconn.execute(
                "UPDATE libraries SET last_scan_at = ?, updated_at = ? WHERE library_key = ?",
                (now, now, library_key),
            )

        return {
            "ok": True,
            "library_key": library_key,
            "provider": provider_name,
            "items_synced": items_synced,
            "favorites_imported": favs_imported,
            "history_imported": hist_imported,
        }
