"""Commitments for the resumable work held in both databases.

Read the original and the blocked candidate through the same projection. New
columns may be added by the candidate. Never accept a missing journal as an
empty one after the database has recorded its creation. SQL names below are
installer constants, not input from the release, a plugin or a database.
"""
from __future__ import annotations

import hashlib
import json
import re
import zlib


# First data version, unique ordering key, stable fields beyond that key.
_CATALOG = {
    "local_copy_proofs": (6, "local_source_id", "origin_source_id origin_revision same_cut bytes mtime_ns sha256"),
    "inventory_changes": (12, "seq", "item_id"),
}
_PERSONAL = {
    # Partial exports predate the complete user schema. Compare available
    # rows there too, and require these journals in a full installation.
    "watch_later": (23, "user_id canonical_key", "created_at"),
    "collections": (23, "id", "user_id name kind rule_json created_at"),
    "collection_items": (23, "collection_id canonical_key start_ms end_ms", "user_id note created_at"),
    "facet_hidden": (23, "user_id kind facet_key", "created_at"),
    "user_preferences": (3, "user_id", "prefs_json"),
    "personal_tags": (17, "user_id canonical_key name", "origin removed updated_at"),
    "user_comments": (23, "id", "user_id canonical_key body created_at updated_at"),
    "history_versions": (12, "user_id canonical_key file_key",
                         "source_stamp position duration played_at client_ts finished"),
    "story_scripts": (23, "canonical_key style", "pages_json updated_at"),
    "subtitle_choice": (23, "user_id canonical_key", "subtitle_id updated_at"),
    "subtitle_item": (23, "subtitle_id canonical_key", "created_at"),
    "subtitle_owned": (23, "canonical_key filename", "source provider analysis_only created_at"),
    "subtitle_version": (23, "id", "canonical_key filename source provider sid action created_at"),
    "organize_ledger": (23, "id", "batch_id library_key canonical_key source_id src_path dst_path "
                         "sidecars_json created_files_json mode status error executed_at rolled_back_at"),
    "download_receipts": (23, "user_id task_id revision", "state event occurred_at"),
    "download_accounts": (23, "user_id provider", "account_ref plugin_id state"),
    "download_destinations": (23, "user_id provider account_ref destination_key", "folder_id"),
    "download_upgrade_permissions": (25, "user_id plugin_id target_mark", "revision grant_id routes_json"),
    "download_selection_permissions": (27, "user_id", "grant_id routes_json"),
    "download_confirmations": (27, "task_id", "user_id grant_id pool_item_id canonical_key link_digest "
                                              "provider destination_key confirmed_at"),
    "download_saved_links": (28, "id", "user_id resource_id uri protocol canonical_key title source "
                                       "pool_item_id catalog_id marks_json created_at"),
    "download_places": (28, "user_id provider account_ref destination_key", "label"),
    "download_folder_rules": (28, "user_id provider account_ref", "plugin_id revision rules_json"),
    "download_intents": (28, "task_id", "user_id source decision purpose marks_json library original_id "
                                        "folder_key folder_name label rule service created_at"),
    "download_receiver_pins": (28, "task_id", "provider revision"),
    "download_inboxes": (28, "user_id provider account_ref folder_id", "library_id root_digest"),
    "download_matches": (28, "task_id", "user_id library_id root_digest source_id confirmed_at"),
    "download_order_routes": (32, "task_id", "user_id grant_id signature primary_json backup_json "
                                             "rejected_digest changed_at"),
    "download_batch_choices": (32, "grant_id", "user_id allowed_json provider duration binding nonce "
                                               "last_run last_name last_count"),
    "download_target_changes": (33, "user_id task_id revision", "old_provider old_folder old_binding "
                                                               "new_provider new_folder new_binding authority changed_at"),
    "personal_works": (34, "id", "user_id canonical_key fields_json credits_json first_origin "
                                 "historical reused created_at updated_at"),
    "personal_cast": (34, "id", "user_id name"),
    "work_origins": (34, "user_id canonical_key channel origin",
                     "description notes_json resources_json first_seen last_seen"),
    "work_decisions": (34, "user_id canonical_key", "item_id decision version previous_json updated_at"),
    "work_prior_choices": (34, "user_id canonical_key reference", "stage observed_at"),
    "work_review_options": (34, "user_id", "enabled source_revision"),
    "work_unresolved": (34, "user_id reference", "channel reason title seen_at"),
    "work_issue_details": (35, "user_id reference", "origin suggested resolved_key resolved_at"),
    "download_recoveries": (36, "user_id task_id revision", "provider request_id remote_id binding "
                            "resource_id prior_progress prior_library_id prior_root_digest confirmed_at"),
    "download_observations": (37, "task_id", "binding phase status checked sampled advanced baseline "
                                              "percent received misses retry_after lease lease_until"),
    "download_queue_evidence": (37, "user_id provider", "scope sampled since flow capacity occupied members"),
    "download_cancel_requests": (37, "task_id", "binding scope status requested"),
    "download_inventory_reviews": (38, "task_id", "user_id rule revision status reason checked failures due "
                                 "source_id item_id evidence outcome outcome_at"),
    "download_inventory_cursor": (38, "rule", "catalog_seq history_id history_through history_done"),
    "work_sync_sources": (39, "scope", "user_id plugin_id job_id origin health observed upstream returned "
                          "complete imported retry_at expires refresh_after total snapshot receipt generation "
                          "progress last_job"),
    "work_sync_entries": (39, "scope canonical_key", "fingerprint outcome historical changed missing_since "
                          "link_count held losses"),
    "work_sync_pending": (39, "scope ordinal", "payload"),
    "work_sync_undo": (39, "scope canonical_key", "before_image after_hash"),
    "download_rotation_rules": (40, "user_id provider", "pin after_id backup enabled next_check strikes "
                                   "last_flow last_task successors token"),
    "download_lane_samples": (40, "user_id provider", "pin sampled since flow busy waiting members"),
    "download_rotations": (40, "task_id", "user_id provider binding pin requested outcome backup "
                              "previous_attempt remote_digest original_id original_request original_folder checked"),
    "download_stop_evidence": (40, "task_id", "cloud_digest observed receipt_digest"),
    "local_copy_batches": (41, "id", "user_id created_at target_name selection_json"),
    "local_copy_interruptions": (41, "user_id job_id generation", "failure happened_at"),
    "subtitle_sidecars": (42, "subtitle_id canonical_key source_id filename", "library_key path_tag"),
    "gallery_runs": (43, "owner", "mode allow_new generation reason due stats epoch spent work_seconds analyzed"),
    "gallery_links": (43, "owner item work ref", "stamp source model digest data evidence checked"),
    "user_satisfactions": (46, "id", "user_id canonical_key marked_date local_hour position_sec "
                                    "duration_sec source_id note created_at"),
}


