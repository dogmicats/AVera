"""Reconcile a new alias with an unambiguous, unclaimed credit in one catalogue transaction.

Personal records are never copied into this database. If a retiring identity
already owns account data it needs review, not a two-database best effort.
"""
from __future__ import annotations

from contextlib import closing, nullcontext
import hashlib
import json
import os
import re
import sqlite3

from server.db import actor_identity as names
from server.db.connection import utc_now_iso


def _dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _profile(c, aid):
    row = c.execute("SELECT * FROM actors WHERE id=?", (aid,)).fetchone()
    return dict(row) if row else None


class AccountCheck:
    """Serialize the personal-reference check with a live catalogue commit.

    Acquire only for a real merge candidate. Never wait on an account writer,
    never change its database, and release immediately after catalogue commit.
    """
    def __init__(self, path, *, assets=None, readonly=False):
        self.path = path
        self.assets = assets if assets is not None else path.parent.parent / "assets"
        self.readonly = readonly
        self.reader = None

    def __enter__(self):
        return self

    def snapshot(self):
        if self.reader is None:
            mode = "ro" if self.readonly else "rw"
            self.reader = sqlite3.connect(self.path.resolve().as_uri()+"?mode="+mode, uri=True, timeout=0)
        if not self.reader.in_transaction:
            self.reader.execute("BEGIN" if self.readonly else "BEGIN IMMEDIATE")
            self.reader.execute("PRAGMA query_only=ON")
        return nullcontext(self.reader)

    def __exit__(self, *exc):
        if self.reader is not None:
            self.reader.close()


def _has_portrait(assets, aid):
    """Older generated previews may have outlived their short job history."""
    folder = assets / "live_portraits"
    if assets.is_symlink() or folder.is_symlink():
        return True
    try:
        with os.scandir(folder) as entries:
            return any(e.name.startswith((f"actor_{aid}_v", f".previous-{aid}-")) and
                       e.name.endswith(".webp") for e in entries)
    except FileNotFoundError:
        return False


def _render_in_use(state, aid, receiving):
    jobs = state.get("jobs")
    if not isinstance(jobs, list):
        return True
    for job in jobs:
        if not isinstance(job, dict) or type(job.get("actor_id")) is not int or job["actor_id"] < 1:
            return True
        phase = job.get("state")
        if phase in ("pending", "running", "paused"):
            if job["actor_id"] in (aid, receiving):
                return True
        elif phase == "ready":
            if job["actor_id"] == aid:
                return True
        elif phase not in ("stopped", "changed", "miss", "error"):
            return True
    return False


