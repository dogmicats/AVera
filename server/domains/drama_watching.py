"""Continue a series from local catalog and playback facts, independently of discovery."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import re
import unicodedata

from fastapi import HTTPException

from server.domains import playback_history
from server.domains.library_art import reader_art
from server.domains.local_metadata import refresh_local_fts
from server.downloads import queue as download_queue
from server.ingest import discovery_search
from server.ingest.drama_library import _files, _missing, _versions, _title
from server.media.classifier import short_folder_title
from server.rbac import resolve_allowed_library_keys


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:24]


def _read(ctx, user, keys):
    versions = playback_history.sources_for(ctx.db, keys, resolve_allowed_library_keys(ctx, user))
    history, watches = {}, {}
    with ctx.db.user_db() as conn:
        for r in conn.execute("SELECT series_key,seen_json FROM drama_library_follows WHERE user_id=?", (user.user_id,)):
            watches[r["series_key"]] = set(json.loads(r["seen_json"]))
        for table in ("history", "history_versions"):
            for r in conn.execute(
                f"SELECT canonical_key,file_key,source_stamp,position,duration,played_at,client_ts,finished FROM {table} "
                "WHERE user_id=? AND canonical_key IN (SELECT value FROM json_each(?))",
                (user.user_id, json.dumps(list(versions))),
            ):
                ck = r["canonical_key"]
                known = versions[ck]
                file, status, _ = playback_history.match_source(r["file_key"], r["source_stamp"], known)
                if status == "unassigned" and len(known) == 1:
                    file = next(iter(known))
                elif not file and r["file_key"] in known and not known[r["file_key"]]["online"]:
                    stored = known[r["file_key"]]["stamp"]
                    if not r["source_stamp"] or r["source_stamp"] == stored:
                        file = r["file_key"]
                if not file:
                    continue
                pair = (ck, file)
                stamp = (r["played_at"] or "", r["client_ts"] or 0)
                if pair not in history or history[pair][0] < stamp:
                    history[pair] = stamp, r
    return history, watches


def _render(name, rows, uncertain, history, watches):
    key = _digest(name)
    follows = key in watches
    grouped = defaultdict(list)
    title = rows[0][2]["display"]
    for season, num, row in rows:
        grouped[season, num].append(row)
    slots = set(grouped)
    # Keep a legacy folder's range label while the declared set is still incomplete.
    # It never determines identity, playable counts or missing episodes.
    first_row = rows[0][2]
    legacy = first_row["series"]
    if legacy.startswith(("【", "[")) and "@" not in legacy and '"series"' not in first_row["locked_fields_json"]:
        clean, bounds = short_folder_title(legacy)
        if bounds and _title(clean)[0] == name and not set(range(bounds[0], bounds[1] + 1)) <= {n for _, n in slots}:
            title = legacy
    # Only declare gaps *within* an observed season. No invented end of season.
    last = defaultdict(int)
    for season, num in slots:
        last[season] = max(last[season], num)
    gaps = {(s, n) for s, end in last.items() for n in range(1, end) if (s, n) not in slots}
    episodes, present = [], set()
    played = []
    catalogued = ""
    # Compact gaps are sufficient for large gaps; avoid building thousands of empty buttons.
    visible = slots | gaps if len(gaps) <= 24 else slots
    for season, number in sorted(visible):
        raw = grouped[season, number]
        label = (f"第 {season} 季 · " if season else "") + f"第 {number} 集"
        versions = _versions(raw)
        episode_id = f"{season}.{number}"
        for v, r in zip(versions, raw):
            stamp, prior = history.get((v["canonical_key"], v["file_key"]), (None, None))
            origin = "播放引用" if r["is_strm"] else ("网盘" if r["mounted"] else "本地")
            if v["label"] == "本地正片":
                v["label"] = "正片"
            v.update(episode_label=label, where=origin, position=float(prior["position"] or 0) if prior else 0,
                     duration=float(prior["duration"] or 0) if prior else 0,
                     finished=bool(prior and prior["finished"]),
                     unread=follows and v["online"] and episode_id not in watches[key])
            if v["online"]:
                present.add(episode_id)
            if prior and (v["position"] > 0 or v["finished"]):
                played.append((stamp, (season, number), v))
            catalogued = max(catalogued, r["created_at"])
        episodes.append(dict(season=season, number=number, label=label, missing=not versions, versions=versions))
    first = resume = following = None
    def single(pair):
        candidates = [v for e in episodes if (e["season"], e["number"]) == pair for v in e["versions"] if v["online"]]
        return candidates[0] if len(candidates) == 1 else None

    notes = []
    last_seen = ""
    if played:
        when, pair, previous = max(played, key=lambda x: x[0])
        last_seen = when[0]
        if not previous["finished"]:
            if previous["online"]:
                resume = previous
            else:
                notes.append("上次观看的版本暂时离线，进度已保留。")
        else:
            season, n = pair
            following = single((season, n + 1))
            if (season, n + 1) in slots and not following:
                notes.append("请展开下一集查看可用版本。")
            elif not following and (season, n + 1) not in gaps:
                notes.append("已看到当前收录的最后一集。" if pair == max(slots) else "请选择要看的季或集。")
    elif min(slots)[1] == 1:
        first = single(min(slots))
    if any(title_key == name for title_key, _ in uncertain):
        notes.append("另有无法确认集数的文件，未自动排列。")
    if len({s for s, _ in slots}) > 1 and 0 in last:
        notes.append("没标季的剧集单独列出。")
    item = dict(key=key, title=title, following=follows,
                unread=len(present - watches[key]) if follows else 0,
                total=len(slots), available=len(present), episodes=episodes,
                missing=_missing(gaps).replace("本地缺", "片库缺") if gaps else "",
                resume=resume, first=first, next=following, note=" ".join(notes),
                revision=_digest((key, sorted(present), sorted(watches[key]) if follows else None)))
    return (last_seen, catalogued), item, present


def _directory(ctx, user):
    # The tracker only reads saved listings here. A damaged listing must not block local playback.
    try:
        return ctx.drama_tracker.read(user)["items"]
    except (ValueError, TypeError, KeyError, OSError, AttributeError):
        return []


def _numbers(record):
    _, fixed = _title(record["title"])
    return {(int(ep.get("season") or fixed), int(ep["number"]))
            for ep in record.get("episodes", ()) if str(ep.get("number", "")).isdigit()
            and 0 < int(ep["number"]) <= 9999}


def _describe(ctx, groups, catalog, records, user_id=None):
    by_name = defaultdict(list)
    for record in records:
        if not record.get("reference"):
            by_name[_title(record["title"])[0]].append(record)
    # Only read already-generated frames for visible episodes. Never open a
    # video or queue extraction while serving the library or hub.
    art = {}
    if user_id:
        keys = list({r["canonical_key"] for rows in groups.values() for _, _, r in rows if not r["poster_path"]})
        for start in range(0, len(keys), 900):
            art.update(reader_art(ctx.db, user_id, keys[start:start + 900]))
    for name, (_, item, _) in catalog.items():
        rows = [r for _, _, r in groups[name]]
        image = next((r["item_id"] for r in rows if r["poster_path"]), None)
        item.update(basis="片库分集", listed=0, poster_url=ctx.sign_media_urls(image)["thumb_md"] if image else "")
        if not item["poster_url"] and art:
            for row in rows:
                poster_url = (art.get(row["canonical_key"]) or (None,))[0]
                if poster_url:
                    item["poster_url"] = ctx.public_image_url(poster_url)
                    break
        # Only present shared metadata as series facts. Episode-specific plots stay on the episode.
        for field, label in (("plot", "plot"), ("release_date", "year"), ("tags_json", "genre")):
            values = {str(row[field] or "").strip() for row in rows}
            if field == "release_date":
                values = {v[:4] for v in values if v[:4].isdigit()}
            if len(values) != 1:
                continue
            value = values.pop()
            if field == "tags_json":
                try:
                    value = " · ".join(str(v) for v in json.loads(value)[:4] if isinstance(v, str))
                except (ValueError, TypeError, KeyError):
                    continue
            if value:
                item[label] = value[:600]
        slots = {(ep["season"], ep["number"]) for ep in item["episodes"] if ep["versions"]}
        seasons = {s for s, n in slots}
        hits = []
        for rec in by_name[name]:
            listed = _numbers(rec)
            rs = {s for s, n in listed} or {_title(rec["title"])[1]}
            if rs == {0} and seasons == {1}:
                listed = {(1, n) for _, n in listed}
            elif not rs.issubset(seasons) or (0 in rs and len(seasons) > 1):
                continue
            if not listed or not listed.intersection(slots):
                continue
            hits.append((rec, listed))
        if len(hits) != 1 or len(by_name[name]) > 1 or "无法确认" in item["note"]:
            if by_name[name]:
                item["note"] += " 目录与分集尚未唯一对应，仅按片库记录显示。"
            continue
        rec, listed = hits[0]
        item.update(listed=len(listed), directory_key=rec["key"],
                    basis="片库分集 · " + (rec.get("source_name") or "已保存目录"),
                    status=rec.get("status", ""))
        if not item["poster_url"] and rec.get("poster_url"):
            item["poster_url"] = rec["poster_url"]
        if not item["poster_url"] and rec.get("source") and ctx.drama_tracker.art:
            cover = ctx.drama_tracker.art.path(rec["key"])
            if cover:
                item["poster_url"] = ctx.public_image_url(cover)
        missing = listed - slots
        item["missing"] = _missing(missing).replace("本地缺", "片库缺")
        episodes = {(e["season"], e["number"]): e for e in item["episodes"] if e["versions"]}
        for season, n in missing:
            label = (f"第 {season} 季 · " if season else "") + f"第 {n} 集"
            episodes[season, n] = dict(season=season, number=n, label=label, versions=[], missing=True)
        item["episodes"] = [dict(episodes[k], listed=k in listed) for k in sorted(episodes)]


def join_discovery(ctx, user, records):
    # One read per board, not per card. Never substitute cloud files for the separate local count.
    if not any(record.get("source") and record.get("episodes") for record in records):
        return
    by_key = {it.get("directory_key"): it for it in library(ctx, user, directory=records)["items"]
              if it.get("directory_key")}
    for rec in records:
        group = by_key.get(rec["key"])
        if not group or rec["library"]["state"] == "ambiguous":
            continue
        summary = f"片库有 {group['total']} 集 · {group['available']} 集可播"
        resume = group["resume"]
        if resume:
            sec = int(resume["position"])
            summary += f" · {resume['episode_label']} 看到 {sec//60:02}:{sec%60:02}"
        rec["shelf"] = dict(key=group["key"], state="ready", summary=summary, missing=group["missing"],
                            note=group["note"], episodes=group["episodes"])
        if not rec["poster_url"]:
            rec["poster_url"] = group["poster_url"]


def library(ctx, user, *, target="", enabled=None, revision=None, directory=None, last_seen=None):
    matches, uncertain, _ = _files(ctx, user, None)
    # A compilation has no chapter offsets. Keep that file in the ordinary
    # library rather than offering multiple buttons leading to the same start.
    groups = {k: [v for v in rows if not v[2]["span"]] for k, rows in matches.items()}
    keys = {r["canonical_key"] for rows in groups.values() for _, _, r in rows}
    history, watches = _read(ctx, user, keys)
    catalog = {name: _render(name, rows, uncertain, history, watches)
               for name, rows in groups.items() if rows}
    if target:
        name = next((n for n, (_, item, _) in catalog.items() if item["key"] == target), None)
        if name is None:
            raise HTTPException(404, "片库里暂时找不到这部剧。")
        _, item, present = catalog[name]
        if revision is not None and (not item["following"] or item["revision"] != revision):
            raise HTTPException(409, "剧集或在看状态刚有变化，请刷新后再确认。")
        with ctx.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stored = conn.execute("SELECT seen_json FROM drama_library_follows WHERE user_id=? AND series_key=?",
                                  (user.user_id, target)).fetchone()
            if (set(json.loads(stored[0])) if stored else None) != watches.get(target):
                raise HTTPException(409, "在看状态已变化，请刷新后再确认。")
            if enabled is False:
                conn.execute("DELETE FROM drama_library_follows WHERE user_id=? AND series_key=?", (user.user_id, target))
                watches.pop(target, None)
            elif not stored or revision:
                watches.setdefault(target, set()).update(present)
                conn.execute("INSERT OR REPLACE INTO drama_library_follows(user_id,series_key,seen_json) VALUES(?,?,?)",
                             (user.user_id, target, json.dumps(sorted(watches[target]))))
        catalog[name] = _render(name, groups[name], uncertain, history, watches)
    _describe(ctx, groups, catalog, _directory(ctx, user) if directory is None else directory,
              user_id=user.user_id)
    items = [item for _, item, _ in sorted(catalog.values(), key=lambda x: (
        bool(x[1]["resume"]), bool(x[1]["unread"]), x[1]["following"], x[0], x[1]["key"]
    ), reverse=True)]
    from server.ingest.discovery_search import allowed_listing
    items = [item for item in items if allowed_listing(item)]
    if last_seen is not None:
        last_seen.update((item["key"], stamps[0]) for stamps, item, _ in catalog.values())
    return dict(items=items, unread=sum(i["unread"] for i in items))


def rename_series(ctx, user, key, new_title):
    if user.role != "admin":
        raise HTTPException(403, "只有管理员可以修改片库剧名。")
    title = new_title.strip()
    name, _ = _title(title)
    if not name or len(new_title) > 80 or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in new_title):
        raise HTTPException(422, "剧名须为 1 至 80 字，且不能包含控制字符。")
    # Reserve the catalog writer before looking up visible versions so another
    # rename, scan or private-group edit cannot change the set under our feet.
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        items = library(ctx, user, directory=[])["items"]
        item = next((i for i in items if i["key"] == key), None)
        if not item:
            raise HTTPException(404, "片库里暂时找不到这部剧。")
        ids = {v["item_id"] for ep in item["episodes"] for v in ep["versions"]}
        for iid in ids:
            row = conn.execute("SELECT locked_fields_json FROM catalog_items WHERE id=?", (iid,)).fetchone()
            locks = json.loads(row[0] or "[]")
            if "series" not in locks:
                locks.append("series")
            conn.execute("UPDATE catalog_items SET series=?,locked_fields_json=? WHERE id=?",
                         (title, json.dumps(locks, ensure_ascii=False), iid))
            refresh_local_fts(conn, iid)
    ctx.query_builder.invalidate_snapshot()
    return dict(ok=True, old_key=key, new_key=_digest(name), title=title, updated_items=len(ids))


def hub(ctx, user, *, filter="all", sort="hot", q=""):
    from server.domains.drama_hub import aggregate
    from server.ingest.discovery_search import allowed_listing

    saved = ctx.drama_tracker.read(user)
    records = [r for r in saved["items"] if allowed_listing(r)]
    last_seen = {}
    local = library(ctx, user, directory=records, last_seen=last_seen)
    return aggregate(ctx, user, saved, records, local, last_seen, filter, sort, q)


_SINGLE_ZH_RE = re.compile(r"(?:第\s*(?P<s>\d{1,2})\s*季\s*)?第\s*(?P<n>\d{1,3})\s*[集话期](?!\s*[-~～至到—])")
_SINGLE_SE_RE = re.compile(r"(?<![a-z0-9])S(?P<s>\d{1,2})\s*[._ -]*E(?P<n>\d{1,3})(?!\d|\s*[-~～]\s*E?\d)", re.I)
_SINGLE_EP_RE = re.compile(r"(?<![a-z0-9])EP?\.?\s*(?P<n>\d{1,3})(?!\d|\s*[-~～]\s*E?P?\.?\d)", re.I)
_BRACKET_EP_RE = re.compile(r"(?:\(|\[|【)\s*(?P<n>\d{1,3})\s*(?:\)|\]|】)")
_NON_EP_TOKENS_RE = re.compile(
    r"(?i)\b(?:2160|1440|1080|720|480|360)p\b|\b[248]k\b|\b(?:x|h)\.?26[45]\b|\b10bit\b|\b(?:19|20)\d{2}\b"
)
_GENERIC_PACK_RE = re.compile(r"合集|全集|合辑|合并版|全套")
_MATCH_ORDER = {
    "fill_gap": 0,
    "new_episode": 1,
    "bundle_with_new": 2,
    "unknown": 3,
    "owned": 4,
    "clip": 5,
}


def _format_ep_runs(nums: list[int]) -> str:
    if not nums:
        return ""
    ordered = sorted(set(nums))
    runs: list[list[int]] = []
    for n in ordered:
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    if len(runs) > 4:
        return f"共 {len(ordered)} 集"
    return "、".join(f"{r[0]}–{r[-1]}" if len(r) > 2 else "、".join(str(x) for x in r) for r in runs)


def parse_sniff_episodes(title: str, coverage_info: dict | None = None) -> tuple[str, int, set[int]]:
    """Parse declared episode coverage from a torrent/resource title.

    Title declarations are clues only — never proof of file contents prior to download.
    """
    info = coverage_info or {}
    fmt = str(info.get("format") or "")
    if fmt == "clip":
        return "clip", 0, set()
    ep_range = info.get("episode_range")
    if fmt == "bundle" and isinstance(ep_range, (list, tuple)) and len(ep_range) == 2:
        a, b = int(ep_range[0]), int(ep_range[1])
        if 0 < a < b <= 500:
            return "bundle", int(info.get("range_season") or 0), set(range(a, b + 1))

    span = discovery_search.span(title)
    if span:
        if span["format"] == "clip":
            return "clip", 0, set()
        if span["format"] == "bundle" and 0 < span["first"] < span["last"] <= 500:
            return "bundle", int(span["season"] or 0), set(range(span["first"], span["last"] + 1))

    cleaned = _NON_EP_TOKENS_RE.sub(" ", title)
    for pattern in (_SINGLE_ZH_RE, _SINGLE_SE_RE, _SINGLE_EP_RE):
        m = pattern.search(cleaned)
        if m:
            n = int(m.group("n"))
            s = int(m.groupdict().get("s") or 0)
            if 0 < n <= 500:
                return "single", s, {n}

    if not _GENERIC_PACK_RE.search(cleaned):
        m = _BRACKET_EP_RE.search(cleaned)
        if m:
            n = int(m.group("n"))
            if 0 < n <= 500:
                return "single", 0, {n}

    return "unknown", 0, set()


def _active_download_resource_ids(ctx, user_id: int) -> set[str]:
    with ctx.db.user_db() as conn:
        rows = conn.execute(
            "SELECT resource_id FROM download_tasks WHERE user_id=? AND state!='cancelled' AND resource_id!=''",
            (user_id,),
        ).fetchall()
    return {str(r[0]) for r in rows if r and r[0]}


def _safe_resource_key(uri: str) -> str:
    raw = str(uri or "").strip()
    if not raw.lower().startswith(("magnet:", "ed2k:")):
        return ""
    try:
        return download_queue.resource_key(raw)
    except ValueError:
        return ""


def annotate_local_sniff(ctx, user, series_key: str, result: dict, *, local_item: dict | None = None) -> dict:
    """Compare sniffed short-drama candidates against one local series' owned/gap episodes."""
    if local_item is None:
        items = library(ctx, user, directory=[])["items"]
        local_item = next((it for it in items if it["key"] == series_key), None)
        if local_item is None:
            raise HTTPException(404, "片库里暂时找不到这部短剧。")

    owned_slots = {(int(ep["season"]), int(ep["number"])) for ep in local_item["episodes"] if ep.get("versions")}
    gap_slots = {(int(ep["season"]), int(ep["number"])) for ep in local_item["episodes"] if ep.get("missing")}
    owned_seasons = {s for s, _ in owned_slots}
    max_ep = max((n for _, n in owned_slots), default=0)
    active_ids = _active_download_resource_ids(ctx, user.user_id)

    annotated: list[tuple[tuple, int, dict]] = []
    for idx, raw in enumerate(result.get("items") or []):
        item = dict(raw)
        rk = _safe_resource_key(item.get("uri", ""))
        in_dl = bool(rk and rk in active_ids)
        kind, season, nums = parse_sniff_episodes(str(item.get("title") or ""), item)

        fills_gaps: list[int] = []
        new_eps: list[int] = []
        overlap: list[int] = []

        if kind == "clip":
            match_kind = "clip"
            match_label = "剪辑 · 不计完整集数"
        elif kind == "unknown" or not nums:
            match_kind = "unknown"
            match_label = "集数未标明 · 请确认"
        elif season == 0 and len(owned_seasons) > 1:
            match_kind = "unknown"
            match_label = "未标明季号 · 请确认"
        else:
            if season == 0:
                s_owned = {n for _, n in owned_slots}
                s_gaps = {n for _, n in gap_slots}
            else:
                s_owned = {n for ss, n in owned_slots if ss == season}
                s_gaps = {n for ss, n in gap_slots if ss == season}

            fills_gaps = sorted(nums & s_gaps)
            new_eps = sorted(nums - s_owned)
            overlap = sorted(nums & s_owned)
            beyond_max = sorted(n for n in new_eps if n not in s_gaps)

            if not new_eps:
                match_kind = "owned"
                match_label = "片库已有"
            elif fills_gaps:
                match_kind = "fill_gap"
                if overlap and len(overlap) >= 2:
                    extra = f" · 含新集 {_format_ep_runs(beyond_max)}" if beyond_max else ""
                    match_label = f"补缺 {_format_ep_runs(fills_gaps)}{extra}（整包，含已有 {len(overlap)} 集）"
                else:
                    extra = f" · 新集 {_format_ep_runs(beyond_max)}" if beyond_max else ""
                    match_label = f"补缺：第 {_format_ep_runs(fills_gaps)} 集{extra}"
            elif overlap and len(overlap) >= 2:
                match_kind = "bundle_with_new"
                match_label = f"含新集 {_format_ep_runs(new_eps)}（整包，含已有 {_format_ep_runs(overlap)}）"
            else:
                match_kind = "new_episode"
                match_label = f"新集：第 {_format_ep_runs(new_eps)} 集"

        item.update(
            match_kind=match_kind,
            match_label=match_label,
            fills_gaps=fills_gaps,
            new_episodes=new_eps,
            overlap_count=len(overlap),
            already_in_downloads=in_dl,
        )
        priority = (
            1 if in_dl else 0,
            _MATCH_ORDER.get(match_kind, 3),
            -len(fills_gaps),
            -len(new_eps),
            len(overlap),
        )
        annotated.append((priority, idx, item))

    annotated.sort(key=lambda entry: (entry[0], entry[1]))
    local_summary = dict(
        key=local_item["key"],
        title=local_item["title"],
        total=local_item["total"],
        available=local_item["available"],
        missing=local_item["missing"],
        max_episode=max_ep,
        suggested_folder=f"短剧 / {local_item['title']}",
    )
    return {**result, "items": [entry[2] for entry in annotated], "local_summary": local_summary}


def sniff_local(ctx, user, key: str, *, title: str = "", public_sources: list[str] | None = None, limit: int = 20) -> dict:
    """Explicit on-demand episode sniff for one owned local short drama."""
    items = library(ctx, user, directory=[])["items"]
    local_item = next((it for it in items if it["key"] == key), None)
    if local_item is None:
        raise HTTPException(404, "片库里暂时找不到这部短剧。")
    query = title.strip() or local_item["title"]
    result = ctx.sniffer.sniff_creator_resources(
        query,
        kind="short_drama",
        limit=limit,
        plugin_manager=ctx.plugins,
        allow_public_fallback=True,
        user_id=user.user_id,
        public_sources=public_sources,
    )
    if "items" in result:
        result = {**result, "items": [dict(item) for item in result["items"]]}
        for item in result["items"]:
            item.pop("download_ticket", None)
    if user.role == "admin" or user.can_download is not False:
        result = ctx.downloads.links.offer_discovery(user.user_id, result)
    return annotate_local_sniff(ctx, user, key, result, local_item=local_item)
