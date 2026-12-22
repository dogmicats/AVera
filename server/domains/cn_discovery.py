"""Reversible discovery views. A publication, a credit and a file are separate facts."""
from collections import defaultdict
import hashlib
import json
import re
import time
import unicodedata
from pathlib import PurePosixPath

from server.domains import visual_assets
from server.domains.creator_visuals import qualified_image
from server.ingest import cn_archive, cn_identity, cn_portraits, cn_directory as directory
from server.ingest.creator_public import recent
from server.ingest.inventory import source_condition

_PACK = re.compile(r"合集|合辑|合輯|打包|全集|全套|\b(?:pack|bundle|collection|compilation)\b", re.I)
_CREDIT = re.compile(r"(?<![\w@])@([a-zA-Z][\w.]{2,39})", re.ASCII)


def uid(kind, *parts):
    return kind + "-" + hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:32]


def card(kind, key, name, label, **facts):
    return dict(kind=kind, key=key, title=name[:180], detail=label, images=[], members=[], **facts)


def load_rows(conn, allowed):
    from server.domains.creators import _NOT_PRIVATE
    sql, args = source_condition(allowed)
    # Scope first, including before forming a duplicate or a set.
    return [dict(r) for r in conn.execute(
        "SELECT ci.id,ci.canonical_key,ci.title,ci.poster_path,ci.fanart_path,ci.extrafanart_json,ci.locked_fields_json,"
        "ci.actors_json,ci.updated_at,cs.library_key,cs.file_path,cs.file_size,cs.rel_path,cs.id sid,cs.duration_sec,"
        "cs.is_online,cs.provider,cs.is_strm,cs.updated_at source_version,cs.oshash,"
        "(SELECT COUNT(*) FROM item_actors ia WHERE ia.item_id=ci.id)=1 solo,"
        "NOT EXISTS(SELECT 1 FROM item_actors ia WHERE ia.item_id=ci.id) unassigned "
        "FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
        f"WHERE ci.content_type='cn_selfie' AND {_NOT_PRIVATE} AND {sql} ORDER BY ci.id DESC, cs.id",
        args)]


def basename(r):
    return PurePosixPath((r["file_path"] or "").replace("\\", "/"))


def pack_key(r):
    title = r["title"].strip()
    if not _PACK.search(title) or not directory.eligible(title):
        return None
    parent = str(basename(r).parent)
    return r["library_key"], parent if parent != "." else r["canonical_key"], title


def group_candidates(rows):
    groups = defaultdict(dict)
    for r in rows:
        name = unicodedata.normalize("NFC", basename(r).name).casefold()
        if name and not r["is_strm"] and r["provider"] == "local" and r["file_size"] > 0:
            groups[name, r["file_size"]].setdefault(r["id"], r)
    return [list(g.values()) for g in groups.values() if len(g) > 1]


def suggest_handles(rows, accounts):
    # Require an exact public handle plus a matching credit in a second field.
    # A suggestion never mutates an actor, a title or a personally edited credit.
    from server.domains.creator_review import uncertain, match_term
    by_handle = defaultdict(list)
    for actor in accounts:
        handle = actor["social_handle"].strip().lstrip("@").lower()
        if re.fullmatch(r"[a-z0-9_]{3,39}", handle) and not uncertain(actor["canonical_name"]):
            by_handle[handle].append(actor["canonical_name"])
    candidates = defaultdict(set)
    for r in rows:
        if not r["unassigned"] or r["locked_fields_json"] != "[]" or r["actors_json"] != "[]":
            continue
        folder = PurePosixPath((r["rel_path"] or "").replace(chr(92), "/")).parent.name
        matches = {i.lower() for i in _CREDIT.findall(r["title"])}
        if not matches:
            continue
        for handle in matches:
            names = by_handle.get(handle, [])
            candidates[r["id"]].add(names[0] if len(names) == 1 and match_term(names[0], folder) else "")
    return {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1 and "" not in v}


