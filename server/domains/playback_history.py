"""Keep the most recent work and each actual edit separate, even on late delivery."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any

from server.db.connection import utc_now_iso
from server.domains.source_parts import part_fields


def sources_for(db, keys, allowed: set[str] | None) -> dict[str, dict]:
    """Use source IDs locally. Never use display order, title or matching runtime."""
    result = {key: {} for key in keys}
    if not result:
        return result
    visible = {key: [] for key in result}
    with db.catalog_db() as conn:
        for row in conn.execute(
            "SELECT ci.canonical_key,cs.id,cs.library_key,cs.file_path,cs.version_tags_json,cs.oshash,cs.file_size,cs.is_online "
            "FROM catalog_sources cs JOIN catalog_items ci ON ci.id=cs.item_id "
            "WHERE ci.canonical_key IN (SELECT value FROM json_each(?)) ORDER BY cs.id",
            (json.dumps(list(result)),),
        ):
            if allowed is not None and row["library_key"] not in allowed:
                continue
            visible[row["canonical_key"]].append(row)
    for ck, rows in visible.items():
        versions = result[ck]
        parts = part_fields(rows)
        for row in rows:
            try:
                tags = json.loads(row["version_tags_json"] or "[]")
            except ValueError:
                tags = []
            label = parts.get(row["id"], {}).get("source_title", f"版本 {len(versions) + 1}")
            if isinstance(tags, list) and tags:
                label += " · " + "/".join(str(tag) for tag in tags[:2])
            oshash = str(row["oshash"] or "").lower()
            size = int(row["file_size"] or 0)
            versions[f'f{row["id"]}'] = {
                "label": label, "online": bool(row["is_online"]),
                "stamp": f"{oshash}:{size}" if size and re.fullmatch("[a-f0-9]{16}", oshash) else "",
            }
    return result


def match_source(key: str, stamp: str, versions: dict) -> tuple[str, str, str]:
    """Only match a moved file with a unique hash+size, never a reassigned ordinal."""
    if not key and not stamp:
        return "", "unassigned", "历史记录未区分版本"
    source = versions.get(key)
    if stamp and (not source or source["stamp"] != stamp):
        matches = [fk for fk, item in versions.items() if item["stamp"] == stamp]
        key = matches[0] if len(matches) == 1 else ""
        source = versions.get(key)
    if not source:
        return "", "unmatched", "原版本未能匹配，进度已保留"
    if not source["online"]:
        return "", "unmatched", "原版本暂时离线，进度已保留"
    return key, "matched", source["label"]


def check_source(db, canonical_key: str, raw: str, allowed: set[str] | None) -> tuple[str, str]:
    key = str(raw or "").strip()
    if not key:
        return "", ""
    if key.isdecimal():
        key = f"f{key}"
    versions = sources_for(db, [canonical_key], allowed)[canonical_key]
    if key not in versions:
        raise ValueError("这个版本已不可用，请重新打开影片选择片源。")
    # Going offline while watching must not discard progress.
    return key, versions[key]["stamp"]


def resume_fields(history, versions) -> dict:
    if history is None:
        return {}
    key, status, label = match_source(history["file_key"], history["source_stamp"], versions)
    return {"resume_file_key": key, "resume_status": status, "resume_label": label}


def detail_fields(db, uid, ck, history, allowed) -> dict[str, Any]:
    if not history:
        return {}
    versions = sources_for(db, [ck], allowed)[ck]
    result = resume_fields(history, versions)
    available = {}
    with db.user_db() as conn:
        for row in conn.execute(
            "SELECT file_key,source_stamp,position,duration,finished FROM history_versions "
            "WHERE user_id=? AND canonical_key=? ORDER BY client_ts DESC,played_at DESC", (uid, ck),
        ):
            key, status, label = match_source(row["file_key"], row["source_stamp"], versions)
            if status == "matched":
                available.setdefault(key, {
                    "file_key": key, "label": label, "position": row["position"],
                    "duration": row["duration"], "finished": bool(row["finished"]),
                })
    result["resume_versions"] = list(available.values())
    return result


def _clear_key(uid, ck=""):
    suffix = hashlib.sha256(ck.encode()).hexdigest() if ck else ""
    return f"history_clear:{uid}:{suffix}"


def record_clear(conn, uid, ck=""):
    # Keep no title, file identity or progress. A full clear supersedes individual cutoffs.
    if not ck:
        conn.execute("DELETE FROM app_settings WHERE key GLOB ?", (_clear_key(uid) + "*",))
    conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?)",
                 (_clear_key(uid, ck), str(time.time()), utc_now_iso()))


def _fast_receipt_state(conn, uid, reported, payload, received_at, previous) -> tuple[float | None, bool]:
    """Return the first receipt of a replay, or whether a normal clock can take over."""
    # Only fast clocks need a replay hint. Keep a bounded per-account list of
    # fingerprints and first receipt times, with no recoverable playback fields.
    key = f"history_fast:{uid}"
    row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()
    recent = json.loads(row[0]) if row else {}
    if not recent and reported <= received_at:
        return None, False
    fingerprint = hashlib.sha256(json.dumps((reported, *payload)).encode()).hexdigest()
    if fingerprint in recent:
        return recent[fingerprint], False
    if reported > received_at:
        recent[fingerprint] = received_at
        conn.execute("INSERT OR REPLACE INTO app_settings(key,value_json,is_secret,updated_at) VALUES(?,?,1,?)",
                     (key, json.dumps(dict(list(recent.items())[-128:])), utc_now_iso()))
        return None, False
    # Only a known fast receipt gets subsecond leeway. Rounding to a whole
    # second here would also admit genuinely late reports across a boundary.
    return None, 0 < previous - reported < 1 and previous in recent.values()


def save_progress(db, uid, ck, position, duration, finished, client_ts, client_ts_ms, file_key, allowed,
                  *, sample=None):
    pos, dur = float(position or 0), float(duration or 0)
    ts = float(client_ts or 0)
    if client_ts_ms:
        ms = int(client_ts_ms)
        if not ts or abs(ms / 1000 - ts) < 1:
            ts = ms / 1000
    if not all(map(math.isfinite, (pos, dur, ts))):
        raise ValueError("进度时间无效。")
    if not finished and pos < 5:
        return {"ok": True, "skipped": True}
    received_at = time.time()
    reported = ts
    ts = min(ts, received_at) if ts > 0 else received_at
    key, stamp = check_source(db, ck, file_key, allowed)
    now = utc_now_iso()
    with db.user_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cutoff = conn.execute(
            "SELECT max(CAST(value_json AS REAL)) FROM app_settings WHERE key IN (?,?)",
            (_clear_key(uid), _clear_key(uid, ck)),
        ).fetchone()[0]
        old = conn.execute(
            "SELECT * FROM history WHERE user_id=? AND canonical_key=?", (uid, ck),
        ).fetchone()
        previous = float(old["client_ts"]) if old else 0
        # An identical retry can arrive even after the server clock catches up.
        first, takeover = None, False
        if reported > 0:
            first, takeover = _fast_receipt_state(
                conn, uid, reported, (ck, key, pos, dur, bool(finished)), received_at, previous,
            )
        replay = first is not None
        if cutoff is not None and (ts <= cutoff or (replay and first <= cutoff)):
            return {"ok": True, "skipped": True, "stale_ignored": True}
        if replay and not old:
            return {"ok": True, "skipped": True, "stale_ignored": True}
        stale = replay or (ts < previous and not takeover)
        if not stale:
            if old and not old["file_key"] and key:
                # A legacy position with no source evidence must remain recoverable.
                save_version(conn, uid, ck, dict(old))
            conn.execute(
                "INSERT INTO history(user_id,canonical_key,position,duration,played_at,client_ts,finished,plays,file_key,source_stamp) "
                "VALUES(?,?,?,?,?,?,?,1,?,?) ON CONFLICT(user_id,canonical_key) DO UPDATE SET "
                "position=excluded.position,duration=excluded.duration,played_at=excluded.played_at,"
                "file_key=excluded.file_key,source_stamp=excluded.source_stamp,client_ts=excluded.client_ts,"
                "finished=CASE WHEN excluded.file_key='' AND history.file_key='' THEN max(history.finished,excluded.finished) "
                "ELSE excluded.finished END,"
                "plays=history.plays + (CASE WHEN julianday(excluded.played_at)-julianday(history.played_at)>=0.020833 THEN 1 ELSE 0 END)",
                (uid, ck, pos, dur, now, ts, int(finished), key, stamp),
            )
            if sample and dur > 0:
                sample(conn)
        if key and not replay:
            # A delayed report from A may advance A, never the newer resume point for B.
            save_version(conn, uid, ck, dict(file_key=key, source_stamp=stamp, position=pos, duration=dur,
                                             played_at=now, client_ts=ts, finished=int(finished)),
                         replaces_ts=previous if takeover and key == old["file_key"] else None)
        row = conn.execute(
            "SELECT position,duration,finished,plays,client_ts FROM history WHERE user_id=? AND canonical_key=?", (uid, ck)
        ).fetchone()
        return {"ok": True, **dict(row), "finished": bool(row["finished"]), **({"stale_ignored": True} if stale else {})}


def save_version(conn, uid: int, ck: str, item: dict, *, imported: bool = False, replaces_ts: float | None = None):
    # A handoff may replace only the matching edition at the same fast timestamp.
    conn.execute(
        "INSERT INTO history_versions(user_id,canonical_key,file_key,source_stamp,position,duration,played_at,client_ts,finished) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key,file_key) DO UPDATE SET "
        "position=excluded.position,duration=excluded.duration,source_stamp=excluded.source_stamp,"
        "played_at=excluded.played_at,client_ts=excluded.client_ts,finished=excluded.finished "
        "WHERE ? OR history_versions.client_ts=? OR excluded.client_ts>history_versions.client_ts OR "
        "(excluded.client_ts=history_versions.client_ts "
        "AND excluded.played_at>=history_versions.played_at)",
        (uid, ck, item["file_key"], item["source_stamp"], item["position"], item["duration"],
         item["played_at"], item["client_ts"], item["finished"], imported, replaces_ts),
    )


def merge_imported_progress(
    conn, uid: int, ck: str, item: dict, *, aggregate: bool = True, now: str | None = None,
) -> bool:
    """Merge one historical event as a unit, never take individual maxima across cuts.

    Import time is not a playback date. An undated source can seed an empty
    history but cannot displace a user's established position on the next sync.
    """
    played = str(item.get("played_at") or "").strip()
    moment = conn.execute("SELECT julianday(?)", (played,)).fetchone()[0] if played else None
    stamp = float(item.get("client_ts") or 0)
    if not math.isfinite(stamp):
        stamp = 0
    event = {
        "position": float(item.get("position") or 0),
        "duration": float(item.get("duration") or 0),
        "finished": int(bool(item.get("finished"))),
        "file_key": str(item.get("file_key") or ""),
        "source_stamp": str(item.get("source_stamp") or ""),
        "client_ts": stamp,
        "played_at": played if moment is not None else now or utc_now_iso(),
    }
    if not all(math.isfinite(event[k]) and event[k] >= 0 for k in ("position", "duration")):
        raise ValueError("播放记录包含无效时间，未导入。")

    def newer(previous) -> bool:
        if previous is None:
            return True
        if moment is None:
            return False
        then = conn.execute("SELECT julianday(?)", (previous["played_at"],)).fetchone()[0]
        if then is None or then != moment:
            return then is None or then < moment
        return stamp > float(previous["client_ts"] or 0)

    old = conn.execute(
        "SELECT * FROM history WHERE user_id=? AND canonical_key=?", (uid, ck),
    ).fetchone()
    latest = aggregate and newer(old)
    if latest:
        if old and old["file_key"] != event["file_key"]:
            save_version(conn, uid, ck, dict(old))
        conn.execute(
            "INSERT INTO history(user_id,canonical_key,position,duration,played_at,client_ts,finished,plays,file_key,source_stamp) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,canonical_key) DO UPDATE SET "
            "position=excluded.position,duration=excluded.duration,played_at=excluded.played_at,client_ts=excluded.client_ts,"
            "finished=excluded.finished,plays=max(history.plays,excluded.plays),"
            "file_key=excluded.file_key,source_stamp=excluded.source_stamp",
            (uid, ck, event["position"], event["duration"], event["played_at"], stamp, event["finished"],
             max(1, int(item.get("plays") or 1)), event["file_key"], event["source_stamp"]),
        )
    if not latest and not old:
        return False
    # A different cut may have useful progress even when a newer cut owns Continue Watching.
    if event["file_key"] or not aggregate or (old and old["file_key"]):
        previous = conn.execute(
            "SELECT played_at,client_ts FROM history_versions WHERE user_id=? AND canonical_key=? AND file_key=?",
            (uid, ck, event["file_key"]),
        ).fetchone()
        if newer(previous) and (latest or not old or old["file_key"] != event["file_key"]):
            save_version(conn, uid, ck, event, imported=True)
            return True
    return latest
