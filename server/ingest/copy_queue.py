"""Admin-only preview and explicit multi-edition saves. Browsing never opens the source."""
from __future__ import annotations

import json
import uuid
from collections import defaultdict

from server.domains.source_parts import part_fields
from server.downloads.queue import safe_text
from server.ingest import copy_files as files
from server.ingest.copy_files import CopyIssue
from server.ingest.local_copies import MAX_PLANNED, ISSUES, _display, _target_stamp, valid_choice
from server.providers.base import MARK_ORDER, source_edition_marks, source_filename


def _rows(service, *, q="", actor_id=0, requested=None):
    """One read snapshot for every version of the selected works."""
    args = []
    if requested:
        where = "i.id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(sorted(requested)))
    elif actor_id:
        where = "i.id IN (SELECT item_id FROM item_actors WHERE actor_id=?)"
        args.append(actor_id)
    else:
        where = "(instr(lower(i.number),?) OR instr(lower(i.title),?))"
        args.extend((q.lower(), q.lower()))
    by_item = defaultdict(list)
    with service.db.catalog_db() as db:
        for r in db.execute(
            "SELECT s.*, i.title,i.number,i.canonical_key,l.name AS library_name,p.origin_source_id "
            "FROM catalog_items i JOIN catalog_sources s ON s.item_id=i.id "
            "LEFT JOIN libraries l ON l.library_key=s.library_key "
            "LEFT JOIN local_copy_proofs p ON p.local_source_id=s.id WHERE " + where +
            " ORDER BY i.id DESC,s.id", args,
        ):
            by_item[r["item_id"]].append(dict(r))
    return by_item


def _proposed(service, rows, libraries, targets, target_key, owner):
    preferred = targets.get(target_key) if target_key else None
    if target_key and not preferred:
        raise CopyIssue("target")
    for iid, sources in rows.items():
        parts = part_fields(sources)
        saved = {(s["origin_source_id"], s["library_key"]) for s in sources if s["origin_source_id"]}
        entries = []
        has_local = False
        has_target_local = False
        target_set = {target_key} if target_key else set(targets)
        for src in sources:
            entry = service._entry(src, libraries, targets, True, owner)[0]
            if entry["kind"] == "local" and entry["available"]:
                has_local = True
                if src["library_key"] in target_set:
                    has_target_local = True
            allowed = [k for k in entry["target_keys"] if (not target_key or target_key == k)
                       and (src["id"], k) not in saved]
            if allowed:
                try:
                    raw_marks = source_edition_marks(src)
                    src_marks = [m for m in MARK_ORDER if m in raw_marks]
                except (ValueError, TypeError, KeyError):
                    src_marks = []
                # A segment title, the actual filename and the original edition
                # label are all useful when the same work has different cuts.
                entries.append(dict(entry, target_keys=allowed,
                                    library_key=src["library_key"],
                                    marks=src_marks,
                                    filename=source_filename(src["file_path"])[:240],
                                    **parts.get(src["id"], {})))
        if entries:
            yield {"item_id": iid, "number": _display(sources[0]["number"]), "title": _display(sources[0]["title"]),
                   "has_local": has_local, "has_target_local": has_target_local, "sources": entries}


def preview(service, owner, *, q="", actor_id=0, target_key="", offset=0):
    service._authorise(owner)
    q = q.strip()
    actors = []
    actor = None
    with service.db.catalog_db() as db:
        if actor_id:
            actor = db.execute("SELECT id,canonical_name AS name FROM actors WHERE id=?", (actor_id,)).fetchone()
            if not actor:
                raise CopyIssue("changed")
        elif q:
            actors = [dict(r) for r in db.execute(
                "SELECT a.id,a.canonical_name AS name, count(ia.item_id) AS works FROM actors a "
                "JOIN item_actors ia ON ia.actor_id=a.id "
                "WHERE instr(lower(a.canonical_name),?) OR instr(lower(a.aliases_json),?) "
                "GROUP BY a.id ORDER BY lower(a.canonical_name)=? DESC,works DESC,a.id LIMIT 30",
                (q.lower(), q.lower(), q.lower()),
            )]
    libraries = service._libraries()
    targets = service._targets(libraries)
    dests = [{"library_key": k, "name": _display(v["name"])} for k, v in targets.items()]
    rows = _rows(service, actor_id=actor_id, q=q) if targets and (actor or q) else {}
    works = list(_proposed(service, rows, libraries, targets, target_key, owner))
    selected = works[offset:offset+MAX_PLANNED]
    return {"can_manage": True, "actor": dict(actor) if actor else None, "actors": actors, "targets": dests, "items": selected,
            "total": len(works), "matched": len(rows), "has_more": offset+len(selected) < len(works),
            "max_choices": MAX_PLANNED}


