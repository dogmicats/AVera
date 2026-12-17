"""Host-owned, transactional download SDK. The offline importer never registers a tool."""
from __future__ import annotations

import contextlib
import contextvars
from types import SimpleNamespace

from . import queue

_actor = contextvars.ContextVar("download_actor", default=None)


_assistant = contextvars.ContextVar("download_assistant", default=False)
_reviewing = contextvars.ContextVar("review_without_delivery", default=False)


@contextlib.contextmanager
def review_scope():
    """A native candidate page can record decisions, never call download controls."""
    token = _reviewing.set(True)
    try:
        yield
    finally:
        _reviewing.reset(token)


@contextlib.contextmanager
def assistant_scope():
    token = _assistant.set(True)
    try:
        yield
    finally:
        _assistant.reset(token)


@contextlib.contextmanager
def action_scope(plugin_id, user_id):
    token = _actor.set((plugin_id, user_id))
    try:
        yield
    finally:
        _actor.reset(token)


def action_user(default=1):
    # Existing built-in timers have their own legacy default. An authenticated
    # interactive callback must never inherit the first account.
    caller = _actor.get()
    if caller is None:
        return default
    if type(caller[1]) is not int or caller[1] < 1:
        raise PermissionError("请以当前账号操作。")
    return caller[1]


def _methods(plugin_id: str, migration_user=None, lookup=None):
    def check(conn, user_id):
        if migration_user is not None:
            if user_id != migration_user:
                raise PermissionError("导入账号与旧记录不一致。")
            row = conn.execute("SELECT role,is_disabled FROM users WHERE id=?", (user_id,)).fetchone()
            if not row or row[0] != "admin" or row[1]:
                raise PermissionError("需要由原管理员核对。")
        elif _actor.get() != (plugin_id, user_id):
            raise PermissionError("只能操作本人队列。")

    def enqueue_download(conn, payload):
        if _assistant.get() or _reviewing.get():
            raise PermissionError("新选择和资源补充请回主站确认。")
        check(conn, payload.get("user_id"))
        provider = queue.identifier(payload.get("provider"))
        binding = lookup(provider) if lookup else ""
        entry = binding if isinstance(binding, dict) else {"plugin_id": binding}
        return queue.enqueue(conn, dict(payload), origin=plugin_id, legacy=migration_user is not None,
                             provider_plugin=entry.get("plugin_id", ""), provider_revision=entry.get("revision", ""))

    def get_downloads(conn, *, user_id, task_ids=None, limit=100, offset=0):
        check(conn, user_id)
        return queue.fetch(conn, user_id=user_id, task_ids=task_ids, limit=limit, offset=offset)

    def cancel_download(conn, *, user_id, task_id):
        check(conn, user_id)
        if _assistant.get() or _reviewing.get() or migration_user is not None:
            raise PermissionError("撤销请通过主站下载中心确认。")
        task = queue.get_task(conn, user_id, task_id)
        if task["origin"] != plugin_id:
            raise PermissionError("其他入口的任务请到下载中心处理。")
        return queue.mutate(conn, user_id=user_id, task_id=task_id, action="cancel")

    return dict(enqueue_download=enqueue_download, get_downloads=get_downloads, cancel_download=cancel_download)


def plugin_methods(plugin_id: str, *, lookup=None):
    return _methods(queue.identifier(plugin_id), lookup=lookup)


def import_api(*, user_id: int, plugin_id: str):
    """Provide an operator's frozen-import adapter on a caller-owned DB transaction."""
    if type(user_id) is not int or user_id < 1:
        raise ValueError("请选择旧记录对应的管理员。")
    return SimpleNamespace(**_methods(queue.identifier(plugin_id), migration_user=user_id))
