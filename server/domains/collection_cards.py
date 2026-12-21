"""Browse-only collections. No reassignment of credits, files or playback keys."""
import json
from collections import defaultdict

from server.domains.creator_review import KINDS, declared_person, review
from server.media.cn_parser import strip_ad_domains


def index(conn, keys):
    """Call with the already authorised selection. Do not derive membership outside this set."""
    if not keys:
        return {}
    selfie = set()
    actors, credits, owners = {}, defaultdict(list), defaultdict(list)
    groups = defaultdict(list)
    for row in conn.execute(
        "SELECT ci.id AS item_id,ci.canonical_key,ci.content_type,ci.series_title,ci.series,"
        "ci.episode_group_key,ci.locked_fields_json AS item_locks,a.id,a.canonical_name,"
        "a.creator_kind,a.profile_source,a.locked_fields_json,a.bio_json,a.external_ids_json,a.birthday "
        "FROM json_each(?) k "
        "CROSS JOIN catalog_items ci ON ci.canonical_key=k.value LEFT JOIN item_actors x ON x.item_id=ci.id "
        "LEFT JOIN actors a ON a.id=x.actor_id WHERE ci.content_type IN ('comic_3d','cn_selfie')",
        (json.dumps(list(dict.fromkeys(keys))),)):
        if row["content_type"] == "cn_selfie":
            selfie.add(row["canonical_key"])
        if row["content_type"] == "comic_3d":
            if row["episode_group_key"]:
                groups["drama", row["episode_group_key"]].append(row)
        elif row["id"] is not None:
            if declared_person(row):
                row = dict(row, creator_kind="cn_selfie")
            actors[row["id"]] = row
            credits[row["id"]].append(row)
            owners[row["item_id"]].append(row)
    issues = review(actors.values(), credits)
    for rows in owners.values():
        if len(rows) != 1:
            continue
        row = rows[0]
        if row["id"] not in issues and row["creator_kind"] in KINDS:
            groups["creator", row["id"]].append(row)
    out = {}
    for (kind, identifier), members in groups.items():
        member = members[0]
        unique = {m["canonical_key"] for m in members}
        title = member["canonical_name"] if kind == "creator" else (
            member["series_title"] or member["series"] or "")
        if kind == "drama" and not (member["item_locks"] or "").strip("[] "):
            title = strip_ad_domains(title).lstrip(" @_-")
        for key in unique:
            out[key] = {"collection_kind": kind, "collection_name": title, "collection_size": len(unique),
                        "collection_id": str(identifier)}
    # Navigation bucket, never a person. Includes joint and disputed credits.
    other = selfie.difference(out)
    for ck in other:
        out[ck] = dict(collection_kind="unfiled", collection_id="other",
                       collection_name="其他作品", collection_size=len(other))
    return out


def shelf(rows, info, *, limit=8, diverse=False):
    """Preserve first occurrence, prefer an illustrated representative, retain standalone rows."""
    picks = {}
    for row in rows:
        ck = row["canonical_key"]
        data = info.get(ck)
        identity = (data["collection_kind"], data["collection_id"]) if data else ("item", ck)
        if not data and diverse and row["content_type"] == "cn_selfie":
            # Do not turn unverified credits into people or fill a shelf with misc clips.
            identity = ("sample", "cn_selfie")
        if identity not in picks:
            picks[identity] = row
        elif "poster_path" in row.keys() and row["poster_path"] and not picks[identity]["poster_path"]:
            picks[identity] = row
    return list(picks.values())[:limit]
