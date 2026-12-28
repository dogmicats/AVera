"""Emby / Jellyfin read-only bridge provider.

Inherits battle-tested path-prefix + canonical_key fallback matching from legacy import_emby.py,
respects ProxyRouter's local_direct channel so LAN Emby/Jellyfin never gets broken by proxies,
and supports:
  1. Per-library selection (`list_views` + `selected_view_ids`) so NSFW/JAV libraries are cleanly
     separated from mainstream Movies / TV Shows / Anime libraries.
  2. Hybrid workflow `sync_mode="memory_only"` for users who manage local files via Amane / MDCx /
     JavSP and use Emby solely as a player: merges years of favorites, watch history, play counts,
     and ratings into existing AVera catalog items WITHOUT creating duplicate sources or overwriting
     local metadata.
  3. Optional `only_jav_pattern=True` guard for mixed Emby libraries.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

from server.config import PathMapper, ProxyRouter
from server.db.canonical import parse_media_identity
from server.db.connection import DatabaseManager, utc_now_iso
from server.domains.playback_history import merge_imported_progress
from server.providers.source_facts import media_record
from server.providers.base import canonical_source_path, upsert_catalog_item, upsert_catalog_source

_NSFW_LIB_HINT_RE = re.compile(
    r"(?<![a-z])(?:jav|av|nsfw|adult|r18|18\+|fc2|giga|metatube|porn|xxx)(?![a-z])"
    r"|(?:成人|日本电影|步兵|骑兵|破解|无码|有码|里番|福利|私人|小姐姐|学习资料|女优|暗黑|番号|片库)",
    re.I,
)
_MAINSTREAM_COLLECTION_TYPES = {"tvshows", "music", "books", "musicvideos", "audiobooks", "livetv", "playlists", "boxsets"}
_MAINSTREAM_NAME_RE = re.compile(
    r"(?:电视剧|美剧|韩剧|日剧|英剧|国剧|国产剧|综艺|纪录片|动画|动漫|番剧|音乐|播客|有声书|家庭照片|相册|正片|院线|华语电影|欧美电影|movies|tv\s*shows|anime|music|photos)",
    re.I,
)
_JAV_TAG_HINT_RE = re.compile(r"(?:jav|metatube|dmm|fanza|javdb|javbus|fc2|有码|无码|中文字幕|单体作品|单体|女优)", re.I)


def classify_emby_view(name: str, collection_type: str = "") -> dict[str, Any]:
    """Classify an Emby/Jellyfin library view as likely NSFW/JAV vs mainstream media."""
    nm = (name or "").strip()
    ctype = (collection_type or "").strip().lower()
    if ctype in _MAINSTREAM_COLLECTION_TYPES:
        return {"suggested_nsfw": False, "category_hint": "正经媒体（剧集/音乐/合集，默认不勾选）"}
    if _NSFW_LIB_HINT_RE.search(nm):
        return {"suggested_nsfw": True, "category_hint": "疑似成人/JAV 媒体库（建议勾选）"}
    if _MAINSTREAM_NAME_RE.search(nm):
        return {"suggested_nsfw": False, "category_hint": "疑似正经影视/动漫库（默认不勾选）"}
    return {"suggested_nsfw": False, "category_hint": "普通媒体库（请按需手动勾选）"}


class UserSelectionError(ValueError):
    """A named remote account could not be resolved unambiguously."""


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
        kwargs: dict[str, Any] = {"timeout": 30.0, "trust_env": False}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif proxy:
            kwargs["proxy"] = proxy
        return httpx.Client(**kwargs)

    @staticmethod
    def _valid_user(user: Any) -> bool:
        return isinstance(user, dict) and all(
            isinstance(user.get(field), str) and user[field].strip() for field in ("Name", "Id")
        )

    @classmethod
    def _pick_user(cls, users: list[dict[str, Any]], username: str) -> dict[str, Any]:
        target = username.strip()
        entries = users if isinstance(users, list) else []
        if target:
            # Fold only to detect collisions. A broader spelling match alone
            # (e.g. Straße / Strasse) cannot establish the selected identity.
            matches = [
                u for u in entries if isinstance(u, dict) and isinstance(u.get("Name"), str)
                and u["Name"].strip().casefold() == target.casefold()
            ]
            if (len(matches) == 1 and cls._valid_user(matches[0])
                    and matches[0]["Name"].strip().lower() == target.lower()):
                return matches[0]
        elif not entries:
            raise RuntimeError("No users returned by Emby/Jellyfin server")
        elif cls._valid_user(entries[0]):
            return entries[0]
        raise UserSelectionError("无法确认指定的 Emby/Jellyfin 用户，请重新选择用户后再同步。")

    def _remote_user(self, client, base, headers, username, expected=None):
        response = client.get(f"{base}/Users", headers=headers)
        response.raise_for_status()
        users = response.json()
        chosen = self._pick_user(users, username)
        uid = chosen["Id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", uid):
            raise UserSelectionError("无法确认远端用户，请重新选择用户。")
        server_id = chosen.get("ServerId")
        if not server_id:
            info = client.get(f"{base}/System/Info/Public", headers=headers)
            info.raise_for_status()
            data = info.json()
            server_id = data.get("Id") if isinstance(data, dict) else None
        if not isinstance(server_id, str) or not server_id.strip():
            raise UserSelectionError("无法确认远端服务器，请检查地址后重新选择用户。")
        if expected is not None and (server_id, uid) != expected:
            raise UserSelectionError("远端服务器或用户已变更，请重新选择用户后再同步。")
        return chosen["Name"].strip(), (server_id, uid), [u["Name"] for u in users if self._valid_user(u)]

    @staticmethod
    def binding(config):
        pair = config.get("remote_server_id"), config.get("remote_user_id")
        if not all(isinstance(v, str) and v.strip() for v in (*pair, config.get("username"))):
            raise UserSelectionError("请管理员先预览并重新选择远端用户，再同步个人记录。")
        return pair

    def confirm_binding(self, base_url, config, views):
        expected = self.binding(config)
        base = base_url.rstrip("/")
        headers = {"X-Emby-Token": config.get("api_key") or ""}
        with self._client(base) as client:
            name, (_, uid), _ = self._remote_user(client, base, headers, config["username"], expected)
            available = {str(v.get("Id")) for v in self._views(client, base, headers, uid) if v.get("Id")}
            if not set(views).issubset(available):
                raise UserSelectionError("所选媒体库已变化，请重新预览并选择媒体库。")
        config["username"] = name

    @staticmethod
    def _views(client, base, headers, uid):
        response = client.get(f"{base}/Users/{uid}/Views", headers=headers)
        response.raise_for_status()
        data = response.json()
        views = data.get("Items") if isinstance(data, dict) else None
        if not isinstance(views, list) or not all(isinstance(v, dict) for v in views):
            raise ValueError("未能读取远端媒体库，请检查后重新预览。")
        return views

    def list_views(
        self,
        *,
        base_url: str,
        api_key: str,
        username: str = "",
        expected: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """Connect read-only to Emby/Jellyfin and return its users & selectable libraries (views)."""
        base = base_url.rstrip("/")
        headers = {"X-Emby-Token": api_key}
        with self._client(base) as client:
            name, (server_id, emby_uid), users = self._remote_user(client, base, headers, username, expected)

            raw_views = self._views(client, base, headers, emby_uid)

            views_out: list[dict[str, Any]] = []
            for vw in raw_views:
                vid = str(vw.get("Id") or "")
                vname = str(vw.get("Name") or "")
                ctype = str(vw.get("CollectionType") or "")
                if not vid:
                    continue
                cls = classify_emby_view(vname, ctype)
                # Note: Emby Views' ChildCount is the number of attached root folders (often 1!), NOT actual movie count.
                # Always query TotalRecordCount with Limit=0 to get the true item count!
                item_count = 0
                try:
                    cr = client.get(
                        f"{base}/Users/{emby_uid}/Items",
                        headers=headers,
                        params={"ParentId": vid, "Recursive": "true", "IncludeItemTypes": "Movie,Video,Episode", "Limit": 0},
                    )
                    if cr.status_code == 200:
                        item_count = int((cr.json() or {}).get("TotalRecordCount") or 0)
                except Exception:
                    item_count = int(vw.get("ChildCount") or 0)
                views_out.append({
                    "id": vid,
                    "name": vname,
                    "collection_type": ctype,
                    "item_count": item_count,
                    "suggested_nsfw": cls["suggested_nsfw"],
                    "category_hint": cls["category_hint"],
                })

        return {
            "ok": True,
            "selected_user": name,
            "selected_user_id": emby_uid,
            "selected_server_id": server_id,
            "users": users,
            "views": views_out,
        }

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
        selected_view_ids: list[str] | None = None,
        sync_mode: str = "full",
        only_jav_pattern: bool = False,
        dedup_existing_local: bool = True,
        library_snapshot: tuple[str, str, str] | None = None,
        expected: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """Read-only sync from Emby/Jellyfin.

        - `selected_view_ids`: restrict fetch strictly to chosen Emby libraries (`ParentId`), preventing
          mainstream movies/TV shows from polluting AVera.
        - `sync_mode`:
            - `"full"`: import/merge catalog items + Emby stream source (deduping same local physical
              file & same canonical_key) + user memory.
            - `"memory_only"`: hybrid workflow (local files managed by Amane/MDCx/JavSP + played in Emby).
              Does NOT create duplicate catalog items or Emby sources; strictly matches existing AVera
              items by mapped path / filename / canonical_key and merges favorites, history & ratings.
        - `only_jav_pattern`: extra safety filter for mixed Emby libraries — skips items that neither
          parse as a standard AV number nor carry JAV/MetaTube tags.
        """
        base = base_url.rstrip("/")
        headers = {"X-Emby-Token": api_key}
        eff_mode = "memory_only" if str(sync_mode or "").strip().lower() == "memory_only" else "full"
        view_ids = [str(v).strip() for v in (selected_view_ids or []) if str(v).strip()]

        with self._client(base) as client:
            if library_snapshot is not None:
                if expected is None:
                    raise UserSelectionError("请管理员重新选择远端用户。")
                _, (_, emby_uid), _ = self._remote_user(client, base, headers, username, expected)
            else:
                users_resp = client.get(f"{base}/Users", headers=headers)
                users_resp.raise_for_status()
                emby_uid = self._pick_user(users_resp.json(), username)["Id"]

            fetched: list[dict[str, Any]] = []
            seen_ext_ids: set[str] = set()
            parent_batches: list[str | None] = view_ids if view_ids else [None]
            page_size = 200
            for pid in parent_batches:
                start = 0
                pages_seen: set[tuple[str, ...]] = set()
                while True:
                    params: dict[str, Any] = {
                        "Recursive": "true",
                        "IncludeItemTypes": "Movie,Video",
                        "Fields": "Path,Overview,People,Genres,Tags,Studios,PremiereDate,RunTimeTicks,OriginalTitle,CommunityRating,UserData,ProviderIds,MediaSources",
                        "Limit": page_size,
                        "StartIndex": start,
                    }
                    if pid is not None:
                        params["ParentId"] = pid
                    resp = client.get(f"{base}/Users/{emby_uid}/Items", headers=headers, params=params)
                    resp.raise_for_status()
                    payload = resp.json()
                    batch = payload.get("Items") if isinstance(payload, dict) else None
                    if not isinstance(batch, list) or not all(isinstance(row, dict) for row in batch):
                        raise ValueError("没有读到媒体列表，请检查所选媒体库后重试。")
                    total = payload.get("TotalRecordCount")
                    if not batch:
                        if total is not None and start < int(total):
                            raise ValueError("来源只返回了部分媒体，请稍后重试。本次未替换已有进度。")
                        break
                    signature = tuple(str(row.get("Id") or row.get("Path") or row.get("Name")) for row in batch)
                    if signature in pages_seen:
                        raise ValueError("来源重复返回了同一页，请检查媒体库分页后重试。")
                    pages_seen.add(signature)
                    for it in batch:
                        if it.get("UserData") is not None and not isinstance(it["UserData"], dict):
                            raise ValueError("远端个人记录格式异常，请检查后重试。")
                        eid = str(it.get("Id") or "")
                        if eid and eid in seen_ext_ids:
                            continue
                        if eid:
                            seen_ext_ids.add(eid)
                        fetched.append(it)
                        if limit > 0 and len(fetched) >= limit:
                            break
                    if limit > 0 and len(fetched) >= limit:
                        break
                    start += len(batch)
                    if total is not None and start >= int(total):
                        break
                if limit > 0 and len(fetched) >= limit:
                    break

            # No personal writes until the same remote identity is confirmed after paging.
            if library_snapshot is not None:
                self._remote_user(client, base, headers, username, expected)

        now = utc_now_iso()
        items_synced = 0
        sources_deduped_local = 0
        filtered_non_jav = 0
        matched_existing = 0
        unmatched_memory_only = 0
        metadata_enriched = 0
        favs_imported = 0
        hist_imported = 0
        ratings_imported = 0

        with self.db.catalog_db() as cconn, self.db.user_db() as uconn:
            if library_snapshot is not None:
                cconn.execute("BEGIN IMMEDIATE")
                current = cconn.execute(
                    "SELECT provider,root_path,config_json FROM libraries WHERE library_key=?", (library_key,)
                ).fetchone()
                if not current or tuple(current) != library_snapshot:
                    raise UserSelectionError("媒体库设置已变化，请确认用户后重新同步。")
            # Build fast lookup maps for path-first + filename + canonical_key dedup matching
            existing_by_path: dict[str, tuple[int, str]] = {}
            existing_by_basename: dict[str, list[tuple[int, str]]] = {}
            local_item_paths: dict[int, set[str]] = {}
            path_sources: dict[tuple[int, str], list[tuple[int, str]]] = {}
            for sr in cconn.execute(
                "SELECT s.id, s.item_id, ci.canonical_key, s.provider, s.file_path, s.oshash, s.file_size "
                "FROM catalog_sources s JOIN catalog_items ci ON ci.id = s.item_id WHERE s.file_path != ''"
            ).fetchall():
                iid = int(sr["item_id"])
                ck = str(sr["canonical_key"])
                fp_norm = canonical_source_path(str(sr["file_path"])).lower()
                if fp_norm:
                    existing_by_path[fp_norm] = (iid, ck)
                    bn = Path(fp_norm).name.lower()
                    if bn:
                        existing_by_basename.setdefault(bn, []).append((iid, ck))
                    if str(sr["provider"] or "") in ("local", "strm"):
                        local_item_paths.setdefault(iid, set()).add(fp_norm)
                        h, size = str(sr["oshash"] or "").lower(), int(sr["file_size"] or 0)
                        stamp = f"{h}:{size}" if size and re.fullmatch("[a-f0-9]{16}", h) else ""
                        path_sources.setdefault((iid, canonical_source_path(sr["file_path"])), []).append((sr["id"], stamp))

            existing_by_ck: dict[str, int] = {
                str(r["canonical_key"]): int(r["id"])
                for r in cconn.execute("SELECT id, canonical_key FROM catalog_items").fetchall()
            }

            for it in fetched:
                raw_path = str(it.get("Path") or "")
                mapped_path = canonical_source_path(self.path_mapper.to_local(raw_path)) if raw_path else ""
                name = str(it.get("Name") or "")
                ident = parse_media_identity(mapped_path or name)
                if ident.is_non_standard and name and mapped_path:
                    ident_name = parse_media_identity(name)
                    if not ident_name.is_non_standard:
                        ident = ident_name

                tags = list(dict.fromkeys([*(it.get("Tags") or []), *(it.get("Genres") or [])]))
                pids = it.get("ProviderIds") or {}
                has_jav_hint = (
                    (not ident.is_non_standard)
                    or any(_JAV_TAG_HINT_RE.search(str(t)) for t in tags)
                    or any(k.lower() in ("metatube", "javdb", "javbus", "dmm", "fanza") for k in pids.keys())
                )
                if only_jav_pattern and not has_jav_hint:
                    filtered_non_jav += 1
                    continue

                # Resolve match against existing AVera catalog (path -> unique basename -> canonical_key)
                matched_iid: int | None = None
                matched_ck: str = ident.canonical_key
                norm_mpath = mapped_path.lower() if mapped_path else ""
                if norm_mpath and norm_mpath in existing_by_path:
                    matched_iid, matched_ck = existing_by_path[norm_mpath]
                elif raw_path:
                    bn = Path(raw_path.replace("\\", "/")).name.lower()
                    cands = existing_by_basename.get(bn) or []
                    uniq_cks = {c[1] for c in cands}
                    if len(uniq_cks) == 1:
                        matched_iid, matched_ck = cands[0]
                if matched_iid is None and ident.canonical_key in existing_by_ck:
                    matched_iid = existing_by_ck[ident.canonical_key]
                    matched_ck = ident.canonical_key

                run_ticks = int(it.get("RunTimeTicks") or 0)
                runtime_sec = int(run_ticks // 10_000_000) if run_ticks else 0

                progress_sid, progress_stamp = 0, ""
                # A basename/number can match a work, never a particular cut.
                exact = path_sources.get((matched_iid, mapped_path), [])
                if len(exact) == 1:
                    progress_sid, progress_stamp = exact[0]

                if eff_mode == "memory_only":
                    if matched_iid is None:
                        unmatched_memory_only += 1
                        continue
                    matched_existing += 1
                    target_ck = matched_ck
                    # Non-destructively backfill ONLY missing metadata fields from Emby (never overwrites existing or locked fields!)
                    cur_item = cconn.execute(
                        "SELECT plot, studio, release_date, tags_json, scores_json, locked_fields_json "
                        "FROM catalog_items WHERE id = ?",
                        (matched_iid,),
                    ).fetchone()
                    if cur_item:
                        import json as _json

                        locks = set(_json.loads(cur_item["locked_fields_json"] or "[]"))
                        upd_m: dict[str, Any] = {}
                        emby_plot = str(it.get("Overview") or "").strip()
                        if emby_plot and not str(cur_item["plot"] or "").strip() and "plot" not in locks:
                            upd_m["plot"] = emby_plot
                        emby_studios = [s.get("Name", "") for s in (it.get("Studios") or []) if isinstance(s, dict) and s.get("Name")]
                        if emby_studios and not str(cur_item["studio"] or "").strip() and "studio" not in locks:
                            upd_m["studio"] = emby_studios[0]
                        emby_rel = str(it.get("PremiereDate") or "")[:10]
                        if emby_rel and not str(cur_item["release_date"] or "").strip() and "release_date" not in locks:
                            upd_m["release_date"] = emby_rel
                        if tags and "tags" not in locks:
                            cur_tags = _json.loads(cur_item["tags_json"] or "[]")
                            if not cur_tags:
                                upd_m["tags_json"] = _json.dumps(tags, ensure_ascii=False)
                        if it.get("CommunityRating"):
                            cur_scores = _json.loads(cur_item["scores_json"] or "{}")
                            if provider_name not in cur_scores:
                                cur_scores[provider_name] = round(float(it["CommunityRating"]), 2)
                                upd_m["scores_json"] = _json.dumps(cur_scores, ensure_ascii=False)
                        if upd_m:
                            upd_m["updated_at"] = now
                            set_s = ", ".join(f"{k} = ?" for k in upd_m)
                            cconn.execute(f"UPDATE catalog_items SET {set_s} WHERE id = ?", (*upd_m.values(), matched_iid))
                            metadata_enriched += 1
                else:
                    actors = [
                        p.get("Name", "").strip()
                        for p in (it.get("People") or [])
                        if p.get("Type") in ("Actor", None, "") and p.get("Name")
                    ]
                    studios = [s.get("Name", "") for s in (it.get("Studios") or []) if isinstance(s, dict) and s.get("Name")]
                    studio = studios[0] if studios else ""
                    release = str(it.get("PremiereDate") or "")[:10]
                    scores = {}
                    if it.get("CommunityRating"):
                        scores[provider_name] = round(float(it["CommunityRating"]), 2)
                    ext_id = str(it.get("Id") or "")
                    poster_ref = f"{base}/Items/{ext_id}/Images/Primary" if ext_id else ""
                    fanart_ref = f"{base}/Items/{ext_id}/Images/Backdrop" if ext_id else ""

                    target_ck = matched_ck
                    item_id = upsert_catalog_item(
                        cconn,
                        canonical_key=target_ck,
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
                    existing_by_ck[target_ck] = item_id

                    # Avoid creating a duplicate source if the exact same physical file already exists as a local/strm source!
                    already_local_same_file = bool(
                        dedup_existing_local
                        and norm_mpath
                        and norm_mpath in local_item_paths.get(item_id, set())
                    )
                    if already_local_same_file:
                        sources_deduped_local += 1
                    else:
                        progress_stamp = ""
                        progress_sid = upsert_catalog_source(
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
                            original_facts=media_record(it, provider_name, base, emby_uid),
                        )
                    items_synced += 1

                if import_user_state:
                    ud = it.get("UserData") or {}
                    if ud.get("IsFavorite"):
                        uconn.execute(
                            "INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(?,?,?)",
                            (user_id, target_ck, now),
                        )
                        favs_imported += 1
                    pos_ticks = int(ud.get("PlaybackPositionTicks") or 0)
                    pos_sec = pos_ticks / 10_000_000.0
                    played = 1 if ud.get("Played") else 0
                    if pos_sec > 0 or played:
                        identified = bool(progress_sid and len(it.get("MediaSources") or []) <= 1)
                        changed = merge_imported_progress(uconn, user_id, target_ck, {
                            "position": pos_sec, "duration": runtime_sec, "played_at": ud.get("LastPlayedDate"),
                            "finished": played, "plays": ud.get("PlayCount"),
                            "file_key": f"f{progress_sid}" if identified else "",
                            "source_stamp": progress_stamp if identified else "",
                        }, now=now)
                        hist_imported += int(changed)
                    raw_ur = ud.get("Rating")
                    if raw_ur is not None:
                        try:
                            # Normalize 10-point or 5-point Emby user rating into 1..5 stars without overwriting newer local rating
                            r_val = float(raw_ur)
                            stars = int(round(r_val / 2.0)) if r_val > 5 else int(round(r_val))
                            stars = max(1, min(5, stars))
                            uconn.execute(
                                "INSERT OR IGNORE INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?)",
                                (user_id, target_ck, stars, now),
                            )
                            ratings_imported += 1
                        except (TypeError, ValueError):
                            pass

            if library_key:
                cconn.execute(
                    "UPDATE libraries SET last_scan_at = ?, updated_at = ? WHERE library_key = ?",
                    (now, now, library_key),
                )

        return {
            "ok": True,
            "library_key": library_key,
            "provider": provider_name,
            "sync_mode": eff_mode,
            "selected_view_ids": view_ids,
            "items_synced": items_synced,
            "matched_existing": matched_existing,
            "unmatched_memory_only": unmatched_memory_only,
            "metadata_enriched": metadata_enriched,
            "sources_deduped_local": sources_deduped_local,
            "filtered_non_jav": filtered_non_jav,
            "favorites_imported": favs_imported,
            "history_imported": hist_imported,
            "ratings_imported": ratings_imported,
        }
