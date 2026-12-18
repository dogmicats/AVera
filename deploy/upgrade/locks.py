"""Process lifetime locks survive listener shutdown and are released on crash."""
import os
from contextlib import contextmanager


@contextmanager
def exclusive(root, *, writer=False):
    p = root / ("writer.lock" if writer else "service.lock")
    if p.resolve() != p or root.resolve() != root or p.exists() and p.stat().st_nlink != 1:
        raise ValueError("installation")
    with p.open("a+b") as f:
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def writer_active(root):
    try:
        with exclusive(root, writer=True):
            return False
    except OSError:
        return True
