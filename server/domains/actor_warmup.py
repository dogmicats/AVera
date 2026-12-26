"""One durable, bounded queue for explicit portrait requests and idle suggestions.

No media paths, picture data or model inputs in the queue. The sampler resolves
each work against the current local library and the cloud guard on every turn.
"""
from __future__ import annotations

from collections import Counter
import json
import re
import logging
import threading
import time
from pathlib import Path

from server.media.live_portrait import cleanup_interrupted_encodes, get_live_portrait_path

_LOG = logging.getLogger(__name__)
_KEY = "actor_preview_queue_v1"
LANES = ("covers", "portraits", "photos", "creators")
OPEN = {"pending", "running", "paused"}
MAX_JOBS = 48
RECENT = 24


def revision(assets: Path, aid: int) -> int:
    try:
        p = get_live_portrait_path(assets, aid)
        return p.stat().st_mtime_ns if p else 0
    except OSError:
        return 0


_SKIP_LABELS = {
    "unstable": "所在的片段无法持续看清本人",
    "absent": "没检测到人脸", "unclear": "脸部不够清晰或完整",
    "identity": "没能与原头像匹配", "group": "同框时无法单独确认本人",
}


def _window(raw):
    if not isinstance(raw, dict):
        return None
    ids = raw.get("ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 12
            or not all(type(i) is int and i > 0 for i in ids)
            or type(raw.get("offset")) is not int or not 0 <= raw["offset"] < 24
            or type(raw.get("turns")) is not int or not 0 <= raw["turns"] < 3):
        return None
    encoded = raw.get("encoded", 0)
    if type(encoded) is not int or not 0 <= encoded < 3:
        return None
    window = {"ids": ids, "offset": raw["offset"], "turns": raw["turns"], "encoded": encoded}
    if "basis" in raw:
        points = raw.get("points")
        if (not isinstance(raw["basis"], str) or not re.fullmatch(r"[0-9a-f]{64}", raw["basis"])
                or not isinstance(points, list) or len(points) != len(ids)):
            return None
        for row in points:
            if not isinstance(row, list) or len(row) > 12 or any(
                    type(t) is not int or not 0 <= t <= 7*86400*1000 for t in row):
                return None
        window.update(basis=raw["basis"], points=points)
    return window


def _analysis(raw):
    allowed = ("frame_new", "frame_reused", "preview_new", "preview_reused",
               "stills", "sheets", "prioritized", "uncached", "preview_missing",
               "nearby", "tracking", "encoded")
    if not isinstance(raw, dict):
        return {}
    return {k: min(raw[k], 1_000_000) for k in allowed if type(raw.get(k)) is int and raw[k] > 0}


def _counts(raw):
    if not isinstance(raw, dict):
        return {}
    return {k: n for k, n in raw.items() if k in _SKIP_LABELS and type(n) is int and 0 < n <= 24000}


def message(job):
    n = len(job.get("visited", ()))
    count = f"已抽看 {n} 部本地作品" if n else "正在准备本地画面"
    if job.get("frames"):
        count += f" · {job['frames']} 个画面"
    state = job["state"]
    if state == "running":
        return count + "，可以离开页面。"
    if state == "pending":
        if job.get("busy"):
            return (count + "。" if n else "") + "正在为播放或其他任务让路，空闲后自动继续。"
        if job.get("window"):
            return count + "，空闲时会接着看这批作品。"
        if job.get("tried") or job.get("round"):
            return count + "，会自动换一批画面继续找。"
        return "已加入制作队列，可以离开页面。"
    if state == "paused":
        return "已暂停，继续时保留已检查的进度。"
    if state == "ready":
        return "动态肖像已就绪。"
    if state == "changed":
        return "已经有更新的肖像，已保留你的选择。"
    if state == "stopped":
        return "本次制作已停止，原头像保留。"
    if state == "miss":
        if not n:
            return "暂时读不到可用画面。可以先播放本地作品，或继续用原头像。"
        if job.get("still_only"):
            return count + "，没能在整段画面里持续看清本人。已保留原头像，可以换一批画面。"
        counts = _counts(job.get("skips"))
        if counts:
            if len(counts) == 1 and sum(counts.values()) == job.get("frames"):
                return f"{count}，都{_SKIP_LABELS[next(iter(counts))]}。已保留原头像，可以换一批画面。"
            ranked = sorted(counts, key=counts.get, reverse=True)[:2]
            detail = "，".join(f"{counts[k]} 个画面{_SKIP_LABELS[k]}" for k in ranked)
            return f"{count}。其中 {detail}。已保留原头像，可以换一批画面。"
        return count + "。这批画面里暂时没选到合适的片段，已保留原头像，可以换一批画面。"
    return job.get("error") or "暂时无法制作，原头像保留。可稍后重试。"


