"""Join verified episode numbers to an account's accessible files, never to website players."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

from server.ingest.inventory import source_condition
from server.media.cloud_guard import configured_cloud_mount, is_path_on_cloud_mount
from server.media.classifier import (
    normalize_content_type, short_drama_folder, short_folder_title, short_series_parts, short_series_span,
    short_series_extra,
)
from server.rbac import resolve_allowed_library_keys


def _title(value):
    title, season = short_series_parts(value)
    return re.sub(r"[\s._·-]+", "", title.casefold()), season


def _library_scope(conn, allowed, *, include_mounts=False):
    """Read cloud flags and eligible folders in the same snapshot as the files."""
    cloud, roots, libraries = set(), [], {}
    for row in conn.execute("SELECT library_key,name,provider,config_json,root_path,last_scan_at FROM libraries"):
        key, name, root = row["library_key"], row["name"], row["root_path"]
        try:
            cfg = json.loads(row["config_json"] or "{}")
        except (ValueError, TypeError):
            cfg = None
        # An unreadable flag is not evidence that a folder lives on disk.
        if not isinstance(cfg, dict) or configured_cloud_mount(row["provider"], name, root, cfg):
            cloud.add(key)
            if root:
                roots.append(root)
            if not include_mounts or not isinstance(cfg, dict):
                continue
        if row["provider"] not in ("local", "strm") or (allowed is not None and key not in allowed):
            continue
        kind = normalize_content_type(str(cfg.get("default_content_type") or ""))
        if kind == "comic_3d" or (not kind and short_drama_folder(f"{name} {root}")):
            libraries[key] = (root, bool(row["last_scan_at"]))
    local = {key: ready for key, (root, ready) in libraries.items() if not is_path_on_cloud_mount(root, roots)}
    return cloud, roots, local


def _files(ctx, user, wanted):
    """One permission-filtered catalog pass per response. No walks, writes or network."""
    allowed = resolve_allowed_library_keys(ctx, user)
    condition, params = source_condition(allowed)
    matches = defaultdict(list)
    uncertain = set()
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN")
        personal = wanted is None
        cloud, roots, libraries = _library_scope(conn, allowed, include_mounts=personal)
        hidden = ctx.smart_groups.get_hidden_item_ids(scope="catalog", user_id=user.user_id) if personal else set()
        sources = ("cs.provider IN ('local','strm','legacy_amane')" if personal
                   else "cs.provider='local' AND cs.is_strm=0")
        rows = conn.execute(
            "SELECT ci.id AS item_id,ci.canonical_key,ci.series,ci.episode_no,ci.poster_path,ci.locked_fields_json,"
            "cs.id AS source_id,cs.library_key,cs.file_path,cs.is_online,cs.version_tags_json,cs.is_strm,cs.created_at,"
            "ci.content_type,cs.duration_sec,cs.media_info_json,ci.episode_group_key,ci.plot,ci.release_date,ci.tags_json "
            "FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id "
            f"WHERE {sources} AND cs.file_path!='' "
            "AND ci.content_type IN ('','comic_3d') "
            "AND (ci.content_type='comic_3d' OR cs.library_key IN (SELECT value FROM json_each(?)) "
            "OR instr(cs.file_path,'短剧') OR instr(cs.file_path,'短劇')) "
            "AND NOT EXISTS (SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
            "WHERE gm.item_id=ci.id AND sg.visibility_mode='private') "
            f"AND {condition} ORDER BY cs.is_online DESC,cs.id",
            (json.dumps(list(libraries)), *params),
        )
        for row in rows:
            mounted = row["library_key"] in cloud or is_path_on_cloud_mount(row["file_path"], roots)
            if row["item_id"] in hidden or (mounted and not personal):
                continue
            path = PurePosixPath(row["file_path"].replace("\\", "/"))
            if (row["library_key"] not in libraries and not short_drama_folder(str(path.parent))
                    and not (personal and row["content_type"] == "comic_3d")):
                continue
            locked = '"series"' in row["locked_fields_json"]
            series = row["series"].strip() if locked else short_folder_title(row["series"])[0]
            title, season = _title(series)
            if short_series_extra(path.stem):
                continue
            ep = short_series_span(path.name, str(path.parent))
            if not ep:
                if (personal and row["content_type"] == "comic_3d" and row["episode_group_key"]
                        and title):
                    stored = re.fullmatch(r"(?:S(\d+))?E(\d+)", str(row["episode_no"] or ""), re.I)
                    if stored and 0 < int(stored[2]) <= 999:
                        file_season = int(stored[1]) if stored[1] else season
                        number = int(stored[2])
                        version = dict(row, span="", display=series, mounted=mounted)
                        matches[title].append((file_season, number, version))
                        continue
                if title and (personal or title in wanted):
                    uncertain.add((title, season))
                continue
            raw, file_season, numbers = ep
            parsed, _ = _title(raw)
            stored = re.fullmatch(r"(?:S(\d+))?E(\d+)", row["episode_no"], re.I)
            if stored and (int(stored[2]) not in numbers or
                           (stored[1] and file_season and int(stored[1]) != file_season)):
                uncertain.update(((title, season), (parsed, file_season)))
                continue
            if stored and stored[1]:
                file_season = int(stored[1])
            group_key = parsed
            display = short_series_parts(raw)[0]
            if locked and title:
                group_key, display = title, series
            elif title and title != parsed and (personal or title in wanted):
                if personal and row["content_type"] == "comic_3d" and row["episode_group_key"]:
                    group_key = title
                    display = series
                else:
                    # Never replace a deliberate attribution or use a conflicting file as positive evidence.
                    uncertain.update(((title, season), (parsed, file_season)))
                    continue
            if not personal and group_key not in wanted:
                continue
            if not locked and season and file_season and season != file_season:
                uncertain.add((parsed, file_season))
                continue
            span = f"{numbers[0]}–{numbers[-1]}" if len(numbers) > 1 else ""
            version = dict(row, span=span, display=display, mounted=mounted)
            for number in numbers:
                matches[group_key].append((file_season or season, number, version))
    return matches, uncertain, libraries


def _versions(rows):
    out = []
    for idx, row in enumerate(rows, 1):
        tags = re.findall(r'(?i)"(2160p|1440p|1080p|720p|480p|[248]k|HDR|杜比视界)"', row["version_tags_json"])
        label = " ".join(dict.fromkeys(tags[:2]))
        if row["span"]:
            label = f"合集 {row['span']}"
        if len(rows) > 1:
            label = f"版本 {idx} {label}".rstrip()
        out.append(dict(item_id=row["item_id"], canonical_key=row["canonical_key"], source_id=row["source_id"],
                        file_key=f"f{row['source_id']}", label=label or "本地正片", online=bool(row["is_online"])))
    return out


def _missing(pairs):
    groups = defaultdict(list)
    for season, number in sorted(pairs):
        groups[season].append(number)
    parts = []
    for season, numbers in groups.items():
        first = f"第 {season} 季" if season else ""
        runs = []
        for n in numbers:
            if runs and n == runs[-1][-1] + 1:
                runs[-1].append(n)
            else:
                runs.append([n])
        if len(runs) > 5:
            parts.append(f"{first}共 {len(numbers)} 集")
            continue
        else:
            label = "、".join(f"{run[0]}–{run[-1]}" if len(run) > 2
                              else "、".join(map(str, run)) for run in runs)
        parts.append(f"{first}第 {label} 集")
    if len(parts) > 2:
        return f"本地缺 {len(pairs)} 集"
    return "本地缺" + "、".join(parts) if parts else ""


def _inventory(item, matches, uncertain, libraries, identical):
    title, fixed = _title(item["title"])
    listed = {(int(ep.get("season") or fixed), int(ep["number"])) for ep in item["episodes"] if ep.get("number")}
    seasons = {s for s, _ in listed} or {fixed}
    candidates = matches.get(title, [])
    unresolved = any((title, s) in uncertain for s in seasons | {0})
    # A site without a season never borrows S02 or later, even if it has only one result.
    by_episode = defaultdict(list)
    ambiguous = False
    if not title or (candidates and len(identical) > 1):
        ambiguous = True
    elif 0 in seasons and (any(s > 1 for s, _, _ in candidates) or len(seasons) > 1):
        ambiguous = True
    elif seasons == {0} and {s for s, _, _ in candidates} == {0, 1}:
        ambiguous = True
    else:
        for season, number, row in candidates:
            if season in seasons:
                by_episode[season, number].append(row)
            elif season == 1 and seasons == {0}:
                by_episode[0, number].append(row)
            elif not season and fixed:
                unresolved = True

    count = len(by_episode)
    note = ""
    if ambiguous:
        state, summary = "ambiguous", "同名待确认"
        note = "剧名或季数有多种对应，暂不合并本地分集。"
    elif not libraries and not count and not unresolved:
        state, summary = "unconfigured", "尚未添加短剧目录"
        note = "管理员可在「管理片源」的「AI 漫剧 / 短剧 / 3D」添加本地目录，扫描后按剧名、季和集号核对。"
    elif unresolved or (libraries and not all(libraries.values())):
        state, summary = "pending", f"本地 {count} 集 · 待核对" if count else "本地待核对"
        note = "本地有未确定的分集，暂不计算缺集。" if unresolved else "等短剧目录扫描完再核对缺集。"
    else:
        state, summary = "ready", f"本地 {count} 集" if count else "本地未收录"
        if not listed:
            note = "尚无逐集目录，只显示本地已收录的分集。"
    if any(r["span"] for rows in by_episode.values() for r in rows):
        note += "合集内的分集共用一个文件，打开时按整段合集播放。"
    missing = _missing(listed - by_episode.keys()) if state == "ready" else ""
    episodes = []
    for season, number in sorted(listed | by_episode.keys()):
        label = (f"第 {season} 季 " if season else "") + f"第 {number} 集"
        episodes.append(dict(season=season, number=number, label=label, listed=(season, number) in listed,
                             versions=_versions(by_episode.get((season, number), ()))))
    image = next((row["item_id"] for rows in by_episode.values() for row in rows if row["poster_path"]), None)
    return dict(state=state, summary=summary, note=note, missing=missing, episodes=episodes), image


def enrich(ctx, user, response):
    from server.ingest.discovery_search import theme, allowed_listing, drama_display
    original = response.get("items", ())
    items = [it for it in original if allowed_listing(it)]
    if len(items) != len(original):
        response["items"] = items
        visible = {it["key"] for it in items}
        for it in items:
            if "same_title" in it:
                it["same_title"] = [k for k in it["same_title"] if k in visible]
        if "unread" in response:
            response["unread"] = sum(bool(it.get("new_numbers")) for it in items)
    if not items:
        return response
    by_name = defaultdict(set)
    wanted = set()
    for item in items:
        item["theme"] = theme(item["title"])
        key = _title(item["title"])
        wanted.add(key[0])
        if not item.get("reference"):
            by_name[key].add(item["key"])
    matches, uncertain, libraries = _files(ctx, user, wanted)
    art = ctx.drama_tracker.art
    for item in items:
        item["library"], image = _inventory(item, matches, uncertain, libraries, by_name[_title(item["title"])])
        cover = art.path(item["key"]) if art and "source" in item else ""
        item["poster_url"] = (ctx.public_image_url(cover) if cover else
                              ctx.sign_media_urls(image)["thumb_md"] if image else "")
        if "cover_state" in item and item["poster_url"]:
            item.update(cover_state="ready", cover_hint="", cover_retryable=False)
    # Keep the local-only inventory for clients that manage physical copies.
    from server.domains.drama_watching import join_discovery
    join_discovery(ctx, user, items)
    for item in items:
        name, text = drama_display(item)
        if text:
            item["title"] = name
            item["tagline"] = text
    return response
