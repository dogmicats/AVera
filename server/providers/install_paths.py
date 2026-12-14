"""Installed server paths use the server's conventions, regardless of the UI host."""
from __future__ import annotations

import os
import re

from server.providers.base import canonical_source_path


def installation_mode() -> str:
    mode = os.environ.get("AVERA_DEPLOYMENT", "").lower().strip()
    if mode in ("windows", "docker"):
        return mode
    return "windows" if os.name == "nt" else "native"


def folder_path(raw: str, mode: str, *, old: str = "") -> str:
    text = raw.strip()
    if mode in ("windows", "docker") and len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        text = text[1:-1].strip()
    path = canonical_source_path(text)
    if old and path == canonical_source_path(old):
        return old
    if mode == "windows":
        # A drive-relative path (D:Movies), device path or single leading slash
        # can resolve relative to the running program, never the browser's folder.
        unc = re.fullmatch(r"//[^/\\\s?:]+/[^/\\:]+(?:/.*)?", path)
        if (not (re.match(r"^[A-Z]:/", path) or unc) or path.startswith(("//./", "//../"))
                or ":" in path[2:] or any(c in path for c in '\x00"*?<>|')):
            raise ValueError(r"请选择服务所在电脑的文件夹，如 D:\影片，或填写已授权的共享目录，如 \\NAS\影片。")
    elif mode == "docker":
        if not path.startswith("/") or path.startswith("//") or "\\" in text or "\x00" in path:
            raise ValueError("请先只读映射媒体目录，再填容器内的路径，如 /media/影片。")
    return path


def unavailable_message(mode: str) -> str:
    if mode == "windows":
        return "没有读到这个文件夹。请确认运行 AVera 的电脑能打开它，或重新选择目录。"
    if mode == "docker":
        return "容器没读到这个目录。请核对只读映射、容器内路径和读取权限。"
    return "没有读到这个目录。请核对服务端路径和读取权限。"


def windows_volume_choices():
    """List drive letters, never probe a disconnected network drive or open its root here."""
    try:
        drives = os.listdrives()
    except (AttributeError, OSError):
        drives = []
    entries = []
    for letter in sorted({d[0].upper() for d in drives if re.fullmatch(r"[A-Za-z]:[\\/]", d)}):
        drive = f"{letter}:/"
        entries.append({"name": f"{letter}:", "path": drive, "is_cloud_hint": False,
                        "suggested_content_type": "", "parent": "", "is_root": True})
    return {"ok": True, "current_path": "", "parent_path": "", "roots": entries, "entries": entries}
