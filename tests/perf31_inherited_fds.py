"""Linux only. Run with python3 -B tests/perf31_inherited_fds.py.

Simulate a kernel stall while closing a low-numbered inherited descriptor.
No mount, media, credentials, or running AVera instance are involved.
"""
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path


def _block(address):
    with socket.socket(socket.AF_UNIX) as signal:
        signal.settimeout(10)
        signal.connect(address)
        if signal.recv(1) != b"g":
            raise RuntimeError("test gate closed")


def _parent(pid):
    return int(next(s.split()[1] for s in Path(f"/proc/{pid}/status").read_text().splitlines()
                    if s.startswith("PPid:")))


def _sockets(pid):
    return {s for fd in Path(f"/proc/{pid}/fd").iterdir()
            if (s := os.readlink(fd)).startswith("socket:[")}


@contextmanager
def _launch(path, address, low_fd, runner):
    if runner is None:
        # Model the pre-exec close_fds sequence. Once the low fd leaves
        # the table its flush can block before higher sockets are closed.
        pid = os.fork()
        if not pid:
            try:
                os.closerange(3, low_fd + 1)
                _block(address)
            except BaseException:
                os._exit(1)
            os._exit(0)
        try:
            yield
        finally:
            _, status = os.waitpid(pid, 0)
        assert status == 0
        return

    # Use the real command dispatcher. The test executable waits for the
    # same release signal, keeping both it and its launcher observable.
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(runner, [str(path), address], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=15, check=True)
        yield
        assert result.result().returncode == 0


def _exercise(path, runner=None, prestarted=()):
    address = str(path.with_suffix(".sock"))
    with socket.socket(socket.AF_UNIX) as gate, open(os.devnull, "rb") as low, socket.socket() as listener:
        gate.settimeout(10)
        gate.bind(address)
        gate.listen()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2) as client, listener.accept()[0] as server:
            assert low.fileno() < min(listener.fileno(), server.fileno())
            targets = {os.readlink(f"/proc/self/fd/{s.fileno()}") for s in (server, listener)}
            with _launch(path, address, low.fileno(), runner), gate.accept()[0] as signal:
                pid = struct.unpack("3i", signal.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
                server.close()
                listener.close()
                if runner is None:
                    assert targets <= _sockets(pid)
                    assert not select.select([client], [], [], 0.15)[0], "unexpected early EOF"
                else:
                    worker = _parent(pid)
                    broker = _parent(worker)
                    assert worker != os.getpid() and broker in prestarted
                    for process in (broker, worker, pid):
                        assert targets.isdisjoint(_sockets(process))
                    assert client.recv(1) == b"", "expected EOF while the probe is still blocked"
                signal.sendall(b"g")
            if runner is None:
                assert client.recv(1) == b"", "expected EOF after the child exited"
    os.unlink(address)


def main():
    if sys.platform != "linux" or not __debug__:
        raise SystemExit("Requires Linux with assertions enabled")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server.media import isolated_run

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "ffprobe")
        path.write_text(f"#!{sys.executable} -B\nimport runpy,sys\n"
                        f"runpy.run_path({str(Path(__file__).resolve())!r})['_block'](sys.argv[1])\n")
        path.chmod(0o700)
        _exercise(path)
        print("direct fork: both sockets retained, EOF only after release")
        try:
            isolated_run.start()
            children = {int(pid) for entry in Path("/proc/self/task").glob("*/children")
                        for pid in entry.read_text().split()}
            _exercise(path, isolated_run.run, children)
            print("prestarted forkserver: no socket inheritance, EOF before release")
        finally:
            isolated_run.stop()


if __name__ == "__main__":
    main()
