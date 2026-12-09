"""Direct Play (Range / 206) and Web Direct Stream Remux (ffmpeg -c:v copy -c:a aac)."""

from __future__ import annotations

import mimetypes
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterator

from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

BROWSER_DIRECT_EXTS = {".mp4", ".m4v", ".webm"}
CHUNK_SIZE = 256 * 1024
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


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


def direct_play_response(file_path: Path, request: Request) -> Response:
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found or drive offline")

    file_size = file_path.stat().st_size
    media_type = mimetypes.guess_type(str(file_path))[0] or "video/mp4"
    range_header = request.headers.get("range")
    is_head = request.method.upper() == "HEAD"

    if range_header:
        start, end = parse_byte_range(range_header, file_size)
        content_len = end - start + 1
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_len),
            "Cache-Control": "no-store",
        }
        if is_head:
            return Response(status_code=206, headers=headers, media_type=media_type)
        return StreamingResponse(
            _iter_file_range(file_path, start, content_len),
            status_code=206,
            headers=headers,
            media_type=media_type,
        )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Cache-Control": "no-store",
    }
    if is_head:
        return Response(status_code=200, headers=headers, media_type=media_type)
    return StreamingResponse(
        _iter_file_range(file_path, 0, file_size),
        status_code=200,
        headers=headers,
        media_type=media_type,
    )


def needs_web_remux(file_path: Path) -> bool:
    return file_path.suffix.lower() not in BROWSER_DIRECT_EXTS


def build_remux_command(file_path: Path, start_sec: float = 0.0) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(
            status_code=503,
            detail="ffmpeg not installed on server; cannot remux non-MP4 container for Web playback",
        )
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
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


def web_remux_response(file_path: Path, request: Request, start_sec: float = 0.0) -> Response:
    """Stream video for Web browsers: Direct Play if MP4/WebM, else zero-video-transcode fMP4 remux."""
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found or drive offline")

    if not needs_web_remux(file_path) and start_sec <= 0:
        return direct_play_response(file_path, request)

    cmd = build_remux_command(file_path, start_sec=start_sec)
    if request.method.upper() == "HEAD":
        return Response(
            status_code=200,
            media_type="video/mp4",
            headers={"X-AVera-Play-Mode": "direct-stream-remux", "Cache-Control": "no-store"},
        )

    # Use DEVNULL for stderr so verbose ffmpeg warnings on messy MKV/AC3 timestamps
    # can NEVER fill the OS pipe buffer (4KB-64KB) and deadlock playback mid-stream.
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
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

    return StreamingResponse(
        _stream(),
        status_code=200,
        media_type="video/mp4",
        headers={"X-AVera-Play-Mode": "direct-stream-remux", "Cache-Control": "no-store"},
    )