def local_cards(rows, verified=None, hints=None, pins=None):
    packs, works = defaultdict(dict), {}
    for r in rows:
        if not directory.eligible(r["title"]):
            continue
        if r["id"] not in works or (r["poster_path"] and not works[r["id"]]["poster_path"]):
            works[r["id"]] = r
        group = pack_key(r)
        if group:
            bucket = packs[group]
            if r["id"] not in bucket or r["poster_path"]:
                bucket[r["id"]] = r

    def build(kind, name, detail, members, *identifiers):
        item = card(kind, uid(kind, *identifiers), name, detail, heat=0)
        item["members"] = [m["id"] for m in members]
        item["images"] = visual_assets.montage(members)
        return item

    for group, records in packs.items():
        yield build("pack", group[2], f"本地 · {len(records)} 部作品", list(records.values()), *group)
    groups = group_candidates([r for r in rows if r["id"] in works])
    # Collapse only verified, single-source, untouched records in the reader's view.
    # Retain all links and keep pinned items separate so a bookmark cannot disappear.
    from collections import Counter
    counts = Counter(r["id"] for r in rows)
    folded = set()
    for group in groups:
        if (not verified or len({m["title"] for m in group}) != 1 or
                any(not m["unassigned"] or counts[m["id"]] != 1 or m["locked_fields_json"] != "[]"
                    or m.get("actors_json", "[]") != "[]" or m.get("manual_art")
                    or uid("clip", m["canonical_key"]) in (pins or {}) for m in group)
                or not verified(group)):
            continue
        folded.update(m["id"] for m in group)
        yield build("clip", group[0]["title"], f"上次校验一致 · {len(group)} 个片源",
                    group, group[0]["canonical_key"])
    for r in works.values():
        if r["unassigned"] and r["id"] not in folded:
            name = (hints or {}).get(r["id"])
            label = "建议核对 · " + name if name else "在库 · 暂无署名"
            yield build("clip", r["title"], label, [r], r["canonical_key"])
    for group in groups:
        keys = sorted(m["canonical_key"] for m in group)
        count = len({m["library_key"] for m in group})
        same = verified and verified(group)
        label = "上次校验内容一致" if same else "同名同大小 · 待核对"
        yield build("match", group[0]["title"], f"{count} 个库 · {label}", group, *keys)


def domestic_hint(title):
    # Keep foreign-language hits out of the domestic feed unless explicitly attributed.
    return bool(re.search(r"国产|國產|华语|華語|台湾|台灣|中国|中國|\b(?:Chinese|Taiwanese)\b", title, re.I)
                or (re.search(r"[\u3400-\u9fff]{2}", title) and not re.search(r"[\u3040-\u30ff]", title)))


def publications(rows):
    seen = set()
    for r in rows:
        digest = r["hash"].lower()
        if digest in seen or not domestic_hint(r["title"]) or not directory.eligible(r["title"]):
            continue
        seen.add(digest)
        pack = bool(_PACK.search(r["title"]))
        label = "站外合集 · 成员待核对" if pack else "站外发布 · 署名待核对"
        yield card("pack" if pack else "clip", uid("pub", digest), r["title"], label,
                   heat=int(r.get("heat", 0)), date=r.get("published", "")[:32])


def profiles(state, visuals):
    for row in state.get("entries", []):
        if row["seen"] < time.time() - 30 * 86400 or not directory.eligible(row["name"]):
            continue
        c = card("account", uid("account", row["id"]), row["name"],
                 ("简介提及男性创作" if row["role"] else "公开账号") + " · @" + row["handle"],
                 role=row["role"], url="https://bsky.app/profile/" + row["id"], heat=row["first"])
        if visuals and qualified_image(row["image"], row["id"]) and visuals.cached_path(row["image"]):
            c["images"] = [row["image"]]
            c["avatar_index"] = 0
        yield c


def pin_key(user_id):
    return "cn_discovery_pins_v1_" + str(int(user_id))


