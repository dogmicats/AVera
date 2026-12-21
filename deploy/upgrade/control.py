"""Installer-side, instance-bound update controls. This module does not run in AVera."""
from __future__ import annotations

import json
import os
import re
import socketserver
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from server.upgrade_wire import Pair, session_digest

from .supervisor import Supervisor
from .windows import NightWindow

_MESSAGES = {
    "scheduled": "已安排升级，将在空闲时继续。可以离开此页。",
    "waiting": "已有任务正在进行，结束后会自动继续。",
    "preparing": "正在检查新版和恢复条件，原服务仍可使用。",
    "fencing": "正在做最后核对，连接可能短暂中断。",
    "snapshot": "正在自动备份并检查恢复点。",
    "trial": "正在验证新版能否启动和读取原有资料。",
    "committed": "检查通过，正在恢复连接。",
    "complete": "已完成切换，可以继续使用。",
    "cancelled": "已取消本次安排，原服务保持不变。",
    "restored": "新版未通过检查，已恢复原版本。",
    "failed": "准备未通过，原服务保持不变。请检查安装包、权限和可用空间。",
    "restoring": "本次切换未通过核对，正在恢复原版本。",
    "rescue": "无法确认服务已恢复。请在安装设备上打开升级服务的恢复检查，保留现有数据。",
}
_BUSY = {"playback": "播放或投屏", "transfer": "传输或入库", "receipt": "下载状态核对",
         "generation": "内容生成", "maintenance": "片库维护", "unknown": "尚未确认的活动"}


@dataclass(frozen=True)
class Edition:
    target: str
    version: str
    notes: str = ""

    def public(self):
        return {"target": self.target, "version": self.version, "notes": self.notes}


