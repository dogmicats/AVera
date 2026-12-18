"""No remote provider, model, local media or production grant is involved."""
from contextlib import contextmanager, closing
from dataclasses import replace
from io import BytesIO
import sqlite3

import pytest

from server.media import preview_budget as preview


class Sample:
    status = 206
    enforces_bounds = True
    retry_after_seconds = 1500
    requests = 0
    consumed = 0
    content_type = "video/mp4"
    encoding = "identity"

    @contextmanager
    def once(self, frame, deadline):
        self.requests += 1
        self.revision = frame.revision
        self.extent = (frame.offset, frame.offset + frame.length - 1, frame.size)
        self.length = frame.length
        self.data = BytesIO(b"x" * frame.length)
        yield self

    def read(self, amount):
        data = self.data.read(amount)
        self.consumed += len(data)
        return data


@pytest.fixture
def scope(tmp_path, monkeypatch):
    now = [1000]
    monkeypatch.setattr(preview.time, "time", lambda: now[0])
    path = tmp_path / "limits.sqlite"
    rules = preview.Limit(3, 196608, 2, 65536, 1, 2)
    frame = preview.Frame("a"*64, "b"*64, "c"*64, 400000, 60, 65536, 1200)
    return now, path, rules, frame, Sample()


def test_parallel_account_and_foreground(scope):
    now, path, rules, frame, reader = scope
    first = preview.Budget(path)
    other = preview.Budget(path)
    def read(pool, item=frame, permitted=lambda _: True):
        return pool.read(item, rules, permitted=permitted, reader=reader)
    with pytest.raises(preview.Deferred, match="withdrawn"):
        read(first, permitted=lambda _: False)
    assert reader.requests == 0
    def grant(_):
        if reader.consumed:
            now[0] += 10
            with pytest.raises(preview.Deferred, match="busy"):
                read(other, replace(frame, revision="d"*64))
            return False
        return True
    with pytest.raises(preview.Deferred, match="withdrawn"):
        read(first, permitted=grant)
    assert reader.requests == 1 and reader.consumed == 32768
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT reserved,actual,outcome FROM charges").fetchone() == (65536, 32768, "withdrawn")
    now[0] += 2
    assert len(read(other)) == frame.length
    now[0] += 3
    with pytest.raises(preview.Deferred, match="sampled"):
        read(preview.Budget(path))
    assert len(read(first, replace(frame, revision="d"*64))) == frame.length
    now[0] += 3
    with pytest.raises(preview.Deferred, match="quota"):
        read(other, replace(frame, revision="e"*64))
    assert reader.requests == 3


@pytest.mark.parametrize(("status", "reason"), [(200, "range"), (302, "range"), (401, "authorization"),
                                                (403, "authorization"), (429, "limited")])
def test_bad_response_no_body_no_restart_bypass(scope, status, reason):
    now, path, rules, frame, reader = scope
    reader.status = status
    def attempt(item):
        return preview.Budget(path).read(item, rules, permitted=lambda _: True, reader=reader)
    with pytest.raises(preview.Deferred, match=reason):
        attempt(frame)
    now[0] += 10
    with pytest.raises(preview.Deferred, match=reason):
        attempt(replace(frame, revision="d"*64))
    assert reader.requests == 1 and reader.consumed == 0
    reader.status = 206
    assert len(attempt(replace(frame, account="e"*64))) == frame.length
    now[0] += 1501
    if status in (401, 403):
        with pytest.raises(preview.Deferred, match=reason):
            attempt(frame)
    else:
        assert len(attempt(frame)) == frame.length


def test_no_whole_file_or_unbounded_adapter(scope):
    _, path, limits, frame, reader = scope
    budget = preview.Budget(path)
    for f in (replace(frame, size=frame.length), replace(frame, length=100000),
              replace(frame, offset=frame.size-1)):
        with pytest.raises(preview.Deferred):
            budget.read(f, limits, reader=reader, permitted=lambda _: True)
    reader.enforces_bounds = False
    with pytest.raises(preview.Deferred):
        budget.read(frame, limits, reader=reader, permitted=lambda _: True)
    assert not reader.requests
