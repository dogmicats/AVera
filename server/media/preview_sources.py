"""Offline registrations for revision-bound previews. Never accept a URL from a client."""
from __future__ import annotations

from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Any, Mapping

from .preview_budget import Frame, Limit
from server.providers.source_facts import fingerprint


@dataclass(frozen=True)
class PreviewSource:
    plugin: str
    owner: int
    library: str
    scope: str
    provider: str
    account: str
    label: str
    version: str
    authorization: str
    limits: Limit
    depth: int
    # Only an already available key-frame index, not a callback to fetch one.
    ranges: Mapping[str, tuple[Frame, ...]]
    reader: Any

    @property
    def pool(self):
        return fingerprint(self.provider, self.account)

    def public_limits(self):
        return {"light": dict(vars(self.limits), frames=1),
                "deep": dict(vars(self.limits), frames=self.depth)}


def register(plugin, version, digest, library, reader, *, owner, scope, provider, account,
             authorization, label, limits, ranges, depth=3):
    """The adapter supplies opaque identities, immutable independent segments and a bounded reader.

    Each descriptor is (original bytes, byte offset, length, first presentation time in ms).
    No playback URL, account credential or filename crosses this boundary. The provider
    and account IDs must be stable across libraries and renewals of a signed URL.
    """
    if (type(owner) is not int or owner < 1 or not version or not isinstance(library, str)
            or not 1 <= len(library.strip()) <= 256 or not isinstance(label, str)
            or not re.fullmatch(r"[\w ·()（）.-]{1,48}", label) or not label.strip()
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
                       for v in (digest, scope, provider, account, authorization))
            or getattr(reader, "enforces_bounds", False) is not True or not callable(getattr(reader, "once", None))
            or not isinstance(limits, dict) or not isinstance(ranges, dict) or len(ranges) > 50000):
        raise ValueError("预览需要已核实的账号、片源和可限量的读取方式。")
    limit = Limit(**limits)
    limit.validate()
    if (type(depth) is not int or not 1 <= depth <= min(limit.per_file, 5)
            or limit.timeout > 8 or limit.interval > 86400):
        raise ValueError("请核对预览时点和读取上限。")
    index = {}
    for signature, rows in ranges.items():
        if not isinstance(rows, (tuple, list)) or not 1 <= len(rows) <= depth:
            raise ValueError("请核对可独立解码的预览片段。")
        mapped = []
        for entry in rows:
            if not isinstance(entry, (tuple, list)) or len(entry) != 4:
                raise ValueError("没有可靠的预览时间。")
            frame = Frame(provider, account, signature, *entry)
            frame.check(limit)
            if (frame.size > 2**60 or frame.at_ms > 7 * 86400000
                    or mapped and (frame.at_ms <= mapped[-1].at_ms or frame.size != mapped[-1].size
                                   or frame.offset < mapped[-1].offset + mapped[-1].length)):
                raise ValueError("请核对预览时点与原文件。")
            mapped.append(frame)
        index[signature] = tuple(mapped)
    key = fingerprint(plugin, version, digest, owner, scope, library, provider, account,
                      authorization, vars(limit), depth)
    return PreviewSource(plugin, owner, library, scope, provider, account, label.strip(), key,
                         authorization, limit, depth, MappingProxyType(index), reader)
