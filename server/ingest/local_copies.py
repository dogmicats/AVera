"""Explicit, bounded, non-destructive saves to a paired local media library."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sys
from server.ingest.probe_worker import ProbeWorker
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from server.db.connection import utc_now_iso
from server.ingest import copy_files as files, mounted_exports as mounted
from server.ingest.copy_files import CopyIssue, stamp
from server.ingest.copy_timing import TransferTiming, public_timing
from server.media.cloud_guard import configured_cloud_mount, is_path_on_cloud_mount
from server.media.fingerprint import compute_oshash
from server.domains.source_parts import part_fields
from server.providers.base import canonical_source_path, source_filename, upsert_catalog_source
from server.providers.fs_probe import is_mount_read_only
from server.providers.strm import read_reference
from server.scraper.organizer import SUBTITLE_EXTS

log = logging.getLogger(__name__)
ACTIVE = ("queued", "copying", "checking", "indexing", "planned")
UNAVAILABLE = {
    "library_removed": ("目标片库已移除", "原来保存的文件可能仍在磁盘上。"),
    "source_removed": ("副本记录已移除", "找不到对应的片源记录，文件是否仍在磁盘上还不能确定。"),
    "offline": ("本地副本离线", "本地副本暂时不可用，请先检查磁盘连接。"),
    "not_found": ("原位置未找到", "请确认文件是否搬家，再重新检查对应文件夹。"),
    "unverified": ("副本待核对", "副本信息不一致，请核对文件大小和所在片库。"),
    "restricted": ("无法查看副本", "请检查目标片库的访问权限。"),
}
LABELS = {
    "missing": "副本不可用",
    "planned": "分批等待保存", "queued": "等待保存", "copying": "正在复制", "checking": "检查完整文件", "indexing": "确认入库",
    "ready": "本地已有副本", "failed": "未完成", "paused": "已暂停", "cancelled": "已取消保存",
}
ISSUES = {
    "legacy_copy": "该版本有旧转存文件。先核对原任务和本地目录，避免重复保存。",
    "probe_wait": "本地媒体检查超时或工具不可用。文件已保留，请核对本地文件，无需再次下载。",
    "export_review": "取回结果待核对。请检查原任务，确认前不要重复提交。",
    "export_unavailable": "已配对的取回服务不可用。请本人检查授权和插件后重试，未改用网盘直读。",
    "export_wait": "取回服务还未就绪。请检查原任务，准备好后继续。",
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
    "interrupted": "上次保存因服务中断而暂停，原件未动。",
    "paused": "已暂停，原件未动。",
    "cancelled": "已取消本地保存，云端原件保留。",
    "cancel_cleanup": "已取消，不会入库。正在等读取结束后清理本次暂存。",
    "cancel_review": "已取消。暂存位置已变化，未删除无法核实的文件。请检查目标库。",
    "expired": "暂存内容已清理，本次需要从头复制。",
    "index": "文件已落位，关联尚未完成。重试将重新核对本地文件，不会重新搬运。",
    "missing": "本地副本暂时不可用。请检查目标磁盘后重试确认。",
    "busy": "已有相同保存任务或队列暂满。请稍后回到这里查看。",
}
MAX_TRANSFER_BYTES = 256 * 1024**3
REVIEW_CODES = ("export_review", "export_wait", "export_unavailable")


def needs_review(job):
    return job["state"] in ("failed", "paused") and job["failure"] in REVIEW_CODES


MAX_PENDING = 64
MAX_PLANNED = 1024
MAX_FAILED = 160
MAX_PREFIXES = 8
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


def valid_choice(entry, choice):
    return bool(choice and (entry.get("can_save") and choice == entry.get("choice")
                            or choice == entry.get("mount_choice")))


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
        self._probe_worker = ProbeWorker() if sys.platform == "linux" else None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._pausing: set[str] = set()
        self._cancelling: set[str] = set()
        self._closing_reads: set[str] = set()
        self._sample_lock = threading.Lock()
        self._sample_key: tuple[str, int, int] | None = None
        self._samples: deque[tuple[float, int]] = deque(maxlen=90)
        self._precision = "bytes"
        self._interval = 0
        self._remote_rate = None
        self._phase = "transferring"
        self._thread: threading.Thread | None = None

    def start(self):
        """Pause interrupted writers and resume work that never started."""
        if self._probe_worker:
            self._probe_worker.warm()
        self._stop.clear()
        with self.db.user_db() as conn:
            conn.execute(
                "UPDATE local_copy_jobs SET state='paused',failure='interrupted',generation=generation+1,"
                "updated_at=? WHERE state IN ('copying','checking','indexing')", (utc_now_iso(),),
            )

        # A restart invalidates an old writer. Only its owned scratch space
        # can be discarded. No connection to the cloud is resumed.
        with self.db.user_db() as conn:
            pending = [r[0] for r in conn.execute(
                "SELECT job_id FROM local_copy_jobs WHERE state='cancelled' AND failure='cancel_cleanup'"
            )]
        for job_id in pending:
            self._finish_cancel(job_id)
        with self.db.user_db() as conn:
            pending_queue = conn.execute("SELECT 1 FROM local_copy_jobs WHERE state IN ('queued','planned') LIMIT 1").fetchone()
        if pending_queue:
            self._wake()

    def close(self):
        self._stop.set()
        if self._probe_worker:
            self._probe_worker.close()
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
            if lib["provider"] == "local":
                try:
                    lib["root_grant"] = mounted.grant_for(self.ctx.plugins, lib["root_path"])
                except CopyIssue:
                    lib["blocked"] = True
                if lib.get("root_grant"):
                    lib["cloud"] = True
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

    def _entry(self, src: dict, libraries: dict, targets: dict, admin: bool, owner=None):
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
        grant = lib.get("root_grant") if lib else None
        backup = False
        if admin and kind in ("link", "mounted"):
            paired = lib and mounted.CONFIG_KEY in lib["config"]
            if grant or (lib and lib.get("blocked")):
                if (grant and not paired and owner == grant.owner and lib["read_only"]
                        and kind == "mounted" and src["provider"] == "local"):
                    try:
                        mounted.request_fields(src, lib)
                    except CopyIssue:
                        pass
                    else:
                        backup = True
                        provider = self.ctx.plugins.mounted_root_provider(grant)
            elif paired:
                if kind == "mounted":
                    provider = mounted.resolve(self.ctx.plugins, lib, owner)
                    if provider is not None:
                        try:
                            mounted.request_fields(src, lib)
                        except CopyIssue:
                            provider = None
            elif kind == "link":
                provider = self.ctx.plugins.media_export_provider(src["library_key"], src["stream_ref"])
            if not online or not lib or not src["file_path"] or not lib["root_path"]:
                reason = "source"
            elif lib.get("blocked") or (grant and not backup) or (paired and not provider):
                reason = "export_unavailable"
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
                      method=("专用取回" if isinstance(provider, mounted.MountedExport) or backup
                              else "普通挂载复制" if kind == "mounted" and not grant and not lib.get("blocked") and mounted.CONFIG_KEY not in lib["config"]
                              else "完整原片链接" if provider and kind == "link" else ""),
                      reason=ISSUES.get(reason, ""),
                      choice=stamp(_choice(src, lib, provider), sorted(_target_stamp(targets[k]) for k in choices))
                      if choices else "", target_keys=choices, same_cut_ids=[])
        if choices and isinstance(provider, mounted.MountedExport):
            result["choice"] = mounted.CHOICE_PREFIX + result["choice"]
            result["status_text"] = "由已配对服务取回 · 只保存当前文件"
        if choices and backup:
            result["status_text"] = "默认专用取回" if provider else "专用取回暂不可用"
            result["mount_choice"] = mounted.MANUAL_PREFIX + stamp(
                _choice(src, lib, None), lib["id"], grant.owner, grant.plugin_id, grant.revision, grant.digest,
                sorted(_target_stamp(targets[k]) for k in choices))
            if not provider:
                result.update(can_save=False, choice="", reason=ISSUES["export_unavailable"])
        return result, provider

    def _sample_copy(self, job, done, total, *, precision="bytes", interval_seconds=0,
                     rate_bps=None, phase="transferring"):
        now = time.monotonic()
        key = (job["job_id"], job["generation"], total)
        with self._sample_lock:
            rows = self._samples
            if not interval_seconds and (precision == "percent" or phase != "transferring"):
                rows.clear()
                interval_seconds = 8
            if (key != self._sample_key or precision != self._precision or phase != self._phase or
                    (rows and (done < rows[-1][1] or now - rows[-1][0] > max(6, interval_seconds * 4)))):
                rows.clear()
            self._sample_key, self._precision, self._interval = key, precision, interval_seconds
            self._phase, self._remote_rate = phase, rate_bps
            window = 10 if not interval_seconds else max(90, 6 * interval_seconds)
            while rows and now - rows[0][0] > window:
                rows.popleft()
            rows.append((now, done))

    def _pace(self, job):
        done, total = job["bytes_done"], job["bytes_total"]
        key = (job["job_id"], job["generation"], total)
        result = dict(rate_bps=None, eta_seconds=None)
        if job["state"] not in ("copying", "checking"):
            return result
        with self._sample_lock:
            if key != self._sample_key or not self._samples:
                return result
            step, precision, phase = self._interval, self._precision, self._phase
            start, previous = self._samples[0]
            end, recent = self._samples[-1]
            rate = self._remote_rate
        if job["state"] == "checking" and (phase != "transferring" or not step or done >= total):
            return result
        remote = bool(step)
        if remote:
            result.update(phase=phase, interval_seconds=step, rate_kind="waiting")
        if phase in ("verifying", "waiting_review"):
            return result
        if time.monotonic() - end > max(4, step * 3):
            if remote:
                result["rate_kind"] = "stale"
            return result
        if recent != done or (total and done >= total):
            return result
        elapsed = end - start
        estimated = precision == "percent" and rate is None
        if not rate:
            if elapsed < (20 if estimated else 1.2):
                return result
            if done <= previous:
                if remote and elapsed >= max(30, step * 3):
                    result["rate_kind"] = "unchanged"
                return result
            # Do not turn a single one-percent jump into an instantaneous rate.
            if estimated and done - previous < max(1, total // 50 - 1):
                return result
            rate = int((done - previous) / elapsed)
        if rate:
            result.update(rate_bps=rate, rate_kind="estimate" if estimated else "measured",
                          eta_seconds=((total - done + rate - 1) // rate if total > done else None))
        return result

    def _copy_pace(self, job):
        data = self._pace(job)
        return data["rate_bps"], data["eta_seconds"]

    def _snapshot_job(self, row, targets, entries=None) -> dict:
        job = dict(row)
        if job.get("observed") == "missing":
            job.update(state="missing", failure="missing")
        info = self._public(job, targets, entries)
        if job["state"] == "missing":
            why = job.get("absence") or "unverified"
            label, message = UNAVAILABLE[why]
            manifest = _json(job["manifest_json"])
            allow = bool(job["local_source_id"] and (not manifest.get("mounted_request") or manifest.get("verified")))
            info.update(status_text=label, message=message, absence=why,
                        can_forget=allow and why in ("library_removed", "source_removed", "not_found"))
        if job["job_id"] in self._pausing and job["state"] == "copying":
            info.update(pausing=True, can_pause=False, message="正在等当前一小段写完。")
        elif job["state"] in ("copying", "checking"):
            info.update(self._pace(job))
            if info.get("phase"):
                info["status_text"] = {"receiving": "正在取回", "verifying": "正在校验取回文件", "waiting_review": "等待核对原任务",
                                       "transferring": "正在保存到本地"}[info["phase"]]
        if job["state"] in ("checking", "indexing", "copying"):
            stage = _json(job["manifest_json"]).get("stage")
            if stage in ("transferring", "checking", "probe", "indexing"):
                info["phase"] = stage
                info["status_text"], info["message"] = {
                    "transferring": ("写入本地", "已取回，正在写入目标磁盘。"),
                    "checking": ("核对文件内容", "正在逐块核对本地副本，完成后还需验证可播放性。"),
                    "probe": ("检查播放", "正在检查音视频信息和首尾画面。"),
                    "indexing": ("确认入库", "正在核对目标和片源关联，入库后才能播放。"),
                }[stage]
                info.update(rate_bps=None, eta_seconds=None)
                if stage == "checking":
                    info["checked_bytes"] = _json(job["manifest_json"]).get("checked_bytes", 0)
            elif info.get("phase") == "waiting_review":
                info["message"] = "读取进度中断，正在核对原任务，不会再次提交。"
        return info

    def _queue_snapshot(self, conn, visible, params, targets, totals) -> dict:
        # The current job stays visible even when the user searches history.
        # Work only on this account's rows, never inspect the source mount.
        current = conn.execute(
            visible + "SELECT * FROM visible WHERE observed IN ('copying','checking','indexing') "
            "ORDER BY seq LIMIT 1", params,
        ).fetchone()
        titles = conn.execute(
            visible + "SELECT title, item_id FROM visible WHERE observed IN ('queued','planned') "
            "ORDER BY seq LIMIT 3", params,
        )
        review = conn.execute(
            visible + "SELECT count(*) FROM visible WHERE observed='failed' AND failure IN (?,?,?)",
            (*params, *REVIEW_CODES)).fetchone()[0]
        return {
            **({"review": review} if review else {}),
            "current": self._snapshot_job(current, targets) if current else None,
            "waiting": totals.get("queued", 0) + totals.get("planned", 0),
            "paused": totals.get("paused", 0),
            "failed": totals.get("failed", 0) + totals.get("missing", 0) - review,
            "next_titles": [row[0] or f"作品 #{row[1]}" for row in titles],
        }

    @staticmethod
    def _absence(catalog, checks, allowed=None):
        # No filesystem access. A missing catalog row does not prove file deletion.
        keys = {r[0] for r in catalog.execute("SELECT library_key FROM libraries")}
        known = {r[0]: r for r in catalog.execute(
            "SELECT s.id,s.item_id,s.library_key,s.is_online,s.file_size,p.bytes,o.missing_at "
            "FROM catalog_sources s LEFT JOIN local_copy_proofs p ON p.local_source_id=s.id "
            "LEFT JOIN source_observations o ON o.source_id=s.id "
            "WHERE s.id IN (SELECT value FROM json_each(?))",
            (json.dumps([x[1] for x in checks if x[1]]),))}
        missing = {}
        for iid, sid, job_id, key in checks:
            row = known.get(sid)
            if allowed is not None and key not in allowed:
                reason = "restricted"
            elif key not in keys:
                reason = "library_removed"
            elif not row:
                reason = "source_removed"
            elif row[1] != iid or row[2] != key or row[4] != row[5]:
                reason = "unverified"
            elif not row[3]:
                reason = "not_found" if row[6] else "offline"
            else:
                continue
            missing[job_id] = reason
        return missing

    def forget(self, owner, job_id, generation, allowed=None):
        """Dismiss orphaned history while preserving the receipt and destination identity."""
        self._authorise(owner)
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=? AND generation=? AND state='ready'",
                (job_id, owner, generation)).fetchone()
            if not row or row["failure"] or not row["local_source_id"] or _json(row["manifest_json"]).get("history_hidden"):
                raise CopyIssue("changed")
            manifest = _json(row["manifest_json"])
            if manifest.get("mounted_request") and not manifest.get("verified"):
                raise CopyIssue("export_review")
            with self.db.catalog_db() as catalog:
                catalog.execute("BEGIN")
                cases = [(row["item_id"], row["local_source_id"], job_id, row["target_key"])]
                if self._absence(catalog, cases, allowed).get(job_id) not in ("library_removed","source_removed","not_found"):
                    raise CopyIssue("changed")
                conn.execute("UPDATE local_copy_jobs SET manifest_json=json_set(manifest_json,'$.history_hidden',1),"
                             "generation=generation+1 WHERE job_id=? AND user_id=? AND generation=? AND state='ready'",
                             (job_id, owner, generation))
        return {"ok": True}

    def visible_jobs(self, conn, user_id, item_id=0, q="", allowed=None, job_ids=None):
        """The same ownership and on-disk proof for the manager and the small activity view."""
        scope = "user_id=?" + (" AND item_id=?" if item_id else "")
        scope += " AND NOT (state='ready' AND COALESCE(json_extract(manifest_json,'$.history_hidden'),0)=1)"
        scope += " AND NOT (state IN ('failed','cancelled') AND json_valid(manifest_json) AND COALESCE(json_extract(manifest_json,'$.attention_hidden'),0)=1)"
        scope_args = [user_id, item_id] if item_id else [user_id]
        if job_ids is not None:
            scope += " AND local_copy_jobs.job_id IN (SELECT value FROM json_each(?))"
            scope_args.append(json.dumps(job_ids))
        needle = "" if item_id else q.strip().lower()
        checks = conn.execute(
            "SELECT item_id,local_source_id,job_id,target_key FROM local_copy_jobs WHERE " + scope
            + ("" if needle else " AND state='ready'"), scope_args,
        ).fetchall()
        missing = {}
        hits = []
        if checks:
            with self.db.catalog_db() as cat:
                missing = self._absence(cat, checks, allowed)
                if needle:
                    hits = [r[0] for r in cat.execute(
                        "SELECT id FROM catalog_items WHERE id IN (SELECT value FROM json_each(?)) "
                        "AND (instr(lower(number),?) OR instr(lower(title),?))",
                        (json.dumps(sorted({r[0] for r in checks})), needle, needle),
                    )]
        sql = (
            "WITH absent AS (SELECT key AS ref,value AS absence FROM json_each(?)), "
            "visible AS (SELECT local_copy_jobs.rowid AS seq,local_copy_jobs.*,absence,"
            "CASE WHEN state='ready' AND absence IS NOT NULL THEN 'missing' ELSE state END AS observed "
            "FROM local_copy_jobs LEFT JOIN absent ON job_id=ref WHERE " + scope
        )
        args = [json.dumps(missing), *scope_args]
        return sql, args, hits

    def list(self, user_id: int, item_id: int, *, admin: bool, allowed=None, bucket="recent", offset=0, q="") -> dict:
        if item_id > 0:
            from server.ingest.inventory import heal_item_offline_sources
            heal_item_offline_sources(self.ctx, int(item_id))
        libs = self._libraries()
        targets = self._targets(libs) if admin else {}
        sources = self._sources(item_id, allowed) if item_id else []
        entries = {s["id"]: self._entry(s, libs, targets, admin, user_id)[0] for s in sources}
        if admin:
            parts = part_fields(sources)
            for src in sources:
                entries[src["id"]].update(
                    filename=source_filename(src["file_path"])[:240] if src["file_path"] else "",
                    **parts.get(src["id"], {}),
                )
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
                if not origin["target_keys"]:
                    origin["can_save"] = False
                    origin.pop("mount_choice", None)
                    origin["reason"] = ("本地库已有从此来源保存的副本。" if available else ISSUES["missing"])

        jobs = []
        queue = None
        counts = {"all": 0, "active": 0, "attention": 0, "ready": 0}
        more = False
        if admin:
            with self.db.user_db() as conn:
                # Reconcile local availability *before* counts and pagination. Keep a single
                # read snapshot, and only fetch full manifests for this user's current page.
                conn.execute("BEGIN")
                sql, args, hits = self.visible_jobs(conn, user_id, item_id, q, allowed)
                needle = "" if item_id else q.strip().lower()
                if not item_id:
                    # Only a still-visible, verified copy supersedes a cancellation.
                    # Apply before search and paging so a label cannot revive old cards.
                    sql += """ AND (state!='cancelled' OR NOT EXISTS (
                        SELECT 1 FROM local_copy_jobs newer
                        WHERE newer.user_id=local_copy_jobs.user_id AND newer.item_id=local_copy_jobs.item_id
                        AND newer.state='ready' AND COALESCE(json_extract(newer.manifest_json,'$.history_hidden'),0)=0
                        AND (newer.updated_at,newer.rowid)>(local_copy_jobs.updated_at,local_copy_jobs.rowid)
                        AND (newer.source_id=local_copy_jobs.source_id OR newer.target_key=local_copy_jobs.target_key)
                        AND NOT EXISTS (SELECT 1 FROM absent WHERE ref=newer.job_id)
                    ))"""
                    visible = sql + ") "
                    totals = dict(conn.execute(visible + "SELECT observed,count(*) FROM visible GROUP BY observed", args))
                    queue = self._queue_snapshot(conn, visible, args, targets, totals)
                if needle:
                    sql += (" AND (instr(lower(title),?) OR instr(lower(label),?) OR instr(lower(target_name),?)"
                            " OR item_id IN (SELECT value FROM json_each(?)))")
                    args.extend([needle] * 3 + [json.dumps(hits)])
                sql += ") "
                if not item_id:
                    filtered = conn.execute(
                        sql + "SELECT observed,count(*) FROM visible GROUP BY observed", args
                    ) if needle else totals.items()
                    for state, n in filtered:
                        counts["all"] += n
                        if state != "cancelled":
                            counts["active" if state in ACTIVE else "ready" if state == "ready" else "attention"] += n
                sql += "SELECT * FROM visible"
                if not item_id:
                    sql += {
                        "active": " WHERE observed IN ('queued','planned','copying','checking','indexing')",
                        "attention": " WHERE observed IN ('failed','paused','missing')",
                        "ready": " WHERE observed='ready'",
                    }.get(bucket, "")
                sql += " ORDER BY observed IN ('copying','checking','indexing') DESC,observed IN ('queued','planned') DESC,"
                # Match the worker's first-in order. Finished rows stay newest first.
                sql += "CASE WHEN observed IN ('queued','planned') THEN seq END ASC,updated_at DESC,seq DESC"
                if not item_id:
                    sql += " LIMIT 101 OFFSET ?"
                    args.append(offset)
                rows = [dict(r) for r in conn.execute(sql, args)]
                if not item_id and len(rows) > 100:
                    more = True
                    rows.pop()
            jobs = [self._snapshot_job(r, targets, entries if item_id else None) for r in rows]
            if not item_id and queue is not None:
                # Flutter navigates by canonical key. IDs may be
                # reassigned after removal, so require a matching source as well.
                shown = jobs + ([queue["current"]] if queue["current"] else [])
                if shown:
                    ids = {src for j in shown for src in (j["source_id"], j["local_source_id"]) if src}
                    with self.db.catalog_db() as cat:
                        keys = {(r[0], r[1]): r[2] for r in cat.execute(
                            "SELECT s.item_id,s.id,i.canonical_key FROM catalog_sources s "
                            "JOIN catalog_items i ON i.id=s.item_id "
                            "WHERE s.id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(ids)),)
                        )}
                    for j in shown:
                        j["canonical_key"] = (keys.get((j["item_id"], j["source_id"])) or
                                              keys.get((j["item_id"], j["local_source_id"])) or "")
        with self.db.user_db() as conn:
            failed_count = conn.execute("SELECT count(*) FROM local_copy_jobs WHERE user_id=? AND state='failed' "
                                        "AND (NOT json_valid(manifest_json) OR COALESCE(json_extract(manifest_json,'$.attention_hidden'),0)=0)", (user_id,)).fetchone()[0] if admin else 0
        return {"item_id": item_id, "sources": list(entries.values()), "can_manage": admin,
                "failed_local_copy_count": failed_count,
                **({"queue": queue, "batch_history_supported": True} if queue is not None else {}),
                "counts": counts, "has_more": more,
                "targets": [{"library_key": k, "name": _display(v["name"])} for k, v in targets.items()], "jobs": jobs}

    def candidates(self, query: str, *, owner=None) -> list[dict]:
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
                grant = libs[key].get("root_grant")
                if libs[key].get("blocked") or (grant and (grant.owner != owner or r["is_strm"]
                        or not libs[key]["read_only"] or mounted.CONFIG_KEY in libs[key]["config"])):
                    continue
                if mounted.CONFIG_KEY in libs[key]["config"] and (r["is_strm"] or not mounted.resolve(
                        self.ctx.plugins, libs[key], owner)):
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
        if state == "planned":
            out["state"] = "queued"
        retry = state in ("failed", "paused")
        valid_target = targets is None or (
            job["target_key"] in targets and job["identity"] == stamp(
                job["item_id"], job["source_id"], _target_stamp(targets[job["target_key"]])
            )
        )
        if not valid_target:
            retry = False
        if entries is not None and not _json(job["manifest_json"]).get("verified"):
            source = entries.get(job["source_id"]) or {}
            if not valid_choice(source, job["choice"]):
                retry = False
        manifest = _json(job["manifest_json"])
        verified = bool(manifest.get("verified"))
        linked = bool(manifest.get("mounted_request"))
        if linked and state in ("ready", "paused", "failed"):
            timing = public_timing(manifest.get("timing"))
            if timing:
                out["timing"] = timing
        prefix = manifest.get("prefix") or {}
        offset = int(prefix.get("bytes", 0)) if state in ("paused", "failed") else 0
        issue = ISSUES.get(job["failure"], "")
        if linked and state == "copying":
            issue = "配对服务正在取回。暂停只停止本次接收，外部任务可能继续。"
        if linked and job["failure"] in ISSUES:
            out["failure"] = job["failure"]
        if state in ("paused", "failed") and verified and job["failure"] not in ("missing", "index"):
            issue += " 继续只核对已经保存的文件。"
        if state in ("paused", "failed") and not verified:
            out["bytes_done"] = job["bytes_done"] if linked else offset
            if linked and job["failure"] in ("export_unavailable", "export_wait"):
                issue = "暂时无法读取取回进度。外部任务可能仍在继续，保留上次进度。"
            if linked:
                if job["failure"] == "paused":
                    issue = "原件未动。"
                issue += " 继续时将自动核对进度。" if job["failure"] in ("export_unavailable", "export_wait") else " 已暂停本次接收，可随时继续保存。"
            elif offset:
                issue += " 继续前会核对来源和断点。超过 24 小时或暂存已满时可能需从头复制。"
            elif state == "paused" and job["failure"] == "interrupted":
                issue += " 没有可用断点，本次需从头复制。"
        if state == "cancelled" and linked:
            if job["failure"] == "cancelled":
                issue = "已取消本地保存。"
            issue += " 云端原件保留，可随时重新保存到本地。"
        paired = job.get("choice", "").startswith(mounted.CHOICE_PREFIX)
        # Older clients use checking for both the local write and verification.
        # The manifest and generation change atomically at the real boundary.
        writing = (state == "checking" and paired and linked and manifest.get("stage") == "transferring")
        if writing:
            issue = "正在写入本地。取消只阻止本地入库，外部任务可能仍在继续。"
        elif not issue and state in ("checking", "indexing"):
            issue = "正在核验完整副本，此时不能取消。"
        # Preserve the legacy transport enum and retry contract. The outcome
        # distinguishes uncertain handoffs from a proven transfer failure.
        label = LABELS[state]
        if needs_review(job):
            label = "待核对原任务"
            out.update(outcome="review")
            issue = ("暂时读不到取回结果，外部任务可能仍在继续。请核对原任务，勿重新提交。"
                     if linked else ISSUES[job["failure"]])
        elif verified and state == "failed":
            label = "本地文件待核对"
            out.update(outcome="local_check")
        return {**out, "status_text": label, "message": issue, "updated_at": job["updated_at"],
                "can_cancel": bool((writing or state in ("queued", "planned", "copying", "paused", "failed"))
                                   and not verified and not job["local_source_id"] and job["identity"] != job["job_id"]),
                "can_unlock": bool(linked and state in ("cancelled", "failed", "paused")
                                   and job["failure"] != "cancel_cleanup" and not verified
                                   and not job["local_source_id"] and job["identity"] != job["job_id"]),
                "cancel_pending": job["failure"] == "cancel_cleanup",
                "generation": job.get("generation", 1), "remote_active": paired or linked,
                "method": job.get("method") or ("专用取回" if paired else ""),
                "can_pause": state in ("copying", "queued", "planned"), "resume_bytes": offset,
                "verify_only": (verified or linked) and state in ("paused", "failed"),
                "can_discard": bool(valid_target and not linked and state in ("paused", "failed") and not verified and not job["local_source_id"]
                                    and job["identity"] != job["job_id"]),
                "can_retry": retry, "local_source_id": job["local_source_id"] if state == "ready" else None}

    def _authorise(self, owner: int) -> None:
        with self.db.user_db() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0",
                                (owner,)).fetchone():
                raise CopyIssue("permission")

    def clear_failed(self, owner: int) -> dict:
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_disabled=0", (owner,)).fetchone():
                raise CopyIssue("permission")
            cur = conn.execute("UPDATE local_copy_jobs SET manifest_json=json_set(CASE WHEN json_valid(manifest_json) THEN manifest_json ELSE json_object('original_invalid_manifest',manifest_json) END,'$.attention_hidden',1), "
                               "generation=generation+1 WHERE user_id=? AND state='failed' "
                               "AND (NOT json_valid(manifest_json) OR COALESCE(json_extract(manifest_json,'$.attention_hidden'),0)=0)", (owner,))
        return {"ok": True, "cleared": cur.rowcount}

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
        entry, provider = self._entry(src, libs, targets, True, job["user_id"])
        if not local_only:
            if job["choice"].startswith(mounted.CHOICE_PREFIX) and not isinstance(provider, mounted.MountedExport):
                raise CopyIssue("export_unavailable")
            if not valid_choice(entry, job["choice"]) or job["target_key"] not in entry["target_keys"]:
                raise CopyIssue("changed")
            if job["choice"] == entry.get("mount_choice"):
                provider = None
        return src, libs[src["library_key"]], target, provider, identity

    @staticmethod
    def reserved_bytes(conn, key):
        return conn.execute(
            "SELECT coalesce(sum(max(0,bytes_total-bytes_done)),0) FROM local_copy_jobs "
            "WHERE target_key=? AND state IN ('planned','queued','copying','checking','indexing')", (key,)
        ).fetchone()[0]

    def available_space(self, owner: int, key: str) -> int:
        """On-demand estimate for one eligible target, never probe the source."""
        self._authorise(owner)
        target = self._targets(self._libraries()).get(key)
        if not target:
            raise CopyIssue("target")
        dest = self._root(target)
        with self.db.user_db() as conn:
            pending = self.reserved_bytes(conn, key)
        return max(0, shutil.disk_usage(dest).free - files.HEADROOM - pending)

    def submit(self, owner: int, item_id: int, source_id: int, target_key: str, choice: str) -> dict:
        job = dict(job_id=uuid.uuid4().hex, user_id=owner, item_id=item_id, source_id=source_id,
                   target_key=target_key, choice=choice)
        src, _, target, _, identity = self._resolve(job)
        with self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            result = self._enqueue(conn, job, src, target, identity)
        self._wake()
        return result

    @staticmethod
    def _held_sources(conn, source_ids):
        """One snapshot inside the caller's write transaction, including batch selections."""
        held = {}
        for sid, identity, choice, closing in conn.execute(
            "SELECT source_id,identity,choice,(state='cancelled' AND failure='cancel_cleanup') "
            "FROM local_copy_jobs WHERE state!='ready' "
            "AND (identity!=job_id OR (state='cancelled' AND failure='cancel_cleanup')) "
            "AND source_id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(source_ids)),),
        ):
            held.setdefault(sid, []).append((identity, closing or choice.startswith(mounted.CHOICE_PREFIX)))
        return held

    def _enqueue(self, conn, job, src, target, identity, *, batch=False, held=None):
        now = utc_now_iso()
        owner, item_id, choice = job["user_id"], job["item_id"], job["choice"]
        # A pending handoff owns its request ID across retries, target changes
        # and restarts. Never replace it with a fresh remote submission.
        if held is None:
            held = self._held_sources(conn, (job["source_id"],))
        if any(other != identity and (reserved or choice.startswith(mounted.CHOICE_PREFIX))
               for other, reserved in held.get(job["source_id"], ())):
            raise CopyIssue("busy")
        row = conn.execute("SELECT * FROM local_copy_jobs WHERE identity=?", (identity,)).fetchone()
        if row:
            if _json(row["manifest_json"]).get("history_hidden"):
                raise CopyIssue("missing")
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
            if row["state"] == "cancelled":
                raise CopyIssue("export_review" if _json(row["manifest_json"]).get("mounted_request") else "busy")
            if row["state"] not in ("paused", "failed") or row["choice"] == choice:
                return self._public(dict(row))
            if _json(row["manifest_json"]).get("mounted_request"):
                raise CopyIssue("export_review")
            if _json(row["manifest_json"]).get("verified"):
                raise CopyIssue("index")
            # A changed origin needs fresh consent and a fresh job, not a replay.
            conn.execute("UPDATE local_copy_jobs SET identity=job_id WHERE job_id=?", (row["job_id"],))
        if choice.startswith(mounted.CHOICE_PREFIX):
            # Only check the explicit target. Never stat the remote pathname.
            folder = src["number"] or src["canonical_key"]
            name = Path(src["file_path"]).name
            if folder and name and Path(folder).name == folder and folder not in (".", ".."):
                root = self._root(target)
                previous = root / folder
                try:
                    previous.lstat()
                except FileNotFoundError:
                    pass
                else:
                    files.confined(root, previous, directory=True)
                    for old in (previous / name, previous / ("." + name + ".avera_transfer.part")):
                        try:
                            old.lstat()
                        except FileNotFoundError:
                            continue
                        raise CopyIssue("legacy_copy")
        queue = self._queue_slot(conn, batch)
        number, title = _display(src["number"]), _display(src["title"])
        if number and number.lower() not in title.lower():
            title = " · ".join(filter(None, [number, title]))
        job.update(identity=identity, title=title,
                   method="专用取回" if choice.startswith(mounted.CHOICE_PREFIX) else
                   "完整原片链接" if src["is_strm"] else "普通挂载复制",
                   label=_source_label(src), target_name=_display(target["name"]),
                   state=queue, bytes_done=0, bytes_total=0 if src["is_strm"] else src["file_size"],
                   failure="", manifest_json="{}", created_at=now, updated_at=now, local_source_id=None, generation=1)
        conn.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,"
                     "label,title,target_name,state,bytes_total,created_at,updated_at,method) VALUES"
                     "(:job_id,:identity,:user_id,:item_id,:source_id,:target_key,:choice,:label,:title,"
                     ":target_name,:state,:bytes_total,:created_at,:updated_at,:method)", job)
        return self._public(job)

    @staticmethod
    def _queue_slot(conn, batch: bool) -> str:
        n, buffered = conn.execute(
            "SELECT count(*),count(CASE WHEN state='planned' THEN 1 END) FROM local_copy_jobs "
            "WHERE state IN ('queued','copying','checking','indexing','planned')"
        ).fetchone()
        if n - buffered < MAX_PENDING:
            return "queued"
        if batch and buffered < MAX_PLANNED:
            return "planned"
        raise CopyIssue("busy")

    def pause(self, owner: int, job_id: str, *, generation=None) -> dict:
        """A running writer owns the checkpoint and acknowledges at a block boundary."""
        self._authorise(owner)
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
            if not row:
                raise CopyIssue("permission")
            job = dict(row)
            if generation is not None and job["generation"] != generation:
                raise CopyIssue("changed")
            if job["state"] in ("queued", "planned"):
                conn.execute("UPDATE local_copy_jobs SET state='paused',failure='paused',updated_at=?,"
                             "generation=generation+1 WHERE job_id=?", (utc_now_iso(), job_id))
                job.update(state="paused", failure="paused", generation=job["generation"] + 1)
            elif job["state"] == "copying":
                self._pausing.add(job_id)
                return {**self._public(job), "pausing": True, "message": "正在等当前一小段写完。"}
            return self._public(job)

    def cancel(self, owner: int, job_id: str, *, generation: int) -> dict:
        """Invalidate the writer before acknowledging. Do not wait on a blocked remote read."""
        self._authorise(owner)
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
            if not row:
                raise CopyIssue("permission")
            job = dict(row)
            if job["state"] == "cancelled":
                return self._public(job)
            if job["generation"] != generation:
                raise CopyIssue("changed")
            if not self._public(job)["can_cancel"]:
                raise CopyIssue("busy")
            # BEGIN IMMEDIATE serialises the phase check with the start of verification.
            running = job["state"] in ("copying", "checking")
            # Once cancelled, neither that writer nor a stale retry can publish.
            updated = conn.execute(
                "UPDATE local_copy_jobs SET generation=generation+1,state='cancelled',failure='cancel_cleanup',"
                "updated_at=? WHERE user_id=? AND job_id=? AND generation=? AND state=? RETURNING *",
                (utc_now_iso(), owner, job_id, generation, job["state"]),
            ).fetchone()
            if not updated:
                raise CopyIssue("changed")
            if running:
                self._pausing.discard(job_id)
                self._cancelling.add(job_id)
        if not running:
            self._finish_cancel(job_id)
        with self.db.user_db() as conn:
            current = conn.execute("SELECT * FROM local_copy_jobs WHERE user_id=? AND job_id=?", (owner,job_id)).fetchone()
        return self._public(dict(current or updated))

    def _finish_cancel(self, job_id):
        """Only after the worker relinquishes its stream. Never touch a remote path or a published directory."""
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND state='cancelled' "
                               "AND failure='cancel_cleanup' AND local_source_id IS NULL", (job_id,)).fetchone()
            if not row:
                return
            job = dict(row)
            manifest = _json(job["manifest_json"])
            try:
                target = self._targets(self._libraries()).get(job["target_key"])
                if (not target or manifest.get("verified") or
                        job["identity"] != stamp(job["item_id"], job["source_id"], _target_stamp(target))):
                    raise CopyIssue("target")
                stage, final = _paths(self._root(target), job)
                if final.exists() or final.is_symlink() or stage.is_symlink():
                    raise CopyIssue("conflict")
                if stage.exists():
                    self._clear_partial(stage, job)
            except (OSError, ValueError, CopyIssue):
                conn.execute("UPDATE local_copy_jobs SET failure='cancel_review',updated_at=? WHERE job_id=?",
                             (utc_now_iso(), job_id))
                return
            # An external handoff may already have been accepted. Retain its
            # job identity permanently instead of allowing a duplicate request.
            linked = bool(manifest.get("mounted_request"))
            conn.execute(
                "UPDATE local_copy_jobs SET identity=?,manifest_json=?,bytes_done=0,failure='cancelled',"
                "updated_at=? WHERE job_id=?",
                (job["identity"] if linked else job_id, json.dumps({"mounted_request": True} if linked else {}),
                 utc_now_iso(), job_id),
            )
            conn.execute(
                "DELETE FROM local_copy_jobs WHERE job_id IN (SELECT job_id FROM local_copy_jobs "
                "WHERE state='cancelled' AND failure='cancelled' AND identity=job_id AND user_id=? "
                "ORDER BY updated_at DESC,rowid DESC LIMIT -1 OFFSET ?)", (job["user_id"], MAX_FAILED),
            )

    def unlock(self, owner: int, job_id: str, *, generation: int) -> dict:
        self._authorise(owner)
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
            if not row:
                raise CopyIssue("permission")
            job = dict(row)
            if job["generation"] != generation:
                raise CopyIssue("changed")
            if (not self._public(job)["can_unlock"] or job_id in self._cancelling
                    or job_id in self._closing_reads or job["failure"] == "cancel_cleanup"):
                raise CopyIssue("busy")
            target = self._targets(self._libraries()).get(job["target_key"])
            if not target:
                raise CopyIssue("target")
            if job["identity"] != stamp(job["item_id"], job["source_id"], _target_stamp(target)):
                raise CopyIssue("changed")
            try:
                stage, final = _paths(self._root(target), job)
                if final.exists() or final.is_symlink() or stage.is_symlink():
                    raise CopyIssue("conflict")
                if stage.exists():
                    self._clear_partial(stage, job)
            except (OSError, ValueError):
                raise CopyIssue("target") from None
            manifest = _json(job["manifest_json"])
            manifest["unlocked"] = True
            row = conn.execute(
                "UPDATE local_copy_jobs SET identity=job_id,manifest_json=?,generation=generation+1,updated_at=? "
                "WHERE job_id=? RETURNING *", (json.dumps(manifest), utc_now_iso(), job_id),
            ).fetchone()
        return self._public(dict(row))

    def discard(self, owner: int, job_id: str) -> dict:
        """Discard only a job's unfinished scratch copy. Published files are never eligible."""
        self._authorise(owner)
        with self._lock, self.db.user_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
            if not row:
                raise CopyIssue("permission")
            job = dict(row)
            if _json(job["manifest_json"]).get("mounted_request"):
                raise CopyIssue("export_review")
            if (job["state"] not in ("paused", "failed") or job["local_source_id"]
                    or _json(job["manifest_json"]).get("verified")):
                raise CopyIssue("busy")
            target = self._targets(self._libraries()).get(job["target_key"])
            if not target:
                raise CopyIssue("target")
            if job["identity"] != stamp(job["item_id"], job["source_id"], _target_stamp(target)):
                raise CopyIssue("changed")
            try:
                stage, final = _paths(self._root(target), job)
                if final.exists() or final.is_symlink():
                    raise CopyIssue("conflict")
                if stage.exists():
                    self._clear_partial(stage, job)
            except (OSError, ValueError):
                raise CopyIssue("target") from None
            conn.execute("DELETE FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner))
        return {"ok": True}

    def retry(self, owner: int, job_id: str, *, generation=None) -> dict:
        with self.db.user_db() as conn:
            row = conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=? AND user_id=?", (job_id, owner)).fetchone()
        if not row:
            raise CopyIssue("permission")
        job = dict(row)
        if generation is not None and job["generation"] != generation:
            raise CopyIssue("changed")
        if job["state"] == "cancelled":
            raise CopyIssue("changed")
        if job["state"] in ACTIVE:
            return self._public(job)
        if _json(job["manifest_json"]).get("history_hidden"):
            raise CopyIssue("changed")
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
            conn.execute("BEGIN IMMEDIATE")
            slot = self._queue_slot(conn, True)
            conn.execute("UPDATE local_copy_jobs SET state=?,failure='',generation=generation+1,"
                         "bytes_done=CASE WHEN ? THEN bytes_done ELSE 0 END,updated_at=? "
                         "WHERE job_id=? AND user_id=? AND generation=? AND state=?",
                         (slot, local_only or bool(_json(job["manifest_json"]).get("prefix")), utc_now_iso(),
                           job_id, owner, job["generation"], job["state"]))
            new = dict(conn.execute("SELECT * FROM local_copy_jobs WHERE job_id=?", (job_id,)).fetchone())
        self._wake()
        return self._public(new)

    def _wake(self):
        with self._lock:
            if self._stop.is_set() or self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._drain, daemon=True, name="manual-local-copy")
            self._thread.start()

    def _read_closed(self, job_id):
        try:
            self._finish_cancel(job_id)
        finally:
            with self._lock:
                self._closing_reads.discard(job_id)
                self._wake()

    def _drain(self):
        while not self._stop.is_set():
            with self._lock:
                # Bound the number of outstanding kernel reads even across repeated cancellations.
                if len(self._closing_reads) >= 2:
                    self._thread = None
                    return
                with self.db.user_db() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "UPDATE local_copy_jobs SET state='queued' WHERE job_id=("
                        " SELECT job_id FROM local_copy_jobs WHERE state='planned' ORDER BY rowid LIMIT 1"
                        ") AND (SELECT count(*) FROM local_copy_jobs WHERE state IN "
                        "('queued','copying','checking','indexing')) < ?", (MAX_PENDING,),
                    )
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
                self._update(job, state="paused" if code in ("interrupted", "paused") else "failed", failure=code)
                log.info("Local save stopped: %s", code)
                if _json(job["manifest_json"]).get("prefix"):
                    try:
                        self.maintain()
                    except Exception:
                        log.warning("Scratch cleanup deferred to daily maintenance.")
            finally:
                with self._lock:
                    self._pausing.discard(job["job_id"])
                    cancelled = job["job_id"] in self._cancelling
                    self._cancelling.discard(job["job_id"])
                if cancelled:
                    pending = job.get("_read_close")
                    if pending is None or pending.done():
                        self._finish_cancel(job["job_id"])
                    else:
                        with self._lock:
                            self._closing_reads.add(job["job_id"])
                        pending.add_done_callback(lambda _, jid=job["job_id"]: self._read_closed(jid))
                with self._sample_lock:
                    self._samples.clear()
                    self._sample_key = None

    def _update(self, job: dict, **changes):
        timing = job.get("_timing")
        if timing:
            original = _json(changes.get("manifest_json", job["manifest_json"]))
            if original.get("mounted_request"):
                original["timing"] = timing.snapshot()
                changes["manifest_json"] = json.dumps(original)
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

    def _inspect(self, movie):
        if self._probe_worker:
            return self._probe_worker.verify(files.verify_video, movie)
        return files.verify_video(movie)

    def _run(self, job: dict) -> None:
        record = _json(job["manifest_json"])
        verified = bool(record.get("verified"))
        src, lib, target, provider, _ = self._resolve(job, local_only=verified)
        root = self._root(target)
        stage, final = _paths(root, job)
        last_check = last_update = 0.0

        def checked_folder(folder):
            start = time.monotonic()
            previous = start

            def read_progress(done):
                nonlocal previous
                at = time.monotonic()
                if at - previous >= 3:
                    previous = at
                    state = _json(job["manifest_json"])
                    state.update(stage="checking", checked_bytes=done)
                    self._update(job, manifest_json=json.dumps(state))

            if not record.get("name") or Path(record["name"]).name != record["name"]:
                raise CopyIssue("changed")
            expected = files.stable_identity(files.confined(folder, folder / record["name"]))
            movie = files.verify_folder(folder, record, check, on_read=read_progress)
            if expected != files.stable_identity(movie):
                raise CopyIssue("changed")
            if "_timing" in job:
                job["_timing"].measured("readback_ms", start)
            return movie, expected

        def check(force=False):
            nonlocal last_check
            if self._stop.is_set():
                raise CopyIssue("interrupted")
            with self._lock:
                if job["job_id"] in self._cancelling:
                    raise CopyIssue("cancelled")
                if job["job_id"] in self._pausing:
                    raise CopyIssue("paused")
            if force or time.monotonic() - last_check > 1:
                since = time.monotonic()
                current, _, dest, plugin, _ = self._resolve(job, local_only=verified)
                if self._root(dest) != root or current["item_id"] != src["item_id"]:
                    raise CopyIssue("changed")
                if not verified and plugin is not provider:
                    raise CopyIssue("provider")
                last_check = time.monotonic()
                if "_timing" in job:
                    job["_timing"].measured("recheck_ms", since)

        def progress(done, total, **sample):
            nonlocal last_update
            if "_timing" in job:
                job["_timing"].step(sample.get("phase", "receiving"), done=done,
                                    interval=sample.get("interval_seconds", 0),
                                    precision=sample.get("precision", "percent"))
            if done == 0 or sample.get("phase", "transferring") != self._phase or time.monotonic() - last_update >= .6:
                self._update(job, bytes_done=done, bytes_total=total)
                self._sample_copy(job, done, total, **sample)
                last_update = time.monotonic()

        check(True)
        if verified:
            if record.get("mounted_request"):
                job["_timing"] = TransferTiming()
                job["_timing"].step("checking")
            self._update(job, state="indexing", manifest_json=json.dumps(dict(record, stage="checking")))
            if not final.exists():
                if not stage.exists():
                    raise CopyIssue("missing")
                staged, prior = checked_folder(files.confined(root, stage, directory=True))
                if record.get("probe_pending"):
                    started = time.monotonic()
                    job["_probe"] = self._inspect(staged)
                    if files.stable_identity(staged) != prior:
                        raise CopyIssue("changed")
                    if "_timing" in job:
                        job["_timing"].measured("index_probe_ms", started)
                    record.pop("probe_pending")
                check(True)
                if final.exists():
                    raise CopyIssue("conflict")
                stage.rename(final)
                movie = files.confined(files.confined(root, final, directory=True), final / record["name"])
                if files.stable_identity(movie) != prior:
                    raise CopyIssue("changed")
            else:
                _, prior = checked_folder(files.confined(root, final, directory=True))
            job["_checked"] = prior
            if "_timing" in job:
                job["_timing"].step("indexing")
            self._update(job, manifest_json=json.dumps(dict(record, stage="indexing")))
        else:
            if final.exists():
                raise CopyIssue("conflict")
            paired = isinstance(provider, mounted.MountedExport)
            if paired:
                # The pair describes a remote object. Resolving the mount, even
                # just for a sidecar or a resume checkpoint, can transfer it.
                source, origin_root = Path(src["file_path"]), Path(lib["root_path"])
                if src["file_size"] > MAX_TRANSFER_BYTES:
                    raise CopyIssue("capacity")
            else:
                # Refuse an impossible copy before accessing the mounted file. The
                # actual stream is checked again after its length is known.
                files.verify_space(root, job["bytes_total"] - job["bytes_done"])
                base = self.ctx.resolve_local_media_path(lib["root_path"])
                source = files.confined(base, self.ctx.resolve_local_media_path(src["file_path"]))
                origin_root = base.resolve(strict=True)
            if root.is_relative_to(origin_root) or origin_root.is_relative_to(root):
                raise CopyIssue("target")
            resume = record.get("prefix") if not paired and not src["is_strm"] else None
            if resume:
                if not stage.exists():
                    # A scratch file can have expired or been removed independently.
                    self._update(job, manifest_json="{}", bytes_done=0)
                    raise CopyIssue("expired")
                self._clear_partial(stage, job, preserve=resume)
            else:
                if stage.exists():
                    self._clear_partial(stage, job)
                stage.mkdir(mode=0o700)
            preserve = False
            try:
                if not resume:
                    (stage / ".avera-awaiting-index").write_text(job["job_id"], encoding="ascii")

                written_at = 0.0

                def local_write(done, total):
                    nonlocal written_at
                    now = time.monotonic()
                    if now - written_at >= 1 and done < total:
                        self._update(job, bytes_done=done, bytes_total=total)
                        written_at = now

                def checkpoint(prefix):
                    self._update(job, manifest_json=json.dumps({"prefix": prefix}),
                                 bytes_done=prefix["bytes"], bytes_total=prefix["size"])

                def interruptible(chunks):
                    def cancelled():
                        with self._lock:
                            return job["job_id"] in self._cancelling

                    def defer(closed):
                        job["_read_close"] = closed

                    return files.cancellable_blocks(chunks, cancelled, defer)

                reader = interruptible if not paired and not src["is_strm"] else None
                check()
                if paired:
                    job["_timing"] = TransferTiming()
                    self._update(job, manifest_json=json.dumps({"mounted_request": True}))
                    stream = mounted.open_stream(provider, src, lib, job, check, progress)
                elif src["is_strm"]:
                    if (not provider or source.suffix.lower() != ".strm"
                            or read_reference(source) != src["stream_ref"]):
                        raise CopyIssue("changed")
                    stream = provider.open_export(library_key=src["library_key"], source_id=src["id"],
                                                  canonical_key=src["canonical_key"], url=src["stream_ref"])
                else:
                    stream = files.mounted_file(source)
                with stream as export:
                    if paired:
                        job["_timing"].step("transferring")
                        self._update(job, state="checking", bytes_done=0, bytes_total=src["file_size"],
                                     manifest_json=json.dumps({"mounted_request": True, "stage": "transferring"}))
                    elif not src["is_strm"]:
                        previous = _json(src["media_info_json"]).get("mount_stamp_ns")
                        if ((src["file_size"] and export["size_bytes"] != src["file_size"])
                                or previous and str(previous) != export["revision"]):
                            raise CopyIssue("changed")
                        # A legacy mount without a recorded revision can be saved, but
                        # its old playhead is not evidence of an identical timeline.
                        if not previous:
                            export["same_cut"] = False
                    clip = source.stem if "://" not in source.stem else src["canonical_key"]
                    record = files.receive(
                        stage, clip, export, check, local_write if paired else progress, MAX_TRANSFER_BYTES,
                        source=source if not paired and not src["is_strm"] else None,
                        resume=resume, checkpoint=checkpoint if not paired and not src["is_strm"] else None,
                        mount_reader=reader,
                    )
                received_identity = record.pop("_identity")
                if paired:
                    job["_timing"].step("checking")
                check(True)
                if not paired:
                    files.copy_companions(source, stage, record, check, mount_reader=reader)
                self._update(job, state="checking", bytes_done=record["bytes"], bytes_total=record["bytes"],
                             manifest_json=json.dumps(dict(_json(job["manifest_json"]), stage="checking")))
                movie = files.confined(stage, stage / record["name"])
                prior = files.stable_identity(movie)
                if prior != received_identity:
                    raise CopyIssue("changed")
                if prior[2] != record["bytes"]:
                    raise CopyIssue("incomplete")
                state = _json(job["manifest_json"])
                self._update(job, manifest_json=json.dumps(dict(state, stage="probe")))
                start = time.monotonic()
                try:
                    info = self._inspect(movie)
                except CopyIssue as exc:
                    if str(exc) == "probe_wait" and paired and files.stable_identity(movie) == prior:
                        check(True)
                        job["_timing"].measured("probe_ms", start)
                        # Keep the file hidden until a full readback and decode succeed.
                        record.update(origin_revision=_revision(src), verified=True, mounted_request=True,
                                      probe_pending=True, stage="probe")
                        self._update(job, manifest_json=json.dumps(record))
                    raise
                if files.stable_identity(movie) != prior:
                    raise CopyIssue("changed")
                # Ephemeral only. A new attempt must read back and probe its own file.
                job["_checked"] = prior
                job["_probe"] = info
                if paired:
                    job["_timing"].measured("probe_ms", start)
                check(True)
                if src["is_strm"] and read_reference(source) != src["stream_ref"]:
                    raise CopyIssue("changed")
                if final.exists():
                    raise CopyIssue("conflict")
                if paired:
                    record["mounted_request"] = True
                    job["_timing"].step("indexing")
                record.update(origin_revision=_revision(src), verified=True, stage="indexing")
                self._update(job, state="indexing", manifest_json=json.dumps(record))
                start = time.monotonic()
                stage.rename(final)
                movie = files.confined(files.confined(root, final, directory=True), final / record["name"])
                if files.stable_identity(movie) != prior:
                    raise CopyIssue("changed")
                if paired:
                    job["_timing"].measured("rename_ms", start)
            except (OSError, CopyIssue) as exc:
                # Unfinished mount transfers can resume only from a durable prefix.
                # A provider stream has no implicit seek or resume contract.
                prefix = _json(job["manifest_json"]).get("prefix")
                if prefix and (isinstance(exc, OSError) or str(exc) in ("interrupted", "paused", "space")):
                    preserve = True
                    self._update(job, bytes_done=prefix["bytes"])
                raise
            finally:
                if not preserve and stage.exists() and not _json(job["manifest_json"]).get("verified"):
                    self._clear_partial(stage, job)
                    marker = '{"mounted_request": true}' if paired else "{}"
                    self._update(job, manifest_json=marker, bytes_done=job["bytes_done"] if paired else 0)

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
        expected = job.get("_checked")
        if not expected or files.stable_identity(movie) != expected:
            raise CopyIssue("changed")
        timing = job.get("_timing")
        info = job.get("_probe")
        if not info or not expected[1]:
            start = time.monotonic()
            info = self._inspect(movie)
            if timing:
                timing.measured("index_probe_ms", start)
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
        start = time.monotonic()
        oshash = compute_oshash(movie)
        if timing:
            timing.measured("fingerprint_ms", start)
        self._authorise(job["user_id"])
        start = time.monotonic()
        with self.db.catalog_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if timing:
                timing.measured("db_wait_ms", start)
            start = time.monotonic()
            if files.stable_identity(movie) != expected:
                raise CopyIssue("changed")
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
            if files.stable_identity(movie) != expected:
                raise CopyIssue("changed")
        if timing:
            timing.measured("db_write_ms", start)
        marker = final / ".avera-awaiting-index"
        if (files.regular(marker) and marker.stat().st_size == 32
                and marker.read_bytes() == job["job_id"].encode("ascii")):
            journal = final / ".avera-staged"
            if files.regular(journal):
                journal.unlink()
            marker.unlink()
        return sid

    @staticmethod
    def _clear_partial(stage: Path, job: dict, *, preserve: dict | None = None) -> None:
        """Remove only files this job recorded as its own in the hidden scratch directory."""
        marker, journal = stage / ".avera-awaiting-index", stage / ".avera-staged"
        if (stage.name != ".avera-incoming-" + job["job_id"] or not files.regular(stage, directory=True)
                or not files.regular(marker) or marker.stat().st_size != 32
                or marker.read_bytes() != job["job_id"].encode("ascii")):
            raise CopyIssue("conflict")
        names = []
        if files.regular(journal):
            if journal.stat().st_size > 128 * 1024 or journal.stat().st_nlink != 1:
                raise CopyIssue("conflict")
            for line in journal.read_text("utf-8").splitlines():
                name = json.loads(line)
                if (not isinstance(name, str) or not name or Path(name).name != name or name in (".", "..")
                        or name.startswith(".avera-") or ":" in name or name in names):
                    raise CopyIssue("conflict")
                names.append(name)
        if preserve and (not names or preserve["name"] != names[0]):
            raise CopyIssue("conflict")
        extra = {f for f in stage.iterdir() if f not in (marker, journal)}
        if not extra.issubset({stage / name for name in names}) or not all(files.regular(f) for f in extra):
            raise CopyIssue("conflict")
        for name in names[1 if preserve else 0:]:
            f = stage / name
            if f in extra:
                f.unlink()
        if preserve:
            if len(names) > 1:
                journal.write_text(json.dumps(names[0]) + "\n", encoding="utf-8")
            return
        if files.regular(journal):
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
                "SELECT *, (unixepoch(updated_at) < unixepoch('now')-?) AS expired "
                "FROM local_copy_jobs WHERE state IN ('failed','paused') ORDER BY updated_at DESC, rowid DESC",
                (TEMP_MAX_AGE,),
            )]
        removed = kept = retained_bytes = 0
        for n, job in enumerate(jobs):
            manifest = _json(job["manifest_json"])
            prefix = manifest.get("prefix")
            if not job["expired"]:
                if not prefix:
                    continue
                size = int(prefix["bytes"])
                if kept < MAX_PREFIXES and retained_bytes + size <= MAX_TRANSFER_BYTES:
                    kept += 1
                    retained_bytes += size
                    continue
            target = targets.get(job["target_key"])
            if not target or (job["identity"] != job["job_id"] and job["identity"] != stamp(
                    job["item_id"], job["source_id"], _target_stamp(target))):
                continue
            verified = bool(manifest.get("verified"))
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
                        removed += 1
                    if verified or _json(job["manifest_json"]).get("prefix"):
                        marker = '{"mounted_request": true}' if manifest.get("mounted_request") else "{}"
                        conn.execute("UPDATE local_copy_jobs SET manifest_json=?,failure='expired',"
                                     "bytes_done=0 WHERE job_id=?", (marker, job["job_id"]))
                    if (n >= MAX_FAILED and job["expired"] and job["state"] == "failed" and not verified
                            and not manifest.get("mounted_request")):
                        conn.execute("DELETE FROM local_copy_jobs WHERE job_id=?", (job["job_id"],))
            except (OSError, ValueError, CopyIssue):
                continue
        return removed
