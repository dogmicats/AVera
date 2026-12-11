"""Direct Play (Range / 206), 4 MiB Aligned CloudBlockCache & Web Direct Stream Remux.

Inherits legacy Amane's CD2 / 115 production lessons:
  - 4 MiB aligned persistent disk LRU block cache (`CloudBlockCache`) with per-block single-flight locks:
    absorbs hundreds of tiny interleaved demuxer Range seeks into a single sequential 4 MiB read and
    protects head/tail `moov` blocks on LRU eviction so reopening a cloud film hits local SSD in milliseconds.
  - Web Direct Stream Remux (`ffmpeg -c:v copy -c:a aac`) uses `stderr=DEVNULL` (zero pipe deadlock),
    capped probe size (`-analyzeduration 2M -probesize 4M`) on cloud mounts, and single-active-remux-per-source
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
from fastapi.responses import Response, StreamingResponse

from server.providers.fs_probe import PathState, probe_path

BROWSER_DIRECT_EXTS = {".mp4", ".m4v", ".webm"}
CHUNK_SIZE = 256 * 1024
CLOUD_BLOCK_SIZE = 4 * 1024 * 1024  # 4 MiB aligned blocks (proven optimal against CD2/115 seek storms)
PLAY_CACHE_VERSION = 1
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# Track at most 1 active ffmpeg remux process per cloud source_id (scrubbing cancels stale remux immediately)
_ACTIVE_CLOUD_REMUX_LOCK = threading.Lock()
_ACTIVE_CLOUD_REMUX: dict[int, subprocess.Popen[bytes]] = {}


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

    def iter_range(self, file_path: Path, file_size: int, mtime_ns: int, start: int, length: int) -> Iterator[bytes]:
        pos = start
        end_excl = start + length
        while pos < end_excl:
            blk_idx = pos // self.block_size
            blk_offset = pos % self.block_size
            blk_data = self.read_block(file_path, file_size, mtime_ns, blk_idx)
            if not blk_data or blk_offset >= len(blk_data):
                break
            take = min(len(blk_data) - blk_offset, end_excl - pos)
            view = memoryview(blk_data)[blk_offset : blk_offset + take]
            # Yield in browser-friendly 256 KB sub-chunks
            sub = 0
            while sub < take:
                yield bytes(view[sub : sub + CHUNK_SIZE])
                sub += CHUNK_SIZE
            pos += take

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


def _ensure_playable_file(file_path: Path) -> None:
    """Distinguish transient FUSE/SMB ENOTCONN/EIO (503) from confirmed ENOENT (404)."""
    pr = probe_path(file_path)
    if pr.state == PathState.MOUNT_UNAVAILABLE:
        raise HTTPException(
            status_code=503,
            detail=f"存储挂载通道暂不可用，请检查网盘/NAS挂载后重试（{pr.detail}）",
        )
    if pr.state != PathState.PRESENT_FILE:
        raise HTTPException(status_code=404, detail="Media file not found or drive offline")


def direct_play_response(
    file_path: Path,
    request: Request,
    *,
    cloud_cache: CloudBlockCache | None = None,
    as_attachment: bool = False,
) -> Response:
    _ensure_playable_file(file_path)

    st = file_path.stat()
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
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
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
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    # On cloud mounts, supersede any stale remux process for the same source_id immediately
    # so rapid seek-bar scrubbing NEVER spawns parallel cloud downloads against 115/CD2!
    if is_cloud_mount and source_id > 0:
        with _ACTIVE_CLOUD_REMUX_LOCK:
            old = _ACTIVE_CLOUD_REMUX.get(source_id)
            _ACTIVE_CLOUD_REMUX[source_id] = proc
        if old is not None and old is not proc:
            _terminate_proc(old)

    def _stream() -> Iterator[bytes]:
        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        finally:
            if is_cloud_mount and source_id > 0:
                with _ACTIVE_CLOUD_REMUX_LOCK:
                    if _ACTIVE_CLOUD_REMUX.get(source_id) is proc:
                        _ACTIVE_CLOUD_REMUX.pop(source_id, None)
            _terminate_proc(proc)

    hdrs = {"X-AVera-Play-Mode": "direct-stream-remux", "Cache-Control": "no-store"}
    if is_cloud_mount:
        hdrs["X-AVera-Cloud-Guard"] = "single-stream-capped-probe"
    return StreamingResponse(
        _stream(),
        status_code=200,
        media_type="video/mp4",
        headers=hdrs,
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
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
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