def _owned(user_path, actor, *, receiving=None):
    """Use existence checks only, including old string and current ID spellings."""
    aid = actor["id"]
    keys = list(dict.fromkeys([actor["canonical_name"], *names.words(actor["aliases_json"]),
                               str(aid), f"actor:{aid}", f"creator:{aid}"]))
    if len(keys) > 128:
        return True
    slots = ",".join("?" for _ in keys)
    try:
        live = isinstance(user_path, AccountCheck)
        reader = user_path.snapshot() if live else closing(
            sqlite3.connect(user_path.resolve().as_uri()+"?mode=ro", uri=True, timeout=0))
        with reader as u:
            if not live:
                u.execute("PRAGMA query_only=ON")
                u.execute("BEGIN")
            tables = {r[0] for r in u.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"actor_favorites", "actor_gallery", "radar_subscriptions"}.issubset(tables):
                return True
            for table in ("actor_favorites", "actor_gallery", "actor_photos", "radar_follows", "radar_items"):
                if table in tables and u.execute(
                        f"SELECT 1 FROM {table} WHERE actor_key COLLATE NOCASE IN ({slots}) LIMIT 1", keys).fetchone():
                    return True
            # A prewarm attempt only records a count and timestamp. Leave its
            # cooldown intact (including for undo), but protect actual choices.
            if "app_settings" in tables:
                for k, raw in u.execute(
                    "SELECT key,value_json FROM app_settings WHERE is_secret=0 AND key IN "
                    "('actor_live_portrait_rotation','actor_portrait_storage_v1','actor_preview_queue_v1')"
                ):
                    state = json.loads(raw)
                    if not isinstance(state, dict):
                        return True
                    if k == "actor_preview_queue_v1":
                        if _render_in_use(state, aid, receiving):
                            return True
                    elif k == "actor_live_portrait_rotation":
                        entry = state.get(str(aid), {})
                        if not isinstance(entry, dict) or entry.get("protected") or entry.get("choice"):
                            return True
                    elif not isinstance(state.get("entries", {}), dict) or str(aid) in state.get("entries", {}):
                        return True
            for table in ("actor_sns_links", "actor_source_ids"):
                if table in tables and u.execute(f"SELECT 1 FROM {table} WHERE actor_id=? LIMIT 1", (aid,)).fetchone():
                    return True
            if "actor_source_ids" in tables and u.execute(
                    f"SELECT 1 FROM actor_source_ids WHERE actor_key COLLATE NOCASE IN ({slots}) LIMIT 1", keys).fetchone():
                return True
            for table in ("radar_subscriptions", "radar_checks"):
                if table in tables and u.execute(
                        f"SELECT 1 FROM {table} WHERE kind='actor' AND target_value COLLATE NOCASE IN ({slots}) LIMIT 1",
                        keys).fetchone():
                    return True
            if "subscription_pool_items" in tables and u.execute(
                    "SELECT 1 FROM subscription_pool_items WHERE canonical_key IN (?,?) LIMIT 1",
                    (f"actor:{aid}", f"creator:{aid}")).fetchone():
                return True
            return _has_portrait(user_path.assets if live else user_path.parent.parent / "assets", aid)
    except (sqlite3.Error, OSError, ValueError, TypeError):
        # Old, busy or offline account store: no destructive reconciliation.
        return True


def _source_key(provider):
    key = provider.strip().casefold()
    if key == "theporndb":
        return "tpdb"
    return "wikidata" if key in {"wikidata_id", "wikidataid"} else key


def _comparison_id(source, raw):
    value = str(raw).strip()
    if source in {"tpdb", "stashdb", "fansdb"} and _identity_number(source, value):
        return value.lower()
    return value


def provider_owners(conn, provider, raw):
    """Keep disputed IDs visible even when one profile has conflicting metadata."""
    key = _source_key(provider)
    value = _comparison_id(key, raw)
    structured = key in {"stashdb", "fansdb", "tpdb"} and _identity_number(key, value)
    rows = conn.execute("SELECT * FROM actors WHERE external_ids_json != '{}' OR bio_json LIKE '%provider_ids%'")
    for row in rows:
        for field in ("external_ids_json", "bio_json"):
            try:
                ids = json.loads(row[field])
            except (ValueError, TypeError):
                continue
            if field == "bio_json":
                if not structured or not isinstance(ids, dict):
                    continue
                ids = ids.get("provider_ids")
            if not isinstance(ids, dict):
                continue
            if structured:
                match = any(_source_key(k) == key and _comparison_id(key, v) == value for k, v in ids.items())
            else:
                # Do not promote slugs or numeric IDs to case-insensitive identifiers.
                match = str(ids.get(provider) or "") == str(raw)
            if match:
                yield row
                break


