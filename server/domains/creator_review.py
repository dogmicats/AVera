"""Read-only identity review. A search hit is never permission to change credits."""
import json
import re
import unicodedata
from collections import defaultdict

from server.domains.creator_profiles import PEOPLE, key as name_key

KINDS = PEOPLE
AUTO = {"auto_extracted", "auto_folder", "folder_consensus", "local_parser"}
_NOISE = re.compile(
    r"auto_create|(?:^|[\s_-])(?:vid|img|dsc|mov|pxl)[_-]?\d{5,}|磁链|种子下载|加群|扫码|免费资源|"
    r"\.(?:mp4|mkv|avi|mov|rar|zip|7z|wmv|webm|m4v)$|(?:www\.|https?://)|"
    r"\d+\s*[pv]\s*\d+(?:\.\d+)?\s*[gmk]|^\d+\s*(?:[pv]|[gmk]b?|月份?)$|"
    r"^(?:ai\s*短剧|ai\s*增强|最新更新|最近更新|国产精品|国产网红|全国优质探花|国产自拍|成人游戏|第一弹|合集|全集|精选|资源分享|新作合集|无码合集|网红合集)$|"
    r"^ai\s*短剧[\s_\-】]|^\d{4}[-.年]\d{1,2}[-.月]|^.{0,10}(?:最新合集|资源合集)$", re.I)
_COLLAB = re.compile(r"\s+(?:and|with|feat\.?|x|&)\s+|[、／/]|(?:联合出演|多人合集)", re.I)
_PREFIX = re.compile(r"^(?:(?:onlyfans|fansly|twitter|推特|网红|网黄|国产自拍)\s*[-:：·｜|\s]+\s*|【(?:onlyfans|推特|网红|国产)】\s*)+", re.I)
_SUFFIX = re.compile(r"(?:[\s_-]+(?:合集|全集|无水印|高清|1080p|4k|(?:\d+[pv]\s*)+(?:\d+(?:\.\d+)?g[b]?)?))+$", re.I)


def clean_name(value):
    name = unicodedata.normalize("NFKC", value or "").strip()
    return _SUFFIX.sub("", _PREFIX.sub("", name)).strip()


def declared_person(row):
    """Read the old structured role without changing a profile or trusting a free-text bio."""
    if (not row or row["creator_kind"] != "jav_actor" or row["profile_source"] != "manual"
            or row["locked_fields_json"] not in ("", "[]") or row["birthday"]
            or row["external_ids_json"] not in ("", "{}") or row["bio_json"] in ("", "{}")):
        return False
    try:
        old = json.loads(row["bio_json"])
    except (TypeError, ValueError, RecursionError):
        return False
    return (isinstance(old, dict) and old.get("kind") == "cn_selfie"
            and isinstance(old.get("platform"), str) and bool(old["platform"].strip()))


def uncertain(value):
    name = clean_name(value)
    return (not name or len(name) > 30 or not any(ch.isalpha() for ch in name)
            or bool(_NOISE.search(name) or _COLLAB.search(name)))


def compact(value):
    return re.sub(r"[\s._·@_\-]+", "", unicodedata.normalize("NFKC", value or "").casefold())


def match_term(term, text):
    """Allow separators inside an alias but reject an ASCII account's numeric neighbours."""
    term = compact(term)
    if not term or len(term) > 100:
        return False
    text = unicodedata.normalize("NFKC", text or "").casefold()[:4096]
    pattern = r"[\s._·\-]*".join(map(re.escape, term))
    if term[0].isascii():
        pattern = r"(?<![a-z0-9])" + pattern
    if term[-1].isascii():
        pattern += r"(?![a-z0-9])"
    return bool(re.search(pattern, text))


def review(actors, credits):
    """Scope credits before calling. Never infer a merge from shared works."""
    issues, sets = {}, defaultdict(list)
    for row in actors:
        if row["creator_kind"] not in KINDS:
            continue
        aid = row["id"]
        works = credits.get(aid, ())
        if row["profile_source"] not in AUTO or row["locked_fields_json"] not in ("", "[]", None):
            continue
        if uncertain(row["canonical_name"]):
            issues[aid] = "疑似文件名、合集或多人署名"
        if works and not any(w["content_type"] == "cn_selfie" for w in works):
            issues[aid] = "仅关联其他类别作品"
        ids = frozenset(w["item_id"] for w in works if w["content_type"] == "cn_selfie")
        if len(ids) > 1:
            sets[ids].append(aid)
    for ids, aids in sets.items():
        if len(aids) > 1:
            for aid in aids:
                issues.setdefault(aid, f"与其他档案关联了相同的 {len(ids)} 部作品")
    return issues


