"""Optional local proofs for older still indexes without reliable verification times.

A saved positive is valid only after the normal managed-file resolver observes
the same physical file, including nanosecond POSIX change time. It grants no
membership, provides no path, and is never used to deliver image bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading

NAME = "gallery-verified-v1.bin"
_MAX = 16384
_lock = threading.Lock()


def _key(location, digest):
    path, stamp = location
    return hashlib.sha256(os.fsencode(path) + b"\0" + repr(stamp).encode("ascii")
                          + b"\0" + digest.encode("ascii")).digest()


def _read(filename):
    try:
        with filename.open("rb") as stream:
            meta = os.fstat(stream.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid()
                    or meta.st_mode & 0o077):
                return frozenset()
            data = stream.read(32 * (_MAX + 1) + 1)
        if (len(data) > 32 * (_MAX + 1) or len(data) % 32
                or data[:32] != hashlib.sha256(data[32:]).digest()):
            return frozenset()
        return frozenset(data[i:i + 32] for i in range(32, len(data), 32))
    except OSError:
        return frozenset()


def contains(db, location, digest):
    if os.name != "posix" or not getattr(db, "db_dir", None) or location[1][4] <= 0:
        return False
    saved = getattr(db, "_verified_still_receipts", None)
    if saved is None:
        with _lock:
            saved = getattr(db, "_verified_still_receipts", None)
            if saved is None:
                path = Path(db.db_dir) / NAME
                saved = frozenset() if path.is_symlink() else _read(path)
                db._verified_still_receipts = saved
    return bool(saved) and _key(location, digest) in saved


def build(db_dir, assets_dir, output_dir):
    """Collect legacy byte matches offline using the normal strict verifier."""
    from .library import StillChecks, count_review, still_proof
    from .manifest import _readonly

    if os.name != "posix" or output_dir.resolve().is_relative_to(assets_dir.resolve()):
        raise ValueError("Use a private output folder and a POSIX change clock")

    class Reader:
        backups_dir = assets_dir / "backups"

        def catalog_db(self):
            return _readonly(db_dir / "catalog.db")

    checks = StillChecks(Reader())
    matches = set()
    with _readonly(db_dir / "user.db") as conn:
        for ref, raw, when in conn.execute(
                "SELECT still_ref,attrs_json,updated_at FROM still_attrs WHERE canonical_key != '_dims' "
                "AND (instr(attrs_json,'gallery_v1') OR instr(attrs_json,'\\u'))"):
            try:
                data = json.loads(raw)
                if not isinstance(data, dict) or not isinstance(data.get("gallery_v1"), dict):
                    continue
                proof, review = still_proof(ref, data), count_review(data, when)
                if not proof or (review and checks.current_review(proof, review)):
                    continue
                if checks.valid(proof):
                    matches.add(_key(checks.locate(ref), proof[1]))
                    if len(matches) >= _MAX:
                        break
            except (TypeError, ValueError, AttributeError):
                continue
    payload = b"".join(sorted(matches))
    output_dir.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output_dir) as temp:
        pending = Path(temp) / NAME
        pending.write_bytes(hashlib.sha256(payload).digest() + payload)
        pending.chmod(0o600)
        pending.replace(output_dir / NAME)
    return len(matches)
