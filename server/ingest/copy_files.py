"""Read one explicitly selected edition and prove a complete, independent local copy.

The host never treats a playback URL as a download grant. The generic mounted-file
reader is read-only. Provider implementations live outside the transfer queue.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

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


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(BLOCK):
            yield chunk


def digest_file(path: Path, check: Callable[[], None] = lambda: None) -> str:
    if not regular(path):
        raise CopyIssue("changed")
    digest = hashlib.sha256()
    for data in _chunks(path):
        check()
        digest.update(data)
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


def receive(stage: Path, base: str, stream: dict[str, Any], check: Callable,
            progress: Callable, limit: int) -> dict[str, Any]:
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
    verify_space(stage, size)
    name = sanitize_segment(base, max_bytes=128, fallback="AVera") + suffix
    dst = stage / name
    count = 0
    digest = hashlib.sha256()
    progress(0, size)
    with dst.open("xb") as out:
        _record_ownership(dst)
        for data in stream["chunks"]:
            check()
            if not isinstance(data, (bytes, bytearray, memoryview)):
                raise CopyIssue("invalid")
            if not data:
                continue
            if count + len(data) > limit:
                raise CopyIssue("capacity")
            if size and count + len(data) > size:
                raise CopyIssue("incomplete")
            if count // (16 * BLOCK) != (count + len(data)) // (16 * BLOCK) or not count:
                verify_space(stage, len(data))
            out.write(data)
            digest.update(data)
            count += len(data)
            progress(count, size)
        out.flush()
        os.fsync(out.fileno())
    sha = digest.hexdigest()
    if not count or (size and count != size) or (expected and sha != expected) or dst.stat().st_size != count:
        raise CopyIssue("incomplete")
    return {"name": name, "bytes": count, "sha256": sha, "same_cut": stream.get("same_cut") is True,
            "revision": stamp(stream.get("revision") or ""), "sidecars": []}


def copy_companions(source: Path, folder: Path, record: dict, check: Callable) -> None:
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
        with dest.open("xb") as out:
            _record_ownership(dest)
            for chunk in _chunks(src):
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


def verify_folder(folder: Path, record: dict, check: Callable) -> Path:
    for entry in [record, *record["sidecars"]]:
        check()
        filename = entry["name"]
        if Path(filename).name != filename:
            raise CopyIssue("changed")
        f = confined(folder, folder / filename)
        if f.stat().st_size != entry["bytes"] or digest_file(f, check) != entry["sha256"]:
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
        probe = subprocess.run([ffprobe, "-v", "error", *limits, "-select_streams", "V:0",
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
            frame = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-threads", "1", *limits,
                                    "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:V:0",
                                    "-frames:v", "1", "-vf", "scale=8:8", "-pix_fmt", "rgb24",
                                    "-f", "rawvideo", "pipe:1"], **opts)
            if frame.returncode or len(frame.stdout) != 8 * 8 * 3:
                raise CopyIssue("invalid")
    except (OSError, ValueError, IndexError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise CopyIssue("invalid") from exc
    return {"video_width": width, "video_height": height, "duration_sec": max(1, round(duration)),
            "media_info": {"codec": str(video.get("codec_name") or ""), "container": path.suffix[1:]}}
