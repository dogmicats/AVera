"""Consent is narrow: one administrator, library, provider, account and source revision."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager, nullcontext
import json
import re
import sqlite3
import threading

from server.providers.source_facts import fingerprint, scope
from .preview_budget import Deferred
from .preview_store import Store, peek, revision, source_key, usage


MESSAGES = {
    "unsupported": "这个来源不能保证只读一小段视频。仍可用现有图片和资料。",
    "unavailable": "暂时读不到预览。稍后再查看，不影响播放。",
    "provider": "原来的预览工具不可用。请检查工具和账号，确认后再开启。",
    "changed": "片库或来源有变化。请刷新后重新选择。",
    "conflict": "有多个工具管理同一片库。请在插件管理中只保留一个预览来源。",
    "empty": "还没有可单独读取的画面。等来源提供后再开启。",
    "limits": "同一网盘账号的读取上限不一致。请先核对来源设置。",
    "quota": "已达到读取上限。等最早的一笔用量满 24 小时后再检查。",
    "busy": "正在读取预览，同一网盘账号一次只读一段。",
    "interval": "正在等下一次允许读取的时间。",
    "limited": "网盘要求稍后再试。等待期间，这个账号的所有片库都会停读。",
    "authorization": "网盘授权已失效。请在来源工具中重新授权，再回来开启。",
    "paused": "多次读取未成功。请先在来源工具检查连接并重新授权。",
    "range": "来源没有按约定返回指定片段，已停止读取。请检查来源。",
    "withdrawn": "这次读取已停止，已有影片和封面不受影响。",
    "timeout": "读取超时，已暂停尝试。请稍后再查看。",
    "image": "这段视频没有可用的预览画面。原有图片已保留。",
    "storage": "预览空间不足。请在运行服务器的设备上检查可用空间。",
    "foreground": "正在播放或保存影片，预览会等到空闲时再继续。",
    "manual": "已暂停。恢复后只会为接下来浏览的影片准备预览。",
    "disabled": "只用已有图片和资料，后台不会访问视频。",
    "enabled": "浏览时只补缺少的预览，播放和保存影片优先。",
}


def _label(raw):
    if not isinstance(raw, str) or re.search(r"[/\\:@?#\x00-\x1f]|(?:\d+\.){3}\d+", raw):
        return "网盘片库"
    return raw.strip()[:80] or "网盘片库"


def _eligible(lib):
    if lib["provider"] in ("strm", "emby", "jellyfin"):
        return True
    try:
        return lib["provider"] == "local" and json.loads(lib["config_json"]).get("is_cloud_mount") is True
    except (ValueError, AttributeError, TypeError):
        return False


def _identity(lib, provider):
    return fingerprint(lib["id"], lib["library_key"], lib["created_at"], scope(lib),
                       provider.version if provider else "")


class Permissions:
    def __init__(self, ctx):
        self.ctx = ctx
        self.path = ctx.db.user_path.resolve().with_name("preview-limits-v1.sqlite")
        self.lock = threading.RLock()
        self._store = None
        self._unsafe = False

    @property
    def configured(self):
        return not self._unsafe and bool(self.ctx.plugins._preview_sources) and self.path.is_file()

    def refresh_registry(self):
        """Losing a tool or changing root must not re-enable consent when it comes back."""
        if not self.path.is_file():
            return
        try:
            # The plugin controller may be holding its installation lock. Never
            # wait for the view lock here or run adapter code while writing SQL.
            sources = self.ctx.plugins.active_preview_sources()
            by_slot = {}
            with self.ctx.db.catalog_db() as db:
                for source in sources:
                    lib = db.execute("SELECT * FROM libraries WHERE library_key=?", (source.library,)).fetchone()
                    slot = source_key(source.owner, source.library)
                    if slot in by_slot or not lib or not _eligible(lib) or source.scope != scope(lib):
                        by_slot[slot] = None
                    else:
                        by_slot[slot] = _identity(lib, source)
            (self._store or Store(self.path)).reconcile(by_slot)
        except (OSError, sqlite3.Error, ValueError, TypeError, Deferred, AttributeError):
            self._unsafe = True

    def storage(self, *, create=False):
        with self.lock:
            if self._store is None:
                if not create and not self.path.exists():
                    return None
                self._store = Store(self.path)
            return self._store

    @contextmanager
    def inputs(self, owner, library=None):
        # Only existing registry metadata. Opening Settings never calls a provider.
        with self.ctx.db.catalog_db() as catalog:
            if library is None:
                rows = catalog.execute("SELECT * FROM libraries ORDER BY id").fetchall()
            else:
                rows = catalog.execute("SELECT * FROM libraries WHERE library_key=?", (library,)).fetchall()
        with self.ctx.db.user_db() as users:
            live = {x[0] for x in users.execute("SELECT plugin_id FROM plugin_registry WHERE enabled=1 AND status='loaded'")}
        choices = {}
        for lib in rows:
            key = lib["library_key"]
            providers = [s for s in self.ctx.plugins.bounded_previews(owner, key) if s.plugin in live]
            source = providers[0] if len(providers) == 1 else None
            error = "conflict" if len(providers) > 1 else ""
            if not _eligible(lib) or source and source.scope != scope(lib):
                source, error = None, "changed"
            if source and not source.ranges:
                error = "empty"
            choices[key] = (lib, source, error)
        yield choices

    def snapshot(self, owner):
        items = []
        store = self.storage()
        with self.inputs(owner) as by_key, store.reading() if store else nullcontext() as db:
            shared = Counter(adapter.pool for _, adapter, _ in by_key.values() if adapter)
            for key, (lib, provider, problem) in by_key.items():
                slot = source_key(owner, key)
                row = peek(db, slot)
                if not _eligible(lib) and (not row or row["mode"] == "off"):
                    continue
                identity = _identity(lib, provider)
                mode = row["mode"] if row else "off"
                needs_check = mode != "off" and row["binding"] != identity
                paused = bool(row and row["paused"]) or needs_check
                account, hint = usage(db, provider)
                can_enable = bool(provider) and not problem
                if not provider and not problem:
                    problem = "provider" if needs_check else "unsupported"
                if provider and hint in {"authorization", "paused", "limits"}:
                    can_enable = bool(row and row["pool"] == provider.pool
                                      and row["auth"] != provider.authorization and not account["until"]
                                      and not problem and hint != "limits")
                if needs_check and not problem:
                    problem = "changed"
                if not problem and paused:
                    problem = "manual"
                if not problem and store and store.connected(db, provider.pool):
                    problem = "foreground"
                if not problem:
                    prior = row["reason"] if row and mode != "off" else ""
                    problem = hint or (prior if prior in {"range", "image", "storage"} else "")
                if not problem:
                    problem = "disabled" if mode == "off" else "enabled"
                if self._unsafe:
                    can_enable, problem = False, "storage"
                items.append(dict(
                    needs_confirmation=needs_check, shared_libraries=shared.get(provider.pool, 0) if provider else 0,
                    library_key=key, name=_label(lib["name"]), service=_label(provider.label) if provider else "",
                    revision=revision(slot, identity, row), mode=mode, paused=paused,
                    available=can_enable, reason=problem, message=MESSAGES.get(problem, MESSAGES["unavailable"]),
                    limits=provider.public_limits() if provider else None, usage=account))
        return {"items": items}

    def choose(self, owner, library, previous, action):
        with self.lock, self.inputs(owner, library) as current:
            if library not in current:
                raise Deferred("changed")
            lib, provider, problem = current[library]
            if (self._unsafe or problem or not provider) and action not in {"pause", "off"}:
                raise Deferred(problem or "unsupported")
            identity = _identity(lib, provider)
            store = self.storage(create=action in {"light", "deep"})
            if not store:
                raise Deferred("changed")
            store.choose(source_key(owner, library), identity, provider, previous, action)
        return self.snapshot(owner)

    def authorized(self, owner, sid, *, idle=True):
        if not sid:
            return False
        with self.ctx.db.user_db() as db:
            if not db.execute(
                """SELECT 1 FROM users u JOIN device_sessions d ON u.id=d.user_id
                   WHERE u.id=? AND u.is_disabled=0 AND u.role='admin' AND d.session_id=?
                   AND coalesce(d.revoked_at,'')='' AND julianday(d.expires_at)>julianday('now')""",
                (owner, sid)).fetchone():
                return False
            if not idle:
                return True
            # File verification and indexing have the same priority as receiving it.
            if db.execute("""SELECT 1 FROM local_copy_jobs WHERE state IN
                          ('planned','queued','copying','checking','indexing') LIMIT 1""").fetchone():
                return False
            if db.execute("SELECT 1 FROM cast_tokens WHERE julianday(expires_at)>julianday('now') LIMIT 1").fetchone():
                return False
        return not self.ctx.ingest_pipeline.playback_active()

    def binding(self, owner, key, lib=None):
        # Resolve the registry and its account before opening the preview DB.
        # Reloading plugins acquires these locks in that order as well.
        if lib is None:
            with self.ctx.db.catalog_db() as c:
                lib = c.execute("SELECT * FROM libraries WHERE library_key=?", (key,)).fetchone()
        if not lib or not _eligible(lib):
            return None
        adapters = self.ctx.plugins.bounded_previews(owner, key)
        if len(adapters) != 1 or adapters[0].scope != scope(lib):
            return None
        source = adapters[0]
        with self.ctx.db.user_db() as users:
            if not users.execute("SELECT 1 FROM plugin_registry WHERE plugin_id=? AND enabled=1 AND status='loaded'",
                                 (source.plugin,)).fetchone():
                return None
        return lib, source

    @staticmethod
    def current(cache, binding):
        if binding:
            lib, source = binding
            row = peek(cache, source_key(source.owner, source.library))
            if (row and row["binding"] == _identity(lib, source) and not row["paused"]
                    and row["mode"] in ("light", "deep")):
                return row, source
        return None
