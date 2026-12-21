"""A healthy landing page and an anonymous 401 do not prove a new login works."""
import asyncio
import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from deploy.upgrade.child import _check_sign_in
from server.auth import AuthService


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    live = tmp_path / "live"
    live.mkdir()
    (live / "unchanged").write_bytes(b"keep")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    for var, path in (("DATA", live), ("DB", live / "db"), ("ASSETS", live / "assets"),
                      ("PLUGINS", live / "plugins")):
        monkeypatch.setenv("AVERA_" + var + "_DIR", str(path))
    yield scratch
    assert list(live.iterdir()) == [live / "unchanged"]
    assert (live / "unchanged").read_bytes() == b"keep"
    assert not list(scratch.iterdir())


def test_real_login_and_both_transports_are_disposable(isolated, monkeypatch):
    login = AuthService.login
    calls = []

    def record(self, *args, **kwargs):
        path = Path(self.db.user_path).resolve()
        assert path.is_relative_to(isolated.resolve())
        calls.append(path)
        return login(self, *args, **kwargs)

    monkeypatch.setattr(AuthService, "login", record)
    asyncio.run(_check_sign_in())
    assert len(calls) == 1 and not calls[0].exists()


@pytest.mark.parametrize("failure", ["unavailable", "cookie", "session"])
def test_candidate_cannot_pass_a_partial_auth_failure(isolated, monkeypatch, failure):
    login = AuthService.login

    def broken(self, *args, **kwargs):
        if failure == "unavailable":
            raise HTTPException(503, "temporary failure")
        result = login(self, *args, **kwargs)
        if failure == "session":
            result["session_id"] = ""
        return result

    monkeypatch.setattr(AuthService, "login", broken)
    if failure == "cookie":
        monkeypatch.setattr(AuthService, "set_session_cookie", lambda *args, **kwargs: None)
    with pytest.raises(ValueError, match="sign-in"):
        asyncio.run(_check_sign_in())
