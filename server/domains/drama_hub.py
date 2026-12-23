"""Read-only projection over saved boards and one account's visible library."""
from __future__ import annotations

from collections import defaultdict
import random
import re

from server.db.text_norm import norm_query
from server.ingest.discovery_search import drama_display
from server.ingest.drama_library import _title
from server.media.classifier import short_folder_title


def _normalized(text):
    return re.sub(r"[\W_]+", "", norm_query(text))


def _identity(title):
    name, season = _title(title)
    return _normalized(name), season


def _noise(title):
    text = norm_query(title)
    if re.search(r"回复术士|转生史莱姆|无职转生|(?<![a-z])ova(?![a-z])|hentai", text):
        return True
    cjk = len(re.findall(r"[一-鿿]", text))
    if cjk >= 12 and re.search(r"隐藏着|不为人知的秘密|逐渐浮出水面|讲述了|隐藏在.{1,10}背后", text):
        return True
    return cjk > 22 and bool(re.search(r"随着.{2,}的|没想到|原来是|却发现|[。！？!?]$", text))


def _boards(ctx, user, saved):
    boards = saved["boards"]
    warnings = sum(bool(b["warning"]) for b in boards)
    with ctx.db.user_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM short_drama_sources WHERE user_id=?", (user.user_id,)).fetchone()[0]
    return dict(active=saved["active"], enabled=bool(saved["active"]), checking=saved["checking"],
                total_boards=len(boards), healthy_boards=sum(bool(b["checked_at"]) and not b["warning"] for b in boards),
                warning_boards=warnings, can_manage=user.is_admin, supports_site_rules=saved["supports_site_rules"],
                custom_feeds_count=count, boards=boards)


def _local_fields(local):
    return dict(local_key=local.get("key", ""), local_available=local.get("available", 0),
                local_total=local.get("total", 0), local_missing=local.get("missing", ""),
                local_resume=local.get("resume"))


def _merge(ctx, sources, local):
    # Keep the action key and revision together, even when another source supplies the directory.
    action = min(sources, key=lambda s: (not s["following"], not s["new_numbers"], s["reference"], s["disabled"]))
    main = max(sources, key=lambda s: (not s["disabled"] and not s["reference"], len(s["episodes"]), s["reported"]))
    episodes = max((s["episodes"] for s in sources), key=len)
    reported = max(s["reported"] for s in sources)
    complete = any(s["complete"] and not s["disabled"] and not s["reference"] for s in sources)
    if complete:
        status = f"全 {reported} 集" if reported else "已完结"
    elif reported > len(episodes):
        status = f"更新至第 {reported} 集"
    elif episodes:
        status = f"已列出 {len(episodes)} 集"
    else:
        status = "集数待核对"
    art = ctx.drama_tracker.art
    poster = ""
    for s in sources:
        if art and (path := art.path(s["key"])):
            poster = ctx.public_image_url(path)
            break
    poster = poster or local.get("poster_url", "")
    pending = any(s["cover_state"] == "pending" for s in sources)
    numbers = sorted({n for s in sources if s["following"] for n in s["new_numbers"]})
    return dict(
        key=main["key"], merged_keys=[s["key"] for s in sources], title=main["title"],
        poster_url=poster, cover_state="ready" if poster else "pending" if pending else main["cover_state"],
        status=status, reported=reported, complete=complete,
        rank=min((s["rank"] for s in sources if s["rank"] > 0), default=0),
        sources=[dict(key=s["key"], source=s["source"], source_name=s["source_name"], status=s["status"],
                      episode_count=len(s["episodes"]), reference=s["reference"]) for s in sources],
        episodes=episodes, following=action["following"] or local.get("following", False),
        following_key=action["key"], revision=action["revision"], new_numbers=numbers,
        unread=len(numbers) + local.get("unread", 0), **_local_fields(local),
    )


def _local_update(item):
    return dict(key=item["key"], merged_keys=[], title=item["title"], poster_url=item["poster_url"],
                cover_state="ready" if item["poster_url"] else "missing", status=f"片库有 {item['total']} 集",
                reported=0, complete=False, rank=0, sources=[], episodes=[], following=True,
                following_key="", unread=item["unread"], new_numbers=[], revision=0, **_local_fields(item))


def _hot_order(card):
    return (not (card["following"] and card["unread"]), not card["poster_url"],
            card["rank"] or float("inf"), -len(card["sources"]), -max(card["reported"], len(card["episodes"])))


def aggregate(ctx, user, saved, records, local, last_seen, filter, sort, q):
    by_directory = {}
    by_name = defaultdict(list)
    for item in local["items"]:
        if item.get("directory_key"):
            by_directory[item["directory_key"]] = item
        name, _ = _identity(short_folder_title(item["title"])[0])
        seasons = {ep["season"] for ep in item["episodes"] if ep["versions"]}
        for season in seasons:
            by_name[name, season].append(item)
        if seasons == {1}:
            by_name[name, 0].append(item)

    groups = defaultdict(list)
    for record in records:
        title, _ = drama_display(record)
        groups[_identity(title)].append(dict(record, title=title.strip("《》 ")))

    stamps = {b["source"]: b["checked_at"] for b in saved["boards"]}
    recent = {}
    hot, updates = [], []
    linked = set()
    query = _normalized(q)
    for identity, sources in groups.items():
        item = next((by_directory[s["key"]] for s in sources if s["key"] in by_directory), None)
        if not item and len(by_name[identity]) == 1:
            item = by_name[identity][0]
        if not (item and item["following"]) and not any(s["following"] for s in sources):
            if _noise(sources[0]["title"]):
                continue
        card = _merge(ctx, sources, item or {})
        if card["following"]:
            updates.append(card)
            linked.add(card["local_key"])
        if query and not any(query in _normalized(s["title"]) for s in sources):
            continue
        if (filter == "serial" and card["complete"] or filter == "complete" and not card["complete"]
                or filter == "following" and not card["following"] or filter == "owned" and not item):
            continue
        hot.append(card)
        recent[card["key"]] = max(max(s["checked_at"], stamps.get(s["source"], "")) for s in sources)

    updates.extend(_local_update(i) for i in local["items"] if i["following"] and i["key"] not in linked)
    updates.sort(key=lambda c: c["title"])
    updates.sort(key=lambda c: (bool(c["unread"]), last_seen.get(c["local_key"], "")), reverse=True)
    if sort == "random":
        random.shuffle(hot)
    elif sort == "recent":
        hot.sort(key=lambda c: recent[c["key"]], reverse=True)
    else:
        hot.sort(key=_hot_order)
    return dict(ok=True, library_items=local["items"], library_unread=local["unread"],
                hot_items=hot, hot_total=len(hot), updates=updates, updates_unread=sum(c["unread"] for c in updates),
                boards_meta=_boards(ctx, user, saved))
