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


class InUse(Exception):
    """Inspection has no right to stop another writer."""


@contextmanager
def inspect_idle(root, *, writer=False):
    """Take a shared lock without creating, truncating or updating the lock file."""
    from .packages import regular
    p = root / ("writer.lock" if writer else "service.lock")
    info = regular(p, 1)
    with p.open("rb") as f:
        if info.st_size != 1 or not os.path.samestat(info, os.fstat(f.fileno())):
            raise ValueError("unknown lock")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBRLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as exc:
            raise InUse() from exc
        yield
        if not os.path.samestat(info, regular(p, 1)):
            raise ValueError("changed lock")
