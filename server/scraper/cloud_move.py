"""Same-mount, no-clobber moves. Never fall back to copying or deleting a movie."""
import ctypes
import errno
import os
from pathlib import Path
import sys

from .organize_guard import require, stamp


def move_new(src, dst, expected, *, content=False):
    src, dst = Path(src), Path(dst)
    require(expected and expected[1] and stamp(src, content=content) == expected,
            "无法确认原件身份，未执行移动。")
    require(not os.path.lexists(dst), "目标已存在，请重新预览。")
    require(dst.parent.stat().st_dev == expected[0], "网盘不支持跨卷整理。")
    try:
        if os.name == "nt":
            os.rename(src, dst)  # MoveFileExW without REPLACE_EXISTING or COPY_ALLOWED
        elif sys.platform.startswith("linux"):
            libc = ctypes.CDLL(None, use_errno=True)
            rename = getattr(libc, "renameat2", None)
            require(rename is not None, "系统不支持安全改名，原件保留。")
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100, os.fsencode(src), -100, os.fsencode(dst), 1):  # AT_FDCWD, RENAME_NOREPLACE
                raise OSError(ctypes.get_errno(), "renameat2")
        else:
            raise ValueError("当前平台不支持安全改名，未改动原件。")
    except FileExistsError as exc:
        raise ValueError("目标已被占用，未覆盖。") from exc
    except OSError as exc:
        if exc.errno in {errno.EXDEV, errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL, errno.EROFS}:
            raise ValueError("挂载只读或不支持同卷安全改名，请检查 FUSE 能力。不会复制或删除原件。") from exc
        raise
    require(stamp(dst, content=content) == expected and stamp(src) is None,
            "挂载未能确认移动结果，已停止，请核对两个位置。")