def read(db, user_id, allowed, visuals, *, admin=False):
    from server.domains.cn_assets import verified_group
    with db.catalog_for_user(user_id) as conn:
        rows = load_rows(conn, allowed)
        hints = {}
        if admin:
            ids = sorted({r["id"] for r in rows})
            accounts = conn.execute(
                "SELECT DISTINCT a.id,a.social_handle,a.canonical_name FROM actors a "
                "JOIN item_actors x ON x.actor_id=a.id WHERE x.item_id IN (SELECT value FROM json_each(?)) "
                "AND a.creator_kind IN ('cn_selfie','twitter_creator','onlyfans','onlyfans_creator') "
                "AND a.social_handle!='' AND a.auto_match_enabled=1 "
                "AND NOT EXISTS (SELECT 1 FROM creator_blocklist WHERE token_norm=lower(a.canonical_name))",
                (json.dumps(ids),))
            hints = suggest_handles(rows, accounts)
    from server.media.cloud_guard import get_cloud_mount_scope
    _, roots = get_cloud_mount_scope(db)
    visual_assets.decorate(rows, visual_assets.additions(db, user_id, rows), roots)
    with db.user_db() as conn:
        pins = directory.get(conn, pin_key(user_id), {})
        sources = list(publications(recent(conn)))
        enabled = directory.get(conn, directory.ENABLED, False)
        state = directory.get(conn, directory.INDEX, {}) if enabled else {}
        archive_on = directory.get(conn, cn_archive.ENABLED, False)
        archive = directory.get(conn, cn_archive.INDEX, {}) if archive_on else {}
        people = []
        profiles_db = conn.execute("SELECT * FROM creator_discover_entries "
                                   "WHERE dismissed=0 AND kind!='cn_studio'").fetchall()
        identity_on = directory.get(conn, cn_identity.ENABLED, False)
        verified_images = cn_identity.image_map(conn, visuals, profiles_db)
        portraits_on = directory.get(conn, cn_portraits.ENABLED, False)
        secondary = cn_portraits.pictures(conn, visuals, profiles_db)
        for p in profiles_db:
            if not directory.eligible(" ".join((p["canonical_name"], p["bio"], p["recent_highlights_json"]))):
                continue
            entry = card("person", uid("person", p["canonical_key"]), p["canonical_name"], "创作者", heat=0)
            key = p["canonical_key"]
            avatar = verified_images.get(key)
            if qualified_image(p["avatar_url"], key) and visuals and visuals.cached_path(p["avatar_url"]):
                avatar = p["avatar_url"]
            kind, image = secondary.get(key, ("", ""))
            if not avatar and kind == "avatar":
                avatar = image
            if avatar:
                # Mark its position before the router signs references. Never duplicate a raw path.
                entry["images"] = [avatar]
                entry["avatar_index"] = 0
            if kind == "cover" and image != avatar:
                entry["images"].append(image)
            people.append(entry)
        digests = directory.get(conn, "cn_equality_v1", {})
        report = directory.get(conn, "cn_frame_progress", {}) if admin else {}
    by_key = {person["key"]: person for person in people}
    art = {r["id"]: r["art"] for r in rows if r["art"] and r["solo"]}
    if art:
        from server.domains.creators import _profile_actors, _discovery_row
        candidates = [_discovery_row(row) for row in profiles_db]
        with db.catalog_for_user(user_id) as conn:
            for profile, actor, works, ids in _profile_actors(conn, candidates, allowed):
                if not actor or len(ids) != 1:
                    continue
                person = by_key.get(uid("person", profile["canonical_key"]))
                if person:
                    previews = [art[i][0] for i in sorted(works & art.keys(), reverse=True)]
                    person["images"] = list(dict.fromkeys(person["images"] + previews))[:3]
    data = list(profiles(state, visuals)) + sources + people
    if archive.get("success", 0) >= time.time() - 7 * 86400 and visuals:
        for record in archive.get("entries", []):
            if qualified_image(record["image"], record["id"]) and visuals.cached_path(record["image"]):
                entry = card("account", uid("account", record["id"]), record["name"],
                             "X 归档 · @" + record["handle"], heat=0, role=False,
                             url="https://x.com/i/user/" + record["id"][2:])
                entry["images"] = [record["image"]]
                entry["avatar_index"] = 0
                data.append(entry)
    data.extend(local_cards(rows, lambda group: verified_group(group, digests), hints, pins))
    # Local rows are reconstructed on every read: never persist their titles or art in user settings.
    known = {c["key"] for c in data}
    for k, saved in pins.items():
        if (k not in known and enabled and k.startswith("account-")
                and saved.get("url","").startswith("https://bsky.app/profile/did:plc:")):
            data.append(card("account", k, saved["title"], "已收藏 · 暂无更新", url=saved["url"], heat=0))
        if k not in known and k.startswith("pub-") and saved and directory.eligible(saved["title"]):
            data.append(card(saved["kind"], k, saved["title"], "已收藏 · 本轮未见", heat=0))
    for c in data:
        c["pinned"] = c["key"] in pins
    return data, dict(enabled=enabled, archive=archive_on, identity=identity_on, portraits=portraits_on,
                      failed=bool(state.get("failed") or archive.get("failed")), progress=report)


def page(data, tab, offset, limit, shuffle, q):
    items = [c for c in data if (tab == c["kind"] or (tab == "saved" and c["pinned"])
                                or (tab == "role" and c.get("role")))
             and q.strip().casefold() in (c["title"] + " " + c["detail"]).casefold()]
    if shuffle:
        items.sort(key=lambda c: uid("shuffle", shuffle, c["key"]))
    else:
        items.sort(key=lambda c: -c["heat"])
    return {"total": len(items), "items": items[offset:offset + limit]}


def pin(db, user_id, item, selected):
    key = item["key"]
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        pins = directory.get(conn, pin_key(user_id), {})
        if selected:
            if len(pins) >= 2000 and key not in pins:
                raise ValueError("收藏已满，请先整理收藏")
            pins[key] = {k: item[k] for k in ("title", "kind", "url") if k in item} if key.startswith(("pub-", "account-")) else {}
        else:
            pins.pop(key, None)
        directory.put(conn, pin_key(user_id), pins)
    return {"ok": True, "pinned": selected}
