"""One registered, owner-paired transfer path per read-only mounted library.

The app never guesses a provider from a path. Looking up a pairing is pure;
only the copy worker may call a provider. There is no export plugin action.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Callable

from server.ingest import copy_files as files
from server.ingest.copy_files import CopyIssue, stamp

CONFIG_KEY = "mounted_export"
CHOICE_PREFIX = "mounted-v1:"
MANUAL_PREFIX = "mount-once:"


@dataclass(frozen=True)
class MountedExport:
    plugin_id: str
    revision: str
    owner: int
    open_export: Callable = field(repr=False)
    root: str = ""
    prefix: str = field(default="mounted-v1", init=False)


@dataclass(frozen=True)
class RootGrant:
    """Operator-pinned independently of plugin discovery, even while uninstalled."""
    root: str
    owner: int
    plugin_id: str
    revision: str
    digest: str

    def __post_init__(self):
        if (not isinstance(self.root, str) or not self.root or not Path(self.root).is_absolute()
                or Path(self.root).parent == Path(self.root) or ".." in Path(self.root).parts
                or str(Path(self.root)) != self.root or type(self.owner) is not int or self.owner < 1
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,48}", self.plugin_id)
                or not all(re.fullmatch(r"[a-f0-9]{64}", v) for v in (self.revision, self.digest))):
            raise ValueError("取回服务的来源授权不完整。")


def read_grants():
    path = os.environ.get("AVERA_MOUNTED_ROOTS_FILE")
    if not path:
        return ()
    try:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(body, list) or not 1 <= len(body) <= 512:
            return None
        grants = tuple(RootGrant(**row) for row in body)
        if any(Path(a.root).is_relative_to(b.root) for a in grants for b in grants if a is not b):
            return None
        return grants
    except (OSError, ValueError, TypeError):
        # A broken explicit policy must not turn into an unpaired installation.
        return None


def grant_for(plugins, root):
    grants = getattr(plugins, "mounted_root_grants", ())
    if grants is None:
        raise CopyIssue("export_unavailable")
    if not grants:
        return None
    path = Path(root)
    if ".." in path.parts:
        raise CopyIssue("changed")
    for grant in grants:
        if path.is_relative_to(grant.root):
            return grant
    return None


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


def configure_request(ctx, cfg, previous, changes, *, previous_root="", **kwargs):
    from fastapi import HTTPException
    try:
        if kwargs["provider"] == "local" or previous_root:
            root = kwargs["root"]
            if previous_root and previous_root != root and grant_for(ctx.plugins, previous_root):
                raise CopyIssue("changed")
            grant = grant_for(ctx.plugins, root)
            if grant:
                if kwargs["owner"] != grant.owner:
                    raise CopyIssue("permission")
                if (not kwargs["readonly"] or kwargs["provider"] != "local"
                        or CONFIG_KEY in (changes or {}) or CONFIG_KEY in previous):
                    raise CopyIssue("changed")
                cfg["is_cloud_mount"] = True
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

    def report(done, total, *, precision="percent", interval_seconds=8, rate_bps=None, phase="receiving"):
        nonlocal last
        check()
        if type(done) is not int or type(total) is not int or total != size or not 0 <= done <= total:
            raise CopyIssue("export_review")
        if (precision not in ("percent", "bytes") or phase not in ("receiving", "verifying", "transferring", "waiting_review")
                or type(interval_seconds) not in (int, float) or not 0 <= interval_seconds <= 180
                or rate_bps is not None and (type(rate_bps) is not int or not 0 <= rate_bps <= 2**40)):
            raise CopyIssue("export_review")
        if phase == "transferring":
            # Local writing starts a new counter. It cannot authorize a resume.
            progress(min(done, size - 1), size, precision=precision, interval_seconds=interval_seconds or 1,
                     phase=phase, rate_bps=rate_bps)
            return
        if phase in ("verifying", "waiting_review"):
            # Data already received remains visible even while the verifier reads from zero.
            done = max(done, last)
        if done >= last:
            last = done
            progress(min(done, size - 1), size, precision=precision, interval_seconds=interval_seconds,
                     phase=phase, rate_bps=rate_bps)

    check(True)
    try:
        if provider.root:
            fields["library_root"] = library["root_path"]
        cm = provider.open_export(owner=job["user_id"], job_id=job["job_id"], check=check, progress=report, **fields)
        with cm as payload:
            check(True)
            if (not isinstance(payload, dict) or type(payload.get("size_bytes")) is not int
                    or payload["size_bytes"] != size or payload.get("suffix") != Path(src["file_path"]).suffix.lower()
                    or fields["revision"] != payload.get("revision")
                    or ("staged_path" not in payload and ("chunks" not in payload
                        or not re.fullmatch(r"[0-9a-fA-F]{64}", str(payload.get("sha256") or ""))))
                    or ("staged_path" in payload and payload.get("sha256")
                        and not re.fullmatch(r"[0-9a-fA-F]{64}", str(payload["sha256"])))):
                raise CopyIssue("changed")
            yield {**payload, "same_cut": False}
    except CopyIssue:
        raise
    except Exception:
        raise CopyIssue("export_review") from None