def submit_batch(service, owner, selections):
    service._authorise(owner)
    if not 1 <= len(selections) <= MAX_PLANNED:
        raise CopyIssue("busy")
    if len({s.source_id for s in selections}) != len(selections):
        raise CopyIssue("changed")
    targets_requested = {s.target_library_key for s in selections}
    if len(targets_requested) != 1:
        raise CopyIssue("target")
    key, = targets_requested
    libraries = service._libraries()
    targets = service._targets(libraries)
    target = targets.get(key)
    if not target:
        raise CopyIssue("target")
    rows = _rows(service, requested={s.item_id for s in selections})
    sources = {s["id"]: s for items in rows.values() for s in items}
    choices = {s["source_id"]: s for item in _proposed(service, rows, libraries, targets, key, owner)
               for s in item["sources"]}
    size = 0
    skipped, invalid, jobs = 0, [], []
    selections_log = []
    dest = service._root(target)
    with service.db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        held = service._held_sources(conn, (s.source_id for s in selections))
        for item in selections:
            entry = choices.get(item.source_id)
            src = sources.get(item.source_id)
            if not entry or not src or src["item_id"] != item.item_id or not valid_choice(entry, item.choice):
                invalid.append({"source_id": item.source_id, "message": ISSUES["changed"]})
                selections_log.append(["rejected", "", item.source_id])
                continue
            identity = files.stamp(item.item_id, item.source_id, _target_stamp(target))
            job = dict(job_id=uuid.uuid4().hex, user_id=owner, item_id=item.item_id,
                       source_id=item.source_id, target_key=key, choice=item.choice)
            result = service._enqueue(conn, job, src, target, identity, batch=True, held=held)
            selections_log.append(["existing" if result["job_id"] != job["job_id"] else "submitted",
                                   result["job_id"], item.source_id])
            if result["job_id"] != job["job_id"]:
                skipped += 1
                continue
            size += entry["size_bytes"]
            jobs.append(result)
        # Reserve headroom for already scheduled work on this same target.
        if jobs:
            reserved = service.reserved_bytes(conn, key)
            files.verify_space(dest, max(size, reserved))
        from server.db.connection import utc_now_iso
        batch_id = conn.execute(
            "INSERT INTO local_copy_batches(user_id,created_at,target_name,selection_json) VALUES(?,?,?,?)",
            (owner, utc_now_iso(), safe_text(target["name"], 120), json.dumps(selections_log)),
        ).lastrowid
    if jobs:
        service._wake()
    return {"batch_id": batch_id, "submitted": len(jobs), "existing": skipped, "rejected": invalid, "jobs": jobs}


def actor_handoff(service, owner, *, batch_id=None, actor_id=0, source_ids=(), target="", reserve=0):
    """Compatibility for explicit legacy selections. Never reopen the old mounted source."""
    from types import SimpleNamespace
    from server.ingest.copy_history import history
    from server.ingest.mounted_exports import CHOICE_PREFIX
    from pathlib import Path
    import shutil
    service._authorise(owner)
    if batch_id is not None:
        if type(batch_id) is not int or batch_id < 1:
            raise CopyIssue("changed")
        b = history(service, owner, batch_id, 0, None)["batch"]
        return {k: b[k] for k in ("id", "total", "outcomes")} if b else {}
    if (type(actor_id) is not int or actor_id <= 0 or not 1 <= len(source_ids) <= MAX_PLANNED
            or len(set(source_ids)) != len(source_ids) or type(reserve) is not int or reserve < 0):
        raise CopyIssue("changed")
    libs = service._libraries()
    targets = service._targets(libs)
    matches = [k for k, v in targets.items() if Path(v["root_path"]) == Path(target)]
    if len(matches) != 1:
        raise CopyIssue("target")
    key, = matches
    rows = _rows(service, actor_id=actor_id)
    picks = []
    size = 0
    for item in _proposed(service, rows, libs, targets, key, owner):
        if item["has_local"]:
            continue
        for src in item["sources"]:
            if src["source_id"] not in source_ids:
                continue
            if not src["choice"].startswith(CHOICE_PREFIX):
                raise CopyIssue("export_unavailable")
            picks.append(SimpleNamespace(item_id=item["item_id"], source_id=src["source_id"],
                                         target_library_key=key, choice=src["choice"]))
            size += src["size_bytes"]
    if len(picks) != len(source_ids):
        raise CopyIssue("changed")
    if shutil.disk_usage(service._root(targets[key])).free < reserve + size:
        raise CopyIssue("space")
    order = {sid: i for i, sid in enumerate(source_ids)}
    try:
        result = submit_batch(service, owner, sorted(picks, key=lambda p: order[p.source_id]))
    except CopyIssue as exc:
        raise ValueError("请核对本地保存任务与目标目录。") from exc
    return {k: result[k] for k in ("batch_id", "submitted", "existing", "rejected")}
