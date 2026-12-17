"""Bounded, per-service generation. Losing a reader must never replay a paid call."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

Progress = Callable[..., None]
Write = Callable[[Progress], dict]


@dataclass
class _Job:
    key: str
    style: str
    owner: int
    ticket: str = field(default_factory=lambda: uuid.uuid4().hex)
    done: int = 0
    total: int = 0
    preview: dict | None = None
    finished: float | None = None
    result: dict | None = None

    def status(self) -> dict:
        if self.result is not None:
            return self.result
        out = {"ok": True, "pending": True, "job_id": self.ticket, "style": self.style,
               "written": self.done, "total": self.total, "pages": []}
        if self.preview:
            out["story_title"] = str(self.preview.get("story_title") or "")
            out["epigraph"] = str(self.preview.get("epigraph") or "")
            out["reading"] = str(self.preview.get("reading") or "")
            out["pages"] = list(self.preview.get("pages") or [])
        return out


class StoryJobs:
    """Only a bounded receipt may persist. Never replay paid work on restart."""

    def __init__(self) -> None:
        self.receipts = None
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}

    def _prune(self) -> None:
        cutoff = time.monotonic() - 600
        for ticket, job in list(self._jobs.items()):
            if job.finished is not None and (job.finished < cutoff or len(self._jobs) >= 48):
                del self._jobs[ticket]

    def poll(self, ticket: str, key: str, owner: int) -> dict:
        with self._lock:
            self._prune()
            job = self._jobs.get(ticket)
            if job is not None and job.key == key and job.owner == owner:
                return job.status()
        return {"ok": False, "detail": "写作进度已失效。请重新打开查看已保存的小说，没有自动重试。"}

    def start(self, key: str, style: str, owner: int, write: Write, *, one_per_reader: bool = False) -> dict:
        with self._lock:
            self._prune()
            running = [v for v in self._jobs.values() if v.finished is None]
            for job in running:
                if (key, style) == (job.key, job.style):
                    if job.owner == owner:
                        return job.status()
                    return {"ok": False, "detail": "这一版正在写作，完成后请重新打开阅读。"}
                if one_per_reader and (job.key, job.owner) == (key, owner):
                    return {"ok": False, "detail": "正在写这一稿的另一章，等它写完再切换。"}
            if len(running) >= 4:
                return {"ok": False, "detail": "正在写其他小说。请稍后再试，本次尚未开始。"}
            new_job = _Job(key, style, owner)
            if self.receipts is not None and not self.receipts.begin(new_job):
                return {"ok": False, "detail": "暂时无法保存写作进度，本次未调用模型。请检查服务存储空间。"}
            self._jobs[new_job.ticket] = new_job
            try:
                threading.Thread(target=self._run, args=(new_job, write), name="story-writer", daemon=True).start()
            except RuntimeError:
                del self._jobs[new_job.ticket]
                if self.receipts is not None:
                    self.receipts.finish(new_job, {})
                return {"ok": False, "detail": "暂时无法开始写作。可以先读已保存的版本。"}
            return new_job.status()

    def _run(self, job: _Job, write: Write) -> None:
        def progress(done: int, total: int, *, preview: dict | None = None) -> None:
            with self._lock:
                job.done, job.total = done, total
                if preview is not None:
                    job.preview = preview
            if self.receipts is not None:
                self.receipts.progress(job)

        saved = {}
        try:
            result = write(progress)
            saved = result
            if result.get("novelized"):
                # Return the current edition, never a stale private snapshot after a swap.
                result = {"ok": True, "reopen": result["style"], "cached": result.get("cached", False),
                          "warning": result.get("warning"), "rewrite_failed": result.get("rewrite_failed", False)}
        except Exception:
            result = {"ok": False, "detail": "写作被中断。请重新打开已保存的版本，没有自动重试。"}
        if self.receipts is not None:
            self.receipts.finish(job, saved)
        with self._lock:
            job.finished = time.monotonic()
            job.preview = None
            job.result = result
