"""Subtitle inventory for one reader. Check the source before opening local sidecars."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib

from fastapi import HTTPException, Response

from server.rbac import assert_item_allowed, resolve_allowed_library_keys


def _tag(path: str, size=0, oshash="") -> str:
    path_id = hashlib.sha256(path.encode("utf8")).hexdigest()[:24]
    # Use only already scanned facts. A replacement can reuse both source ID and path.
    if size or oshash:
        return f"{path_id}.{int(size or 0)}.{(oshash or '').lower()}"
    return path_id


def _replaced(database, sources):
    if not sources:
        return set()
    with database.catalog_db() as db:
        return {r[0] for r in db.execute(
            "SELECT source_id FROM source_observations WHERE replaced_at!='' AND source_id IN ("
            + ",".join("?" for _ in sources) + ")", tuple(sources),
        )}


@dataclass
class Tracks:
    sources: dict[int, tuple[str, str]]
    cached: set[str]
    analysis: set[str]
    local: dict[tuple[int, str], str]


def _catalog(database, key, allowed, source_id=0):
    with database.catalog_db() as db:
        rows = db.execute(
            "SELECT s.id,s.library_key,s.file_path,s.file_size,s.oshash FROM catalog_sources s "
            "JOIN catalog_items i ON i.id=s.item_id WHERE i.canonical_key=? ORDER BY s.is_online DESC,s.id", (key,)
        ).fetchall()
    sources = {sid: (library, _tag(path, size, oshash)) for sid, library, path, size, oshash in rows
               if (not source_id or sid == source_id) and (allowed is None or library in allowed)}
    return sources, len(rows)


def _tracks(database, key, sources, count, *, restricted):
    result = Tracks(sources, set(), set(), {})
    with database.user_db() as db:
        links = db.execute(
            "SELECT subtitle_id,source_id,library_key,path_tag,filename FROM subtitle_sidecars "
            "WHERE canonical_key=?", (key,)
        ).fetchall()
        rows = db.execute(
            "SELECT i.subtitle_id, o.source, o.analysis_only FROM subtitle_item i "
            "LEFT JOIN subtitle_owned o ON o.canonical_key=i.canonical_key "
            "AND substr(o.filename,1,25)=i.subtitle_id || '.' WHERE i.canonical_key=?", (key,)
        ).fetchall()
    bound = set()
    valid = set()
    replaced = _replaced(database, sources) if links else set()
    for sid, src, library, tag, filename in links:
        bound.add(sid)
        current = sources.get(src)
        if current == (library, tag) or (
            current and src not in replaced and (current[0], current[1].split(".")[0]) == (library, tag)
        ):
            valid.add(sid)
            result.local[src, filename] = sid
    for sid, source, analysis in rows:
        if source == "local" and sid not in valid:
            # Existing single-source caches work until re-read. Never attribute an
            # ambiguous local cache to the first edition after a permission change.
            if sid in bound or count != 1 or not sources or restricted:
                continue
        result.cached.add(sid)
        if analysis:
            result.analysis.add(sid)
    return result


def reader_tracks(database, key, user_id, *, selected=False) -> Tracks | None:
    """Use live grants even for work performed outside a foreground request."""
    from server.ingest.inventory import inventory_scope

    allowed = inventory_scope(database, user_id)
    if allowed is None and not selected:
        return None
    sources, count = _catalog(database, key, allowed)
    if selected and count > 1 and sources:
        with database.user_db() as db:
            row = db.execute("SELECT file_key FROM stream_choice WHERE canonical_key=? AND user_id=?",
                             (key, user_id)).fetchone()
        choice = row[0] if row else ""
        sid = next((s for s in sources if choice in (str(s), f"f{s}")), next(iter(sources)))
        sources = {sid: sources[sid]}
    elif allowed is None and not _replaced(database, sources):
        return None
    if not sources:
        return Tracks({}, set(), set(), {})
    return _tracks(database, key, sources, count, restricted=True)


class SubtitleAccess:
    """Both API families serve the same permitted inventory, including cast playback."""

    def __init__(self, ctx, principal):
        self.ctx = ctx
        self.user = principal
        self.service = ctx.subtitles
        self.db = ctx.db
        if principal.auth_mode == "signed":
            raise HTTPException(403, "请从当前账号的播放器重新打开字幕。")
        self.allowed = self._current_grants()

    def _current_grants(self):
        with self.db.user_db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (self.user.user_id,)).fetchone()
        if not row or row["is_disabled"] or (self.user.auth_mode == "cast" and not row["can_cast"]):
            raise HTTPException(403, "账号已不可用，请重新登录。")
        return resolve_allowed_library_keys(
            self.ctx, self.ctx.auth._row_to_principal(row, auth_mode="read", scope="read")
        )

    def _recheck(self):
        if self.allowed != self._current_grants():
            raise HTTPException(403, "可用片库已经变化，请刷新后重选字幕。")

    def _sources(self, key: str, source_id: int):
        if not key:
            raise HTTPException(422, "请先选择影片。")
        assert_item_allowed(self.ctx, self.user, canonical_key=key)
        sources, count = _catalog(self.db, key, self.allowed, source_id)
        if source_id and not sources:
            raise HTTPException(404, "该播放版本已不可用，请刷新后重选。")
        if self.allowed is not None and not sources:
            raise HTTPException(403, "当前账号无法查看这部影片的字幕。")
        return sources, count

    def tracks(self, key: str, source_id: int = 0) -> Tracks:
        sources, count = self._sources(key, source_id)
        return _tracks(self.db, key, sources, count, restricted=self.allowed is not None)

    def _filter(self):
        inventories = {}

        def visible(key, sid):
            if key not in inventories:
                try:
                    inventories[key] = self.tracks(key).cached
                except HTTPException as exc:
                    if exc.status_code not in (403, 404):
                        raise
                    inventories[key] = set()
            return sid in inventories[key]

        return visible

    def inventory(self, key: str, source_id: int = 0):
        scope = self.tracks(key, source_id)
        result = self.service.list_item_subtitles(
            key, user_id=self.user.user_id, include_cloud=False,
            source_ids=set(scope.sources), cached_ids=scope.cached,
        )
        chosen = (result.get("choice") or {}).get("subtitle_id")
        named = set()
        items = []
        for entry in result["local"]:
            src, name = entry["source_id"], entry["name"]
            sid = scope.local.get((src, name))
            if sid in scope.analysis:
                continue
            if sid:
                named.add(sid)
            items.append({**entry, "id": f"local:{src}:{name}", "source": "local",
                          "selected": bool(sid and chosen == sid), "playback_disabled": chosen == ""})
        for entry in result["cached"]:
            sid = entry["id"]
            if sid not in named and sid not in scope.analysis and not entry["analysis_only"]:
                items.append({**entry, "selected": bool(chosen == sid), "playback_disabled": chosen == ""})
        self._recheck()
        return {**result, "items": items}

    def discover(self, key: str):
        scope = self.tracks(key)
        entries = self.service.discover_subtitles(key, source_ids=set(scope.sources), cached_ids=scope.cached)
        self._recheck()
        return [{k: v for k, v in entry.items() if k != "path"} for entry in entries]

    def owned(self, key: str, **options):
        if key:
            self._sources(key, 0)
        allow = self._filter() if self.allowed is not None or self.user.auth_mode == "cast" else None
        result = self.service.list_owned(key, allow_track=allow, **options)
        self._recheck()
        return result

    def versions(self, key: str):
        if key:
            self._sources(key, 0)
        result = self.service.list_versions(canonical_key=key)
        if self.allowed is not None:
            visible = self._filter()
            result["items"] = [r for r in result["items"] if visible(r["canonical_key"], r["sid"])]
        self._recheck()
        return result

    def load(self, key: str, filename: str, source_id: int = 0):
        sources, _ = self._sources(key, source_id)

        def bind(db, sid, matched):
            src = matched["source_id"]
            library, tag = sources[src]
            if self._sources(key, src)[0] != {src: (library, tag)}:
                raise HTTPException(409, "片源已变更，请刷新后重选字幕。")
            db.execute(
                "INSERT INTO subtitle_sidecars(subtitle_id,canonical_key,source_id,library_key,path_tag,filename) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(subtitle_id,canonical_key,source_id,filename) DO UPDATE SET "
                "library_key=excluded.library_key,path_tag=excluded.path_tag "
                "WHERE library_key!=excluded.library_key OR path_tag!=excluded.path_tag",
                (sid, key, src, library, tag, filename),
            )

        try:
            result = self.service.load_local_subtitle_to_cache(
                key, filename, source_ids=set(sources), include_cloud=False, on_cached=bind, check_active=self._recheck
            )
        except OSError as exc:
            raise HTTPException(404, "该版本下找不到这份字幕，请刷新后重选。") from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, "请核对字幕文件和当前播放版本后重试。") from exc
        self._recheck()
        return result

    def choice(self, key: str):
        scope = self.tracks(key)
        result = self.service.get_choice(key, user_id=self.user.user_id)
        sid = result.get("subtitle_id")
        return {} if sid and (sid not in scope.cached or sid in scope.analysis) else result

    def select(self, key: str, sid: str, *, disabled: bool = False):
        sid = sid.strip()
        if disabled and sid:
            raise HTTPException(422, "关闭字幕时不能同时指定轨道。")
        if sid.startswith("local:"):
            _, src, name = (sid.split(":", 2) + [""])[:3]
            if not src.isdecimal() or len(src) > 18 or not int(src) or not name:
                raise HTTPException(422, "请重新选择本地字幕。")
            sid = self.load(key, name, int(src))["id"]
        scope = self.tracks(key)
        if sid and (sid not in scope.cached or sid in scope.analysis or not self.service._find_cached_file(sid)):
            raise HTTPException(404, "这份字幕不可用于当前影片，请重新选择。")
        self._recheck()
        return self.service.set_choice(key, sid, user_id=self.user.user_id, disabled=disabled)

    def content(self, sid: str, fmt: str):
        with self.db.user_db() as db:
            keys = db.execute("SELECT canonical_key FROM subtitle_item WHERE subtitle_id=?", (sid,)).fetchall()
        if keys:
            visible = self._filter()
            if not any(visible(row[0], sid) for row in keys):
                raise HTTPException(403, "当前账号无法读取这份字幕。")
        elif self.allowed is not None or self.user.auth_mode == "cast":
            raise HTTPException(404, "字幕不可用，请从影片重新选择。")
        try:
            text, media = self.service.get_subtitle_content(sid, fmt=fmt)
        except OSError as exc:
            raise HTTPException(404, "字幕不可用，请从影片重新选择。") from exc
        self._recheck()
        if keys:
            visible = self._filter()
            if not any(visible(row[0], sid) for row in keys):
                raise HTTPException(403, "片源已变化，请重新打开字幕。")
        return Response(text.encode("utf8"), media_type=media,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