def _facts(row):
    bio = json.loads(row["bio_json"])
    ids = json.loads(row["external_ids_json"])
    aliases = json.loads(row["aliases_json"])
    tags = json.loads(row["tags_json"])
    locks = json.loads(row["locked_fields_json"])
    if not isinstance(bio, dict) or not isinstance(ids, dict) or not isinstance(bio.get("provider_ids", {}), dict):
        raise ValueError
    _dump([bio, ids])
    images = bio.get("image_urls", [])
    if not isinstance(images, str) and (not isinstance(images, list) or not all(isinstance(s, str) for s in images)):
        raise ValueError
    if any(not isinstance(a, list) or not all(isinstance(t, str) for t in a) for a in (aliases, tags, locks)):
        raise ValueError
    providers = {}
    for source in (ids, bio.get("provider_ids", {})):
        for provider, raw in source.items():
            if raw is None or raw == "":
                continue
            if type(raw) not in (int, str):
                raise ValueError
            k = _source_key(provider)
            v = _comparison_id(k, raw)
            if not k or not v:
                raise ValueError
            if k in providers and providers[k] != v:
                raise ValueError
            providers[k] = v
    return bio, ids, aliases, tags, set(locks), providers


def profile_mismatch(row, birthday, gender, identifiers):
    """Screen incoming attributes before attaching works or enriching an existing profile."""
    try:
        *_, prior = _facts(row)
        for source, value in identifiers.items():
            key = _source_key(source)
            if value and key in prior and prior[key] != _comparison_id(key, value):
                return True
    except (ValueError, TypeError, AttributeError):
        return True
    return bool((birthday and row["birthday"] and row["birthday"] != birthday)
                or (gender not in ("", None, "unknown") and row["gender"] not in ("", "unknown", gender)))


def _identity_number(source, value):
    # Only structured performer IDs can override independent profile evidence.
    # Preserve opaque provider values as conflict evidence, including old slugs.
    if source == "wikidata":
        return re.fullmatch(r"Q[1-9][0-9]{0,13}", value.upper()) is not None
    if source in {"stashdb", "fansdb", "tpdb", "theporndb"}:
        return re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                            value, re.I) is not None
    return False


def same_provider_identity(left, right):
    """An old stage name can have no characters in common with today's credit."""
    try:
        a, b = _facts(left)[-1], _facts(right)[-1]
    except (ValueError, TypeError):
        return False
    shared = a.keys() & b.keys()
    if any(a[k] != b[k] for k in shared):
        return False
    return any(_identity_number(k, a[k]) for k in shared)


def conflict(keep, other, *, manual=False):
    """Negative evidence always outranks a compatible spelling."""
    if (keep["creator_kind"] != "jav_actor" or other["creator_kind"] != "jav_actor"
            or not keep["auto_match_enabled"] or not other["auto_match_enabled"]):
        return "type_or_disabled"
    try:
        kb, _, ka, _, kl, ki = _facts(keep)
        ob, _, oa, _, ol, oi = _facts(other)
    except (ValueError, TypeError):
        return "malformed_profile"
    if ol:
        return "locked"
    if (kl & {"aliases", "aliases_json"} and
            any(s not in ka for s in [other["canonical_name"], *oa] if s != keep["canonical_name"])):
        return "locked_aliases"
    for field in ("birthday", "gender", "social_handle", "platform"):
        a, b = keep[field], other[field]
        if a and b and "unknown" not in (a, b) and a.casefold() != b.casefold():
            return "different_" + field
    if any(ki[k] != oi[k] for k in ki.keys() & oi.keys()):
        return "different_source_id"
    same_id = same_provider_identity(keep, other)
    if not same_id and (oi or other["birthday"] or other["social_handle"] or ob or (oa and not manual)):
        return "independent_profile"
    if any(k not in {"image_urls", "provider_ids"} and kb[k] and ob[k] and kb[k] != ob[k]
           for k in kb.keys() & ob.keys()):
        return "different_bio"
    return ""


def _credits(c, aid):
    return [dict(r) for r in c.execute(
        "SELECT i.id,i.canonical_key,i.actors_json,i.locked_fields_json FROM item_actors x "
        "JOIN catalog_items i ON x.item_id=i.id WHERE x.actor_id=? ORDER BY i.id", (aid,))]


