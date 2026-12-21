"""Exact, visible directory batches. A directory is a review unit, never proof of identity."""
import hashlib
import json
from uuid import uuid4
from collections import defaultdict

from server.db.actor_identity import key as identity_key
from server.db.connection import utc_now_iso
from server.domains.creator_review import KINDS, compact, folder_hint
from server.domains.local_metadata import refresh_local_fts


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def package_key(library, folder):
    return digest([library, folder])


def folders(conn, library=""):
    """Keep the exact parent, including single-character and case-sensitive leaves."""
    from server.domains.creators import _NOT_PRIVATE, normalize_rel_folder
    rows = conn.execute(
        "SELECT ci.id,ci.title,ci.canonical_key,ci.actors_json,ci.locked_fields_json,"
        "s.id sid,s.rel_path,s.file_path,s.library_key,l.name,l.root_path,s.file_size,"
        "EXISTS(SELECT 1 FROM item_actors ia WHERE ia.item_id=ci.id) claimed "
        "FROM catalog_items ci JOIN catalog_sources s ON s.item_id=ci.id "
        "JOIN libraries l ON l.library_key=s.library_key WHERE ci.content_type='cn_selfie' "
        f"AND {_NOT_PRIVATE} ORDER BY ci.id,s.id")
    groups = {}
    places = defaultdict(set)
    for row in rows:
        rel = (row["rel_path"] or "").replace("\\", "/").strip("/")
        folder = rel.rpartition("/")[0] if rel else normalize_rel_folder(row["file_path"], row["root_path"])
        key = package_key(row["library_key"], folder)
        places[row["id"]].add(key)
        if library and row["library_key"] != library:
            continue
        group = groups.setdefault(key, dict(key=key, folder=folder, library=row["name"], library_key=row["library_key"],
                                           rows={}, existing=set(), protected=set(), versions=[]))
        group["versions"].append((row["id"], row["canonical_key"], row["sid"], rel, row["file_path"],
                                  row["file_size"], row["title"], row["locked_fields_json"]))
        try:
            credits = json.loads(row["actors_json"] or "[]")
            locks = json.loads(row["locked_fields_json"] or "[]")
        except (TypeError, ValueError, RecursionError):
            group["protected"].add(row["id"])
            continue
        if not all(isinstance(vals, list) and all(isinstance(v, str) for v in vals) for vals in (credits, locks)):
            group["protected"].add(row["id"])
        elif row["claimed"] or credits:
            group["existing"].add(row["id"])
        elif {"actors", "actors_json"}.intersection(locks):
            group["protected"].add(row["id"])
        else:
            group["rows"][row["id"]] = row
    for group in groups.values():
        for iid in list(group["rows"]):
            if len(places[iid]) > 1:
                group["protected"].add(iid)
                del group["rows"][iid]
    return groups


def summary(g):
    from server.domains.creator_review import match_term
    hint = folder_hint(g["folder"])
    corroborated = sum(bool(hint) and match_term(hint, (row["rel_path"] or row["file_path"]).replace(chr(92),"/").split("/")[-1])
                       for row in g["rows"].values())
    return dict(key=g["key"], corroborated=corroborated, folder=g["folder"] or "媒体库根目录", library=g["library"],
                hint=hint, count=len(g["rows"]), existing=len(g["existing"]),
                protected=len(g["protected"]), can_remember=bool(g["folder"] and not g["existing"] and not g["protected"]),
                revision=digest([g["versions"], list(g["rows"]), sorted(g["existing"]), sorted(g["protected"])]))


def people(conn):
    return [dict(id=r[0], name=r[1], handle=r[2]) for r in conn.execute(
        "SELECT id,canonical_name,social_handle,creator_kind FROM actors ORDER BY canonical_name COLLATE NOCASE")
        if r[3] in KINDS]


def overview(conn, owner):
    groups = sorted((summary(g) for g in folders(conn).values() if g["rows"]), key=lambda g: -g["count"])
    rules = [dict(r) for r in conn.execute(
        "SELECT r.rule_id package,r.label,a.canonical_name name FROM creator_exact_rules r JOIN actors a ON a.id=r.actor_id")]
    batches = [dict(r) for r in conn.execute(
        "SELECT id,label,created_at,json_array_length(entries) count FROM creator_claim_batches "
        "WHERE owner=? ORDER BY id DESC LIMIT 30", (owner,))]
    return dict(groups=groups, people=people(conn), rules=rules, batches=batches)


