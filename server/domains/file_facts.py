"""Read measurements for one real edition at a time, without touching storage."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from server.db.connection import utc_now_iso
from server.domains.source_parts import part_fields
from server.providers import source_facts
from server.providers.base import _chinese_subtitle, _subtitle_tags, compute_marks, display_duration, display_tags, source_filename

RANGES = ("file_min_bytes", "file_max_bytes", "file_min_seconds", "file_max_seconds")
PRESENCE = ("file_size_known", "file_duration_known")
SORTS = {"file_size": "bytes", "file_duration": "seconds", "first_source": "first_source_at",
         "latest_source": "latest_source_at", "metadata_updated": "metadata_updated_at"}


_SCENE = re.compile(r"(?i)(?<![a-z])(?:scene|场景|場景)[\s._#-]*0*(\d{1,3})(?!\d)")
_FULL = re.compile(r"(?i)(?:\bfull[\s_.-]*(?:movie|film|feature)\b|完整版|完整影片|完整电影|整片版)")
_REPOST = re.compile(r"(?i)(?:[\[【(（\s_.-]|^)(?:转载|轉載|搬运|搬運|repost)(?=[\]】)）\s_.-]|$)")


def _form(leaf):
    # File-level explicit statements only. A directory, another cut or a long
    # running time is not evidence that this is a feature film.
    text = leaf.rpartition(".")[0].replace("_", " ")
    scenes = {int(n) for n in _SCENE.findall(text) if 0 < int(n) < 500}
    full = bool(_FULL.search(text))
    if len(scenes) > 1 or (scenes and full):
        return ""
    if scenes:
        return f"场景 {next(iter(scenes))}"
    if full:
        return "整片"
    return "标注转载" if _REPOST.search(text) else ""


def backfill_duration(conn, sid, seconds):
    """Called in the same transaction as the verified source measurement."""
    if seconds > 0:
        conn.execute(
            "UPDATE catalog_sources SET duration_sec=? WHERE id=? AND duration_sec<=0 AND is_strm=0",
            (seconds, sid),
        )


def record(conn, sid, meta, stamp):
    seconds = int(meta.get("duration_sec") or 0)
    if seconds <= 0:
        return
    backfill_duration(conn, sid, seconds)
    conn.execute(
        "INSERT INTO source_observations(source_id,duration_sec,width,height,codec,measured_at,mtime_ns) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET duration_sec=excluded.duration_sec,"
        "width=excluded.width,height=excluded.height,codec=excluded.codec,measured_at=excluded.measured_at,"
        "mtime_ns=excluded.mtime_ns WHERE source_observations.mtime_ns!=excluded.mtime_ns "
        "OR source_observations.duration_sec!=excluded.duration_sec",
        (sid, seconds, int(meta.get("width") or 0), int(meta.get("height") or 0),
         _token(meta.get("codec")), utc_now_iso(), stamp),
    )


def _token(s):
    return s if isinstance(s, str) and re.fullmatch(r"[\w .+-]{1,24}", s) else ""


class Evidence:
    def __init__(self, conn, focus=None):
        multi = isinstance(focus, (list, tuple))
        match = " IN (SELECT value FROM json_each(?))" if multi else "=?"
        where = " WHERE item_id" + match if focus is not None else ""
        src = " WHERE source_id IN (SELECT id FROM catalog_sources" + where + ")" if where else ""
        args = (json.dumps(focus) if multi else focus,) if where else ()
        self.metadata = dict(conn.execute("SELECT item_id,changed_at FROM catalog_metadata_changes" + where, args))
        self.observed = {row["source_id"]: row for row in conn.execute("SELECT * FROM source_observations" + src, args)}
        self.fingerprints = dict(conn.execute(
            "SELECT f.source_id,f.duration_sec FROM video_fingerprints f JOIN catalog_sources s "
            "ON s.id=f.source_id AND s.item_id=f.item_id WHERE f.duration_sec>0 "
            "AND (s.duration_sec<=0 OR s.duration_sec=f.duration_sec) "
            "AND s.is_strm=0 AND (f.library_key='' OR f.library_key=s.library_key) "
            "AND (f.oshash='' OR s.oshash='' OR f.oshash=s.oshash)" +
            (" AND f.item_id" + match if where else ""), args,
        ))
        # A completed, verified same-cut export is evidence of the target of a
        # reference. Never use the byte length, clock or duration of the stub.
        self.roots = {row["library_key"]: source_facts.scope(row) for row in conn.execute(
            "SELECT library_key,provider,root_path,config_json FROM libraries")}
        self.verified = {}
        for r in conn.execute(
            "SELECT p.origin_source_id,p.origin_revision,p.bytes,s.duration_sec,s.video_width,s.video_height,"
            "s.library_key,s.media_info_json FROM local_copy_proofs p JOIN catalog_sources s ON p.local_source_id=s.id "
            "WHERE p.same_cut=1 AND p.bytes=s.file_size AND s.is_strm=0" +
            (" AND s.item_id" + match if where else ""), args,
        ):
            self.verified.setdefault(r[0], []).append(r)

    def measure(self, row, kind, library, relative="", allowed=None, *, preview=False):
        sid = row["id"]
        tags = display_tags(row)
        tags = _subtitle_tags(tags, row)
        if _chinese_subtitle(row):
            tags.append("中字")
        subtitles = bool(row["has_external_sub"]) or bool({"CHS", "CHT", "SUB", "中字"}.intersection(tags))
        marks = compute_marks(tags, subtitles)
        info = json.loads(row["media_info_json"] or "{}")
        # Older directory scans wrote False for every companion without a
        # Chinese suffix. Keep explicit language facts from other providers.
        legacy_sidecar = (row["has_external_sub"] and row["provider"] in ("local", "strm")
                          and ("container" in info or info.get("strm_zero_probe"))
                          and info.get("sidecar_languages_known") is not True)
        obs = self.observed.get(sid)
        size, seconds = row["file_size"], display_duration(row)
        width, height, codec = row["video_width"], row["video_height"], info.get("codec")
        reason = "file"
        if row["is_strm"]:
            size = seconds = width = height = 0
            codec, reason = "", "reference"
            if sid in self.verified:
                from server.ingest.local_copies import _revision
                revision = _revision(dict(row))
                matches = [v for v in self.verified[sid] if v["origin_revision"] == revision
                           and (allowed is None or v["library_key"] in allowed)]
                if matches and len({tuple(v[2:6]) for v in matches}) == 1:
                    size, seconds, width, height = matches[0][2:6]
                    reason = "verified"
        elif obs and obs["duration_sec"] > 0:
            seconds, width, height, codec = (obs[f] for f in ("duration_sec", "width", "height", "codec"))
            reason = "measured"
        elif info.get("metadata_source") in ("nfo", "social") or row["provider"] in ("emby", "jellyfin"):
            # Historically these rows copied item runtime onto every segment.
            seconds = 0
        elif obs and obs["replaced_at"]:
            seconds = width = height = 0
            codec = ""
        if not seconds and sid in self.fingerprints and not (obs and obs["replaced_at"]):
            seconds, reason = self.fingerprints[sid], "measured"
        report = source_facts.current(row, info, self.roots.get(row["library_key"]))
        extra = {}
        if report and reason == "verified" and report.get("values"):
            # Same cut does not establish that a local export has the original encoding.
            size = seconds = width = height = 0
            codec, reason = "", "reference"
        if report and reason not in ("verified", "measured"):
            values, added, conflict = source_facts.combined(report)
            size = size or values.get("bytes")
            seconds = seconds or values.get("seconds")
            width, height = values.get("width"), values.get("height")
            codec = values.get("codec")
            if values or conflict:
                reason = "provided" if report["values"] else "playback"
                extra = dict(origin=report["origin"], played_fields=added, conflict=conflict,
                             bitrate=values.get("bitrate"), reported_at=report["collected"],
                             expected_parts=report.get("parts"))
                if preview and report.get("original") and not conflict and report.get("identity"):
                    extra["preview_ref"] = source_facts.fingerprint("preview-view", report["identity"])
        if not seconds and reason not in ("reference", "provided", "playback"):
            reason = "not_read"
        leaf = source_filename(row["file_path"] or "")
        ext = _token(leaf.rpartition(".")[2] if "." in leaf else info.get("container")).upper()
        if row["is_strm"]:
            ext = "STRM"
        label = " · ".join(marks) or ("播放引用" if row["is_strm"] else ext or "文件")
        form = _form(leaf)
        if form:
            label = form if not marks else form + " · " + label
        data = dict(**extra, source_id=sid, label=label, form=form, bytes=int(size) if size and size > 0 else None,
                    seconds=int(seconds) if seconds and seconds > 0 else None, measured=bool(seconds),
                    parts=1, online=bool(row["is_online"]), resolution=f"{width}×{height}" if width and height else "",
                    library=library if library and not any(c in library for c in "/\\") else "",
                    format=ext, codec=_token(codec), evidence=reason, first_at=row["created_at"] or "",
                    added_at=(obs["replaced_at"] if obs else "") or row["created_at"] or "",
                    missing=bool(obs and obs["missing_at"] and not row["is_online"]))
        return dict(fact=data, id=sid, library_key=row["library_key"], file_path=row["file_path"], tags=tuple(marks),
                    no_zh_subtitle=info.get("zh_subtitle") is False and not legacy_sidecar,
                    no_subtitle=info.get("zh_subtitle") is False and not subtitles,
                    kind=kind, rel=relative, provider=row["provider"])


def editions(files):
    """Only total unambiguous, consecutive and technically compatible segments."""
    if len(files) < 2:
        return files
    parts = part_fields(files)
    groups = defaultdict(list)
    result = []
    for row in files:
        part = parts.get(row["id"], {})
        f = row["fact"]
        if not part.get("part_group"):
            result.append(row)
            continue
        f["part_number"] = part["part_number"]
        f["label"] += " · " + part["source_title"]
        groups[part["part_group"]].append(row)
    for group in groups.values():
        group.sort(key=lambda s: s["fact"]["part_number"])
        values = [e["fact"] for e in group]
        if (any((f["format"] == "STRM" or f.get("origin")) and f.get("expected_parts") != len(values)
                for f in values)
                or [f["part_number"] for f in values] != list(range(1, len(values) + 1))
                or len({(e["provider"], e["kind"], e["tags"], e["fact"]["format"]) for e in group}) != 1
                or any(len({f.get(k) for f in values if f.get(k)}) > 1 for k in ("resolution", "codec", "form"))):
            result.extend(group)
            continue
        combined = dict(values[0])
        combined.pop("part_number")
        for name in ("bytes", "seconds"):
            combined[name] = sum(f[name] for f in values) if all(f[name] for f in values) else None
        combined.update(parts=len(values), measured=bool(combined["seconds"]),
                        label=values[0]["label"].rsplit(" · ", 1)[0],
                        added_at=max(f["added_at"] for f in values),
                        first_at=min(f["first_at"] for f in values), online=all(f["online"] for f in values),
                        missing=any(f["missing"] for f in values))
        for f in values:
            f["group_bytes"] = combined["bytes"]
            f["group_seconds"] = combined["seconds"]
            f["group_parts"] = len(values)
        result.append({**group[0], "fact": combined,
                       "no_subtitle": all(e.get("no_subtitle") for e in group),
                       "no_zh_subtitle": all(e.get("no_zh_subtitle") for e in group)})
    return result


def bounds(params):
    limits = {}
    for key in RANGES:
        val = params.get(key)
        if val in (None, ""):
            continue
        if not re.fullmatch(r"[0-9]{1,18}", str(val)) or int(val) <= 0:
            raise ValueError("大小和实测时长的范围应为正数。")
        limits[key] = int(val)
    for dim, known in zip(("bytes", "seconds"), PRESENCE):
        value = params.get(known)
        lo, hi = limits.get(f"file_min_{dim}"), limits.get(f"file_max_{dim}")
        if value:
            if value not in ("yes", "no") or (value == "no" and (lo or hi)):
                raise ValueError("未知文件信息不能同时指定数值范围。")
            limits[known] = value
        if lo and hi and lo > hi:
            raise ValueError("文件信息的最小值不能大于最大值。")
    return limits


def choose(info, limits, sort, *, marks=(), sub="", stock="", online=False, libs=(), folders=()):
    """Pick once. Reverse order reorders works, never silently changes the selected edition."""
    candidates = info.get("editions", ())
    if not candidates:
        return None
    required = set(libs).intersection(info["base_libs"]) if libs else set()
    matching = []
    for src in candidates:
        f = src["fact"]
        if required and src["library_key"] not in required:
            continue
        if (online or stock == "online") and not f["online"]:
            continue
        if stock == "offline" and f["online"]:
            continue
        if stock in ("local", "strm") and src["kind"] != stock:
            continue
        if stock == "remote" and src["kind"] not in ("remote", "strm"):
            continue
        if marks and not all(m in src["tags"] for m in marks):
            continue
        if sub == "zh_absent" and not src.get("no_zh_subtitle"):
            continue
        if sub == "confirmed_absent" and not src.get("no_subtitle"):
            continue
        if sub in ("yes", "1", "true", "zh", "any", "no", "0", "false", "none") and (sub in ("yes", "1", "true", "zh", "any")) != ("中字" in src["tags"]):
            continue
        if folders and not any((not lib or lib == src["library_key"]) and
                               (not rel or src["rel"] == rel or src["rel"].startswith(rel + "/"))
                               for lib, rel in folders):
            continue
        if limits:
            for dim, flag in (("bytes", "file_size_known"), ("seconds", "file_duration_known")):
                val = f[dim]
                if flag in limits and (limits[flag] == "yes") != bool(val):
                    break
                low, high = limits.get(f"file_min_{dim}"), limits.get(f"file_max_{dim}")
                if (low and (not val or val < low)) or (high and (not val or val > high)):
                    break
            else:
                matching.append(src)
        else:
            matching.append(src)
    if not matching or (required and not required.issubset(x["library_key"] for x in matching)):
        return None
    facts = [x["fact"] for x in matching]
    if sort == "first_source":
        return min(facts, key=lambda f: (f["first_at"] or "z", f["source_id"]))
    def rank(f):
        primary = f["added_at"] if sort == "latest_source" else 0
        if sort in ("file_size", "file_duration"):
            primary = f.get(SORTS[sort]) or 0
        return primary, f["online"], bool(f["seconds"]), f["added_at"], f["bytes"] or 0, -f["source_id"]
    return max(facts, key=rank)


def _chapter_seconds(conn, db, item_id, sid):
    # Subtitle chapters belong to a work. Count all editions, including hidden
    # ones, before attributing a timeline to the only possible file.
    item = conn.execute(
        "SELECT canonical_key FROM catalog_items WHERE id=? AND NOT EXISTS "
        "(SELECT 1 FROM catalog_sources WHERE item_id=? AND id<>?)", (item_id, item_id, sid),
    ).fetchone()
    if not item:
        return 0
    with db.user_db() as user:
        row = user.execute(
            "SELECT chapters_json FROM media_chapters WHERE canonical_key=? AND status='ok' "
            "ORDER BY updated_at DESC,id DESC LIMIT 1", (item[0],),
        ).fetchone()
    if not row:
        return 0
    try:
        chapters = json.loads(row[0])
    except (ValueError, TypeError):
        return 0
    if not isinstance(chapters, list):
        return 0
    end = 0
    for chapter in chapters:
        if not isinstance(chapter, dict) or chapter.get("source_id", sid) != sid:
            continue
        try:
            seconds = chapter.get("end_sec") or float(chapter.get("end_ms") or 0) / 1000
            end = max(end, int(float(seconds)))
        except (ValueError, TypeError, OverflowError):
            continue
    return end


def details(conn, item_id, rows, allowed=None, *, preview=False, db=None):
    """Both reader APIs must report the same figures as the library."""
    if not rows:
        return {}
    evidence = Evidence(conn, item_id)
    names = dict(conn.execute("SELECT library_key,name FROM libraries"))
    files = [evidence.measure(s, "strm" if s["is_strm"] else "file",
                              names.get(s["library_key"], ""), allowed=allowed, preview=preview) for s in rows]
    if db is not None and len(files) == 1:
        source, fact = rows[0], files[0]["fact"]
        obs = evidence.observed.get(source["id"])
        if (not fact["seconds"] and not display_duration(source) and not source["is_strm"]
                and source["provider"] == "local" and not (obs and obs["replaced_at"])):
            seconds = _chapter_seconds(conn, db, item_id, source["id"])
            if seconds:
                fact.update(seconds=seconds, measured=False, evidence="chapters")
    editions(files)
    return {s["id"]: s["fact"] for s in files}


def creator_works(conn, targets, allowed, order):
    """Build only the requested page, once, from the same facts as library browse."""
    if not targets:
        return {}
    from server.ingest.inventory import source_condition

    visible, args = source_condition(allowed)
    evidence = Evidence(conn, list(targets))
    result, sources = {}, defaultdict(list)
    names = dict(conn.execute("SELECT library_key,name FROM libraries"))
    for s in conn.execute(
        "SELECT cs.* FROM catalog_sources cs WHERE cs.item_id IN (SELECT value FROM json_each(?)) "
        f"AND {visible} ORDER BY cs.id", (json.dumps(list(targets)), *args),
    ):
        kind = "strm" if s["is_strm"] else "file"
        sources[s["item_id"]].append(evidence.measure(s, kind, names.get(s["library_key"], ""), allowed=allowed))
    for iid, files in sources.items():
        versions = editions(files)
        selected = choose({"editions": versions}, {}, order)
        if not selected:
            continue
        summary = []
        if selected.get("form"):
            summary.append(selected["form"])
        if selected["parts"] > 1:
            summary.append(f"{selected['parts']} 段合计")
        if selected["seconds"]:
            minutes, seconds = divmod(int(selected["seconds"]), 60)
            hours, mins = divmod(minutes, 60)
            duration = f"{hours}:{mins:02}:{seconds:02}" if hours else (
                f"{mins}:{seconds:02}" if mins else f"{seconds} 秒")
            summary.append(duration if selected["online"] else duration + "（离线）")
        elif not selected["online"]:
            summary.append("离线")
        if len(versions) > 1:
            summary.append(f"{len(versions)} 份片源")
        elif selected["evidence"] == "reference":
            summary.append("播放引用")
        result[iid] = {
            "file_fact": selected,
            "first_source_at": min((f["fact"]["first_at"] for f in files if f["fact"]["first_at"]), default=""),
            "latest_source_at": max((f["fact"]["added_at"] for f in files), default=""),
            "source_count": len(files), "source_summary": " · ".join(summary),
        }
    return result
