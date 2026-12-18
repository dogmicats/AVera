"""Bounded installer download cache. Never clean developer-supplied release directories."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path

from server.upgrade_wire import Pair

from .packages import (_DIGEST, atomic, digest, inspect_bundle, read_release, regular, sync_dir)
from .recovery import assert_private_tree, discard
from .slots import Slots
from .supervisor import Deferred

# Both archives and unpacked content have independent 512 MiB limits. The
# locally installed bootstrap and manually staged files are never evicted.
_LIMIT = 5


def _raise(error):
    raise error


class DownloadCache:
    def __init__(self, root, key, arch):
        self.root, self.key, self.arch = root, key, arch
        self.repo = root / "repository"
        self.versions = root / "versions"
        self.pair = Pair.load(root / "internal")
        self.slots = Slots(root, self.pair)

    def _receipt(self, target, release):
        if not _DIGEST.fullmatch(target) or release.artifact != self.repo / (target + ".zip"):
            raise ValueError("invalid receipt")
        data = (b"AVera download v1\0" + self.pair.instance.encode() + b"\0" + target.encode()
                + hashlib.sha256(release.manifest + release.signature).digest())
        return hmac.digest(self.pair.key, data, "sha256")

    def record(self, target, release):
        """Only a completed, installer-downloaded archive receives a cleanup receipt."""
        token = self._receipt(target, release)
        marker = self.repo / (target + ".download")
        if marker.exists():
            regular(marker, 32)
            if not hmac.compare_digest(marker.read_bytes(), token):
                raise ValueError("unrecognized receipt")
        else:
            atomic(marker, token)

    def _protected(self, pending):
        path = self.root / "active.json"
        regular(path, 4096)
        state = json.loads(path.read_bytes())
        if set(state) != {"target", "previous", "checkpoint"}:
            raise ValueError("unknown active state")
        keep = {state["target"], pending}
        protected = set()
        if state["previous"]:
            keep.add(state["previous"])
        assert_private_tree(self.slots.home)
        for slot in self.slots.home.iterdir():
            # Stop before touching anything if a backup isn't confirmed.
            record = self.slots._verified(slot)
            keep.add(record["previous"])
            protected.add(slot.name)
        if bool(state["previous"]) != bool(state["checkpoint"]) or (
                state["checkpoint"] and state["checkpoint"] not in protected):
            raise ValueError("incomplete backup")
        for target in keep - {pending}:
            read_release(self.repo, target, self.key, self.arch, installed=True)
        return keep

    def _check_contents(self, target, marker):
        edition, release = read_release(self.repo, target, self.key, self.arch, installed=True)
        regular(marker, 32)
        if not hmac.compare_digest(marker.read_bytes(), self._receipt(target, release)):
            raise ValueError("unrecognized receipt")
        tree = self.versions / target
        if tree.is_symlink():
            raise ValueError("foreign tree")
        if tree.exists():
            assert_private_tree(tree)
            expected = inspect_bundle(release.artifact, edition.version)
            folders = {parent for name in expected for parent in (tree / name).parents if tree in parent.parents}
            seen = set()
            for base, dirs, files in os.walk(tree, onerror=_raise):
                folder = Path(base)
                for d in dirs:
                    p = folder / d
                    if p not in folders or p.resolve() != p:
                        raise ValueError("foreign directory")
                for name in files:
                    p = folder / name
                    rel = p.relative_to(tree).as_posix()
                    if rel not in expected or digest(p) != expected[rel]:
                        raise ValueError("changed file")
                    seen.add(rel)
            if seen != set(expected):
                raise ValueError("incomplete tree")
        return tree

    def reserve(self, pending, available):
        """Called only by the serialized installer before preparing a new download."""
        assert_private_tree(self.repo)
        markers = list(self.repo.glob("*.download"))
        archives = list(self.repo.glob("*.zip"))
        if any(not _DIGEST.fullmatch(k.stem) for k in markers):
            raise Deferred("capacity", seconds=300)
        # An interruption between publishing a zip and recording its receipt
        # must never make that file deletable, or permit unbounded growth.
        if (len(archives) - len(markers) > _LIMIT
                or len(list(self.repo.glob("*.json"))) > _LIMIT * 2 + 6
                or len(list(self.repo.glob("*.sig"))) > _LIMIT * 2 + 6):
            raise Deferred("capacity", seconds=300)
        if len(markers) < _LIMIT:
            return
        try:
            keep = self._protected(pending)
            assert_private_tree(self.versions)
            for marker in sorted(markers, key=lambda m: m.lstat().st_mtime_ns):
                target = marker.stem
                if target in keep:
                    continue
                if not available():
                    raise Deferred("handover")
                tree = self._check_contents(target, marker)
                if not available():
                    raise Deferred("handover")
                if tree.exists():
                    discard(tree, self.versions, frozenset({target}))
                for suffix in (".zip", ".sig", ".json", ".download"):
                    (self.repo / (target + suffix)).unlink()
                sync_dir(self.repo)
                if len(list(self.repo.glob("*.download"))) < _LIMIT:
                    return
        except Deferred:
            raise
        except Exception:
            raise Deferred("capacity", seconds=300) from None
        raise Deferred("capacity", seconds=300)