def prior_rules(db):
    from server.domains.creators import load_folder_rules
    return [dict(package="legacy-" + digest([key, value]), label=str(value.get("folder", "")) + "（旧规则，含子目录）",
                 name=value.get("creator_name") or "原档案") for key, value in load_folder_rules(db).items()]


def forget_prior(db, version):
    from server.domains.creators import CREATOR_FOLDER_RULES_KEY
    with db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT value_json FROM app_settings WHERE key=? AND is_secret=0",
                        (CREATOR_FOLDER_RULES_KEY,)).fetchone()
        rules = json.loads(row[0]) if row else {}
        for key, value in list(rules.items()):
            if "legacy-" + digest([key, value]) == version:
                del rules[key]
                c.execute("UPDATE app_settings SET value_json=?,updated_at=? WHERE key=? AND is_secret=0",
                          (json.dumps(rules, ensure_ascii=False), utc_now_iso(), CREATOR_FOLDER_RULES_KEY))
                return dict(removed=1)
        raise ValueError("旧规则已变化，请刷新后再核对。")


def get_group(conn, key):
    group = folders(conn).get(key)
    if not group:
        raise ValueError("目录已变化，请刷新后重新选择。")
    return group


def preview(conn, key):
    g = get_group(conn, key)
    return dict(**summary(g), works=[dict(id=r["id"], title=r["title"] or "未命名",
                file=(r["rel_path"] or r["file_path"]).replace("\\", "/").rsplit("/", 1)[-1],
                size=r["file_size"], canonical_key=r["canonical_key"]) for r in g["rows"].values()])


def stamp(conn, iid):
    from server.domains.creators import _NOT_PRIVATE
    item = conn.execute(
        "SELECT canonical_key,actors_json,locked_fields_json,content_type FROM catalog_items ci "
        f"WHERE ci.id=? AND {_NOT_PRIVATE}", (iid,)).fetchone()
    sources = conn.execute(
        "SELECT id,library_key,rel_path,file_path,file_size FROM catalog_sources WHERE item_id=? ORDER BY id", (iid,))
    owners = conn.execute(
        "SELECT a.id,a.canonical_name FROM item_actors x JOIN actors a ON a.id=x.actor_id WHERE item_id=? ORDER BY a.id",
        (iid,))
    return digest([tuple(item) if item else None, [tuple(r) for r in sources], [tuple(r) for r in owners]])


