import hashlib
import os
from types import SimpleNamespace

import pytest

from server.ai.gallery import library, verified


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX inode change detection")
def test_older_verifications_require_live_identity(tmp_path, monkeypatch):
    db = SimpleNamespace(db_dir=tmp_path, backups_dir=tmp_path / "assets" / "backups")
    monkeypatch.setattr(library, "get_cloud_mount_scope", lambda db: (set(), []))
    path = tmp_path / "assets" / "resources" / "still.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"correct")
    info = path.stat()
    digest = hashlib.sha256(b"correct").hexdigest()
    proof = (str(path), digest)
    key = verified._key((path, library._stamp(info)), digest)
    index = tmp_path / verified.NAME
    index.write_bytes(hashlib.sha256(key).digest() + key)
    index.chmod(0o600)
    class Slow(Exception):
        pass
    with monkeypatch.context() as patch:
        def unexpected(*_):
            raise Slow
        patch.setattr(library, "_sha", unexpected)
        assert library.StillChecks(db).valid(proof)
    replacement = path.with_suffix(".tmp")
    replacement.write_bytes(b"changed")
    os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
    replacement.replace(path)
    assert not library.StillChecks(db).valid(proof)
    path.unlink()
    assert not library.StillChecks(db).valid(proof)


def test_corrupt_proof_cache_and_untrusted_clock_are_rejected(tmp_path):
    path = tmp_path / verified.NAME
    path.write_bytes(b"!" * 64)
    db = SimpleNamespace(db_dir=tmp_path)
    assert not verified.contains(db, (path, (1, 2, 3, 4, 0)), "1" * 64)
    assert not verified.contains(db, (path, (1, 2, 3, 4, 5)), "1" * 64)