def _digest(c, aid):
    return hashlib.sha256(_dump([_profile(c, aid), _credits(c, aid)]).encode()).hexdigest()


def _write_credit(c, iid, source, target, raw):
    from server.domains.local_metadata import refresh_local_fts
    c.execute("UPDATE item_actors SET actor_id=? WHERE item_id=? AND actor_id=?", (target, iid, source))
    c.execute("UPDATE catalog_items SET actors_json=? WHERE id=?", (raw, iid))
    refresh_local_fts(c, iid)


def _guard(c, user_path, keep, source, links, *, reciprocal=False):
    aid, sid = keep["id"], source["id"]
    if c.execute("SELECT 1 FROM actor_identity_review WHERE reason='undone' AND "
                 "((actor_id=? AND candidate_id=?) OR (actor_id=? AND candidate_id=?))",
                 (aid, sid, sid, aid)).fetchone():
        return "undone"
    if c.execute("SELECT 1 FROM actor_identity_merges WHERE keep_id=?", (sid,)).fetchone():
        return "already_merged"
    reason = conflict(keep, source, manual=reciprocal)
    if reason:
        return reason
    if not names.valid_alias(source["canonical_name"]) or len(names.key(source["canonical_name"])) < 3:
        return "short_name"
    if names.key(source["canonical_name"]) not in {
            names.key(s) for s in [keep["canonical_name"], *names.words(keep["aliases_json"])]}:
        return "no_direct_link"
    if {r["id"] for r in names.candidates(c, source["canonical_name"])} != {aid, sid}:
        return "ambiguous"
    if any(r["id"] not in {aid, sid} for alias in names.words(source["aliases_json"])
           for r in names.candidates(c, alias)):
        return "shared_alias"
    if c.execute("SELECT 1 FROM item_actors a JOIN item_actors b ON a.item_id=b.item_id "
                 "WHERE a.actor_id=? AND b.actor_id=? LIMIT 1", (aid, sid)).fetchone():
        return "co_cast"
    for link in links:
        try:
            cast = json.loads(link["actors_json"])
            locks = json.loads(link["locked_fields_json"])
        except (ValueError, TypeError):
            return "invalid_credit"
        if (not isinstance(cast, list) or not isinstance(locks, list)
                or not all(isinstance(n, str) and n.strip() == n and n for n in cast + locks)):
            return "invalid_credit"
        if {"actors", "actors_json"} & set(locks):
            return "locked_credit"
        credits = names.words(link["actors_json"])
        if credits.count(source["canonical_name"]) != 1 or keep["canonical_name"] in credits:
            return "conflicting_cast"
        if any(names.key(n) in {names.key(s) for s in (keep["canonical_name"], *names.words(keep["aliases_json"]))}
               for n in credits if n != source["canonical_name"]):
            return "possible_co_cast"
    if _owned(user_path, source, receiving=aid):
        return "personal_links"
    return ""


def _combine(keep, source):
    bio, ids, aliases, tags, locks, _ = _facts(keep)
    extra, alt_ids, alt_names, alt_tags, _, _ = _facts(source)
    merged = keep.copy()
    all_names = dict.fromkeys([*aliases, source["canonical_name"], *alt_names])
    merged["aliases_json"] = _dump([s for s in all_names if s != keep["canonical_name"]])
    merged["tags_json"] = _dump(list(dict.fromkeys([*tags, *alt_tags])))
    merged["external_ids_json"] = _dump({**alt_ids, **ids})
    for field in ("birthday", "social_handle", "platform", "avatar_path", "gender"):
        if merged[field] in ("", "unknown") and field not in locks and source[field]:
            merged[field] = source[field]
    images = []
    for record in (bio, extra):
        urls = record.get("image_urls", [])
        images.extend([urls] if isinstance(urls, str) else urls if isinstance(urls, list) else [])
    if source["avatar_path"] and source["avatar_path"] != merged["avatar_path"]:
        images.append(source["avatar_path"])
    combined = {**extra, **bio}
    if "provider_ids" in bio or "provider_ids" in extra:
        combined["provider_ids"] = {**extra.get("provider_ids", {}), **bio.get("provider_ids", {})}
    if images:
        combined["image_urls"] = list(dict.fromkeys(i for i in images if isinstance(i, str) and i))
    merged["bio_json"] = _dump(combined)
    merged["updated_at"] = utc_now_iso()
    for col in ("aliases_json", "tags_json", "bio_json", "external_ids_json"):
        if json.loads(merged[col]) == json.loads(keep[col]):
            merged[col] = keep[col]
        elif col in locks or col.removesuffix("_json") in locks:
            return None
    return merged