def assign(conn, owner, body, legacy=None):
    conn.execute("BEGIN IMMEDIATE")
    group = get_group(conn, body.package)
    view = summary(group)
    ids = set(body.ids)
    if view["revision"] != body.revision or not ids or not ids.issubset(group["rows"]):
        raise ValueError("作品或归属已变化，本次未写入。请重新预览。")
    from server.domains.creators import match_folder_rule
    old_rule = match_folder_rule(legacy, group["library_key"], group["folder"])
    if old_rule and (body.remember or old_rule.get("creator_id") != body.creator_id):
        raise ValueError("上级目录已有归属规则，请先核对旧规则。")
    if body.remember and (not view["can_remember"] or ids != set(group["rows"])):
        raise ValueError("仅允许对完整、无冲突的独立目录建立规则。")
    rule = conn.execute("SELECT actor_id FROM creator_exact_rules WHERE package=?", (body.package,)).fetchone()
    if rule and (body.remember or rule[0] != body.creator_id):
        raise ValueError("已有目录规则，请先核对原规则。")
    now = utc_now_iso()
    aid = body.creator_id
    if aid:
        target = next((p for p in people(conn) if p["id"] == aid), None)
        if not target:
            raise ValueError("找不到该创作者，请刷新。")
        name = target["name"]
        if body.name != name:
            raise ValueError("档案名称已变化，请重新选择。")
    else:
        name = body.name.strip()
        if not name or not compact(name) or any(ord(x)<32 for x in name):
            raise ValueError("请填写创作者名称。")
        target_key = compact(identity_key(name))
        for existing in conn.execute("SELECT canonical_name,social_handle,aliases_json FROM actors"):
            try:
                aliases = json.loads(existing[2] or "[]")
                if not isinstance(aliases, list) or any(not isinstance(t, str) for t in aliases):
                    raise ValueError
            except (TypeError, ValueError, RecursionError) as exc:
                raise ValueError("有档案的别名暂时无法核对，未新建档案。请检查后再试。") from exc
            if any(target_key == compact(identity_key(t)) for t in [*existing[:2], *aliases] if t):
                raise ValueError("名称或别名已存在，请直接选择已有档案。")
        aid = conn.execute("INSERT INTO actors(canonical_name,creator_kind,profile_source,updated_at,"
                           "locked_fields_json) VALUES(?,'cn_selfie','manual',?,'[\"canonical_name\"]')",
                           (name, now)).lastrowid
    entries = []
    for iid in sorted(ids):
        row = group["rows"][iid]
        locks = json.loads(row["locked_fields_json"] or "[]")
        conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, aid))
        conn.execute("UPDATE catalog_items SET actors_json=?,locked_fields_json=?,updated_at=? WHERE id=?",
                     (json.dumps([name], ensure_ascii=False), json.dumps([*locks, "actors"]), now, iid))
        refresh_local_fts(conn, iid)
        entries.append([iid, row["actors_json"], row["locked_fields_json"], stamp(conn, iid)])
    # The folder identifies membership. The rule identifies this specific approval.
    rule_id = uuid4().hex if body.remember else ""
    if body.remember:
        if not conn.execute("SELECT auto_match_enabled FROM actors WHERE id=?", (aid,)).fetchone()[0]:
            raise ValueError("该档案已关闭自动匹配，请取消记住目录。")
        conn.execute("INSERT INTO creator_exact_rules(package,rule_id,actor_id,label,created_at) VALUES(?,?,?,?,?)",
                     (body.package, rule_id, aid, group["folder"], now))
    bid = conn.execute("INSERT INTO creator_claim_batches(owner,created_at,actor_id,label,entries,rule_id) "
                       "VALUES(?,?,?,?,?,?)", (owner, now, aid, name, json.dumps(entries),
                                               rule_id)).lastrowid
    conn.execute("DELETE FROM creator_claim_batches WHERE owner=? AND id NOT IN "
                 "(SELECT id FROM creator_claim_batches WHERE owner=? ORDER BY id DESC LIMIT 30)", (owner, owner))
    return dict(count=len(entries), batch=bid, creator_id=aid)


def undo(conn, owner, bid):
    conn.execute("BEGIN IMMEDIATE")
    batch = conn.execute("SELECT * FROM creator_claim_batches WHERE id=? AND owner=?", (bid, owner)).fetchone()
    if not batch:
        raise ValueError("这次认领已撤销或超出保留范围。")
    entries = json.loads(batch["entries"])
    if any(stamp(conn, entry[0]) != entry[3] for entry in entries):
        raise ValueError("有作品已被再次修改，未撤销任何一项。请逐项核对。")
    for iid, credits, locks, _ in entries:
        conn.execute("DELETE FROM item_actors WHERE item_id=? AND actor_id=?", (iid, batch["actor_id"]))
        conn.execute("UPDATE catalog_items SET actors_json=?,locked_fields_json=?,updated_at=? WHERE id=?",
                     (credits, locks, utc_now_iso(), iid))
        refresh_local_fts(conn, iid)
    if batch["rule_id"]:
        conn.execute("DELETE FROM creator_exact_rules WHERE rule_id=? AND actor_id=? AND created_at=?",
                     (batch["rule_id"], batch["actor_id"], batch["created_at"]))
    conn.execute("DELETE FROM creator_claim_batches WHERE id=?", (bid,))
    return dict(count=len(entries))


def apply_rules(conn, library, service, legacy=None):
    from server.domains.creators import match_folder_rule
    rules = {row[0]: row[1:3] for row in conn.execute(
        "SELECT r.package,a.id,a.canonical_name,a.creator_kind FROM creator_exact_rules r JOIN actors a ON a.id=r.actor_id "
        "WHERE a.auto_match_enabled=1") if row[3] in KINDS}
    if not rules:
        return 0
    count = 0
    for key, group in folders(conn, library).items():
        if key not in rules:
            continue
        aid, name = rules[key]
        if group["protected"] or match_folder_rule(legacy, group["library_key"], group["folder"]):
            continue
        if any({r[0] for r in conn.execute("SELECT actor_id FROM item_actors WHERE item_id=?", (iid,))} != {aid}
               for iid in group["existing"]):
            continue
        for iid in group["rows"]:
            count += service._bind_creator_to_item(conn, iid, aid, name, utc_now_iso())
    return count
