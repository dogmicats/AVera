"""Opt-in, short-lived samples from one visible physical edition. No poster substitutions."""
from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
from pathlib import Path
import shutil
import tempfile
import threading
from time import monotonic

from server.ingest.inventory import inventory_scope
from server.media.cloud_guard import is_path_on_cloud_mount

SAMPLE_VERSION = 1
_CHANGED = "片源已变化或当前不可用。请刷新后重新选择本地版本。"
_BUSY = "本机正在处理其他画面。稍后再试，也可以直接播放。"
_NO_FRAMES = "这份文件暂时取不到正片画面，可以直接播放或换一个版本。"


def potentially_local(row, cloud_scope) -> bool:
    """Catalog-only check. Listing candidates must not open any file."""
    from server.providers.local_dir import VIDEO_EXTS

    keys, roots = cloud_scope
    raw = row["file_path"] or ""
    return bool(
        row["is_online"] and not row["is_strm"] and row["provider"] in ("local", "legacy_amane")
        and row["library_provider"] in ("local", "legacy_amane")
        and row["library_key"] not in keys and not is_path_on_cloud_mount(raw, roots)
        and not raw.startswith(("//", "\\\\")) and Path(raw).is_absolute()
        and Path(raw).suffix.lower() in VIDEO_EXTS - {".strm"}
    )


def local_revision(sid: int, path: Path) -> str:
    stat = path.stat()
    data = (sid, str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return hashlib.sha256(repr(data).encode()).hexdigest()[:24]


def _clock(t: int) -> str:
    return (f"{t // 3600}:" if t >= 3600 else "") + f"{t // 60 % 60:02d}:{t % 60:02d}"


class LocalSamples:
    """Per service, at most 32 sets of four 256 KiB JPEGs. Eviction never touches user media."""

    def __init__(self, media):
        self.media = media
        self._busy = threading.BoundedSemaphore(2)
        self._lock = threading.Lock()
        self._sets = OrderedDict()

    def _selected(self, uid, iid, sid):
        from server.media.live_portrait import resolve_local_item_video

        db = self.media.db
        allowed = inventory_scope(db, uid)
        if allowed is not None:
            with db.catalog_db() as conn:
                row = conn.execute("SELECT library_key FROM catalog_sources WHERE id=? AND item_id=?", (sid, iid)).fetchone()
            if not row or row["library_key"] not in allowed:
                return None
        try:
            selected = resolve_local_item_video(db, iid, sid, exact=True)
            if selected and selected[0] == sid:
                path = selected[1]
                return path, local_revision(sid, path)
        except (OSError, ValueError, RuntimeError):
            pass
        return None

    def _lookup(self, key):
        with self._lock:
            found = self._sets.get(key)
            if found:
                if monotonic() < found[0]:
                    return found[1:]
                self._sets.pop(key)
        return None

    def image(self, uid, iid, sid, revision, second):
        entry = self._lookup((uid, iid, sid, revision))
        if not entry or second not in entry[1]:
            return None
        source = self._selected(uid, iid, sid)
        if source and source[1] == revision:
            return entry[1][second]
        return None

    def sample(self, uid: int, iid: int, sid: int, verify: str | None, *, inline=False) -> dict:
        from server.media.fingerprint import probe_video_meta

        selected = self._selected(uid, iid, sid)
        if not selected or (verify is not None and verify != selected[1]):
            return {"ok": False, "reason": _CHANGED}
        path, revision = selected
        result = {"ok": True, "source_id": sid, "revision": revision}
        if verify is not None:
            return result
        key = uid, iid, sid, revision
        entry = self._lookup(key)
        if entry:
            label, frames = entry
        else:
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                return {"ok": False, "reason": "服务器缺少 FFmpeg 或 FFprobe。安装后重试，也可以直接播放。"}
            if not self._busy.acquire(blocking=False):
                return {"ok": False, "reason": _BUSY}
            try:
                deadline = monotonic() + 24
                meta = probe_video_meta(path)
                duration = int(meta.get("duration_sec") or 0)
                if duration <= 0:
                    return {"ok": False, "reason": _NO_FRAMES}
                size = min(int(meta.get("width") or 0), int(meta.get("height") or 0))
                label = "本地版 · " + (f"{size}p · " if size else "") + _clock(duration)
                frames = {}
                with tempfile.TemporaryDirectory(prefix="avera-frames-") as folder:
                    for ms in self.media._positions(duration, 4, sid):
                        t = min(duration - 1, max(0, ms // 1000))
                        if t in frames or monotonic() > deadline - 5:
                            continue
                        target = Path(folder) / f"{t}.jpg"
                        if self.media._extract_frame(path, t * 1000, target, width=480, timeout=4):
                            if 0 < target.stat().st_size <= 256 * 1024:
                                frames[t] = target.read_bytes()
                if not frames:
                    return {"ok": False, "reason": _NO_FRAMES}
                if self._selected(uid, iid, sid) != selected:
                    return {"ok": False, "reason": _CHANGED}
                with self._lock:
                    self._sets[key] = monotonic() + 600, label, frames
                    while len(self._sets) > 32:
                        self._sets.popitem(last=False)
            except (OSError, ValueError, OverflowError):
                return {"ok": False, "reason": _NO_FRAMES}
            finally:
                self._busy.release()
        base = f"/api/v1/discovery/samples/{iid}/{sid}/{revision}"
        # Desktop and other bearer-only clients cannot attach credentials
        # to an image tag. Send their four small stills in this private reply.
        images = []
        for t, jpeg in frames.items():
            url = f"{base}/{t}.jpg?v={SAMPLE_VERSION}"
            if inline:
                url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
            images.append({"t": t, "url": url})
        return {**result, "label": label, "frames": images}