def _digest(rows):
    # Stream in key order. Neither compressed pages nor raw resource links
    # belong in the result. An internal byte marker is distinct from SQL TEXT.
    h = hashlib.sha256()
    count = 0
    for row in rows:
        data = [["bytes", hashlib.sha256(v).hexdigest()] if isinstance(v, bytes) else v for v in row]
        h.update(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
        h.update(b"\n")
        count += 1
    return {"count": count, "digest": h.hexdigest()}


def _journal(db, version, rules):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    for name, (since, key, fields) in rules.items():
        if name not in tables:
            if version >= since:
                raise ValueError("missing handoff journal")
            yield name, _digest(())
            continue
        selected = ",".join((key + " " + fields).split())
        order = ",".join(key.split())
        yield name, _digest(db.execute(f"SELECT {selected} FROM {name} ORDER BY {order}"))


def catalog_journal(c, version):
    result = dict(_journal(c, version, _CATALOG))
    # An unchanged association id alone cannot attest which version of which
    # file it refers to. Minimal early exports can lack the version fields.
    columns = {r[1] for r in c.execute("PRAGMA table_info(catalog_sources)")}
    fields = "id item_id library_key provider file_path stream_ref external_id file_size " \
             "is_online is_strm disc_part version_tags_json has_external_sub created_at"
    result["source_revisions"] = _digest(c.execute(
        "SELECT " + ",".join(fields.split()) + " FROM catalog_sources ORDER BY id")
        if version >= 11 or set(fields.split()) <= columns else ())
    # An empty feed can still have a high-water mark after removal of a file.
    # Resetting it would make the next insert invisible to an existing cursor.
    if version >= 12:
        _require_triggers(c, {"inventory_source_new": "catalog_sources",
                              "inventory_source_changed": "catalog_sources",
                              "inventory_source_removed": "catalog_sources",
                              "inventory_work_changed": "catalog_items"})
        seq = c.execute("SELECT seq FROM sqlite_sequence WHERE name='inventory_changes'").fetchone()
        result["inventory_changes"]["latest"] = seq[0] if seq else 0
    else:
        result["inventory_changes"]["latest"] = 0
    return result


def _require_triggers(c, required):
    hooks = dict(c.execute("SELECT name,tbl_name FROM sqlite_schema WHERE type='trigger'"))
    if not required.items() <= hooks.items():
        raise ValueError("missing change notification")


def _staged_batches(c):
    """A released source can resume only from its complete committed suffix."""
    if c.execute("SELECT 1 FROM work_sync_pending p LEFT JOIN work_sync_sources s USING(scope) "
                 "WHERE s.scope IS NULL OR s.progress='{}' LIMIT 1").fetchone():
        raise ValueError("orphaned page")
    for scope, progress in c.execute("SELECT scope,progress FROM work_sync_sources WHERE progress<>'{}'"):
        stage = json.loads(progress)
        pages, total, done = stage["pages"], stage["changes"], stage["processed"]
        if (not all(type(n) is int and n >= 0 for n in (pages, total, done))
                or done > total or pages > total - done
                or not re.fullmatch("[0-9a-f]{64}", stage["revision"])):
            raise ValueError("bad restore point")
        last = None
        for ordinal, blob in c.execute("SELECT ordinal,payload FROM work_sync_pending "
                                       "WHERE scope=? ORDER BY ordinal", (scope,)):
            if (not pages or type(ordinal) is not int or ordinal < 0 or
                    (last is not None and ordinal != last + 1) or ordinal > done):
                raise ValueError("out of sequence")
            reader = zlib.decompressobj()
            data = reader.decompress(blob, 2 * 1024 * 1024)
            if not reader.eof or reader.unused_data:
                raise ValueError("invalid page")
            rows = json.loads(data)
            if not isinstance(rows, list) or not 1 <= len(rows) <= 48:
                raise ValueError("invalid records")
            last, pages, done = ordinal, pages - 1, done + len(rows)
        if pages or done != total:
            raise ValueError("incomplete source")


def personal_journal(c, version):
    result = dict(_journal(c, version, _PERSONAL))
    # Earlier partial exports contain just the original four-column receipt.
    # Its compact summary is still retained separately by reconcile.
    result["reading_progress"] = _digest(c.execute(
        "SELECT ticket,user_id,canonical_key,style,chapter,revision,state,written,total,started_at,"
        "updated_at,seen FROM reading_jobs ORDER BY ticket") if version >= 29 else ())
    if version >= 38:
        _require_triggers(c, dict.fromkeys(
            ("inventory_task_new", "inventory_task_changed", "inventory_task_closed"), "download_tasks"))
    if version >= 39:
        _staged_batches(c)
    if version >= 41:
        _require_triggers(c, dict.fromkeys(
            ("local_copy_interruption", "local_copy_forget_interruptions"), "local_copy_jobs"))
    # Losing the high-water mark can recycle a batch id after a user cleared
    # their completed batches. A newly created empty table has no sequence.
    batch_seq = c.execute("SELECT seq FROM sqlite_sequence WHERE name='local_copy_batches'").fetchone() \
        if version >= 41 else None
    result["local_copy_batches"]["latest"] = batch_seq[0] if batch_seq else 0
    result["account_grants"] = _digest(c.execute(
        "SELECT id,role,is_disabled,hidden_on_login,allowed_library_ids_json,can_download,can_use_ai,"
        "ai_daily_budget_usd,can_cast,can_edit_meta,max_concurrent_sessions FROM users ORDER BY id")
        if version >= 6 else ())
    result["playback_sources"] = _digest(c.execute(
        "SELECT user_id,canonical_key,position,duration,played_at,client_ts,finished,plays,file_key,"
        "source_stamp FROM history ORDER BY user_id,canonical_key") if version >= 12 else ())
    # A cleared history may have no rows left. Keep its cutoff and fast-clock
    # receipts, without making unrelated application preferences immutable.
    result["playback_receipts"] = _digest(c.execute(
        "SELECT key,value_json,is_secret FROM app_settings WHERE key GLOB 'history_clear:*' "
        "OR key GLOB 'history_fast:*' ORDER BY key") if version >= 12 else ())
    # Before v28 a local save had no method column. Its migration default is
    # the empty string, including for existing paused jobs.
    method = "method" if version >= 28 else "''"
    result["local_copy_progress"] = _digest(c.execute(
        "SELECT job_id,identity,user_id,item_id,source_id,target_key,choice,label,title,target_name,state,"
        "failure,bytes_done,bytes_total,local_source_id,generation,manifest_json,created_at,updated_at,"
        + method + " FROM local_copy_jobs ORDER BY job_id") if version >= 13 else ())
    # Compare saved notes and clips against the defaults actually added by
    # v10/v12/v16/v22, including a pre-existing playlist that gains a role.
    provenance = "needs_version_match source_uid legacy_file_key" if version >= 10 else "0 '' ''"
    stamp = "source_stamp" if version >= 16 else "''"
    edition = "file_key source_stamp" if version >= 12 else "'' ''"
    role = "quick_save" if version >= 22 else "0"
    clip = "moment_kind file_revision" if version >= 22 else "'segment' ''"
    result.update(_journal(c, version, {
        "annotations": (23, "id", f"user_id canonical_key file_key t_ms body created_at {provenance} {stamp}"),
        "moment_playlists": (23, "id", f"user_id name description created_at updated_at {role}"),
        "moment_playlist_items": (23, "id", "playlist_id canonical_key label start_ms end_ms quote_text "
                                            f"sort_order created_at {edition} {clip}"),
        "subscription_pool_items": (23, "id", "user_id canonical_key channel decision ingest_note "
                                             "meta_json created_at updated_at"),
        "tombstone_ledger": (23, "user_id canonical_key", "reason source created_at"),
    }))
    # V25 introduced optional version targets. Compare the old default values
    # explicitly, including when an older installation already has orders.
    targets = "target_mark,upgrade_grant,original_item_id" if version >= 25 else "'','',NULL"
    result["order_bindings"] = _digest(c.execute(
        "SELECT id,user_id,task_id,work_key,canonical_key,resource_id,uri,provider,provider_plugin,"
        "destination_key,origin,source_ref,sources_json,priority,paused,migration_hold,legacy_order,"
        "progress,not_before,account_ref,folder_id,checked_at,issue,item_id," + targets +
        " FROM download_tasks ORDER BY id") if version >= 23 else ())
    result["destination_labels"] = _digest(c.execute(
        "SELECT user_id,provider,account_ref,destination_key,name FROM download_destinations "
        "ORDER BY user_id,provider,account_ref,destination_key") if version >= 23 else ())
    return result
