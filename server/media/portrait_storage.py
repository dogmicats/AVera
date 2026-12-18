"""Local portrait capacity. No movie paths, person names or images in the journal.

One record per actor. Old files without a verifiable automatic origin are retained.
An accepted budget only changes the limit. Reclamation runs at publication time.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

PORTRAIT_BUDGET_FORMAT = 1
MIB = 1024 * 1024
DEFAULT_LIMIT = 200 * MIB
DISK_RESERVE = 256 * MIB
# 3:4, <=3.5s at 12 fps. Allow a full uncompressed RGB stream plus overhead.
ENCODE_ROOM = 16 * MIB
LOCK = threading.RLock()
_KEY = "actor_portrait_storage_v1"
_ROTATION = "actor_live_portrait_rotation"
_NAME = re.compile(r"actor_([1-9][0-9]{0,17})_v([1-9][0-9]{0,8})\.webp")
_TEMP = re.compile(r"\.encode-[a-z0-9_]{8}\.webp")
_SHADOW = re.compile(r"\.previous-([1-9][0-9]{0,17})-([1-9][0-9]{0,8})-(\d{1,20})-(\d{1,20})\.webp")
_active = {}


class Conflict(Exception):
    """A reviewed plan no longer describes this cache."""


class NoSpace(Exception):
    """No safe way to publish this particular output."""


def _load(c, key):
    row = c.execute("SELECT value_json,is_secret FROM app_settings WHERE key=?", (key,)).fetchone()
    if not row:
        return {}
    value = json.loads(row[0])
    if row[1] or not isinstance(value, dict):
        raise ValueError("portrait record")
    return value


def _write(c, key, value):
    c.execute(
        "INSERT INTO app_settings(key,value_json,updated_at) VALUES (?,?,strftime('%Y-%m-%dT%H:%M:%SZ','now')) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
        (key, json.dumps(value, separators=(",", ":"), allow_nan=False)),
    )


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _root(folder):
    if (folder.is_symlink() or folder.parent.is_symlink()
            or folder.resolve().parent != folder.parent.resolve() or folder.exists() and not folder.is_dir()):
        raise OSError("invalid portrait directory")
    return folder if folder.exists() else folder.parent


def _regular(p):
    try:
        s = p.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(s.st_mode):
        raise OSError("not a regular portrait")
    return s


def _ident(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _space(folder):
    return shutil.disk_usage(_root(folder)).free


@contextmanager
def encoding(folder: Path):
    # Do not hold the writer lock while encoding. Reserve independently of
    # the eventual net change. The temp file is counted again before publish.
    with LOCK:
        key = folder.resolve()
        if _space(folder) < DISK_RESERVE + ENCODE_ROOM * (_active.get(key, 0) + 1):
            raise NoSpace
        _active[key] = _active.get(key, 0) + 1
    try:
        yield
    finally:
        with LOCK:
            _active[key] -= 1
            if not _active[key]:
                del _active[key]


@dataclass(frozen=True)
class Picture:
    aid: int
    path: Path
    stamp: tuple
    protected: bool
    old: bool
    favorite: bool
    quality: float
    last_use: int

    @property
    def size(self):
        return self.stamp[2]

    @property
    def value(self):
        # Recency only breaks ties after value, favourite and proven use.
        return (not self.old, self.favorite, self.quality, self.last_use, self.stamp[3], self.aid)


def _favorites(c, db):
    keys = {r[0] for r in c.execute(
        "SELECT actor_key FROM actor_favorites UNION SELECT facet_key FROM facet_rating "
        "WHERE kind='actor' AND stars>=4")}
    if not keys:
        return set()
    # Older favourites may keep a numeric identifier even before a remapped
    # actor row is visible. Preserve that choice alongside exact display names.
    ids = {int(key) for key in keys if re.fullmatch(r"[1-9][0-9]{0,17}", key)}
    with db.catalog_db() as cat:
        return ids | {r[0] for r in cat.execute(
            "SELECT id FROM actors WHERE canonical_name IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(keys)),))}


def _load_state(c):
    state = _load(c, _KEY)
    state.setdefault("entries", {})
    if type(state.get("limit", 0)) is not int or ("limit" in state and not MIB <= state["limit"] <= 1048576 * MIB):
        raise ValueError("invalid limit")
    if not isinstance(state["entries"], dict):
        raise ValueError("invalid records")
    return state


class Inventory:
    def __init__(self, folder, version, c, db, default_limit):
        self.folder, self.version = folder, version
        self.free = _space(folder)
        self.user = _load(c, _ROTATION)
        self.state = _load_state(c)
        self.entries = self.state["entries"]
        self.limit = self.state.get("limit", default_limit)
        self.pictures = []
        self.temp = 0
        liked = _favorites(c, db)
        files, old_versions, damaged = set(), set(), set()
        with os.scandir(folder) if folder.exists() else nullcontext(()) as entries:
            for entry in entries:
                name = entry.name
                match = _NAME.fullmatch(name)
                if not match:
                    if _TEMP.fullmatch(name) or _SHADOW.fullmatch(name):
                        if entry.is_file(follow_symlinks=False):
                            try:
                                self.temp += entry.stat(follow_symlinks=False).st_size
                            except FileNotFoundError:
                                pass
                    continue
                p = folder / name
                st = _regular(p)
                if not st:
                    continue
                key, ver = match.groups()
                old = int(ver) != version
                if old:
                    old_versions.add(key)
                elif st.st_size <= 4096:
                    damaged.add(key)
                else:
                    files.add(key)
                row, note = self.user.get(key, {}), self.entries.get(key, {})
                if not isinstance(row, dict) or not isinstance(note, dict):
                    raise ValueError("invalid protection record")
                own = note.get("mtime") == st.st_mtime_ns and note.get("size") == st.st_size
                if (not old and note.get("reason") in {"automatic", "manual"}
                        and note.get("mtime") == st.st_mtime_ns and note.get("size") != st.st_size):
                    damaged.add(key)
                    files.discard(key)
                known = (own and note.get("reason") == "automatic") or (
                    not note and float(row.get("rotated_at") or 0) > 0
                    and abs(st.st_mtime - float(row["rotated_at"])) <= 2)
                pinned = bool(st.st_nlink != 1 or row.get("protected") or not known)
                self.pictures.append(Picture(
                    int(key), p, _ident(st), pinned, old, int(key) in liked,
                    float(note.get("quality", 0)) if own else 0, int(st.st_atime) // 86400,
                ))
        self.pictures.sort(key=lambda f: f.value)
        self.used = sum(f.size for f in self.pictures)
        self.fixed = [f for f in self.pictures if f.protected]
        self.protected = sum(f.size for f in self.fixed)
        self.images = len(files)
        self.removed, self.missing, self.deleted = 0, 0, 0
        self.damaged = len(damaged)
        outdated = old_versions - files - damaged
        self.outdated = len(outdated)
        for k in self.entries.keys() | self.user.keys():
            if k in files or k in damaged:
                continue
            note, row = self.entries.get(k, {}), self.user.get(k, {})
            why = note.get("reason")
            if why == "capacity":
                self.removed += 1
            elif why == "deleted":
                self.deleted += 1
            elif k not in outdated and (why in {"automatic", "manual"} or
                                        (row.get("rotated_at") and not row.get("protected"))):
                self.missing += 1

    def reclaim(self, need, dest=None):
        out = []
        for f in self.pictures:
            if need <= 0:
                break
            if not f.protected and f.path != dest:
                out.append(f)
                need -= f.size
        return out, max(0, need)

    def summary(self):
        available = max(0, min(self.limit - self.used, self.free - DISK_RESERVE))
        status = "ready"
        message = "还有空间保存新的动态肖像。"
        if self.free < DISK_RESERVE + ENCODE_ROOM:
            status, message = "disk_low", "磁盘剩余空间不足。请先腾出空间，原头像会保留。"
        elif self.protected >= self.limit:
            status, message = "blocked", "手选或受保护的肖像已占满额度。提高容量后才能继续新增。"
        elif self.used >= self.limit:
            status, message = "full", "已到容量上限。下次保存可能回收部分自动肖像，也可以提高容量。"
        key = _digest([self.limit, self.state.get("generation", 0), status,
                       [(f.path.name, f.stamp, f.protected, f.value) for f in self.pictures]])
        return dict(revision=key, images=self.images, used_bytes=self.used, limit_bytes=self.limit,
                    protected_bytes=self.protected, protected_count=len(self.fixed), available_bytes=available,
                    disk_free_bytes=self.free, reserve_bytes=DISK_RESERVE, temporary_bytes=self.temp,
                    analysis_bytes=analysis_size(self.folder.parent), status=status, message=message,
                    removed=self.removed, missing=self.missing, deleted=self.deleted,
                    damaged=self.damaged, outdated=self.outdated)


def analysis_size(assets):
    root = assets / "portrait_analysis"
    if not root.is_dir() or root.is_symlink():
        return 0
    return sum(s.st_size for p in root.glob("evidence.sqlite*") if not p.is_symlink() and (s := _regular(p)))


def capacity(db, assets, payload=None):
    from server.media import live_portrait as live

    root = live.live_portrait_dir(assets)
    with LOCK, db.user_db() as c:
        c.execute("BEGIN IMMEDIATE" if payload else "BEGIN")
        inv = Inventory(root, live.LIVE_PORTRAIT_VERSION, c, db, live.LIVE_PORTRAIT_MAX_BYTES)
        info = inv.summary()
        if payload is None:
            return info
        if (set(payload) != {"action", "limit_mib", "revision"} or payload["action"] not in ("preview", "apply")
                or type(payload["limit_mib"]) is not int or not 1 <= payload["limit_mib"] <= 1048576):
            raise TypeError("invalid settings")
        proposed = payload["limit_mib"] * MIB
        victims, rest = inv.reclaim(inv.used - proposed)
        size = sum(f.size for f in victims)
        revision = _digest([info["revision"], payload["limit_mib"]])
        if payload["action"] == "preview":
            if info["revision"] != payload["revision"]:
                raise Conflict
            impact = (f"按当前占用，下次写入可能回收 {len(victims)} 份自动肖像。保存设置时不会删除。"
                      if victims else "保存设置时不会删除任何肖像。")
            if rest:
                impact = "低于受保护肖像占用，请提高容量。手选和受保护的肖像会保留。"
            return dict(info, revision=revision, limit_mib=payload["limit_mib"], permitted=not rest,
                        affected_count=len(victims), affected_bytes=size, impact=impact)
        if rest or revision != payload["revision"]:
            raise Conflict
        inv.state.update(limit=proposed, generation=inv.state.get("generation", 0) + 1)
        _write(c, _KEY, inv.state)
        inv.limit = proposed
        return inv.summary()


def _shadow(p, stamp, replacement):
    match = _NAME.fullmatch(p.name)
    if not match:
        raise ValueError("invalid managed path")
    return p.with_name(f".previous-{match[1]}-{match[2]}-{stamp[3]}-{replacement}.webp")


def _restore(c, folder):
    """Complete or roll back *our* interrupted swaps while the writer is exclusive."""
    if not folder.exists():
        return
    _root(folder)
    state = _load_state(c)
    records = state["entries"]
    for previous in folder.glob(".previous-*.webp"):
        match = _SHADOW.fullmatch(previous.name)
        if not match:
            continue
        key, version, old, new = match.groups()
        s = _regular(previous)
        if not s or s.st_mtime_ns != int(old):
            raise Conflict
        dest = folder / f"actor_{key}_v{version}.webp"
        visible = _regular(dest)
        record = records.get(key, {})
        if new == "0":
            if state.get("retired", {}).get(previous.name) == list(_ident(s)):
                previous.unlink()
            elif not visible:
                previous.replace(dest)
            else:
                raise Conflict
        elif visible and visible.st_ino == s.st_ino and visible.st_dev == s.st_dev:
            previous.unlink()  # Stopped just after creating the safety link.
        elif visible and visible.st_mtime_ns == int(new):
            if record.get("mtime") == int(new) and record.get("size") == visible.st_size:
                previous.unlink()
            else:
                previous.replace(dest)
        elif not visible:
            previous.replace(dest)
        else:
            raise Conflict  # Never touch a later, unrelated manual selection.


def recover(db, folder):
    _root(folder)
    if not folder.exists() or not any(folder.glob(".previous-*.webp")):
        return
    with LOCK, db.user_db() as c:
        c.execute("BEGIN IMMEDIATE")
        _restore(c, folder)


def _verify(picture):
    if (not (s := _regular(picture.path)) or s.st_nlink != 1 or _ident(s) != picture.stamp):
        raise Conflict


def _stage_evictions(inv, victims):
    inv.state["retired"] = {}
    for f in victims:
        _verify(f)
        backup = _shadow(f.path, f.stamp, 0)
        if backup.exists() or backup.is_symlink():
            raise Conflict
        f.path.replace(backup)
        inv.state["retired"][backup.name] = list(f.stamp)
        if not f.old:
            inv.entries[str(f.aid)] = dict(reason="capacity", size=f.size, mtime=f.stamp[3],
                                           at=int(time.time()))


def publish(db, tmp, dest, *, manual=False, automatic=False, quality=0., expected=None, stopped=None):
    """Authorize, re-stat and swap under the same lock for manual and automatic writes.

    SQLite serializes across processes. Keep a recoverable link to the old output
    until the user transaction commits. Never touch another media cache or the movie.
    """
    from server.media import live_portrait as live

    folder = dest.parent
    match = _NAME.fullmatch(dest.name)
    if not match or int(match[2]) != live.LIVE_PORTRAIT_VERSION or tmp.parent != folder:
        raise ValueError("invalid target")
    key = match[1]
    if db is None:
        raise Conflict
    with LOCK:
        _root(folder)
        recover(db, folder)
        target = _regular(tmp)
        if not target or target.st_nlink != 1 or target.st_size <= 4096 or not _TEMP.fullmatch(tmp.name):
            raise Conflict
        installed = False
        original = None
        try:
            with db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                inv = Inventory(folder, live.LIVE_PORTRAIT_VERSION, c, db, live.LIVE_PORTRAIT_MAX_BYTES)
                original = next((f for f in inv.pictures if f.path == dest), None)
                current = original.stamp[3] if original and original.size > 4096 else 0
                if expected is not None and current != expected:
                    raise Conflict
                if not manual and inv.user.get(key, {}).get("protected"):
                    if automatic or original is not None or inv.entries.get(key, {}).get("reason") != "deleted":
                        raise Conflict
                    # An explicit request for a new portrait after deleting the last one.
                    inv.user[key].update(protected=False, choice="explicit")
                    _write(c, _ROTATION, inv.user)
                if automatic and original and (original.protected or not original.quality or quality <= original.quality):
                    raise Conflict
                if original:
                    _verify(original)
                net = target.st_size - (original.size if original else 0)
                victims, shortage = inv.reclaim(inv.used + net - inv.limit, dest)
                if shortage or inv.free < DISK_RESERVE:
                    raise NoSpace
                if stopped and stopped():
                    raise Conflict
                if original:
                    backup = _shadow(dest, original.stamp, target.st_mtime_ns)
                    if current == target.st_mtime_ns:
                        raise Conflict
                    os.link(dest, backup)
                _stage_evictions(inv, victims)
                if stopped and stopped():
                    raise Conflict
                inv.entries[key] = dict(reason="manual" if manual else "automatic",
                                        mtime=target.st_mtime_ns, size=target.st_size,
                                        quality=round(float(quality), 5), at=int(time.time()))
                _write(c, _KEY, inv.state)
                if manual:
                    inv.user.setdefault(key, {}).update(protected=True, choice="manual")
                    _write(c, _ROTATION, inv.user)
                tmp.replace(dest)
                installed = True
        except Exception:
            # A new actor has no old link. Only remove the exact file we just
            # installed and only after verifying no commit took place.
            if installed and not original:
                with db.user_db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    if (_load_state(c)["entries"].get(key, {}).get("mtime") != target.st_mtime_ns
                            and (s := _regular(dest)) and _ident(s) == _ident(target)):
                        dest.unlink()
            recover(db, folder)
            raise
        try:
            recover(db, folder)
        except (Conflict, OSError):
            # The new data already committed. Leave the shadow for startup.
            pass


def deferred(db, assets):
    """Skip retired actors until space really returns. An explicit request can proceed."""
    from server.media import live_portrait as live

    with db.user_db() as c:
        state = _load_state(c)
    entries = state["entries"]
    held = {int(k): v["size"] for k, v in entries.items() if v.get("reason") == "capacity"}
    if not held:
        return set()
    root = live.live_portrait_dir(assets)
    if _space(root) < DISK_RESERVE + ENCODE_ROOM:
        return set(held)
    available = state.get("limit", live.LIVE_PORTRAIT_MAX_BYTES)
    for p in root.glob("actor_*_v*.webp"):
        if _NAME.fullmatch(p.name) and (s := _regular(p)):
            available -= s.st_size
    return {aid for aid, size in held.items() if size > available}



def trim(db, folder, version, default_limit, keep):
    """Explicit maintenance only. Normal callers reclaim inside publish()."""
    with LOCK:
        recover(db, folder)
        try:
            with db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                inv = Inventory(folder, version, c, db, default_limit)
                inv.pictures = [p for p in inv.pictures if p.path not in keep]
                victims, _ = inv.reclaim(inv.used - inv.limit)
                if victims:
                    _stage_evictions(inv, victims)
                    _write(c, _KEY, inv.state)
        finally:
            recover(db, folder)
        return len(victims)



def forget(db, dest):
    """Explicit deletion of this derived file is distinct from eviction or a lost disk."""
    key = _NAME.fullmatch(dest.name)[1]
    with LOCK:
        recover(db, dest.parent)
        try:
            with db.user_db() as c:
                c.execute("BEGIN IMMEDIATE")
                state = _load_state(c)
                choices = _load(c, _ROTATION)
                current = _regular(dest)
                if current and current.st_nlink != 1:
                    raise Conflict
                if current:
                    stamp = _ident(current)
                    previous = _shadow(dest, stamp, 0)
                    if previous.exists() or previous.is_symlink():
                        raise Conflict
                    dest.replace(previous)
                    state["retired"] = {previous.name: list(stamp)}
                state["entries"][key] = dict(reason="deleted", at=int(time.time()))
                choices.setdefault(key, {}).update(protected=True, choice="deleted")
                _write(c, _KEY, state)
                _write(c, _ROTATION, choices)
        finally:
            recover(db, dest.parent)
        return current is not None


def preflight(db, assets):
    """One disk inventory per idle cycle, never one per person or movie."""
    from server.media import live_portrait as live

    with LOCK, db.user_db() as c:
        inv = Inventory(live.live_portrait_dir(assets), live.LIVE_PORTRAIT_VERSION, c, db, live.LIVE_PORTRAIT_MAX_BYTES)
    if inv.free < DISK_RESERVE + ENCODE_ROOM or inv.protected + 4096 >= inv.limit:
        return False
    return True
