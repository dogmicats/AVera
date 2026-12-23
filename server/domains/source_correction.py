"""Admin corrections of catalog links. No file operations, discovery or scraping."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4
from zlib import crc32

from server.db.actor_identity import key as identity_key, valid_alias
from server.db.canonical import parse_media_identity
from server.db.connection import utc_now_iso
from server.domains import creator_batches, creators, source_assignment
from server.domains.creator_review import KINDS, clean_name, compact, uncertain
from server.domains.local_metadata import refresh_local_fts
from server.ingest.local_copies import ACTIVE
from server.media.image_proxy import b64url_encode
from server.providers.base import source_filename

CREATORS = KINDS | {"cn_studio"}
STALE = "文件、作品或归属已变化，或已不可见。请刷新后重新核对。"
WARNING = "当前作品包含多个版本，修改博主会影响整部作品；如果只是这个文件放错了，建议改选「移到正确作品」。"


def _strings(raw):
    try:
        values = json.loads(raw or "[]")
    except (TypeError, ValueError, RecursionError):
        return None
    return values if isinstance(values, list) and all(isinstance(v, str) for v in values) else None


def _version(row):
    try:
        return source_assignment._version(row)
    except (ValueError, AttributeError, RecursionError) as exc:
        raise ValueError("片源信息损坏，请先核对文件记录。") from exc


def _source(conn, allowed, sid):
    row = source_assignment._rows(conn, allowed, "AND cs.id=?", (sid,)).fetchone()
    if not row:
        raise ValueError(STALE)
    return row, _version(row)


def _number(text):
    parsed = parse_media_identity(text)
    return "" if parsed.is_non_standard else parsed.number


_NOISE = re.compile(
    r"[\[【](?:推广|广告|解压说明|解压密码)[^\]】]*[\]】]|"
    r"(?<!\d)(?:19|20)\d{2}(?:[-.年_/ ]?\d{1,2}[-.月_/ ]?\d{1,2}日?)?(?!\d)|(?:合|全)集"
)


def _suggest(folder, filename):
    number = _number(f"{folder}/{filename}")
    if number:
        return number
    from server.domains.cn_influencer_engine import extract_influencer_signal, strip_noise_shells
    parent, stem = (clean_name(strip_noise_shells(_NOISE.sub(" ", value)))
                    for value in (folder, filename.rsplit(".", 1)[0]))
    signal = extract_influencer_signal(f"{parent}/{stem}.mp4")
    return next((s for s in (signal["name"], parent, stem) if s and not uncertain(s)), "")


def _poster(ctx, row):
    ref = (row["poster_path"] or "").strip()
    if not ref:
        return ""
    # public_image_url stats raw local paths. Sign the asset route directly instead.
    if not ref.startswith(("http://", "https://", "/api/v1/", "/api/user/", "/img")):
        version = crc32(row["art_version"].encode())
        ref = f"/api/v1/media/asset?p={b64url_encode(ref)}&v={version}"
    return ctx.public_image_url(ref)


def _parent(rel, path, root):
    rel = (rel or "").replace("\\", "/").strip("/")
    if rel:
        return rel.rpartition("/")[0]
    if root:
        return creators.normalize_rel_folder(path, root)
    # A leaf alone would conflate e.g. /one/Set and /two/Set before library registration.
    return path.replace("\\", "/").strip("/").rpartition("/")[0]


@dataclass
class Directory:
    folder: str
    key: str
    files: list
    items: dict
    credits: dict
    protected: dict
    mixed: bool
    incomplete: bool

    def people(self, iid):
        return [p for p in self.credits[iid] if p["creator_kind"] in CREATORS]

    def can_save(self, conn, library, legacy):
        return bool(self.folder and not self.incomplete and not self.mixed and not self.protected
                    and not conn.execute("SELECT 1 FROM creator_exact_rules WHERE package=?", (self.key,)).fetchone()
                    and not creators.match_folder_rule(legacy, library, self.folder))


def _directory(conn, row, allowed):
    library = row["library_key"]
    root = conn.execute("SELECT root_path FROM libraries WHERE library_key=?", (library,)).fetchone()
    root = root[0] if root else ""
    folder = _parent(row["rel_path"], row["file_path"], root)
    # Match exact parents (including case), never a prefix or an adjacent library.
    conn.create_function("same_parent", 2, lambda rel, path: _parent(rel, path, root) == folder)
    scope, params = creators._library_scope(allowed)
    matches = conn.execute(
        "SELECT cs.*,ci.canonical_key,ci.title,ci.content_type,ci.locked_fields_json,ci.actors_json,"
        "ci.poster_path,ci.updated_at art_version,"
        f"(SELECT count(*) FROM catalog_sources v WHERE v.item_id=ci.id AND {scope}) versions,"
        "(SELECT count(*) FROM catalog_sources v WHERE v.item_id=ci.id) total_versions,"
        f"({creators._NOT_PRIVATE}) visible FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id "
        "WHERE cs.library_key=? AND same_parent(cs.rel_path,cs.file_path) ORDER BY cs.id", (*params, library))
    files, items, protected = [], {}, {}
    incomplete = False
    for s in matches:
        if not s["visible"] or not s["file_path"] or s["provider"] not in ("local", "strm"):
            incomplete = True
            continue
        iid = s["item_id"]
        items[iid] = s
        if s["id"] != row["id"]:
            files.append(s)
        locks = _strings(s["locked_fields_json"])
        if locks is None or _strings(s["actors_json"]) is None:
            protected[iid] = "署名或锁定信息异常"
        elif {"actors", "actors_json"}.intersection(locks):
            protected[iid] = "博主已锁定"
        elif s["total_versions"] > 1:
            protected[iid] = "多个文件或目录共用这部作品"
    credits = defaultdict(list)
    for person in conn.execute(
        "SELECT ia.item_id,a.id,a.canonical_name name,a.creator_kind FROM item_actors ia "
        "JOIN actors a ON a.id=ia.actor_id WHERE ia.item_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY ia.rowid", (json.dumps(list(items)),)):
        credits[person["item_id"]].append(dict(id=person["id"], name=person["name"], creator_kind=person["creator_kind"]))
    identities = {p["id"] for group in credits.values() for p in group if p["creator_kind"] in CREATORS}
    return Directory(folder, creator_batches.package_key(library, folder), files, items, credits,
                     protected, len(identities) > 1, incomplete)


def context(ctx, allowed, sid):
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN")
        row, version = _source(conn, allowed, sid)
        group = _directory(conn, row, allowed)
        iid = row["item_id"]
        label = group.folder.rsplit("/", 1)[-1]
        filename = source_filename(row["file_path"])
        source = {k: row[k] for k in ("id", "item_id", "canonical_key", "title", "number", "library_key",
                                     "file_size", "duration_sec")}
        source.update(content_type=group.items[iid]["content_type"], file_name=filename, folder_name=label,
                      library_name=row["library"] or "", version=version, is_online=bool(row["is_online"]),
                      is_strm=bool(row["is_strm"]), manual_assigned=bool(source_assignment._manual(row)),
                      version_count_on_item=group.items[iid]["versions"], item_stamp=creator_batches.stamp(conn, iid))
        return dict(ok=True, source=source, current_creators=group.people(iid), suggested_term=_suggest(label, filename),
                    siblings_summary=dict(total_other_files=len(group.files), distinct_other_items=len(group.items)-1,
                                          has_mixed_creators=group.mixed, folder_label=label))


def _title(row):
    return row["title"] or row["number"] or row["canonical_key"]


def _works(ctx, conn, allowed, row, term, number):
    if not term:
        return []
    visible, args = creators._visible_work(allowed, False)
    scope, keys = creators._library_scope(allowed)
    rows = conn.execute(
        "SELECT ci.id,canonical_key,number,title,content_type,poster_path,updated_at art_version,"
        f"(SELECT count(*) FROM catalog_sources WHERE item_id=ci.id AND {scope}) sources "
        f"FROM catalog_items ci WHERE ci.id!=? AND {visible} AND ("
        "instr(lower(title),lower(?)) OR instr(lower(number),lower(?)) OR "
        "canonical_key COLLATE NOCASE IN (?,?) OR number COLLATE NOCASE=?) "
        "ORDER BY (canonical_key COLLATE NOCASE IN (?,?) OR number COLLATE NOCASE IN (?,?)) DESC,"
        "title COLLATE NOCASE=? DESC,ci.id LIMIT 8",
        (*keys, row["item_id"], *args, term, term, term, number or term, number or term,
         term, number or term, term, number or term, term))
    return [dict(item_id=r["id"], canonical_key=r["canonical_key"], number=r["number"], title=r["title"],
                 content_type=r["content_type"], poster_url=_poster(ctx, r), source_count=r["sources"],
                 impact_text=f"把这个文件从「{_title(row)}」移到「{_title(r)}」，原作品的其他版本和个人记录不变")
            for r in rows]


def _replacement(people, requested):
    if requested is None:
        return people[0] if len(people) == 1 else None
    for p in people:
        if p["id"] == requested:
            return p
    raise ValueError("要替换的博主已不在当前作品中，请重新预览。")


def _profiles(conn, allowed, aid=None):
    visible, args = creators._visible_work(allowed, False)
    where = "" if aid is None else "WHERE a.id=?"
    params = args if aid is None else (*args, aid)
    # Unlinked profiles are valid targets. Never offer a profile known only through hidden works.
    return conn.execute(
        "SELECT a.id,a.canonical_name,a.social_handle,a.aliases_json,a.creator_kind,a.auto_match_enabled,"
        f"count(ci.id) FILTER (WHERE {visible}) item_count,count(ci.id) linked "
        "FROM actors a LEFT JOIN item_actors ia ON ia.actor_id=a.id LEFT JOIN catalog_items ci ON ci.id=ia.item_id "
        f"{where} GROUP BY a.id", params)


def _eligible(r):
    return r["creator_kind"] in CREATORS and (not r["linked"] or r["item_count"])


def _creators(conn, allowed, term, old):
    clean = clean_name(term)
    reason = ""
    if (not valid_alias(term) or clean != term or uncertain(term) or _NOISE.search(term)
            or "\\" in term or term in {"推广", "广告", "解压说明"} or _number(term)):
        reason = "请输入干净的博主名称，去掉番号、广告、日期和合集说明。"
    key = compact(identity_key(term))
    hits = []
    if key:
        for r in _profiles(conn, allowed):
            aliases = _strings(r["aliases_json"])
            if aliases is None:
                reason = "有档案的别名暂时无法核对，请先检查。"
                aliases = []
            name = r["canonical_name"]
            tokens = [compact(identity_key(v)) for v in (name, *aliases, r["social_handle"])]
            if key in tokens:
                reason = ("名称、别名或账号已存在，请选择已有档案。" if _eligible(r)
                          else "这个名称暂不可用于新建博主档案。")
            if not _eligible(r) or not any(key in t for t in tokens):
                continue
            rank = 0 if key == tokens[0] else 1 if key in tokens[1:-1] else 2 if key == tokens[-1] else 3
            impact = (f"把这部作品的博主从「{old['name']}」改为「{name}」（其他合作者保持不变）" if old else
                      f"把这部作品归入「{name}」名下（已有合作者保持不变）")
            hits.append((rank, r["id"], dict(creator_id=r["id"], name=name, aliases=aliases,
                                             creator_kind=r["creator_kind"], item_count=r["item_count"],
                                             impact_text=impact)))
    return [h[2] for h in sorted(hits)[:8]], dict(allowed=bool(key) and not reason, clean_name=clean, reason=reason)


def preview(ctx, allowed, sid, body):
    term = body.term.strip()
    with ctx.db.catalog_db() as conn:
        conn.execute("BEGIN")
        row, version = _source(conn, allowed, sid)
        iid = row["item_id"]
        group = _directory(conn, row, allowed)
        old = _replacement(group.people(iid), body.replace_creator_id)
        number = _number(term)
        people, creation = _creators(conn, allowed, term, old)
        result = dict(ok=True, source_version=version, item_stamp=creator_batches.stamp(conn, iid),
                      parsed_number=number, multi_version_warning=WARNING if group.items[iid]["versions"] > 1 else "",
                      work_candidates=_works(ctx, conn, allowed, row, term, number),
                      creator_candidates=people, can_create_creator=creation, folder_package_key=group.key,
                      can_save_folder_rule=group.can_save(conn, row["library_key"], creators.load_folder_rules(ctx.db)))
        if body.include_siblings:
            siblings = []
            for s in group.files[:200]:
                other = s["item_id"]
                reason = group.protected.get(other, "")
                siblings.append(dict(source_id=s["id"], item_id=other, title=s["title"],
                                     file_name=source_filename(s["file_path"]), poster_url=_poster(ctx, s),
                                     current_creators=[dict(id=p["id"], name=p["name"]) for p in group.people(other)],
                                     protected=bool(reason), protected_reason=reason,
                                     item_stamp=creator_batches.stamp(conn, other),
                                     source_version=_version(s)))
            result["siblings"] = siblings
        return result


@contextmanager
def _transaction(ctx):
    # Reserve the job queue until the catalogue commits. No user data is modified.
    with ctx.db.user_db() as user, ctx.db.catalog_db() as conn:
        user.execute("BEGIN IMMEDIATE")
        conn.execute("BEGIN IMMEDIATE")
        yield user, conn
    ctx.query_builder.invalidate_snapshot()


def _check_jobs(user, ids):
    selected = json.dumps(list(ids))
    if user.execute(
        "SELECT 1 FROM local_copy_jobs WHERE state IN (SELECT value FROM json_each(?)) "
        "AND (source_id IN (SELECT value FROM json_each(?)) OR local_source_id IN (SELECT value FROM json_each(?)))",
        (json.dumps(ACTIVE), selected, selected),
    ).fetchone():
        raise ValueError("此文件正在保存到本地库，等完成后再修改归属。")


def _work(conn, allowed, iid, *, restoring=False):
    visible, args = creators._visible_work(allowed, False)
    # Removing the last file may have left the original work without any library.
    # Its saved key and the still-authorized source establish the undo scope.
    if restoring:
        visible = f"(({visible}) OR ({creators._NOT_PRIVATE} AND NOT EXISTS " \
                  "(SELECT 1 FROM catalog_sources WHERE item_id=ci.id)))"
    item = conn.execute(f"SELECT * FROM catalog_items ci WHERE ci.id=? AND {visible}", (iid, *args)).fetchone()
    if not item:
        raise ValueError(STALE)
    return item


def _move(ctx, conn, owner, row, destination, info):
    conn.execute("UPDATE catalog_sources SET item_id=?,media_info_json=?,updated_at=? WHERE id=?",
                 (destination, info, utc_now_iso(), row["id"]))
    for iid in (row["item_id"], destination):
        ctx.smart_groups.recompute_item(iid, user_id=owner, connection=conn)


def _move_to_work(ctx, conn, allowed, owner, row, body):
    if not row["is_online"]:
        raise ValueError("文件已离线，请恢复在线后再移动。")
    if row["item_id"] == body.target_item_id:
        raise ValueError("文件已经属于这部作品，请选择其他作品。")
    target = _work(conn, allowed, body.target_item_id)
    info = json.loads(row["media_info_json"] or "{}")
    info["manual_assignment"] = {"from": row["item_id"], "origin": row["canonical_key"], "to": target["id"]}
    _move(ctx, conn, owner, row, target["id"], json.dumps(info, ensure_ascii=False))
    _, after = _source(conn, allowed, row["id"])
    snapshot = dict(old_item_id=row["item_id"], old_canonical_key=row["canonical_key"],
                    media_info_json=row["media_info_json"], after_version=after)
    receipt = dict(changed_items=1, protected_items=0, unselected_items=0, target_url=f"/item/{target['id']}",
                   receipt_text=f"已把文件移到「{_title(target)}」，原作品和个人记录已保留。")
    return snapshot, receipt


def _target_creator(conn, allowed, body, now):
    name = body.create_creator_name.strip()
    aid = body.target_creator_id
    if (aid is None and not name) or (aid is not None and name):
        raise ValueError("请选择一位已有博主，或明确填写要新建的名称。")
    if aid is not None:
        target = _profiles(conn, allowed, aid).fetchone()
        if not target or not _eligible(target):
            raise ValueError("找不到可用的博主，请重新选择。")
        if body.save_folder_rule and not target["auto_match_enabled"]:
            raise ValueError("该博主已关闭自动匹配，请取消保存目录规则。")
        return aid, target["canonical_name"]
    _, creation = _creators(conn, allowed, name, None)
    if not creation["allowed"]:
        raise ValueError(creation["reason"])
    aid = conn.execute(
        "INSERT INTO actors(canonical_name,creator_kind,profile_source,locked_fields_json,updated_at) "
        "VALUES(?,'cn_selfie','manual','[\"canonical_name\"]',?)", (name, now)).lastrowid
    return aid, name


def _save_credits(conn, iid, names, locks, now):
    conn.execute("UPDATE catalog_items SET actors_json=?,locked_fields_json=?,updated_at=? WHERE id=?",
                 (names, locks, now, iid))
    refresh_local_fts(conn, iid)


def _change_credits(conn, group, iid, old, aid, now):
    item = group.items[iid]
    locks = _strings(item["locked_fields_json"])
    original = _strings(item["actors_json"])
    if locks is None or original is None:
        raise ValueError("署名或锁定信息异常，请先核对作品。")
    credits = group.credits[iid]
    if set(original) - {p["name"] for p in credits}:
        raise ValueError("作品还有未关联档案的署名，请先核对合作者。")
    ids = [p["id"] for p in credits]
    remove_old = old and old["id"] != aid and old["id"] in ids
    if remove_old:
        conn.execute("DELETE FROM item_actors WHERE item_id=? AND actor_id=?", (iid, old["id"]))
    if aid not in ids:
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, aid))
    names = [r[0] for r in conn.execute(
        "SELECT a.canonical_name FROM item_actors ia JOIN actors a ON a.id=ia.actor_id "
        "WHERE ia.item_id=? ORDER BY ia.rowid", (iid,))]
    if names == original and "actors" in locks and aid in ids and not remove_old:
        return None
    if "actors" not in locks:
        locks.append("actors")
    _save_credits(conn, iid, json.dumps(names, ensure_ascii=False), json.dumps(locks, ensure_ascii=False), now)
    return dict(item_id=iid, item_actors=ids, actors_json=item["actors_json"],
                locked_fields_json=item["locked_fields_json"], after_stamp=creator_batches.stamp(conn, iid))


def _check_items(user, conn, allowed, ids):
    sources = list(conn.execute(
        "SELECT id,library_key FROM catalog_sources WHERE item_id IN (SELECT value FROM json_each(?))",
        (json.dumps(list(ids)),)))
    if allowed is not None and any(r["library_key"] not in allowed for r in sources):
        raise ValueError(STALE)
    _check_jobs(user, (r["id"] for r in sources))


def _set_creator(ctx, user, conn, allowed, row, body, now):
    iid = row["item_id"]
    if creator_batches.stamp(conn, iid) != body.item_stamp:
        raise ValueError(STALE)
    group = _directory(conn, row, allowed)
    old = _replacement(group.people(iid), body.replace_creator_id)
    selected = {iid, *body.extra_item_ids}
    if not selected.issubset(group.items):
        raise ValueError("有作品不在当前可见目录中，请重新预览。")
    for other in selected - {iid}:
        if body.extra_item_stamps and body.extra_item_stamps.get(str(other)) != creator_batches.stamp(conn, other):
            raise ValueError(STALE)
    skipped = (selected - {iid}).intersection(group.protected)
    unselected = len(group.items) - len(selected)
    if body.save_folder_rule and (unselected or not group.can_save(
            conn, row["library_key"], creators.load_folder_rules(ctx.db))):
        raise ValueError("这次选中的范围不能用作以后的目录规则。请全选独立目录并排除混装、受保护项和已有规则。")
    _check_items(user, conn, allowed, selected - skipped)
    aid, name = _target_creator(conn, allowed, body, now)
    entries = []
    for other in sorted(selected - skipped):
        entry = _change_credits(conn, group, other, old, aid, now)
        if entry:
            entries.append(entry)
    rule_id = ""
    if body.save_folder_rule:
        rule_id = uuid4().hex
        conn.execute("INSERT INTO creator_exact_rules(package,rule_id,actor_id,label,created_at) VALUES(?,?,?,?,?)",
                     (group.key, rule_id, aid, group.folder, now))
    if not entries and not rule_id:
        raise ValueError("博主归属未变化，无需重复修正。")
    text = (f"已修正这部作品的博主为「{name}」" if len(group.items) == 1 else
            f"已修改 {len(entries)} 部作品，另 {unselected} 部未选，{len(skipped)} 部受保护")
    if rule_id:
        text += "，已保存以后这个目录的归属规则"
    return dict(entries=entries, rule_id=rule_id, actor_id=aid), dict(
        changed_items=len(entries), protected_items=len(skipped), unselected_items=unselected,
        receipt_text=text, target_url=f"/actors/{aid}")


def apply(ctx, allowed, sid, owner, body):
    with _transaction(ctx) as (user, conn):
        row, version = _source(conn, allowed, sid)
        if version != body.source_version:
            raise ValueError(STALE)
        _check_jobs(user, [sid])
        now = utc_now_iso()
        if body.action == "move_to_work":
            snapshot, receipt = _move_to_work(ctx, conn, allowed, owner, row, body)
        else:
            snapshot, receipt = _set_creator(ctx, user, conn, allowed, row, body, now)
        # Lazy DDL belongs to this same transaction. Reads never install or migrate a table.
        conn.execute("CREATE TABLE IF NOT EXISTS source_correction_ops ("
                     "op_id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, source_id INTEGER NOT NULL,"
                     "action TEXT NOT NULL, snapshot TEXT NOT NULL, created_at TEXT NOT NULL, undone_at TEXT)")
        op_id = conn.execute(
            "INSERT INTO source_correction_ops(owner,source_id,action,snapshot,created_at) VALUES(?,?,?,?,?)",
            (owner, sid, body.action, json.dumps(snapshot, ensure_ascii=False), now)).lastrowid
    return dict(ok=True, op_id=op_id, **receipt)


def _restore_credits(user, conn, allowed, snapshot, now):
    entries = snapshot["entries"]
    _check_items(user, conn, allowed, [e["item_id"] for e in entries])
    actors = {aid for e in entries for aid in e["item_actors"]}
    existing = conn.execute("SELECT count(*) FROM actors WHERE id IN (SELECT value FROM json_each(?))",
                            (json.dumps(list(actors)),)).fetchone()[0]
    if existing != len(actors):
        raise ValueError("原署名档案已被删除或合并，无法精确撤销。")
    for e in entries:
        if creator_batches.stamp(conn, e["item_id"]) != e["after_stamp"]:
            raise ValueError("有作品已被再次修改，未撤销任何一项。请重新核对。")
    for e in entries:
        iid = e["item_id"]
        conn.execute("DELETE FROM item_actors WHERE item_id=?", (iid,))
        conn.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(iid, a) for a in e["item_actors"]])
        _save_credits(conn, iid, e["actors_json"], e["locked_fields_json"], now)
    if snapshot["rule_id"]:
        if not conn.execute("DELETE FROM creator_exact_rules WHERE rule_id=? AND actor_id=?",
                            (snapshot["rule_id"], snapshot["actor_id"])).rowcount:
            raise ValueError("目录规则已变化，本次未撤销，请先核对。")


def undo(ctx, allowed, op_id, owner):
    with _transaction(ctx) as (user, conn):
        missing = "修正记录不存在、已撤销或不属于当前账号。"
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_correction_ops'").fetchone():
            raise ValueError(missing)
        op = conn.execute("SELECT * FROM source_correction_ops WHERE op_id=? AND owner=? AND undone_at IS NULL",
                          (op_id, owner)).fetchone()
        if not op:
            raise ValueError(missing)
        snapshot = json.loads(op["snapshot"])
        row, version = _source(conn, allowed, op["source_id"])
        _check_jobs(user, [op["source_id"]])
        now = utc_now_iso()
        if op["action"] == "move_to_work":
            old = _work(conn, allowed, snapshot["old_item_id"], restoring=True)
            if version != snapshot["after_version"] or old["canonical_key"] != snapshot["old_canonical_key"]:
                raise ValueError(STALE)
            _move(ctx, conn, owner, row, old["id"], snapshot["media_info_json"])
        else:
            _restore_credits(user, conn, allowed, snapshot, now)
        conn.execute("UPDATE source_correction_ops SET undone_at=? WHERE op_id=?", (now, op_id))
    return dict(ok=True, op_id=op_id, receipt_text="已撤销本次修正。")