_PROFILE_FIELDS = ("aliases_json", "birthday", "social_handle", "platform", "avatar_path", "gender",
                   "bio_json", "tags_json", "external_ids_json", "updated_at")


def _write_profile(c, row):
    c.execute("UPDATE actors SET " + ",".join(k+"=?" for k in _PROFILE_FIELDS) + " WHERE id=?",
              (*[row[k] for k in _PROFILE_FIELDS], row["id"]))


def merge(c, user_path, aid, sid, reason="added_alias"):
    """Require the caller's write transaction and re-read both profiles under the lock."""
    if not c.in_transaction or aid == sid:
        raise ValueError("需要同一次事务内的两份不同资料。")
    keep, source = _profile(c, aid), _profile(c, sid)
    if not keep or not source:
        return "changed"
    links = _credits(c, sid)
    reciprocal = (reason == "confirmed_pair" and
                  source["canonical_name"] in names.words(keep["aliases_json"]) and
                  keep["canonical_name"] in names.words(source["aliases_json"]))
    blocked = _guard(c, user_path, keep, source, links, reciprocal=reciprocal)
    merged = None if blocked else _combine(keep, source)
    if merged is None:
        blocked = blocked or "locked"
        c.execute("INSERT INTO actor_identity_review VALUES(?,?,?) ON CONFLICT(actor_id,candidate_id) "
                  "DO UPDATE SET reason=excluded.reason WHERE reason!='undone'", (aid, sid, blocked))
        return blocked
    for link in links:
        cast = [keep["canonical_name"] if n == source["canonical_name"] else n
                for n in names.words(link["actors_json"])]
        _write_credit(c, link["id"], sid, aid, _dump(list(dict.fromkeys(cast))))
    _write_profile(c, merged)
    c.execute("DELETE FROM actors WHERE id=?", (sid,))
    c.execute("INSERT INTO actor_identity_merges VALUES(?,?,?,?,?,?,?,?)",
              (sid, aid, reason, _dump(source), _dump(keep), _dump(links), _digest(c, aid), utc_now_iso()))
    return ""


def reconcile(c, user_path):
    if not names.available(c):
        return
    names.refresh(c)
    changed = c.execute(
        "SELECT d.actor_id,d.old_aliases,a.aliases_json FROM actor_name_changes d "
        "JOIN actors a ON a.id=d.actor_id WHERE d.check_added=1 ORDER BY d.actor_id"
    ).fetchall()
    if not changed:
        return
    c.execute("DELETE FROM actor_name_changes WHERE check_added=1")
    for aid, prior, current in changed:
        c.execute("DELETE FROM actor_identity_review WHERE actor_id=? AND reason!='undone'", (aid,))
        original = {names.spelling(s) for s in names.words(prior)}
        added = {names.key(s) for s in names.words(current)
                 if names.spelling(s) not in original and names.valid_alias(s)}
        for k in sorted(added):
            for row in names.candidates(c, k):
                if row["id"] != aid and names.key(row["canonical_name"]) == k:
                    merge(c, user_path, aid, row["id"])
    # Folding a profile can add its own spellings. Index them, but never chain
    # A -> B -> C in the absence of an independent new observation.
    names.refresh(c)
    c.execute("DELETE FROM actor_name_changes")


