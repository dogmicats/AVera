"""One registered, owner-paired transfer path per read-only mounted library.

The app never guesses a provider from a path. Looking up a pairing is pure;
only the copy worker may call a provider. There is no export plugin action.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Callable

from server.ingest import copy_files as files
from server.ingest.copy_files import CopyIssue, stamp

CONFIG_KEY = "mounted_export"
CHOICE_PREFIX = "mounted-v1:"


@dataclass(frozen=True)
class MountedExport:
    plugin_id: str
    revision: str
    owner: int
    open_export: Callable = field(repr=False)
    prefix: str = field(default="mounted-v1", init=False)


def configure(plugins, cfg, previous, changes, *, library_key, owner, provider, root, readonly):
    """Store the route in library config, independently of the plugin's loaded status.

    Preserve a saved pairing on configuration round trips and on library upserts.
    A disabled plugin must not silently downgrade the next transfer to a mount read.
    """
    if CONFIG_KEY not in previous and CONFIG_KEY not in changes:
        return
    old = previous.get(CONFIG_KEY)
    if CONFIG_KEY in previous and (not isinstance(old, dict) or old.get("owner") != owner):
        raise CopyIssue("permission")
    if CONFIG_KEY in changes and changes[CONFIG_KEY] is None:
        cfg.pop(CONFIG_KEY, None)
        return
    if (provider != "local" or not readonly or not root or cfg.get("is_cloud_mount") is not True):
        raise CopyIssue("changed")
    binding = changes.get(CONFIG_KEY, old)
    key = stamp(library_key, root)
    if old and (old.get("root") != key or old != binding):
        raise CopyIssue("changed")
    if old:
        cfg[CONFIG_KEY] = old
        return
    if (not isinstance(binding, dict) or set(binding) != {"owner", "plugin_id"}
            or type(binding["owner"]) is not int or binding["owner"] != owner
            or not isinstance(binding["plugin_id"], str) or not binding["plugin_id"]):
        raise CopyIssue("permission")
    plugin = plugins.mounted_export_provider(library_key, binding["plugin_id"], owner)
    if not plugin:
        raise CopyIssue("export_unavailable")
    cfg[CONFIG_KEY] = dict(binding, root=key, revision=plugin.revision)


def configure_request(ctx, cfg, previous, changes, **kwargs):
    from fastapi import HTTPException
    try:
        configure(ctx.plugins, cfg, previous, changes or {}, **kwargs)
    except CopyIssue as exc:
        if str(exc) == "permission":
            raise HTTPException(403, "只有配对的管理员本人可以设置本地取回。") from None
        raise HTTPException(409, "请先确认只读网盘、原目录和已启用的取回插件。更换前需由本人解除原配对。") from None


def resolve(plugins, library, owner):
    pairing = library["config"].get(CONFIG_KEY)
    if (not isinstance(pairing, dict) or not library["read_only"] or library["provider"] != "local"
            or not library["cloud"] or type(owner) is not int or pairing.get("owner") != owner
            or not isinstance(pairing.get("plugin_id"), str)):
        return None
    key = library["library_key"]
    if pairing.get("root") != stamp(key, library["root_path"]):
        return None
    service = plugins.mounted_export_provider(key, pairing["plugin_id"], owner)
    if service and pairing.get("revision") == service.revision:
        return service
    return None


def request_fields(src, library):
    # Lexical comparison only. Even stat/resolve on the origin may start a
    # remote request. The provider must independently enforce its own root.
    root, source = Path(library["root_path"]), Path(src["file_path"])
    try:
        rel = source.relative_to(root)
    except ValueError:
        raise CopyIssue("changed") from None
    if (not root.is_absolute() or not rel.parts or any(
            part in ("", ".", "..") or re.search(r"[:\\\x00-\x1f]", part)
            for part in rel.parts) or ".." in root.parts
            or rel.suffix.lower() not in files.FORMATS or src["is_strm"] or src["provider"] != "local"):
        raise CopyIssue("changed")
    try:
        rev = str(json.loads(src["media_info_json"] or "{}").get("mount_stamp_ns") or "")
    except (ValueError, TypeError, AttributeError):
        raise CopyIssue("changed") from None
    if (not re.fullmatch(r"[0-9]{1,24}", rev) or not src["canonical_key"]
            or type(src["file_size"]) is not int or src["file_size"] < 1):
        raise CopyIssue("changed")
    return dict(library_key=src["library_key"], source_id=src["id"], canonical_key=src["canonical_key"],
                relative_path=rel.as_posix(), size_bytes=src["file_size"], revision=rev)


@contextmanager
def open_stream(provider, src, library, job, check, progress):
    fields = request_fields(src, library)
    size = fields["size_bytes"]
    last = 0

    def report(done, total):
        nonlocal last
        check()
        if type(done) is not int or type(total) is not int or total != size or not 0 <= done <= total:
            raise CopyIssue("export_review")
        if done > last:
            last = done
            progress(min(done, size - 1), size)

    check(True)
    try:
        cm = provider.open_export(owner=job["user_id"], job_id=job["job_id"], check=check, progress=report, **fields)
        with cm as payload:
            check(True)
            if (not isinstance(payload, dict) or type(payload.get("size_bytes")) is not int
                    or payload["size_bytes"] != size or payload.get("suffix") != Path(src["file_path"]).suffix.lower()
                    or not re.fullmatch(r"[0-9a-fA-F]{64}", str(payload.get("sha256") or ""))
                    or fields["revision"] != payload.get("revision") or "chunks" not in payload):
                raise CopyIssue("changed")
            yield {**payload, "same_cut": False}
    except CopyIssue:
        raise
    except Exception:
        raise CopyIssue("export_review") from None
