"""Explicit, bounded, non-destructive saves to a paired local media library."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from server.db.connection import utc_now_iso
from server.ingest import copy_files as files
from server.ingest.copy_files import CopyIssue, stamp
from server.media.cloud_guard import configured_cloud_mount, is_path_on_cloud_mount
from server.media.fingerprint import compute_oshash
from server.providers.base import canonical_source_path, upsert_catalog_source
from server.providers.fs_probe import is_mount_read_only
from server.providers.strm import read_reference
from server.scraper.organizer import SUBTITLE_EXTS

log = logging.getLogger(__name__)
ACTIVE = ("queued", "copying", "checking", "indexing")
LABELS = {
    "queued": "等待保存", "copying": "正在复制", "checking": "检查完整文件", "indexing": "确认入库",
    "ready": "本地已有副本", "failed": "未完成", "paused": "已暂停",
}
ISSUES = {
    "source": "来源暂时不可用。请检查挂载或授权后重试，原作品仍保留。",
    "permission": "当前账号不能保存到这个媒体库。请让管理员检查目录权限。",
    "target": "目标库未允许接收副本，或磁盘不可写。请在管理片源中确认。",
    "wait": "来源暂时限制了读取。请等来源允许后再试，本次不会自动重连。",
    "changed": "这份来源或保存位置发生了变化。请刷新后重新选择版本和目标。",
    "provider": "这份链接目前只能尝试播放。需要支持完整保存的来源授权。",
    "tools": "本机暂时无法校验视频。请配置 FFmpeg 和 FFprobe 后重试。",
    "space": "本地空间不足。请腾出空间再重试，原件未改动。",
    "capacity": "本次副本超过暂存容量。请换用较小的版本或由管理员调整存储。",
    "conflict": "目标位置已有其他文件，未覆盖。请检查目标目录或选择另一媒体库。",
    "invalid": "没有收到能独立播放的完整视频。请检查来源后重试。",
    "incomplete": "文件长度或内容核对失败。原件保留，请检查连接后重新保存。",
    "sidecar": "伴随的字幕或资料未能完整复制。请检查对应文件后重试。",
    "interrupted": "上次复制中断。原件未动，重试时会先检查已落位的完整副本。",
    "index": "文件已落位，关联尚未完成。重试将重新核对本地文件，不会重新搬运。",
    "missing": "本地副本暂时不可用。请检查目标磁盘后重试确认。",
    "busy": "已有相同保存任务或队列暂满。请稍后回到这里查看。",
}
MAX_TRANSFER_BYTES = 256 * 1024**3
MAX_PENDING = 64
MAX_FAILED = 160
TEMP_MAX_AGE = 24 * 3600


def _json(raw: str) -> dict:
    try:
        obj = json.loads(raw or "{}")
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError):
        return {}


def _revision(src: dict) -> str:
    info = _json(src.get("media_info_json"))
    return stamp(src["item_id"], src["id"], src["library_key"], src["file_path"], src["stream_ref"],
                 src["file_size"], src["disc_part"], info.get("mount_stamp_ns"), src["oshash"])


def _choice(src: dict, library: dict, provider) -> str:
    return stamp(_revision(src), library["root_path"], library["provider"], library["cloud"],
                 (provider.plugin_id, provider.revision, provider.prefix) if provider else None)


def _display(value: str) -> str:
    value = " ".join(str(value or "").split())
    return "" if "://" in value or value.startswith(("\\", "/")) else value[:120]


def _source_label(s: dict) -> str:
    tags = [str(t) for t in json.loads(s["version_tags_json"] or "[]")]
    return " · ".join(filter(None, [_display(s.get("library_name")), _display(s.get("disc_part")),
                                   _display("/".join(tags))])) or "所选版本"


def _paths(root: Path, job: dict) -> tuple[Path, Path]:
    # A per-job random namespace prevents two clips with the same name from colliding.
    name = str(job["job_id"])
    if uuid.UUID(name).hex != name:
        raise CopyIssue("conflict")
    return root / (".avera-incoming-" + name), root / ("AVera-" + name)


def _target_stamp(lib: dict) -> str:
    return stamp(lib["id"], lib["library_key"], lib["root_path"])


def _target_allowed(lib: dict) -> bool:
    return (lib["provider"] == "local" and not lib["cloud"] and not lib["read_only"]
            and lib["config"].get("accept_local_copies") is True and bool(lib["root_path"])
            and not is_mount_read_only(lib["root_path"]))


class LocalCopyService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.db = ctx.db
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        """A restart never replays pending writes, especially legacy imports."""
        self._stop.clear()
        with self.db.user_db() as conn:
            conn.execute(
                "UPDATE local_copy_jobs SET state='paused',failure='interrupted',generation=generation+1,"
                "updated_at=? WHERE state IN ('queued','copying','checking','indexing')", (utc_now_iso(),),
            )

    def close(self):
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread:
            thread.join(10)

    def _libraries(self) -> dict[str, dict]:
        with self.db.catalog_db() as conn:
            rows = conn.execute("SELECT id,library_key,provider,read_only,config_json,name,root_path FROM libraries")
            result = {r["library_key"]: dict(r) for r in rows}
        for lib in result.values():
            lib["config"] = cfg = _json(lib.pop("config_json"))
            lib["cloud"] = configured_cloud_mount(lib["provider"], lib["name"], lib["root_path"], cfg)
        return result

    @staticmethod
    def _targets(libraries: dict) -> dict[str, dict]:
        clouds = [lib["root_path"] for lib in libraries.values() if lib["cloud"]]
        return {k: lib for k, lib in libraries.items() if _target_allowed(lib)
                and not is_path_on_cloud_mount(lib["root_path"], clouds)}

    def _sources(self, item_id: int, allowed=None) -> list[dict]:
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT s.*,ci.canonical_key,ci.title,ci.number,ci.is_non_standard,l.name AS library_name,"
                "p.origin_source_id,p.origin_revision,p.same_cut,p.bytes AS saved_bytes "
                "FROM catalog_sources s JOIN catalog_items ci ON ci.id=s.item_id "
                "LEFT JOIN libraries l ON l.library_key=s.library_key "
                "LEFT JOIN local_copy_proofs p ON p.local_source_id=s.id "
                "WHERE s.item_id=? ORDER BY s.id", (item_id,),
            )
            return [dict(r) for r in rows if allowed is None or r["library_key"] in allowed]

    def _entry(self, src: dict, libraries: dict, targets: dict, admin: bool):
        lib = libraries.get(src["library_key"])
        kind = ("provider" if src["provider"] not in ("local", "strm") else
                "link" if src["is_strm"] else "mounted" if lib and lib["cloud"] else "local")
        online = bool(src["is_online"])
        label = {
            "link": ("云端链接 · 可尝试播放" if online else "云端链接待更新"),
            "mounted": ("挂载盘 · 可尝试播放" if online else "挂载盘暂不可用"),
            "provider": ("外部媒体库" if online else "外部来源暂不可用"),
            "local": (("本地副本" if src["origin_source_id"] else "本地文件") if online else "本地文件暂不可用"),
        }[kind]
        reason = ""
        choices: list[str] = []
        provider = None
        if admin and kind in ("link", "mounted"):
            if kind == "link":
                provider = self.ctx.plugins.media_export_provider(src["library_key"], src["stream_ref"])
            if not online or not lib or not src["file_path"] or not lib["root_path"]:
                reason = "source"
            elif kind == "link" and not provider:
                reason = "provider"
            elif kind == "mounted" and Path(src["file_path"]).suffix.lower() not in files.FORMATS:
                reason = "source"
            elif not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                reason = "tools"
            else:
                pair = lib["config"].get("local_copy_target")
                choices = [key for key in targets if key != src["library_key"] and (not pair or key == pair)]
                if not choices:
                    reason = "target"
        w, h = src["video_width"], src["video_height"]
        definition = f"{w} × {h}" if w and h else ""
        result = dict(source_id=src["id"], kind=kind, label=_source_label(src), status_text=label,
                      definition=definition,
                      library_name=_display(src["library_name"]), size_bytes=0 if src["is_strm"] else src["file_size"],
                      available=online, can_save=bool(choices), needs_target=reason == "target",
                      reason=ISSUES.get(reason, ""),
                      choice=stamp(_choice(src, lib, provider), sorted(_target_stamp(targets[k]) for k in choices))
                      if choices else "", target_keys=choices, same_cut_ids=[])
        return result, provider

    def list(self, user_id: int, item_id: int, *, admin: bool, allowed=None) -> dict:
        libs = self._libraries()
        targets = self._targets(libs) if admin else {}
        sources = self._sources(item_id, allowed) if item_id else []
        entries = {s["id"]: self._entry(s, libs, targets, admin)[0] for s in sources}
        revisions = {s["id"]: _revision(s) for s in sources}
        for src in sources:
            origin = entries.get(src["origin_source_id"])
            if not origin:
                continue
            available = src["is_online"] and src["file_size"] == src["saved_bytes"]
            if available and src["same_cut"] and src["origin_revision"] == revisions[src["origin_source_id"]]:
                origin["same_cut_ids"].append(src["id"])
                entries[src["id"]]["same_cut_ids"].append(src["origin_source_id"])
            if src["library_key"] in origin["target_keys"]:
                origin["target_keys"].remove(src["library_key"])
                origin["can_save"] = bool(origin["target_keys"])
                if not origin["can_save"]:
                    origin["reason"] = ("本地库已有从此来源保存的副本。" if available else ISSUES["missing"])

        jobs = []
        if admin:
            with self.db.user_db() as conn:
                sql = "SELECT * FROM local_copy_jobs WHERE user_id=?"
                args = [user_id]
                if item_id:
                    sql += " AND item_id=?"
                    args.append(item_id)
                sql += " ORDER BY state IN ('queued','copying','checking','indexing') DESC,updated_at DESC,rowid DESC"
                if not item_id:
                    sql += " LIMIT 100"
                rows = [dict(r) for r in conn.execute(sql, args)]
            confirmed = set()
            if rows:
                with self.db.catalog_db() as conn:
                    confirmed = {(r[0], r[1]) for r in conn.execute(
                        "SELECT s.id,s.item_id FROM catalog_sources s JOIN local_copy_proofs p ON p.local_source_id=s.id "
                        "WHERE s.id IN (SELECT value FROM json_each(?)) AND s.is_online=1 AND s.file_size=p.bytes",
                        (json.dumps([r["local_source_id"] for r in rows]),))}
            for r in rows:
                if r["state"] == "ready" and (r["local_source_id"], r["item_id"]) not in confirmed:
                    r.update(state="paused", failure="missing")
                jobs.append(self._public(r, targets, entries if item_id else None))
        return {"item_id": item_id, "sources": list(entries.values()), "can_manage": admin,
                "targets": [{"library_key": k, "name": _display(v["name"])} for k, v in targets.items()], "jobs": jobs}

    def candidates(self, query: str) -> list[dict]:
        """Only selectable versions. No per-title queries, filesystem checks or export calls."""
        libs = self._libraries()
        targets = self._targets(libs)
        if not targets or not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            return []
        keys = [k for k, v in libs.items() if v["cloud"] and v["provider"] in ("local", "strm")]
        allowed = {k: {t for t in targets if t != k and (not v["config"].get("local_copy_target")
                       or v["config"]["local_copy_target"] == t)}
                   for k, v in libs.items() if v["root_path"] and v["provider"] in ("local", "strm")}
        q = query.strip().lower()
        result = {}
        with self.db.catalog_db() as conn:
            rows = conn.execute(
                "SELECT ci.id AS item_id,ci.title,ci.number,s.file_path,s.library_key,s.is_strm,s.stream_ref,"
                "(SELECT json_group_array(d.library_key) FROM local_copy_proofs p JOIN catalog_sources d "
                " ON d.id=p.local_source_id WHERE p.origin_source_id=s.id AND d.item_id=ci.id) AS occupied "
                "FROM catalog_items ci JOIN catalog_sources s ON s.item_id=ci.id WHERE s.is_online=1 "
                "AND s.file_path!='' AND s.provider IN ('local','strm') AND "
                "(?='' OR instr(lower(ci.number),?) OR instr(lower(ci.title),?)) AND "
                "(s.library_key IN (SELECT value FROM json_each(?)) OR s.is_strm=1) ORDER BY ci.id DESC",
                (q, q, q, json.dumps(keys)),
            )
            for r in rows:
                key, iid = r["library_key"], r["item_id"]
                if iid in result or not (allowed.get(key, set()) - set(json.loads(r["occupied"]))):
                    continue
                if r["is_strm"]:
                    if not self.ctx.plugins.media_export_provider(key, r["stream_ref"]):
                        continue
                elif Path(r["file_path"]).suffix.lower() not in files.FORMATS:
                    continue
                result[iid] = dict(item_id=iid, number=_display(r["number"]), title=_display(r["title"]))
                if len(result) >= 40:
                    break
        return list(result.values())

    @staticmethod
    def _public(job: dict, targets=None, entries=None) -> dict:
        state = job["state"]
        out = {k: job[k] for k in ("job_id", "item_id", "source_id", "label", "title", "target_name",
                                   "state", "bytes_done", "bytes_total")}
        retry = state in ("failed", "paused")
        if targets is not None and job["target_key"] not in targets:
            retry = False
        if entries is not None and not _json(job["manifest_json"]).get("verified"):
            source = entries.get(job["source_id"]) or {}
            if not source.get("can_save") or job["choice"] != source.get("choice"):
                retry = False
        return {**out, "status_text": LABELS[state], "message": ISSUES.get(job["failure"], ""),
                "can_retry": retry, "local_source_id": job["local_source_id"] if state == "ready" else None}

    def _authorise(self, owner: int) -> None:
        with self.db.user_db() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0",
                                (owner,)).fetchone():
                raise CopyIssue("permission")

    def _resolve(self, job: dict, *, local_only: bool = False):
        self._authorise(job["user_id"])
        libs = self._libraries()
        targets = self._targets(libs)
        target = targets.get(job["target_key"])
        if not target:
            raise CopyIssue("target")
        src = next((s for s in self._sources(job["item_id"]) if s["id"] == job["source_id"]), None)
        if not src or src["library_key"] not in libs:
            raise CopyIssue("changed")
        identity = stamp(job["item_id"], job["source_id"], _target_stamp(target))
        if job.get("identity", identity) != identity:
            raise CopyIssue("changed")
        entry, provider = self._entry(src, libs, targets, True)
        if not local_only:
            if not entry["can_save"] or job["target_key"] not in entry["target_keys"]:
                raise CopyIssue("provider" if src["is_strm"] else "source")
            if job["choice"] != entry["choice"]:
                raise CopyIssue("changed")
        return src, libs[src["library_key"]], target, provider, identity

    def submit(self, owner: int, item_id: int, source_id: int, target_key: str, choice: str) -> dict:
        now = utc_now_iso()
        job = dict(job_id=uuid.uuid4().hex, user_id=owner, item_id=item_id, source_id=source_id,
                   target_key=target_key, choice=choice)
        src, _, target, _, identity = self._resolve(job)
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE identity=?", (identity,)).fetchone()
            if row:
                if row["user_id"] != owner:
                    raise CopyIssue("busy")
                # Only retry explicitly. An unrecorded publish cannot be replaced by a new source.
                if row["state"] == "ready":
                    with self.db.catalog_db() as catalog:
                        exists = catalog.execute(
                            "SELECT 1 FROM catalog_sources s JOIN local_copy_proofs p ON p.local_source_id=s.id "
                            "WHERE s.id=? AND s.item_id=? AND s.is_online=1 AND s.file_size=p.bytes",
                            (row["local_source_id"], item_id),
                        ).fetchone()
                    if not exists:
                        raise CopyIssue("missing")
                if row["state"] not in ("paused", "failed") or row["choice"] == choice:
                    return self._public(dict(row))
                if _json(row["manifest_json"]).get("verified"):
                    raise CopyIssue("index")
                # A changed origin needs fresh consent and a fresh job, not a replay.
                conn.execute("UPDATE local_copy_jobs SET identity=job_id WHERE job_id=?", (row["job_id"],))
            if conn.execute("SELECT count(*) FROM local_copy_jobs WHERE state IN "
                            "('queued','copying','checking','indexing')").fetchone()[0] >= MAX_PENDING:
                raise CopyIssue("busy")
            job.update(identity=identity, title=_display(src["title"]) or _display(src["number"]),
                       label=_source_label(src), target_name=_display(target["name"]),
                       state="queued", bytes_done=0, bytes_total=0 if src["is_strm"] else src["file_size"],
                       failure="", manifest_json="{}", created_at=now, updated_at=now)
            conn.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,"
                         "label,title,target_name,state,bytes_total,created_at,updated_at) VALUES"
                         "(:job_id,:identity,:user_id,:item_id,:source_id,:target_key,:choice,:label,:title,"
                         ":target_name,:state,:bytes_total,:created_at,:updated_at)", job)
        self._wake()
        return self._public(job)

    def retry(self, owner: int, job_id: str) -> dict:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
        if not row:
            raise CopyIssue("permission")
        job = dict(row)
        if job["state"] in ACTIVE:
            return self._public(job)
        if job["identity"] == job["job_id"]:
            raise CopyIssue("changed")
        local_only = bool(_json(job["manifest_json"]).get("verified"))
        self._resolve(job, local_only=local_only)
        if job["state"] == "ready":
            with self.db.catalog_db() as conn:
                if conn.execute("SELECT 1 FROM catalog_sources s JOIN local_copy_proofs p ON p.local_source_id=s.id "
                                "WHERE s.id=? AND s.is_online=1 AND s.file_size=p.bytes",
                                (job["local_source_id"],)).fetchone():
                    return self._public(job)
        with self.db.user_db() as conn:
            conn.execute("UPDATE local_copy_jobs SET state='queued',failure='',generation=generation+1,"
                         "bytes_done=CASE WHEN ? THEN bytes_done ELSE 0 END,updated_at=? "
                         "WHERE job_id=? AND user_id=? AND generation=? AND state=?",
                         (local_only, utc_now_iso(), job_id, owner, job["generation"], job["state"]))
            new = dict(conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=?", (job_id,)).fetchone())
        self._wake()
        return self._public(new)

    def _wake(self):
        with self._lock:
            if self._stop.is_set() or self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._drain, daemon=True, name="manual-local-copy")
            self._thread.start()

    def _drain(self):
        while not self._stop.is_set():
            with self._lock:
                with self.db.user_db() as conn:
                    row = conn.execute(
                        "UPDATE local_copy_jobs SET state='copying',updated_at=? WHERE job_id=("
                        "SELECT job_id FROM local_copy_jobs WHERE state='queued' ORDER BY rowid LIMIT 1) "
                        "AND state='queued' RETURNING *", (utc_now_iso(),),
                    ).fetchone()
                if not row:
                    self._thread = None
                    return
            job = dict(row)
            try:
                self._run(job)
            except Exception as exc:
                if isinstance(exc, CopyIssue):
                    code = str(exc)
                elif isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                    code = "space"
                elif isinstance(exc, FileExistsError):
                    code = "conflict"
                else:
                    code = "index" if job["state"] == "indexing" else "source"
                if code not in ISSUES:
                    code = "source"
                self._update(job, state="paused" if code == "interrupted" else "failed", failure=code)
                log.info("Local save stopped: %s", code)

    def _update(self, job: dict, **changes):
        changes["updated_at"] = utc_now_iso()
        sql = ",".join(key + "=?" for key in changes)
        with self.db.user_db() as conn:
            changed = conn.execute(
                f"UPDATE local_copy_jobs SET {sql} WHERE job_id=? AND generation=? "
                "AND state IN ('queued','copying','checking','indexing')",
                (*changes.values(), job["job_id"], job["generation"]),
            ).rowcount
        if changed:
            job.update(changes)
        elif not changes.get("failure"):
            raise CopyIssue("interrupted")

    def _root(self, target: dict) -> Path:
        root = self.ctx.resolve_local_media_path(target["root_path"])
        if not root.is_absolute() or not files.regular(root, directory=True) or is_mount_read_only(root):
            raise CopyIssue("target")
        root = root.resolve(strict=True)
        if root == Path(root.anchor) or not os.access(root, os.W_OK):
            raise CopyIssue("target")
        return root

    def _run(self, job: dict) -> None:
        record = _json(job["manifest_json"])
        verified = bool(record.get("verified"))
        src, lib, target, provider, _ = self._resolve(job, local_only=verified)
        root = self._root(target)
        stage, final = _paths(root, job)
        last_check = last_update = 0.0

        def check(force=False):
            nonlocal last_check
            if self._stop.is_set():
                raise CopyIssue("interrupted")
            if force or time.monotonic() - last_check > 1:
                current, _, dest, plugin, _ = self._resolve(job, local_only=verified)
                if self._root(dest) != root or current["item_id"] != src["item_id"]:
                    raise CopyIssue("changed")
                if not verified and plugin is not provider:
                    raise CopyIssue("provider")
                last_check = time.monotonic()

        def progress(done, total):
            nonlocal last_update
            if done == 0 or time.monotonic() - last_update >= .6:
                self._update(job, bytes_done=done, bytes_total=total)
                last_update = time.monotonic()

        check(True)
        if verified:
            self._update(job, state="indexing")
            if not final.exists():
                if not stage.exists():
                    raise CopyIssue("missing")
                files.verify_folder(files.confined(root, stage, directory=True), record, check)
                check(True)
                if final.exists():
                    raise CopyIssue("conflict")
                stage.rename(final)
            files.verify_folder(files.confined(root, final, directory=True), record, check)
        else:
            if final.exists():
                raise CopyIssue("conflict")
            base = self.ctx.resolve_local_media_path(lib["root_path"])
            source = files.confined(base, self.ctx.resolve_local_media_path(src["file_path"]))
            origin_root = base.resolve(strict=True)
            if root.is_relative_to(origin_root) or origin_root.is_relative_to(root):
                raise CopyIssue("target")
            if stage.exists():
                self._clear_partial(stage, job)
            stage.mkdir(mode=0o700)
            try:
                (stage / ".avera-awaiting-index").write_text(job["job_id"], encoding="ascii")
                if src["is_strm"]:
                    if (not provider or source.suffix.lower() != ".strm"
                            or read_reference(source) != src["stream_ref"]):
                        raise CopyIssue("changed")
                    stream = provider.open_export(library_key=src["library_key"], source_id=src["id"],
                                                  canonical_key=src["canonical_key"], url=src["stream_ref"])
                else:
                    stream = files.mounted_file(source)
                with stream as export:
                    if not src["is_strm"]:
                        previous = _json(src["media_info_json"]).get("mount_stamp_ns")
                        if ((src["file_size"] and export["size_bytes"] != src["file_size"])
                                or previous and str(previous) != export["revision"]):
                            raise CopyIssue("changed")
                        # A legacy mount without a recorded revision can be saved, but
                        # its old playhead is not evidence of an identical timeline.
                        if not previous:
                            export["same_cut"] = False
                    clip = source.stem if "://" not in source.stem else src["canonical_key"]
                    record = files.receive(stage, clip, export, check, progress, MAX_TRANSFER_BYTES)
                files.copy_companions(source, stage, record, check)
                self._update(job, state="checking", bytes_done=record["bytes"], bytes_total=record["bytes"])
                movie = files.verify_folder(stage, record, check)
                files.verify_video(movie)
                check(True)
                if src["is_strm"] and read_reference(source) != src["stream_ref"]:
                    raise CopyIssue("changed")
                if final.exists():
                    raise CopyIssue("conflict")
                record.update(origin_revision=_revision(src), verified=True)
                self._update(job, state="indexing", manifest_json=json.dumps(record))
                stage.rename(final)
            finally:
                if stage.exists() and not _json(job["manifest_json"]).get("verified"):
                    self._clear_partial(stage, job)

        check(True)
        sid = self._index(src, target, final, record, job)
        self._update(job, state="ready", failure="", local_source_id=sid)
        try:
            self.ctx.query_builder.invalidate_catalog()
            self.ctx.pool.reconcile_fulfilled(user_id=job["user_id"], canonical_key=src["canonical_key"])
            self.ctx.ingest_pipeline.enqueue_local_warmup(
                src["canonical_key"], job["target_key"], canonical_source_path(final / record["name"]),
            )
        except Exception:
            # A failed optional analysis cannot turn a verified file into a new copy request.
            log.warning("Local copy available, deferred supplementary analysis.")

    def _index(self, src: dict, target: dict, final: Path, record: dict, job: dict) -> int:
        """Bind the new local source to the *same row*, including works without a number."""
        root = self._root(target)
        files.confined(root, final, directory=True)
        movie = files.confined(final, final / record["name"])
        info = files.verify_video(movie)
        size, mtime = files.evidence(movie)
        if size != record["bytes"]:
            raise CopyIssue("incomplete")
        tags = json.loads(src["version_tags_json"] or "[]")
        sub = any(Path(sc["name"]).suffix.lower() in SUBTITLE_EXTS for sc in record["sidecars"])
        # Verifiable resolution belongs to the new file. A "4K" text label cannot
        # upgrade a low-resolution export or borrow another source's external subtitle.
        if min(info["video_width"], info["video_height"]) > 0:
            tags = [t for t in tags if t.upper() not in ("4K", "2160P", "1080P", "720P", "UHD")]
            width = max(info["video_width"], info["video_height"])
            if width >= 3840:
                tags.append("4K")
            elif width >= 1920:
                tags.append("1080P")
            elif width >= 1280:
                tags.append("720P")
        if src["has_external_sub"] and not sub:
            tags = [t for t in tags if t != "中字"]
        if sub:
            from server.providers.local_dir import has_zh_companion
            info["media_info"]["zh_subtitle"] = (
                has_zh_companion(movie.stem, [Path(sc["name"]).stem for sc in record["sidecars"]])
                or _json(src["media_info_json"]).get("zh_subtitle") is True
                or "中字" in tags and not src["has_external_sub"]
            )
        key = canonical_source_path(movie)
        oshash = compute_oshash(movie)
        self._authorise(job["user_id"])
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            dest = conn.execute("SELECT * FROM libraries WHERE library_key=?", (job["target_key"],)).fetchone()
            if (not dest or _target_stamp(dest) != _target_stamp(target) or dest["read_only"]
                    or _json(dest["config_json"]).get("accept_local_copies") is not True):
                raise CopyIssue("target")
            current = conn.execute("SELECT * FROM catalog_sources WHERE id=?", (src["id"],)).fetchone()
            if not current or current["item_id"] != src["item_id"]:
                raise CopyIssue("changed")
            conflict = conn.execute("SELECT item_id FROM catalog_sources WHERE file_path=? AND item_id!=?",
                                    (key, src["item_id"])).fetchone()
            if conflict:
                raise CopyIssue("conflict")
            sid = upsert_catalog_source(
                conn, item_id=src["item_id"], provider="local", library_key=target["library_key"],
                file_path=key, external_id=key, file_size=size, has_external_sub=sub, disc_part=src["disc_part"],
                version_tags=tags, oshash=oshash, rel_path=movie.relative_to(root).as_posix(), **info,
            )
            conn.execute(
                "INSERT OR REPLACE INTO local_copy_proofs(local_source_id,origin_source_id,origin_revision,"
                "same_cut,bytes,mtime_ns,sha256) VALUES(?,?,?,?,?,?,?)",
                (sid, src["id"], record["origin_revision"], int(bool(record["same_cut"])), size, mtime,
                 record["sha256"]),
            )
        marker = final / ".avera-awaiting-index"
        if (files.regular(marker) and marker.stat().st_size == 32
                and marker.read_bytes() == job["job_id"].encode("ascii")):
            journal = final / ".avera-staged"
            if files.regular(journal):
                journal.unlink()
            marker.unlink()
        return sid

    @staticmethod
    def _clear_partial(stage: Path, job: dict) -> None:
        """Remove only files this job recorded as its own in the hidden scratch directory."""
        marker, journal = stage / ".avera-awaiting-index", stage / ".avera-staged"
        if (stage.name != ".avera-incoming-" + job["job_id"] or not files.regular(stage, directory=True)
                or not files.regular(marker) or marker.stat().st_size != 32
                or marker.read_bytes() != job["job_id"].encode("ascii")):
            raise CopyIssue("conflict")
        if files.regular(journal):
            if journal.stat().st_size > 128 * 1024:
                raise CopyIssue("conflict")
            for line in journal.read_text("utf-8").splitlines():
                name = json.loads(line)
                if not name or Path(name).name != name or name in (".", ".."):
                    raise CopyIssue("conflict")
                f = stage / name
                if files.regular(f):
                    f.unlink()
            journal.unlink()
        if any(f != marker for f in stage.iterdir()):
            raise CopyIssue("conflict")
        marker.unlink()
        stage.rmdir()

    def maintain(self) -> int:
        """Reclaim interrupted scratch space, never a published movie or an unowned file."""
        targets = self._targets(self._libraries())
        with self.db.user_db() as conn:
            jobs = [dict(r) for r in conn.execute(
                "SELECT * FROM local_copy_jobs WHERE state IN ('failed','paused') AND "
                "unixepoch(updated_at) < unixepoch('now')-? ORDER BY updated_at", (TEMP_MAX_AGE,),
            )]
        removed = 0
        for n, job in enumerate(reversed(jobs)):
            target = targets.get(job["target_key"])
            if not target:
                continue
            verified = bool(_json(job["manifest_json"]).get("verified"))
            try:
                stage, final = _paths(self._root(target), job)
                if verified and (final.exists() or not stage.exists()):
                    continue
                with self._lock, self.db.user_db() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if not conn.execute("SELECT 1 FROM local_copy_jobs WHERE job_id=? AND generation=? "
                                        "AND state IN ('failed','paused')", (job["job_id"], job["generation"])).fetchone():
                        continue
                    if stage.exists():
                        self._clear_partial(stage, job)
                        if verified:
                            conn.execute("UPDATE local_copy_jobs SET manifest_json='{}',failure='interrupted',"
                                         "bytes_done=0 WHERE job_id=?", (job["job_id"],))
                        removed += 1
                    if n >= MAX_FAILED:
                        conn.execute("DELETE FROM local_copy_jobs WHERE job_id=?", (job["job_id"],))
            except (OSError, ValueError, CopyIssue):
                continue
        return removed