def administrator(user_db: Path, owner: int, session: str | None = None) -> bool:
    """Check current role and an optional opaque login proof. Do not renew the session."""
    if not user_db.is_file() or user_db.resolve() != user_db or type(owner) is not int or owner < 1:
        return False
    query = "SELECT 1 FROM users u WHERE u.id=? AND u.role='admin' AND u.is_disabled=0"
    values = [owner]
    if session is not None:
        query += """ AND EXISTS (SELECT 1 FROM device_sessions d WHERE d.user_id=u.id
                    AND COALESCE(d.revoked_at,'')='' AND julianday(d.expires_at)>julianday('now')
                    AND session_digest(d.session_id)=?)"""
        values.append(session)
    with closing(sqlite3.connect(user_db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.create_function("session_digest", 1, session_digest)
        return bool(conn.execute(query, values).fetchone())


class Controls:
    """Only locally verified offers can be selected. Public input never becomes an installer path."""

    def __init__(self, engine: Supervisor, name: str, night: NightWindow, editions: list[Edition],
                 authorize, offers):
        self.engine, self.name, self.night = engine, name, night
        self.instance = engine.instance
        self.by_hash = {r.target: r for r in editions}
        self.authorize, self.offers = authorize, offers
        self.lock = threading.Lock()
        self.night.bounds(time.time())

    def _title(self, target):
        return self.by_hash[target].version if target in self.by_hash else "已锁定的版本"

    def _window(self, stamp):
        if not stamp:
            return ""
        return datetime.fromtimestamp(stamp, ZoneInfo(self.night.zone)).strftime("%Y-%m-%d %H:%M %z")

    def _job(self, job):
        if not job:
            return None
        state = job["state"]
        reason = json.loads(job["reason"])
        busy = {k: n for k, n in reason.items() if k in _BUSY and type(n) is int and n > 0}
        message = _MESSAGES[state]
        if state == "restoring" and reason.get("port"):
            message = "原服务端口被占用。请确认其他程序已释放端口，更新助手会自动恢复原版。"
        elif state == "restored" and reason.get("port"):
            message = "切换时原服务端口被占用。端口已空闲，已恢复原版。"
        elif state == "restoring" and reason.get("recovery_space"):
            message = "恢复原版时安装盘空间不足。请保留安装和恢复资料，腾出空间后助手会重新核对。"
        elif state == "restored" and reason.get("recovery_space"):
            message = "恢复时曾因安装盘空间不足暂停。已重新核对并恢复原版。"
        elif state == "restored" and reason.get("startup_timeout"):
            message = "新版启动超时，已恢复原版。可以继续使用，等服务器空闲后再重试。"
        elif state == "restored" and reason.get("validation_timeout"):
            message = "新版已启动，但页面和登录检查未能按时完成。已恢复原版，可以继续使用，稍后再重试。"
        if state == "complete":
            # The versions can have the same display label. Use only the
            # exact verified pair from this job to explain a missing rollback.
            releases = self.engine.releases
            prior, current = releases.get(job["previous"]), releases.get(job["target"])
            if prior and current:
                old = json.loads(prior.manifest).get("schema", {})
                new = json.loads(current.manifest).get("schema", {})
                if any(k in old and k in new and old[k] < new[k] for k in ("user", "catalog")):
                    area = ("订阅同步进度" if old.get("user", 0) < 39 <= new.get("user", 0)
                            else "片库和个人资料")
                    message += f"上一版无法完整读取新版的{area}。为保留新增记录，暂不提供直接回退。"
        if state == "waiting":
            if reason.get("window"):
                message = "等待预约时段，错过后会顺延到下一晚。" if job["schedule"] else "等待指定时段，请检查预约时间。"
            elif reason.get("network") or reason.get("fetch") or reason.get("space"):
                got, total = reason.get("received", 0), reason.get("total", 0)
                progress = f"已下载 {got * 100 // total}%。" if total else ""
                if reason.get("space"):
                    need = (reason.get("shortfall", 0) + 2**20 - 1) // 2**20
                    extra = f"还差约 {need:,} MiB。" if need else ""
                    message = "安装盘空间不足。" + extra + "请腾出空间，系统会自动重新检查。"
                elif reason.get("network"):
                    message = progress + "下载暂时中断。稍后会继续，当前版本照常使用。"
                else:
                    message = "正在下载升级包。" + progress
            elif reason.get("deployment"):
                message = "存储或安装设置与启动时不同。请检查原资料卷和只读媒体目录，恢复后会自动重新核对。"
            elif reason.get("recovery_write"):
                message = "无法写入恢复目录，原版仍可用。请检查写入权限和剩余空间，助手会自动重新检查。"
            elif reason.get("plugin"):
                message = "有外部插件还不能确认是否可以中断。请在插件管理中检查运行状态和兼容版本。"
            elif reason.get("portraits_incompatible"):
                message = "目标版本可能清除已保存的动态肖像。仍在使用当前版本，请取消这次安排并选择支持肖像容量管理的版本。"
            elif reason.get("capacity"):
                message = "现有备份或安装包需要核对。已保留原版本，请在安装设备上检查恢复点和备份容量上限。"
            elif busy:
                if busy.get("unknown"):
                    message = "暂时无法确认后台任务是否结束，原版本继续运行。稍后会自动核对。"
                else:
                    message = "正在等待" + "、".join(f"{_BUSY[k]} {n} 项" for k, n in busy.items()) + "。"
                    if busy.get("receipt"):
                        message += "长时间未确认的任务，可在下载中心查看。不会重复提交。"
                    message += "安全后自动继续。可以关闭此页，请保持服务器运行。"
            else:
                message = "交接时发现新的活动，将在空闲时继续。"
        return dict(id=job["id"], target=job["target"], version=self._title(job["target"]),
                    state=state, revision=job["revision"], scheduled=bool(job["stop"]),
                    start_at=self._window(job["start"]), stop_at=self._window(job["stop"]),
                    message=message, busy=busy, can_cancel=state in ("scheduled", "waiting", "preparing"),
                    can_reschedule=state in ("scheduled", "waiting"),
                    backup_verified=state in ("trial", "committed", "complete"))

    def _select(self):
        current = self.engine.runtime.current()
        upcoming, previous = self.offers(current)
        def allowed(key):
            if key and key != current and key in self.engine.releases and key in self.by_hash:
                return self.by_hash[key].public()
            return None
        return current, allowed(upcoming), allowed(previous)

    def status(self):
        current, upcoming, previous = self._select()
        def hm(n):
            return f"{n // 60:02d}:{n % 60:02d}"
        job = self._job(self.engine.status())
        notice = {"offline": "暂时连不上更新来源，稍后会再检查。原版本可继续使用。",
                  "untrusted": "无法核实新版本的来源或有效期。请检查安装时设置的更新来源及时间。"
                  }.get(getattr(self, "source_issue", ""), "")
        message = ("切换前自动备份。仍有播放或后台任务时会等待。" if upcoming
                   else notice or "暂时没有可安装的新版。")
        if getattr(self.engine.runtime, "conf", {}).get("container"):
            message += "这里只更新 AVera 应用。切换时会短暂重连，容器镜像和部署设置保持不变。"
        return dict(paired=True, instance=self.engine.instance, server_name=self.name,
                    current=self._title(current), reason="", zone=self.night.zone,
                    night=hm(self.night.start_minute) + " – " + hm(self.night.end_minute),
                    message=message, available=upcoming, rollback=previous, job=job)

    def _change(self, owner, change):
        if (type(change) is not dict or set(change) != {"action", "instance", "target", "revision", "job_id"}
                or change["instance"] != self.engine.instance or type(change["revision"]) is not int
                or change["revision"] < 0 or type(change["job_id"]) is not str
                or not re.fullmatch("(?:[a-f0-9]{32})?", change["job_id"])
                or type(change["target"]) is not str or not re.fullmatch("[a-f0-9]{64}", change["target"])):
            raise ValueError("request")
        verb, target, job_id, rev = (change[k] for k in ("action", "target", "job_id", "revision"))
        instance = self.engine.instance
        if verb in ("upgrade", "schedule", "rollback"):
            _, upcoming, previous = self._select()
            choice = previous if verb == "rollback" else upcoming
            if not choice or choice["target"] != target:
                raise ValueError("edition")
            self.engine.request(instance, owner, target, nightly=self.night if verb == "schedule" else None,
                                expected=(job_id, rev))
            return
        latest = self.engine.status()
        # A second administrator may have retried the same build while a tab
        # was open. A stale job id is a conflict, not a lost login.
        if not latest or latest["target"] != target or not job_id or latest["id"] != job_id:
            raise ValueError("changed")
        if verb == "cancel":
            self.engine.cancel(instance, owner, job_id, revision=rev)
        elif verb in ("now", "tonight"):
            self.engine.reschedule(instance, owner, job_id, rev, self.night if verb == "tonight" else None)
        else:
            raise ValueError("command")

    def handle(self, owner, session, change):
        with self.lock:
            if not self.authorize(owner, session):
                raise PermissionError()
            if change is not None:
                self._change(owner, change)
            return self.status()


@contextmanager
def listen(pair: Pair, control):
    """Start an installer-owned loopback or Unix socket, never an HTTP management port."""
    if control.instance != pair.instance:
        raise ValueError("wrong instance")

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                pair.answer(self.request, control.handle)
            except Exception:
                # Never log application frames, session proofs, or exception detail.
                return

    class Loopback(socketserver.TCPServer):
        # POSIX keeps recently closed TCP pairs in TIME_WAIT across restarts.
        # Reclaim those only, never share a listening socket with another writer.
        allow_reuse_address = os.name == "posix"
        allow_reuse_port = False

    kind = Loopback if pair.port else socketserver.UnixStreamServer
    with kind(pair.address, Handler) as server:
        if not pair.port:
            os.chmod(pair.address, 0o600)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
            if not pair.port:
                Path(pair.address).unlink(missing_ok=True)