def folder_names(path):
    names = {}
    for segment in reversed(path.replace("\\", "/").split("/")):
        for raw in re.findall(r"【([^】]{2,20})】|\[([^\]]{2,20})\]|@([a-zA-Z]\w{3,24})", segment):
            name = clean_name(next(s for s in raw if s))
            if not uncertain(name) and not re.search(r"(?i)^(?:onlyfans|twitter|推特|合集|国产|网红|高清|.+?更新|\d+[pv])$|[，,！!。]", name):
                names.setdefault(name_key(name), name)
    return tuple(names.values())


def folder_hint(path):
    names = folder_names(path)
    return names[0] if len(names) == 1 else ""


def suggestions(conn, allowed_sql, args, *, hints=None):
    """Suggest an existing identity only from visible credits and visible source evidence."""
    records = conn.execute(
        "SELECT DISTINCT a.id,a.canonical_name,a.aliases_json,a.social_handle,a.profile_source,"
        "a.locked_fields_json,a.creator_kind,x.item_id,i.content_type FROM actors a "
        "JOIN item_actors x ON a.id=x.actor_id JOIN catalog_items i ON x.item_id=i.id "
        "JOIN catalog_sources ON catalog_sources.item_id=i.id WHERE i.content_type='cn_selfie' "
        "AND NOT EXISTS(SELECT 1 FROM group_members gm JOIN smart_groups sg ON sg.id=gm.group_id "
        "WHERE gm.item_id=i.id AND sg.visibility_mode='private') "
        f"AND a.auto_match_enabled=1 AND ({allowed_sql})", args)
    actors, credits = {}, defaultdict(list)
    for row in records:
        actors[row["id"]] = row
        credits[row["id"]].append(row)
    issues = review(actors.values(), credits)
    blocked = {r[0].casefold() for r in conn.execute("SELECT token_norm FROM creator_blocklist")}
    by_term = defaultdict(set)
    for aid, a in actors.items():
        if a["creator_kind"] not in KINDS or aid in issues:
            continue
        try:
            aliases = json.loads(a["aliases_json"] or "[]")
        except ValueError:
            aliases = []
        for term in [a["canonical_name"], a["social_handle"], *(aliases if isinstance(aliases, list) else [])]:
            if isinstance(term, str) and term.casefold() not in blocked and not uncertain(term) and len(compact(term)) >= (5 if term.isascii() else 2):
                by_term[compact(term)].add(aid)
    out = {}
    hits = defaultdict(set)
    candidates = defaultdict(set)
    for row in conn.execute(
        "SELECT i.id,i.title,rel_path FROM catalog_items i JOIN catalog_sources ON i.id=catalog_sources.item_id "
        "WHERE i.content_type='cn_selfie' AND i.locked_fields_json IN ('','[]') AND i.actors_json IN ('','[]') "
        "AND NOT EXISTS(SELECT 1 FROM item_actors x WHERE x.item_id=i.id) "
        f"AND ({allowed_sql})", args):
        path = (row["rel_path"] or "").replace("\\", "/").split("/")[-3:]
        candidates[row["id"]].update(folder_names("/".join(path[:-1])))
        evidence = " / ".join([row["title"] or "", *path])
        key = compact(evidence)
        for term, aids in by_term.items():
            if term in key and match_term(term, evidence):
                hits[row["id"]].update(aids)
    for iid, aids in hits.items():
        if len(aids) == 1:
            aid = next(iter(aids))
            if any(by_term.get(compact(name)) != {aid} for name in candidates[iid]):
                continue
            out[iid] = {"id": aid, "name": actors[aid]["canonical_name"]}
    if hints is not None:
        hints.update({iid: next(iter(names)) for iid, names in candidates.items()
                      if len(names) == 1 and not hits.get(iid) and next(iter(names)).casefold() not in blocked})
    return out
