"""Read one explicitly selected edition and prove a complete, independent local copy.

The host never treats a playback URL as a download grant. The generic mounted-file
reader is read-only. Provider implementations live outside the transfer queue.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import stat
import subprocess
import threading
import time
from concurrent.futures import Future
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

from server.ingest import probe_worker
from server.scraper.organizer import find_companion_subtitles, sanitize_segment

BLOCK = 4 * 1024 * 1024
HEADROOM = 32 * 1024 * 1024
FORMATS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv", ".ts", ".m2ts"}
DEMUXERS = "mov,matroska,webm,avi,asf,mpegts,flv,mpeg"
EXTENSIONS = {".nfo", ".jpg", ".jpeg", ".png", ".webp"}
MAX_SIDECARS = 64
MAX_SIDECAR_BYTES = 192 * 1024 * 1024


class CopyIssue(Exception):
    """Reason code only. Never put paths or signed URLs in an end-user message."""


def stamp(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def regular(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        return expected(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
    except OSError:
        return False


def confined(root: Path, path: Path, *, directory: bool = False) -> Path:
    if not regular(path, directory=directory):
        raise CopyIssue("unavailable")
    resolved = path.resolve(strict=True)
    base = root.resolve(strict=True)
    if resolved == base or not resolved.is_relative_to(base) or not path.is_relative_to(root):
        raise CopyIssue("changed")
    return resolved


@dataclass(frozen=True)
class ExportProvider:
    plugin_id: str
    revision: str
    prefix: str = field(repr=False)
    open_export: Callable = field(repr=False)

    @classmethod
    def valid_prefix(cls, prefix: str) -> bool:
        if not isinstance(prefix, str) or not prefix or any(c in prefix for c in "?#"):
            return False
        try:
            p = urlsplit(prefix)
            return bool(p.scheme in ("http", "https") and p.hostname and p.port != 0
                        and p.username is None and p.password is None and not p.query and not p.fragment
                        and p.path.endswith("/") and not re.search(r"[\\\s\x00-\x1f]", prefix)
                        and cls._matches(p, p))
        except ValueError:
            return False

    def valid(self) -> bool:
        return self.valid_prefix(self.prefix)

    @staticmethod
    def _matches(scope, target) -> bool:
        path = unquote(target.path)
        return (scope.scheme == target.scheme and scope.netloc.lower() == target.netloc.lower()
                and target.path.startswith(scope.path) and "\\" not in path
                and "%" not in path and not any(part in (".", "..") for part in path.split("/")))

    def covers(self, url: str) -> bool:
        try:
            return self._matches(urlsplit(self.prefix), urlsplit(url))
        except (TypeError, ValueError):
            return False


def evidence(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _stream_blocks(handle):
    # On a slow mount a blocking 4 MiB first read can hide progress for minutes.
    # Start small, grow only when reads actually complete quickly. Keep a single
    # sequential reader and the existing independent durable checkpoint policy.
    size = min(BLOCK, 32 * 1024)
    while True:
        start = time.monotonic()
        chunk = handle.read(size)
        if not chunk:
            return
        delay = time.monotonic() - start
        yield chunk
        if delay < .12:
            size = min(BLOCK, size * 2)
        elif delay > .7:
            size = min(BLOCK, max(16 * 1024, size // 2))


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        yield from _stream_blocks(handle)


def cancellable_blocks(chunks, cancelled: Callable, defer: Callable):
    """Pull one mount block at a time. The reader owns no destination or database.

    A kernel read already in flight can outlive cancellation. Keep the source
    reserved until it closes, discard its result and never request another block.
    """
    pull = threading.Event()
    stop = threading.Event()
    reply = queue.Queue(maxsize=1)
    end = object()
    closed = Future()

    def run():
        try:
            with closing(chunks):
                while True:
                    pull.wait()
                    pull.clear()
                    if stop.is_set() or cancelled():
                        return
                    try:
                        data = next(chunks)
                    except StopIteration:
                        reply.put((end, None))
                        return
                    except Exception as exc:
                        reply.put((None, exc))
                        return
                    reply.put((data, None))
        finally:
            closed.set_result(None)

    thread = threading.Thread(target=run, daemon=True, name="local-mount-reader")
    thread.start()
    try:
        while True:
            if cancelled():
                raise CopyIssue("cancelled")
            pull.set()
            while True:
                try:
                    data, error = reply.get(timeout=.1)
                    break
                except queue.Empty:
                    if cancelled():
                        raise CopyIssue("cancelled")
                    if closed.done() and reply.empty():
                        raise CopyIssue("source")
            if cancelled():
                raise CopyIssue("cancelled")
            if error:
                raise error
            if data is end:
                return
            yield data
    finally:
        stop.set()
        pull.set()
        # The file handle must close before the durable reservation can be lifted.
        thread.join(.1)
        if not closed.done():
            defer(closed)


def stable_identity(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise CopyIssue("changed")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def digest_file(path: Path, check: Callable[[], None] = lambda: None, *, on_read=None) -> str:
    if not regular(path):
        raise CopyIssue("changed")
    digest = hashlib.sha256()
    read = 0
    for data in _chunks(path):
        check()
        digest.update(data)
        if on_read:
            read += len(data)
            on_read(read)
    return digest.hexdigest()


@contextmanager
def mounted_file(source: Path):
    before = evidence(source)
    if source.suffix.lower() not in FORMATS or before[0] <= 0:
        raise CopyIssue("invalid")
    yield {"chunks": _chunks(source), "size_bytes": before[0], "suffix": source.suffix.lower(),
           "same_cut": True, "revision": str(before[1])}
    if not regular(source) or evidence(source) != before:
        raise CopyIssue("changed")


def verify_space(directory: Path, remaining: int = 0) -> None:
    if shutil.disk_usage(directory).free < max(0, remaining) + HEADROOM:
        raise CopyIssue("space")


def _record_ownership(path: Path):
    # The data file is already open with mode xb. A collision cannot become ours.
    with (path.parent / ".avera-staged").open("a", encoding="utf-8") as log:
        log.write(json.dumps(path.name) + "\n")



# A crash can leave extra unwritten/unconfirmed blocks after the last durable
# checkpoint. Only reuse the authenticated prefix of a file owned by this job.
CHECKPOINT = 16 * BLOCK
SAMPLE = 64 * 1024


def _extent(path: Path) -> str:
    """An in-place edit, replaced mount or changed file must invalidate the prefix."""
    st = path.stat()
    return stamp(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _local_id(handle) -> str:
    st = os.fstat(handle.fileno())
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise CopyIssue("conflict")
    return stamp(st.st_dev, st.st_ino)


def _resume_prefix(path: Path, source: Path, record: dict, size: int, check: Callable):
    """Rehash the actual local bytes, then compare small remote boundary samples."""
    at = int(record.get("bytes") or 0)
    if record.get("extent") != _extent(source) or not 0 < at <= size:
        raise CopyIssue("changed")
    if (not regular(path) or path.stat().st_size < at or record.get("name") != path.name
            or path.stat().st_nlink != 1):
        raise CopyIssue("conflict")
    digest = hashlib.sha256()
    with path.open("rb") as previous, source.open("rb") as origin:
        if record.get("file") != _local_id(previous):
            raise CopyIssue("conflict")
        while previous.tell() < at:
            check()
            piece = previous.read(min(BLOCK, at - previous.tell()))
            if not piece:
                raise CopyIssue("incomplete")
            digest.update(piece)
        if digest.hexdigest() != record.get("sha256"):
            raise CopyIssue("incomplete")
        n = min(SAMPLE, at)
        for pos in sorted({0, (at - n) // 2, at - n}):
            check()
            previous.seek(pos)
            origin.seek(pos)
            data = previous.read(n)
            if len(data) != n or origin.read(n) != data:
                raise CopyIssue("changed")
    return at, digest


def _remainder(path: Path, offset: int) -> Iterator[bytes]:
    with path.open("rb") as handle:
        handle.seek(offset)
        yield from _stream_blocks(handle)


def receive(stage: Path, base: str, stream: dict[str, Any], check: Callable,
            progress: Callable, limit: int, *, source: Path | None = None, resume: dict | None = None,
            checkpoint: Callable | None = None, mount_reader: Callable | None = None) -> dict[str, Any]:
    """Write exclusively to an owned stage. Unknown sizes need independent hash evidence."""
    suffix = str(stream.get("suffix") or "").lower()
    size = int(stream.get("size_bytes") or 0)
    expected = str(stream.get("sha256") or "").lower()
    if suffix not in FORMATS or size < 0 or (not size and not expected):
        raise CopyIssue("invalid")
    if expected and not re.fullmatch("[0-9a-f]{64}", expected):
        raise CopyIssue("invalid")
    if size > limit:
        raise CopyIssue("capacity")
    name = sanitize_segment(base, max_bytes=128, fallback="AVera") + suffix
    dst = stage / name
    if "staged_path" in stream:
        try:
            src = Path(stream["staged_path"])
            before = stable_identity(src)
            if not size or before[2] != size or before[0] != stage.stat().st_dev or dst.exists() or dst.is_symlink():
                raise CopyIssue("changed")
            check()
            _record_ownership(dst)
            os.replace(src, dst)
            after = stable_identity(dst)
            # Rename may change ctime; the underlying file and content metadata must match.
            if after[:4] != before[:4]:
                raise CopyIssue("changed")
            sha = expected or digest_file(dst, check)
            if stable_identity(dst) != after:
                raise CopyIssue("changed")
            progress(size, size)
            return {"name": name, "bytes": size, "sha256": sha, "same_cut": False,
                    "revision": stamp(stream.get("revision") or ""), "sidecars": [], "_identity": after}
        except (OSError, TypeError, ValueError):
            raise CopyIssue("changed") from None
    count = 0
    digest = hashlib.sha256()
    chunks = stream["chunks"]
    extent = _extent(source) if source is not None else ""
    if resume:
        if not extent:
            raise CopyIssue("changed")
        count, digest = _resume_prefix(dst, source, resume, size, check)
        chunks = _remainder(source, count)
    verify_space(stage, size - count)
    progress(count, size)
    saved = count
    reader = closing(mount_reader(chunks)) if mount_reader else nullcontext(chunks)
    with dst.open("r+b" if resume else "xb") as out, reader as blocks:
        if resume:
            if _local_id(out) != resume["file"]:
                raise CopyIssue("conflict")
            out.seek(count)
            out.truncate()
        else:
            _record_ownership(dst)

        def commit_prefix():
            nonlocal saved
            if not (checkpoint and extent and count >= BLOCK and count > saved):
                return
            out.flush()
            os.fsync(out.fileno())
            checkpoint({"name": name, "extent": extent, "bytes": count, "size": size,
                        "sha256": digest.hexdigest(), "file": _local_id(out)})
            saved = count

        try:
            for data in blocks:
                check()
                if not isinstance(data, (bytes, bytearray, memoryview)):
                    raise CopyIssue("invalid")
                if not data:
                    continue
                if count + len(data) > limit:
                    raise CopyIssue("capacity")
                if size and count + len(data) > size:
                    raise CopyIssue("incomplete")
                if count // CHECKPOINT != (count + len(data)) // CHECKPOINT or not count:
                    verify_space(stage, len(data))
                if out.write(data) != len(data):
                    raise CopyIssue("incomplete")
                digest.update(data)
                count += len(data)
                if count - saved >= CHECKPOINT:
                    commit_prefix()
                progress(count, size)
                check()
            commit_prefix()
            out.flush()
            os.fsync(out.fileno())
        except (CopyIssue, OSError):
            commit_prefix()
            raise
    if extent and _extent(source) != extent:
        raise CopyIssue("changed")
    sha = digest.hexdigest()
    if not count or (size and count != size) or (expected and sha != expected) or dst.stat().st_size != count:
        raise CopyIssue("incomplete")
    return {"name": name, "bytes": count, "sha256": sha, "same_cut": stream.get("same_cut") is True,
            "revision": stamp(stream.get("revision") or ""), "sidecars": [],
            "_identity": stable_identity(dst)}


def copy_companions(source: Path, folder: Path, record: dict, check: Callable, *, mount_reader=None) -> None:
    """Copy only unambiguous same-stem sidecars. Never copy a shared series folder."""
    pairs = list(find_companion_subtitles(source))
    stem = source.stem.casefold()
    for f in source.parent.iterdir():
        if f.suffix.lower() not in EXTENSIONS:
            continue
        if f.stem.casefold() in (stem, stem + "-poster", stem + "-fanart", stem + "-thumb"):
            pairs.append((f, f.name[len(source.stem):]))
    total = 0
    dest_stem = Path(record["name"]).stem
    for src, tail in pairs:
        check()
        if not regular(src):
            raise CopyIssue("sidecar")
        src = confined(source.parent, src)
        before = evidence(src)
        total += before[0]
        if len(pairs) > MAX_SIDECARS or total > MAX_SIDECAR_BYTES:
            raise CopyIssue("sidecar")
        name = dest_stem + tail
        if Path(name).name != name or any(c in tail for c in ("/", "\\", ":")):
            raise CopyIssue("sidecar")
        dest = folder / name
        verify_space(folder, before[0])
        digest = hashlib.sha256()
        chunks = _chunks(src)
        reader = closing(mount_reader(chunks)) if mount_reader else closing(chunks)
        with dest.open("xb") as out, reader as blocks:
            _record_ownership(dest)
            for chunk in blocks:
                check()
                if out.tell() + len(chunk) > before[0]:
                    raise CopyIssue("sidecar")
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if evidence(src) != before or dest.stat().st_size != before[0]:
            raise CopyIssue("sidecar")
        record["sidecars"].append({"name": name, "bytes": before[0], "sha256": digest.hexdigest()})


def verify_folder(folder: Path, record: dict, check: Callable, *, on_read=None) -> Path:
    for entry in [record, *record["sidecars"]]:
        check()
        filename = entry["name"]
        if Path(filename).name != filename:
            raise CopyIssue("changed")
        f = confined(folder, folder / filename)
        before = stable_identity(f)
        if (before[2] != entry["bytes"] or
                digest_file(f, check, on_read=on_read if entry is record else None) != entry["sha256"] or
                stable_identity(f) != before):
            raise CopyIssue("incomplete")
    return folder / record["name"]


def verify_video(path: Path) -> dict:
    """Only inspect the completed *local* media. Reject text, playlists and non-video responses."""
    if not regular(path) or path.suffix.lower() not in FORMATS:
        raise CopyIssue("invalid")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise CopyIssue("tools")
    # A local filename cannot grant the demuxer access to a network protocol.
    limits = ["-protocol_whitelist", "file", "-format_whitelist", DEMUXERS]
    opts = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=40)
    try:
        probe = probe_worker.run([ffprobe, "-v", "error", *limits, "-select_streams", "V:0",
                                "-show_entries", "stream=width,height,duration,codec_name:format=duration",
                                "-of", "json", str(path)], **opts)
        if probe.returncode:
            raise CopyIssue("invalid")
        info = json.loads(probe.stdout)
        video = info["streams"][0]
        width, height = int(video["width"]), int(video["height"])
        duration = float(info["format"].get("duration") or video.get("duration") or 0)
        if not (width > 0 and height > 0 and 0 < duration < 1_000_000):
            raise CopyIssue("invalid")
        for at in (0, max(0, duration - min(2.0, duration * .2))):
            frame = probe_worker.run([ffmpeg, "-v", "error", "-nostdin", "-threads", "1", *limits,
                                    "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:V:0",
                                    "-frames:v", "1", "-vf", "scale=8:8", "-pix_fmt", "rgb24",
                                    "-f", "rawvideo", "pipe:1"], **opts)
            if frame.returncode or len(frame.stdout) != 8 * 8 * 3:
                raise CopyIssue("invalid")
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise CopyIssue("probe_wait") from exc
    except (ValueError, IndexError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise CopyIssue("invalid") from exc
    return {"video_width": width, "video_height": height, "duration_sec": max(1, round(duration)),
            "media_info": {"codec": str(video.get("codec_name") or ""), "container": path.suffix[1:]}}
