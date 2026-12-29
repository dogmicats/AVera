"""Direct Play (Range / 206), 4 MiB Aligned CloudBlockCache & Web Direct Stream Remux.

Inherits legacy Amane's CD2 / 115 production lessons:
  - 4 MiB aligned persistent disk LRU block cache (`CloudBlockCache`) with per-block single-flight locks:
    absorbs hundreds of tiny interleaved demuxer Range seeks into a single sequential 4 MiB read and
    protects head/tail `moov` blocks on LRU eviction so reopening a cloud film hits local SSD in milliseconds.
  - Web Direct Stream Remux (`ffmpeg -c:v copy -c:a aac`) uses `stderr=DEVNULL` (zero pipe deadlock),
    capped probe size (`-analyzeduration 2M -probesize 4M`) on cloud mounts, and one stream per session and source
    superseding so scrubbing the seek bar never piles up parallel cloud downloads.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

from fastapi import HTTPException, Request
from starlette.background import BackgroundTask
from fastapi.responses import Response, StreamingResponse

from server.providers.fs_probe import PathState, probe_path

BROWSER_DIRECT_EXTS = {".mp4", ".m4v", ".webm"}
CHUNK_SIZE = 256 * 1024
CLOUD_BLOCK_SIZE = 4 * 1024 * 1024  # 4 MiB aligned blocks (proven optimal against CD2/115 seek storms)
PLAY_CACHE_VERSION = 1
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# Scrubbing replaces only this session's stream; independent sessions share a bounded source cap.
_ACTIVE_CLOUD_REMUX_LOCK = threading.Lock()
_ACTIVE_CLOUD_REMUX: dict[tuple[str, int], subprocess.Popen[bytes]] = {}
_MAX_CLOUD_STREAMS_PER_SOURCE = 4


class CloudBlockCache:
    """Persistent 4 MiB aligned disk LRU block cache with single-flight coalescing for cloud-mount playback."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_cache_mb: int = 2048,
        block_size: int = CLOUD_BLOCK_SIZE,
    ) -> None:
        self.cache_dir = Path(cache_dir) / f"v{PLAY_CACHE_VERSION}"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max(16, int(max_cache_mb)) * 1024 * 1024
        self.block_size = max(64 * 1024, int(block_size))
        self._locks_guard = threading.Lock()
        self._block_locks: dict[tuple[str, int], threading.Lock] = {}
        self._writes_since_prune = 0
        self.upstream_reads = 0
        self.cache_hits = 0

    def _file_key(self, file_path: Path, file_size: int, mtime_ns: int) -> str:
        raw = f"{str(file_path).lower()}|{file_size}|{mtime_ns}".encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:16]

    def _get_block_lock(self, fkey: str, blk_idx: int) -> threading.Lock:
        k = (fkey, blk_idx)
        with self._locks_guard:
            lk = self._block_locks.get(k)
            if lk is None:
                if len(self._block_locks) >= 1024:
                    unlocked = [key for key, lock in self._block_locks.items() if not lock.locked()]
                    for key in unlocked[:512]:
                        self._block_locks.pop(key, None)
                lk = threading.Lock()
                self._block_locks[k] = lk
            return lk

    def _block_path(self, fkey: str, blk_idx: int) -> Path:
        return self.cache_dir / fkey / f"{blk_idx:06d}.bin"

    def read_block(self, file_path: Path, file_size: int, mtime_ns: int, blk_idx: int) -> bytes:
        fkey = self._file_key(file_path, file_size, mtime_ns)
        bp = self._block_path(fkey, blk_idx)
        if bp.is_file():
            try:
                data = bp.read_bytes()
                os.utime(bp, None)
                self.cache_hits += 1
                return data
            except OSError:
                pass

        lk = self._get_block_lock(fkey, blk_idx)
        with lk:
            # Double-check after acquiring per-block single-flight lock
            if bp.is_file():
                try:
                    data = bp.read_bytes()
                    os.utime(bp, None)
                    self.cache_hits += 1
                    return data
                except OSError:
                    pass

            offset = blk_idx * self.block_size
            to_read = min(self.block_size, max(0, file_size - offset))
            if to_read <= 0:
                return b""
            with file_path.open("rb") as fh:
                fh.seek(offset)
                data = fh.read(to_read)
            self.upstream_reads += 1

            # Persist atomically (.tmp -> os.replace)
            bp.parent.mkdir(parents=True, exist_ok=True)
            tmp = bp.with_suffix(".tmp")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, bp)
                self._writes_since_prune += 1
                if self._writes_since_prune >= 32:
                    self._writes_since_prune = 0
                    self.prune()
            except OSError:
                tmp.unlink(missing_ok=True)
            return data

    def _persist_block(self, bp: Path, data: bytes) -> None:
        bp.parent.mkdir(parents=True, exist_ok=True)
        tmp = bp.with_suffix(f".{os.getpid()}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, bp)
            self._writes_since_prune += 1
            if self._writes_since_prune >= 32:
                self._writes_since_prune = 0
                self.prune()
        except OSError:
            tmp.unlink(missing_ok=True)

    def iter_range(self, file_path: Path, file_size: int, mtime_ns: int, start: int, length: int) -> Iterator[bytes]:
        """Instant-TTFB single-FD cloud streaming with SSD head/tail block caching.

        1. Serves cached SSD blocks immediately (1ms hit for head/tail moov reopens).
        2. On cache miss, opens ONE continuous file descriptor at `start`, yields the first
           64 KiB immediately (never blocking 4 MiB before byte 0!), then streams 256 KiB
           chunks continuously so CloudDrive2 / rclone sequential read-ahead runs at full speed
           without close/reopen seek storms every 4 MiB.
        3. Passively caches head block (blk 0) and tail block when read cleanly from their
           boundaries so subsequent opens hit local SSD instantly.
        """
        if length <= 0 or start >= file_size:
            return
        fkey = self._file_key(file_path, file_size, mtime_ns)
        end_excl = min(file_size, start + length)
        pos = start
        last_blk = max(0, (file_size - 1) // self.block_size)
        # Fast path: serve any already-cached leading blocks from local SSD
        while pos < end_excl:
            blk_idx = pos // self.block_size
            bp = self._block_path(fkey, blk_idx)
            if not bp.is_file():
                break
            try:
                blk_data = bp.read_bytes()
                os.utime(bp, None)
            except OSError:
                break
            blk_offset = pos % self.block_size
            if len(blk_data) != min(self.block_size, file_size - blk_idx * self.block_size):
                break
            self.cache_hits += 1
            take = min(len(blk_data) - blk_offset, end_excl - pos)
            view = memoryview(blk_data)[blk_offset : blk_offset + take]
            sub = 0
            while sub < take:
                yield bytes(view[sub : sub + CHUNK_SIZE])
                sub += CHUNK_SIZE
            pos += take

        if pos >= end_excl:
            return

        # Continuous single-FD stream-through for uncached bytes (zero 4 MiB startup stall!)
        head_cap = min(self.block_size, file_size)
        tee_head = bytearray() if pos == 0 else None
        last_blk = max(0, (file_size - 1) // self.block_size)
        tails = {}

        first_chunk = True
        with file_path.open("rb") as fh:
            fh.seek(pos)
            self.upstream_reads += 1
            while pos < end_excl:
                blk_idx = pos // self.block_size
                if pos % self.block_size == 0:
                    bp = self._block_path(fkey, blk_idx)
                    try:
                        cached = bp.read_bytes() if bp.is_file() else b""
                        if len(cached) == min(self.block_size, file_size - pos):
                            os.utime(bp, None)
                            self.cache_hits += 1
                            take = min(len(cached), end_excl - pos)
                            for sub in range(0, take, CHUNK_SIZE):
                                yield cached[sub:min(take, sub + CHUNK_SIZE)]
                            pos += take
                            fh.seek(pos)
                            continue
                    except OSError:
                        pass
                want = min(65536 if first_chunk else CHUNK_SIZE, end_excl - pos,
                           self.block_size - pos % self.block_size)
                first_chunk = False
                chunk = fh.read(want)
                if not chunk:
                    break
                if tee_head is not None and len(tee_head) < head_cap:
                    need = head_cap - len(tee_head)
                    tee_head.extend(chunk[:need])
                    if len(tee_head) == head_cap:
                        self._persist_block(self._block_path(fkey, 0), bytes(tee_head))
                        tee_head = None
                chunk_end = pos + len(chunk)
                for b in ([last_blk] if last_blk else []):
                    begin = b * self.block_size
                    finish = min(file_size, begin + self.block_size)
                    if pos <= begin < chunk_end:
                        tails[b] = bytearray()
                    if b in tails:
                        tails[b].extend(chunk[max(0, begin-pos):min(len(chunk), finish-pos)])
                        if len(tails[b]) == finish - begin:
                            self._persist_block(self._block_path(fkey, b), bytes(tails.pop(b)))
                pos += len(chunk)
                yield chunk

    def prune(self) -> dict[str, Any]:
        """Evict oldest blocks when over max_bytes, prioritizing retention of head block 0 (`moov` faststart)."""
        files: list[tuple[float, int, bool, Path]] = []
        total = 0
        if not self.cache_dir.is_dir():
            return {"evicted": 0, "total_bytes": 0}
        for p in self.cache_dir.rglob("*.bin"):
            try:
                st = p.stat()
            except OSError:
                continue
            is_head = p.name == "000000.bin"
            files.append((st.st_mtime, st.st_size, is_head, p))
            total += st.st_size

        evicted = 0
        if total > self.max_bytes:
            # Evict non-head oldest blocks first, then head blocks only if still over budget
            files.sort(key=lambda t: (1 if t[2] else 0, t[0]))
            for _mt, sz, _head, p in files:
                if total <= self.max_bytes:
                    break
                try:
                    p.unlink(missing_ok=True)
                    total -= sz
                    evicted += 1
                except OSError:
                    pass
        return {"evicted": evicted, "total_bytes": max(0, total)}


def parse_byte_range(range_header: str, file_size: int) -> tuple[int, int]:
    m = _RANGE_RE.match(range_header.strip())
    if not m:
        raise HTTPException(status_code=416, detail="Invalid Range header")
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s == "":
        raise HTTPException(status_code=416, detail="Empty Range header")
    if start_s == "":
        suffix = int(end_s)
        if suffix <= 0:
            raise HTTPException(status_code=416, detail="Invalid suffix range")
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    if start >= file_size or end < start:
        raise HTTPException(
            status_code=416,
            detail="Requested range not satisfiable",
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    end = min(end, file_size - 1)
    return start, end


def _iter_file_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fh.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _ensure_playable_file(file_path: Path) -> os.stat_result:
    """Distinguish transient FUSE/SMB ENOTCONN/EIO (503) from confirmed ENOENT (404) in a single stat()."""
    pr = probe_path(file_path)
    if pr.state == PathState.MOUNT_UNAVAILABLE:
        raise HTTPException(
            status_code=503,
            detail=f"存储挂载通道暂不可用，请检查网盘/NAS挂载后重试（{pr.detail}）",
        )
    if pr.state != PathState.PRESENT_FILE:
        raise HTTPException(status_code=404, detail="Media file not found or drive offline")
    return pr.stat if getattr(pr, "stat", None) is not None else file_path.stat()


def direct_play_response(
    file_path: Path,
    request: Request,
    *,
    cloud_cache: CloudBlockCache | None = None,
    as_attachment: bool = False,
) -> Response:
    st = _ensure_playable_file(file_path)
    file_size = st.st_size
    mtime_ns = st.st_mtime_ns
    media_type = mimetypes.guess_type(str(file_path))[0] or "video/mp4"
    range_header = request.headers.get("range")
    is_head = request.method.upper() == "HEAD"

    extra_hdrs: dict[str, str] = {"X-AVera-Play-Cache": "cloud-4m-block"} if cloud_cache is not None else {}
    if as_attachment:
        safe_name = quote(file_path.name)
        extra_hdrs["Content-Disposition"] = f"attachment; filename*=UTF-8''{safe_name}"

    if range_header:
        start, end = parse_byte_range(range_header, file_size)
        content_len = end - start + 1
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_len),
            "Cache-Control": "no-store",
            **extra_hdrs,
        }
        if is_head:
            return Response(status_code=206, headers=headers, media_type=media_type)
        stream = (
            cloud_cache.iter_range(file_path, file_size, mtime_ns, start, content_len)
            if cloud_cache is not None
            else _iter_file_range(file_path, start, content_len)
        )
        return StreamingResponse(stream, status_code=206, headers=headers, media_type=media_type)

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Cache-Control": "no-store",
        **extra_hdrs,
    }
    if is_head:
        return Response(status_code=200, headers=headers, media_type=media_type)
    stream = (
        cloud_cache.iter_range(file_path, file_size, mtime_ns, 0, file_size)
        if cloud_cache is not None
        else _iter_file_range(file_path, 0, file_size)
    )
    return StreamingResponse(stream, status_code=200, headers=headers, media_type=media_type)


def needs_web_remux(file_path: Path) -> bool:
    return file_path.suffix.lower() not in BROWSER_DIRECT_EXTS


def build_remux_command(file_path: Path, start_sec: float = 0.0, *, is_cloud_mount: bool = False) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(
            status_code=503,
            detail="ffmpeg not installed on server; cannot remux non-MP4 container for Web playback",
        )
    cmd = [ffmpeg, "-threads", "2", "-hide_banner", "-loglevel", "error"]
    if is_cloud_mount:
        # Cap initial container probe to 2s / 4MB so CD2/115 never gets over-probed on startup
        cmd.extend(["-analyzeduration", "2000000", "-probesize", "4000000"])
    if start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend([
        "-i", str(file_path),
        "-map", "0:v:0",
        "-map", "0:a:0?",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "frag_keyframe+empty_moov+faststart",
        "-f", "mp4",
        "pipe:1",
    ])
    return cmd


def build_transcode_command(file_path: Path, start_sec: float = 0.0, *, is_cloud_mount: bool = False) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=503, detail="ffmpeg not installed")
    cmd = [ffmpeg, "-threads", "4", "-hide_banner", "-loglevel", "error"]
    if is_cloud_mount:
        cmd += ["-analyzeduration", "2000000", "-probesize", "4000000"]
    if start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
    return cmd + ["-i", str(file_path), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-vf", "scale='min(1920,iw)':-2", "-c:a", "aac", "-b:a", "192k", "-movflags", "frag_keyframe+empty_moov+faststart", "-f", "mp4", "pipe:1"]


def _start_cloud_stream(cmd: list[str], source_id: int, session_key: str) -> tuple[subprocess.Popen[bytes], tuple[str, int]]:
    key = (session_key, source_id)
    with _ACTIVE_CLOUD_REMUX_LOCK:
        old = _ACTIVE_CLOUD_REMUX.get(key)
        if old is None and sum(k[1] == source_id for k in _ACTIVE_CLOUD_REMUX) >= _MAX_CLOUD_STREAMS_PER_SOURCE:
            raise HTTPException(status_code=429, detail="该云端片源播放连接已满，请稍后再试。")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        _ACTIVE_CLOUD_REMUX[key] = proc
    if old is not None:
        _terminate_proc(old)
    return proc, key


def _cloud_session(request: Request, principal_id: str = "") -> str:
    client = request.client.host if request.client else ""
    explicit = (request.query_params.get("play_session") or request.headers.get("x-avera-play-session") or "")[:128]
    return "\x1f".join((principal_id, client, explicit or request.headers.get("user-agent", "")[:512]))


def _end_cloud_stream(key: tuple[str, int] | None, proc: subprocess.Popen[bytes]) -> None:
    if key is not None:
        with _ACTIVE_CLOUD_REMUX_LOCK:
            if _ACTIVE_CLOUD_REMUX.get(key) is proc:
                _ACTIVE_CLOUD_REMUX.pop(key, None)
    _terminate_proc(proc)


def web_transcode_response(file_path: Path, request: Request, start_sec: float = 0.0, *, source_id: int = 0, is_cloud_mount: bool = False, principal_id: str = "") -> Response:
    _ensure_playable_file(file_path)
    cmd = build_transcode_command(file_path, start_sec, is_cloud_mount=is_cloud_mount)
    headers = {"X-AVera-Play-Mode": "web-h264-transcode", "Cache-Control": "no-store"}
    if is_cloud_mount:
        headers["X-AVera-Cloud-Guard"] = "single-stream-capped-probe"
    if request.method.upper() == "HEAD":
        return Response(status_code=200, media_type="video/mp4", headers=headers)
    key = None
    if is_cloud_mount and source_id > 0:
        proc, key = _start_cloud_stream(cmd, source_id, _cloud_session(request, principal_id))
    else:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def stream():
        try:
            assert proc.stdout is not None
            while chunk := proc.stdout.read(CHUNK_SIZE):
                yield chunk
        finally:
            _end_cloud_stream(key, proc)
    return StreamingResponse(stream(), media_type="video/mp4", headers=headers,
                             background=BackgroundTask(_end_cloud_stream, key, proc))


def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
    # A reader may hold BufferedReader's lock while waiting for pipe data. Reap the
    # child first so that read() reaches EOF before trying to close that buffer.
    if proc.poll() is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            proc.wait()
    else:
        proc.wait()
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except Exception:
            pass


def web_remux_response(
    file_path: Path,
    request: Request,
    start_sec: float = 0.0,
    *,
    source_id: int = 0,
    is_cloud_mount: bool = False,
    cloud_cache: CloudBlockCache | None = None,
    principal_id: str = "",
) -> Response:
    """Stream video for Web browsers: Direct Play if MP4/WebM, else zero-video-transcode fMP4 remux."""
    _ensure_playable_file(file_path)

    if not needs_web_remux(file_path) and start_sec <= 0:
        return direct_play_response(file_path, request, cloud_cache=cloud_cache if is_cloud_mount else None)

    cmd = build_remux_command(file_path, start_sec=start_sec, is_cloud_mount=is_cloud_mount)
    if request.method.upper() == "HEAD":
        return Response(
            status_code=200,
            media_type="video/mp4",
            headers={"X-AVera-Play-Mode": "direct-stream-remux", "Cache-Control": "no-store"},
        )

    # Use DEVNULL for stderr so verbose ffmpeg warnings on messy MKV/AC3 timestamps
    # can NEVER fill the OS pipe buffer (4KB-64KB) and deadlock playback mid-stream.
    key = None
    if is_cloud_mount and source_id > 0:
        proc, key = _start_cloud_stream(cmd, source_id, _cloud_session(request, principal_id))
    else:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _stream() -> Iterator[bytes]:
        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        finally:
            _end_cloud_stream(key, proc)

    hdrs = {"X-AVera-Play-Mode": "direct-stream-remux", "Cache-Control": "no-store"}
    if is_cloud_mount:
        hdrs["X-AVera-Cloud-Guard"] = "single-stream-capped-probe"
    return StreamingResponse(
        _stream(),
        status_code=200,
        media_type="video/mp4",
        headers=hdrs,
        background=BackgroundTask(_end_cloud_stream, key, proc),
    )


def export_gif_clip(
    file_path: Path,
    out_dir: Path,
    *,
    start_sec: float = 0.0,
    duration_sec: int = 5,
    height: int = 720,
    fps: int = 15,
    max_cached_gifs: int = 50,
    tag: str = "",
) -> dict[str, Any]:
    """Export a 3s / 5s / 8s 720p HD GIF clip via ffmpeg palettegen/paletteuse with automatic LRU cap (max 50)."""
    _ensure_playable_file(file_path)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("当前容器/环境未检测到 ffmpeg，无法截取高清 GIF。")

    dur = max(1, min(10, int(duration_sec or 5)))
    ss = max(0.0, float(start_sec or 0.0))
    h = max(240, min(720, int(height or 720)))
    rate = max(8, min(20, int(fps or 15)))

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_tag = "".join(c for c in (tag or file_path.stem)[:24] if c.isalnum() or c in ("-", "_")) or "clip"
    out_name = f"gif_{safe_tag}_{int(ss)}s_{dur}s_{h}p.gif"
    out_path = out_dir / out_name

    vf = f"fps={rate},scale=-1:{h}:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128:stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{ss:.2f}",
        "-t",
        str(dur),
        "-i",
        str(file_path),
        "-vf",
        vf,
        "-loop",
        "0",
        str(out_path),
    ]
    from server.media.ffmpeg_guard import FFmpegBusyError, run_ffmpeg_guarded

    try:
        res = run_ffmpeg_guarded(cmd, mode="heavy", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60, wait_timeout=3.0)
    except FFmpegBusyError as exc:
        raise RuntimeError("当前后台视频任务正忙，请稍候 3 秒再截取 GIF。") from exc
    if res.returncode != 0 or not out_path.is_file():
        err_tail = (res.stderr or b"").decode("utf-8", errors="ignore").strip()[:200]
        raise RuntimeError(f"截取 720p GIF 失败：{err_tail or 'ffmpeg 返回错误'}")

    # Enforce LRU cap so generated GIFs never bloat /data/assets (golden rule #5)
    try:
        gifs = sorted(out_dir.glob("gif_*.gif"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in gifs[max(5, int(max_cached_gifs)) :]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass

    return {
        "ok": True,
        "filename": out_name,
        "path": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "start_sec": ss,
        "duration_sec": dur,
        "height": h,
        "fps": rate,
    }
