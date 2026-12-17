"""Continue a series from local catalog and playback facts, independently of discovery."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json

from fastapi import HTTPException

from server.domains import playback_history
from server.ingest.drama_library import _files, _missing, _versions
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


def library(ctx, user, *, target="", enabled=None, revision=None):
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
    items = [item for _, item, _ in sorted(catalog.values(), key=lambda x: (
        bool(x[1]["resume"]), bool(x[1]["unread"]), x[1]["following"], x[0], x[1]["key"]
    ), reverse=True)]
    return dict(items=items, unread=sum(i["unread"] for i in items))