class ActorWarmup:
    def __init__(self, db, assets: Path, generate, *, interval: float = 2.):
        self.db, self.assets, self.generate = db, assets, generate
        self.interval = interval
        from server.media.portrait_storage import Conflict, recover
        try:
            recover(db, assets / "live_portraits")
        except (OSError, Conflict, ValueError):
            _LOG.warning("动态肖像的上次保存未能核实，请检查缓存目录。已保留原有文件。")
        cleanup_interrupted_encodes(assets)
        self._gate = threading.Condition()
        self._thread: threading.Thread | None = None
        self._active = 0
        self._cancel = threading.Event()
        self._closed = False
        self._lanes = {key: threading.Event() for key in LANES}
        self._jobs: dict[int, dict] = {}
        self._activity: dict[str, dict] = {}
        self._disabled = False
        self.is_playing = lambda: False
        with db.user_db() as conn:
            row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (_KEY,)).fetchone()
        if row:
            try:
                data = json.loads(row[0])
                for lane in data.get("paused", []):
                    if lane in self._lanes:
                        self._lanes[lane].set()
                for j in data.get("jobs", [])[:MAX_JOBS+RECENT]:
                    if not isinstance(j, dict) or not isinstance(j.get("actor_id"), int) or j["actor_id"] <= 0:
                        continue
                    if not all(isinstance(j.get(k), (int, float)) for k in
                               ("updated", "before", "ready_at", "frames", "round", "errors")):
                        continue
                    if not all(isinstance(j.get(k), list) and all(type(v) is int for v in j[k])
                               for k in ("tried", "visited")) or not all(
                            type(j.get(k)) is bool for k in ("auto", "regenerate")):
                        continue
                    if j.get("state") not in OPEN | {"ready", "stopped", "changed", "miss", "error"}:
                        continue
                    if j["state"] == "running":
                        j["state"] = "pending"
                    j["ready_at"] = min(time.time()+60., j["ready_at"])
                    if j["state"] in OPEN and sum(k["state"] in OPEN for k in self._jobs.values()) >= MAX_JOBS:
                        continue
                    j["visited"] = j["visited"][:500]
                    previous = j.get("previous_works")
                    if previous is not None and (
                            not isinstance(previous, list) or len(previous) > 500
                            or any(type(v) is not int or v <= 0 for v in previous)):
                        j.pop("previous_works")
                        j.pop("avatar_revision", None)
                    j["tried"] = j["tried"][:500]
                    j["skips"] = _counts(j.get("skips"))
                    j["window"] = _window(j.get("window"))
                    j["analysis"] = _analysis(j.get("analysis"))
                    self._jobs[j["actor_id"]] = j
            except (TypeError, ValueError, AttributeError, KeyError):
                _LOG.warning("无法完整读取肖像制作进度，已保留原头像。")

    def _save(self) -> None:
        active = [r for r in self._jobs.values() if r["state"] in OPEN]
        finished = sorted((r for r in self._jobs.values() if r["state"] not in OPEN),
                          key=lambda r: r["updated"], reverse=True)[:RECENT]
        for old in finished:
            old["tried"] = []
            old.pop("window", None)
            if len(old["visited"]) > 500:
                old["visited"] = old["visited"][:500]
        self._jobs = {j["actor_id"]: j for j in active+finished}
        state = dict(jobs=list(self._jobs.values()), paused=[k for k, flag in self._lanes.items() if flag.is_set()])
        with self.db.user_db() as conn:
            conn.execute(
                "INSERT INTO app_settings(key,value_json,updated_at) VALUES (?,?,strftime('%Y-%m-%dT%H:%M:%SZ','now')) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                (_KEY, json.dumps(state, ensure_ascii=False, separators=(',', ':'))),
            )

    def lane_stop(self, lane):
        return self._lanes[lane]

    def paused(self, lane: str) -> bool:
        return self._lanes[lane].is_set()

    def set_paused(self, lane: str, paused: bool) -> None:
        with self._gate:
            flag = self._lanes[lane]
            flag.set() if paused else flag.clear()
            if lane == "portraits" and self._jobs.get(self._active, {}).get("auto") and paused:
                self._cancel.set()
            self._save()
            self.start()

    def activity(self, lane: str, **state) -> None:
        with self._gate:
            self._activity[lane] = dict(state, updated=int(time.time()))

    def _public(self, job, *, details=False):
        if not job:
            return {"state": "idle", "message": ""}
        data = {k: job[k] for k in ("actor_id", "state", "updated", "auto", "frames")}
        if data["state"] == "ready" and not revision(self.assets, data["actor_id"]):
            return {"state": "idle", "message": ""}
        if data["auto"] and (self.paused("portraits") or self._disabled) and data["state"] in OPEN:
            data["state"] = "paused"
        if details:
            data["analysis"] = {**_analysis(job.get("analysis")), **_counts(job.get("skips"))}
            reason = job.get("reason", "")
            if data["state"] == "error" and not reason:
                # Old jobs recorded the human-facing reason only.
                text = job.get("error") or ""
                if text.startswith("缺少可核对身份的头像"):
                    reason = "no_reference"
                elif text.startswith("肖像空间不足"):
                    reason = "storage"
            if data["state"] == "miss" and job.get("still_only"):
                reason = "no_motion"
            data["reason"] = reason if data["state"] not in OPEN | {"stopped"} and reason in {
                "cached", "generated", "changed", "gone", "permission", "storage", "no_reference",
                "ffmpeg_missing", "detector_unavailable", "no_files", "no_match", "no_motion",
                "exhausted", "no_frames",
            } else ""
        return dict(data, checked=len(job["visited"]), message=message({**job, **data}))

    def get(self, aid: int):
        with self._gate:
            return self._public(self._jobs.get(aid))

    def recent(self, since):
        with self._gate:
            return {aid for aid, j in self._jobs.items() if j["updated"] >= since or j["state"] in OPEN}

    @staticmethod
    def _can_reconsider(job):
        return bool(job and job["auto"] and not job["regenerate"]
                    and isinstance(job.get("avatar_revision"), str)
                    and re.fullmatch(r"(?:[a-f0-9]{64})?", job["avatar_revision"])
                    and (job["state"] == "miss" or
                         (job["state"] == "error" and job.get("reason") == "no_reference")))

    def waiting_for_material(self):
        with self._gate:
            return {aid for aid, job in self._jobs.items() if self._can_reconsider(job)}

    def reconsider(self, aid, avatar, works):
        """Return the finished attempt and previously checked works to exclude.

        This is a scheduling hint, never evidence of a person's identity. An
        unverified upload, changed bio or an unrelated job cannot wake a scan.
        """
        with self._gate:
            job = self._jobs.get(aid)
            if not self._can_reconsider(job):
                return None
            if avatar and avatar != job["avatar_revision"]:
                return job["updated"], set()
            seen = set(job["visited"]).union(job.get("previous_works", ()))
            if (job["state"] == "miss" and len(seen) == job.get("work_count")
                    and seen and len(seen) < 500 and seen < works):
                return job["updated"], seen
            return None

    def forget(self, aid):
        with self._gate:
            if self._active == aid:
                self._cancel.set()
            if self._jobs.pop(aid, None) is not None:
                self._save()

    def overview(self):
        with self._gate:
            jobs = sorted(self._jobs.values(), key=lambda j: (j["state"] not in OPEN, j["auto"], -j["updated"]))
            return dict(lanes={lane: dict(**self._activity.get(lane, {}), paused=self.paused(lane))
                               for lane in LANES}, jobs=[p for j in jobs if (p := self._public(j, details=True))["state"] != "idle"],
                        scheduled=not self._disabled)

    def preempt_auto(self) -> bool:
        with self._gate:
            if self._active and self._jobs.get(self._active, {}).get("auto"):
                self._cancel.set()
                return True
            return False

    def enqueue(self, aid: int, *, regenerate=False, automatic=False, requester=None,
                avatar_revision=None, works=frozenset(), reconsider=None):
        with self._gate:
            if self._closed:
                return dict(state="error", message="服务正在重启，原头像已保留，请稍后重试。")
            if not automatic and self._active and self._active != aid and self._jobs.get(self._active, {}).get("auto"):
                self._cancel.set()
            job = self._jobs.get(aid)
            if reconsider is not None and (
                not automatic or self.reconsider(aid, avatar_revision, works) != reconsider
            ):
                return self._public(job)
            if job and job["state"] in OPEN:
                if not automatic:
                    if job["auto"] and requester is not None:
                        job["requester"] = requester
                    job.update(auto=False, ready_at=time.time(), busy=False, regenerate=bool(regenerate or job["regenerate"]))
                    if job["state"] == "paused":
                        job["state"] = "pending"
                    self._save()
                    self.start()
                return self._public(job)
            if automatic and (self._disabled or self.paused("portraits")
                              or (job and reconsider is None and time.time()-job["updated"] < 86400)):
                return self._public(job)
            open_jobs = [j for j in self._jobs.values() if j["state"] in OPEN]
            if len(open_jobs) >= (MAX_JOBS // 2 if automatic else MAX_JOBS):
                return dict(state="full", message="制作队列已满。可先在预热管理里处理排队的任务。")
            now = time.time()
            job = dict(actor_id=aid, state="pending", auto=automatic, updated=now, ready_at=now,
                       regenerate=bool(regenerate), before=revision(self.assets, aid), frames=0, visited=[],
                       tried=[], round=0, busy=False, errors=0)
            if requester is not None:
                job["requester"] = requester
            if automatic and avatar_revision is not None:
                job.update(avatar_revision=avatar_revision, work_count=len(works))
                if reconsider is not None and reconsider[1]:
                    job["previous_works"] = sorted(reconsider[1])
            self._jobs[aid] = job
            self._save()
            self.start()
            return self._public(job)

    def control(self, aid: int, action: str, *, requester=None):
        with self._gate:
            job = self._jobs.get(aid)
            if job and job["state"] in OPEN:
                if action in ("pause", "stop"):
                    job["state"] = "paused" if action == "pause" else "stopped"
                    if self._active == aid:
                        self._cancel.set()
                elif action == "resume" and job["state"] != "running":
                    if job["auto"] and requester is not None:
                        job["requester"] = requester
                    job.update(state="pending", ready_at=time.time(), auto=False, busy=False)
                job["updated"] = time.time()
                self._save()
                self.start()
            return self._public(job)

    def resume(self, *, allow_automatic: bool):
        with self._gate:
            self._closed = False
            self._disabled = not allow_automatic
            self.start()

    def start(self):
        with self._gate:
            if not self._closed and any(j["state"] == "pending" for j in self._jobs.values()):
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._run, name="avera-portraits", daemon=True)
                    self._thread.start()
            self._gate.notify_all()

    def close(self):
        with self._gate:
            self._closed = True
            self._cancel.set()
            self._gate.notify_all()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=6.)

    def _run(self):
        while True:
            with self._gate:
                if self._closed:
                    return
                pending = [j for j in self._jobs.values() if j["state"] == "pending" and
                           not (j["auto"] and (self.paused("portraits") or self._disabled))]
                if not pending:
                    self._thread = None
                    return
                now = time.time()
                ready = [j for j in pending if j["ready_at"] <= now]
                if not ready:
                    self._gate.wait(timeout=min(30., min(j["ready_at"] for j in pending)-now))
                    continue
                job = min(ready, key=lambda j: (j["auto"], j["ready_at"]))
                aid = job["actor_id"]
                self._active = aid
                self._cancel = threading.Event()
                job.update(state="running", busy=False, updated=now)
                self._save()
            try:
                self._step(aid, job, self._cancel)
            except Exception:
                _LOG.warning("肖像预热暂未完成，保留已有结果。")
                with self._gate:
                    if job["state"] == "running":
                        job["errors"] += 1
                        job.update(state="pending" if job["errors"] < 3 else "error",
                                   ready_at=time.time()+max(self.interval, 5.))
            finally:
                with self._gate:
                    self._active = 0
                    if job["state"] == "running":
                        job["state"] = "pending"
                    job["updated"] = time.time()
                    self._save()
                    if not self._closed:
                        self._gate.wait(timeout=self.interval)

    def _step(self, aid, job, cancel):
        usage = Counter(_analysis(job.get("analysis")))

        def sampled(iid, decoded):
            with self._gate:
                if self._jobs.get(aid) is not job or cancel.is_set():
                    return
                job["analysis"] = _analysis(usage)
                fresh = iid not in job["tried"]
                if fresh and len(job["tried"]) < 500:
                    job["tried"].append(iid)
                if decoded:
                    job["frames"] += 1
                    if iid not in job["visited"] and len(job["visited"]) < 500:
                        job["visited"].append(iid)
                if fresh or (decoded and job["frames"] % 4 == 0):
                    self._save()

        def checkpoint(cursor):
            # Persist with the next progress update, pause or shutdown. If a
            # probe is interrupted, resume that moment, not the next title.
            with self._gate:
                if self._jobs.get(aid) is job and not cancel.is_set() and (saved := _window(cursor)):
                    job["window"] = saved

        previous_n = len(job["tried"])
        window = _window(job.get("window"))
        exclude = set(job["tried"]).union(job.get("previous_works", ()))
        if window:
            exclude.difference_update(window["ids"])
        if self.is_playing():
            result = {"busy": True}
        elif revision(self.assets, aid) != job["before"]:
            result = {"reason": "changed"}
        else:
            result = self.generate(aid, regenerate=job["regenerate"], exclude=exclude, automatic=job["auto"],
                                   **({"sample_window": window} if window else {}),
                                   sampled=sampled, checkpoint=checkpoint, stop=cancel, expected=job["before"],
                                   yielding=self.is_playing, analysis=usage, requester=job.get("requester"))
        with self._gate:
            if self._jobs.get(aid) is not job:
                return
            why = result.get("reason")
            job["analysis"] = _analysis(usage)
            if job["state"] != "running":
                return
            if not cancel.is_set():
                counts = _counts(job.get("skips"))
                for key, value in _counts(result.get("skips")).items():
                    counts[key] = min(counts.get(key, 0) + value, 24000)
                job["skips"] = counts
            job["reason"] = why if why in {
                "changed", "storage", "no_files", "ffmpeg_missing", "detector_unavailable",
                "no_reference", "permission", "no_frames", "no_match", "no_motion", "exhausted", "gone",
            } else ""
            if result.get("ok"):
                job["reason"] = "cached" if result.get("cached") else "generated"
                job["state"] = "ready"
            elif cancel.is_set():
                return
            elif why == "changed":
                job["state"] = "changed"
            elif result.get("busy"):
                # An encoder may become busy after it found a good frame.
                # Give the interrupted titles another chance, same seed.
                del job["tried"][previous_n:]
                job.update(busy=True, ready_at=time.time()+max(10., self.interval))
            elif why == "more_samples" and _window(result.get("window")):
                job.update(window=_window(result["window"]), errors=0, ready_at=time.time()+self.interval)
            elif why in ("exhausted", "no_motion", "no_match", "no_frames"):
                job.pop("window", None)
                if why == "no_motion":
                    job["still_only"] = True
                if why != "exhausted" and not window and len(job["tried"]) == previous_n:
                    job["errors"] += 1
                    if job["errors"] >= 3:
                        job["state"] = "miss"
                        return
                else:
                    job["errors"] = 0
                if why == "exhausted" or len(job["tried"]) >= 500:
                    max_rounds = 2 if len(job["tried"]) == 1 and job["frames"] < 36 else 1
                    if job["round"] < max_rounds and job["tried"]:
                        job.update(round=job["round"] + 1, tried=[])
                    else:
                        job["state"] = "miss"
                job["ready_at"] = time.time()+self.interval
            else:
                reason = {
                    "permission": "片库权限有变化，已停止制作并保留原头像。请确认有权查看本地作品。",
                    "storage": "肖像空间不足，已保留原头像。可请管理员在“图片与章节”检查容量。",
                    "ffmpeg_missing": "服务器缺少视频工具。请在管理页检查安装，原头像已保留。",
                    "detector_unavailable": "人脸检测暂不可用。请在管理页检查安装，原头像已保留。",
                    "no_files": "暂时读不到本地作品，原头像已保留。可在作品入库后再试。",
                    "no_reference": "缺少可核对身份的头像，先保留原图。可以在播放时手选。",
                    "gone": "这位演员的资料已经变动，请刷新列表。",
                }.get(why, "暂时无法制作，原头像已保留。请检查影片能否播放后再试。")
                job.update(state="error", error=reason)