def sweep(c, user_path, *, replay=False):
    """Use the same write path on existing spellings. The caller owns commit or rollback."""
    from collections import Counter
    from server.scraper.actor_aliases import replay_saved

    if not c.in_transaction or not names.available(c):
        raise ValueError("请在升级后的片库事务中核对。")
    names.refresh(c)
    counts = Counter()
    counts["examined"] = c.execute("SELECT COUNT(*) FROM actors WHERE creator_kind='jav_actor'").fetchone()[0]
    if replay:
        counts["learned"] = replay_saved(c)
        names.refresh(c)
    pairs = c.execute(
        "SELECT DISTINCT n.actor_id,m.actor_id FROM actor_name_keys n JOIN actor_name_keys m "
        "ON m.name_key=n.name_key AND n.actor_id<m.actor_id ORDER BY 1,2"
    ).fetchall()
    for x, y in pairs:
        a, b = _profile(c, x), _profile(c, y)
        if not a or not b:
            continue
        def supports(left, right):
            return names.key(right["canonical_name"]) in {names.key(s) for s in names.words(left["aliases_json"])}

        def identified(row):
            return bool(row["birthday"] or row["external_ids_json"] != "{}" or row["bio_json"] != "{}"
                        or names.words(row["aliases_json"]))

        ab, ba = supports(a, b), supports(b, a)
        if ab != ba:
            keep, other = (a, b) if ab else (b, a)
            reason = "recorded_alias"
        elif names.key(a["canonical_name"]) == names.key(b["canonical_name"]) and identified(a) != identified(b):
            keep, other = (a, b) if identified(a) else (b, a)
            reason = "alternate_script"
        else:
            counts["unresolved"] += 1
            continue
        result = merge(c, user_path, keep["id"], other["id"], reason)
        counts[result or "merged"] += 1
        if not result:
            names.refresh(c)
    # Sweeping has already considered the new names. A second pass must
    # neither chase a transitive chain nor reinterpret an old veto.
    names.refresh(c)
    c.execute("DELETE FROM actor_name_changes")
    counts["remaining"] = c.execute("SELECT COUNT(*) FROM actors WHERE creator_kind='jav_actor'").fetchone()[0]
    return dict(counts)


def undo(c, old_id):
    """Undo only an unchanged merge. Never restore a database over newer user edits."""
    if not c.in_transaction:
        raise ValueError("请先锁定本次核对范围。")
    entry = c.execute("SELECT * FROM actor_identity_merges WHERE old_id=?", (old_id,)).fetchone()
    if not entry:
        raise ValueError("没有可撤销的合并记录。")
    aid = entry["keep_id"]
    old = json.loads(entry["old_profile"])
    if (_digest(c, aid) != entry["after_digest"] or c.execute(
            "SELECT 1 FROM actors WHERE id=? OR canonical_name=?", (old_id, old["canonical_name"])).fetchone()):
        raise ValueError("合并后资料或关联作品有变化，已保留现状，请先核对。")
    columns = [r[1] for r in c.execute("PRAGMA table_info(actors)") if r[1] in old]
    c.execute("INSERT INTO actors("+",".join(columns)+") VALUES("+",".join("?" for _ in columns)+")",
              tuple(old[k] for k in columns))
    _write_profile(c, json.loads(entry["prior_profile"]))
    for link in json.loads(entry["credits"]):
        _write_credit(c, link["id"], aid, old_id, link["actors_json"])
    c.execute("DELETE FROM actor_identity_merges WHERE old_id=?", (old_id,))
    c.execute("INSERT INTO actor_identity_review VALUES(?,?,'undone')", (aid, old_id))
    names.refresh(c)
    c.execute("DELETE FROM actor_name_changes WHERE actor_id IN (?,?)", (aid, old_id))
