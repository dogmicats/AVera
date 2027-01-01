"""Run fixed local video probes outside the server's file-descriptor table.

Private pipes only. Start before background readers open cloud files. The parent
also times process creation, which communicate(timeout=...) does not cover.
"""
import base64
import contextvars
import json
import os
import queue
import signal
import subprocess
import sys
import threading
from pathlib import Path

_current = contextvars.ContextVar("local_media_probe", default=None)


def run(argv, **opts):
    worker = _current.get()
    if worker is None:
        from server.media import isolated_run
        return isolated_run.run(argv, **opts)
    return worker.call(argv, opts["timeout"])


def _serve():
    for line in sys.stdin.buffer:
        argv = json.loads(line)
        if (Path(argv[0]).name.lower() not in ("ffmpeg", "ffprobe", "ffmpeg.exe", "ffprobe.exe") or
                argv[argv.index("-protocol_whitelist")+1] != "file"):
            return
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if len(result.stdout) > 65536:
            return
        print(json.dumps([result.returncode, base64.b64encode(result.stdout).decode("ascii")]), flush=True)


def _retire(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
    except ProcessLookupError:
        return
    finally:
        # Never wait on the request thread for a process stuck in kernel I/O.
        def reap():
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
        threading.Thread(target=reap, daemon=True).start()


class ProbeWorker:
    """A single consumer, owned by one local copy queue."""
    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._pending = None
        self._closed = False
        self._spawning = threading.Lock()

    def _launch(self):
        return subprocess.Popen([sys.executable, "-I", "-B", "-S", str(Path(__file__).absolute())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                start_new_session=True)

    def warm(self):
        with self._lock:
            if self._pending is None and not self._closed and self._proc is None:
                self._dispatch(None)

    def _dispatch(self, argv):
        ticket = queue.Queue(maxsize=1)
        self._pending = ticket

        def perform():
            proc = None
            try:
                with self._lock:
                    proc = self._proc
                if proc is None:
                    # A blocked spawn must not create a growing set of launchers.
                    if not self._spawning.acquire(blocking=False):
                        raise OSError("previous launcher unavailable")
                    try:
                        proc = self._launch()
                    finally:
                        self._spawning.release()
                    with self._lock:
                        if self._closed or self._pending is not ticket:
                            _retire(proc)
                            return
                        self._proc = proc
                if argv is None:
                    result = True
                else:
                    proc.stdin.write((json.dumps(argv) + "\n").encode("ascii"))
                    proc.stdin.flush()
                    code, raw = json.loads(proc.stdout.readline(100000))
                    result = subprocess.CompletedProcess(argv, code, base64.b64decode(raw, validate=True))
            except (ValueError, OSError, TypeError, subprocess.SubprocessError):
                result = None
            with self._lock:
                if self._pending is ticket:
                    self._pending = None
                    ticket.put_nowait(result)
        threading.Thread(target=perform, name="local-probe-io", daemon=True).start()
        return ticket

    def _stop(self):
        proc, self._proc = self._proc, None
        self._pending = None
        _retire(proc)

    def close(self):
        with self._lock:
            self._closed = True
            self._stop()

    def call(self, argv, timeout):
        import time
        end = time.monotonic()+timeout
        with self._lock:
            pending = self._pending
        try:
            if pending is not None:
                pending.get(timeout=timeout)
            with self._lock:
                if self._closed:
                    raise OSError("closed")
                ticket = self._dispatch(argv)
            result = ticket.get(timeout=max(0, end-time.monotonic()))
            if result is not None:
                return result
        except queue.Empty:
            with self._lock:
                self._stop()
            raise subprocess.TimeoutExpired("video inspection", timeout) from None
        with self._lock:
            self._stop()
        raise OSError("video inspection stopped")

    def verify(self, verify, path):
        token = _current.set(self)
        try:
            return verify(path)
        finally:
            _current.reset(token)


if __name__ == "__main__":
    _serve()
