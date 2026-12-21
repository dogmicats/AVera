"""Lifecycle of *installer-created* scratch and recovery directories.

An unexpected file, a foreign marker or a changed mount makes the directory
ineligible for retention. Cleaning is never a prerequisite for serving a version.
"""
from __future__ import annotations

import hmac
import re

from .packages import atomic, regular
from .recovery import assert_private_tree, discard, verify


class Slots:
    """Keep two sealed, bootable checkpoints and the current handover."""

    def __init__(self, root, pair):
        self.root = root
        self.pair = pair
        self.home = root / "recovery"

    def _proof(self, label):
        return hmac.digest(self.pair.key, f"AVera recovery v1/{self.pair.instance}/{label}".encode(),
                           "sha256").hex().encode("ascii")

    def _mark(self, path):
        path.mkdir(mode=0o700)
        atomic(path / ".owned", self._proof(path.name))

    def _owned(self, path):
        assert_private_tree(path)
        tag = path / ".owned"
        regular(tag, 64)
        if not hmac.compare_digest(tag.read_bytes(), self._proof(path.name)):
            raise ValueError("ownership")

    def scratch(self):
        temp = self.root / "rehearsal"
        if temp.exists():
            self.clear_scratch()
        self._mark(temp)
        return temp

    def clear_scratch(self):
        temp = self.root / "rehearsal"
        self._owned(temp)
        if set(p.name for p in temp.iterdir()) - {"db", "assets", "plugins", ".owned"}:
            raise ValueError("unexpected scratch files")
        discard(temp, self.root, frozenset({"rehearsal"}))

    def allocate(self, path):
        if path.parent != self.home or not re.fullmatch("[a-f0-9]{32}", path.name):
            raise ValueError("slot")
        assert_private_tree(self.home)
        self._mark(path)

    def _verified(self, path, *, immutable=False):
        self._owned(path)
        if {p.name for p in path.iterdir()} != {".owned", "seal.json", "expected", "original", "confirmed"}:
            raise ValueError("unexpected slot")
        expected = path / "expected"
        regular(expected, 64)
        proof = path / "confirmed"
        regular(proof, 64)
        stamp = expected.read_text("ascii")
        if not hmac.compare_digest(proof.read_bytes(), self._proof(path.name + "/" + stamp)):
            raise ValueError("confirmation")
        return verify(path, path / "original", stamp, immutable=immutable)

    def confirm(self, slot):
        self._owned(slot)
        expected = slot / "expected"
        regular(expected, 64)
        stamp = expected.read_text("ascii")
        verify(slot, slot / "original", stamp)
        atomic(slot / "confirmed", self._proof(slot.name + "/" + stamp))

    def collect(self, active):
        """Validate before deleting, never delete the active or only fallback."""
        assert_private_tree(self.home)
        if not re.fullmatch("[a-f0-9]{32}", active):
            return
        self._verified(self.home / active)
        older = []
        for path in self.home.iterdir():
            if (path.name == active or not re.fullmatch("[a-f0-9]{32}", path.name)
                    or not path.is_dir() or not (path / "confirmed").exists()):
                continue
            self._owned(path)
            older.append(path)
        older.sort(key=lambda p: (p / "confirmed").lstat().st_mtime_ns, reverse=True)
        if older:
            self._verified(older[0])
        for old in older[1:]:
            self._verified(old)
            discard(old, self.home, frozenset({old.name}))

    def discard_failed(self, path):
        """Only an unused candidate is expendable, after the original is healthy again."""
        if not path.exists():
            return
        if path.parent != self.home or not re.fullmatch("[a-f0-9]{32}", path.name):
            raise ValueError("slot")
        self._owned(path)
        if (path / "confirmed").exists():
            # A verified checkpoint may be created just before admitting the release.
            # This cleanup is safe only after the old data is restored, never for a live slot.
            if (path / "original").exists() or (path / "next").exists() or not (path / "rejected").is_dir():
                raise ValueError("protected")
            regular(path / "expected", 64)
            stamp = (path / "expected").read_text("ascii")
            regular(path / "confirmed", 64)
            if not hmac.compare_digest((path / "confirmed").read_bytes(), self._proof(path.name + "/" + stamp)):
                raise ValueError("confirmation")
            (path / "confirmed").unlink()
        if set(p.name for p in path.iterdir()) - {".owned", "next", "rejected", "seal.json", "expected"}:
            raise ValueError("protected")
        discard(path, self.home, frozenset({path.name}))
