"""Background poster and preview reads must not own the user's filename."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from server.media import ffmpeg_guard as guard
from server.media import fingerprint


@pytest.fixture()
def movie(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("Local frame capture requires FFmpeg")
    path = tmp_path / "测试 短片.mp4"
    # Put the moov atom last: a non-seekable input cannot decode this file.
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=12",
                    "-t", "6", "-c:v", "mpeg4", "-threads", "1", str(path)], check=True)
    return path


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")
def test_movable_frame_input_seeks_and_can_be_renamed_while_ffmpeg_is_reading(movie, monkeypatch):
    exe = shutil.which("ffmpeg")
    if not guard._supports_seekable_fd(exe, os.stat(exe).st_mtime_ns):
        pytest.skip("Installed FFmpeg lacks seekable file descriptor input")
    cmd = [exe, "-nostdin", "-loglevel", "error", "-ss", "3", "-i", str(movie),
           "-frames:v", "6", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    expected = guard.run_ffmpeg_guarded(cmd, stdout=subprocess.PIPE, check=True)
    assert len(expected.stdout) == 320 * 180 * 3 * 6
    moved = movie.with_name("已移动.mp4")
    handles = []

    def move_on_first_frame(args, *, stdin, timeout, check, **kwargs):
        handles.append(stdin)
        assert args[args.index("-i") + 1] == "fd:"
        # The pipe is smaller than one frame. The process cannot finish until we drain it.
        with subprocess.Popen(args, stdin=stdin, **kwargs) as proc:
            try:
                first = proc.stdout.read(1)
                assert first and proc.poll() is None
                movie.rename(moved)
                remaining, _ = proc.communicate(timeout=timeout)
                assert proc.returncode == 0
                return subprocess.CompletedProcess(args, proc.returncode, first + remaining)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()

    monkeypatch.setattr(guard.subprocess, "run", move_on_first_frame)
    result = guard.run_ffmpeg_guarded(cmd, movable_input=str(movie), stdout=subprocess.PIPE, check=True)
    assert result.stdout == expected.stdout
    assert handles and handles[0].closed
    assert moved.is_file() and not movie.exists() and str(movie) in cmd


@pytest.mark.parametrize("preview,replace_at", [(False, 1), (True, 1), (True, 3)])
def test_same_size_replacement_is_not_assigned_a_late_poster_or_stills(movie, tmp_path, monkeypatch, preview, replace_at):
    target = tmp_path / "frames"
    capture = guard.run_ffmpeg_guarded
    completed = []

    def replace_after_read(cmd, **kw):
        result = capture(cmd, **kw)
        if result.returncode == 0 and Path(cmd[-1]).stat().st_size > 200:
            completed.append(cmd[-1])
            if len(completed) != replace_at:
                return result
            old = movie.stat()
            movie.rename(tmp_path / "moved.mp4")
            movie.write_bytes(b"\0" * old.st_size)
            os.utime(movie, ns=(old.st_atime_ns, old.st_mtime_ns))
        return result

    monkeypatch.setattr(guard, "run_ffmpeg_guarded", replace_after_read)
    if preview:
        assert fingerprint.extract_skip_intro_previews(movie, target, duration_sec=6) == []
    else:
        assert fingerprint.extract_smart_frame_poster(movie, target, duration_sec=6) == ""
    assert len(completed) == replace_at and not list(target.iterdir())


def test_local_poster_and_four_frames_are_still_available(movie, tmp_path):
    dst = tmp_path / "frames"
    poster = fingerprint.extract_smart_frame_poster(movie, dst, duration_sec=6)
    frames = fingerprint.extract_skip_intro_previews(movie, dst, duration_sec=6)
    assert poster and len(frames) == 4
    assert len({Path(f).read_bytes() for f in [poster, *frames]}) == 5
    assert not list(dst.glob("*.tmp.webp"))


def test_older_ffmpeg_without_fd_uses_the_original_path(movie, tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_supports_seekable_fd", lambda *_: False)
    result = fingerprint.extract_smart_frame_poster(movie, tmp_path / "legacy", duration_sec=6)
    assert result and Path(result).stat().st_size > 200
