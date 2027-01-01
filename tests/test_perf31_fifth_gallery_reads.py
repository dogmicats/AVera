"""Cold cover headers and exact digests share only live, selected artwork."""
from collections import Counter
from pathlib import Path
from threading import Barrier, Event, Lock

import pytest

from server.ai.gallery import library
from test_gallery_explorer import cards, get
from test_perf31_fifth_gallery_covers import _two_cards
from test_subscription_inventory import api


def test_cold_cover_headers_use_two_readers_and_reuse_descriptors(api, monkeypatch):
    client, ctx = api
    paths = set(_two_cards(ctx, monkeypatch))
    open_file = Path.open
    gate = Barrier(2, timeout=5)
    active = peak = 0
    files, lock = [], Lock()

    def track(path, *args, **kwargs):
        nonlocal active, peak
        stream = open_file(path, *args, **kwargs)
        if path in paths:
            with lock:
                files.append((path, stream))
                active += 1
                peak = max(active, peak)
                first = len(files) <= 2
            if first:
                gate.wait()
            with lock:
                active -= 1
        return stream

    monkeypatch.setattr(Path, "open", track)
    first = get(client, view="scene")
    assert {row["number"] for card in cards(first) for row in card["photos"]} == {p.stem for p in paths}
    assert peak == 2 and Counter(path for path, _ in files) == Counter(paths)
    assert get(client, view="scene") == first
    assert len(files) == len(paths) and all(s.closed for _, s in files)


def test_invalid_headers_close_without_hashing_and_refill(api, monkeypatch):
    client, ctx = api
    bad = _two_cards(ctx, monkeypatch)[0]
    dimensions, digest = library._dimensions, library._sha
    opened, hashed = [], []
    open_file = Path.open

    def track(path, *args, **kwargs):
        stream = open_file(path, *args, **kwargs)
        if path == bad:
            opened.append(stream)
        return stream

    def header(path, stamp):
        size = dimensions(path, stamp)
        return None if path == bad else size

    def read(path, stamp):
        hashed.append(path)
        return digest(path, stamp)

    monkeypatch.setattr(Path, "open", track)
    monkeypatch.setattr(library, "_dimensions", header)
    monkeypatch.setattr(library, "_sha", read)
    result = get(client, view="scene")
    assert opened and all(stream.closed for stream in opened) and bad not in hashed
    assert cards(result) and all(row["number"] != bad.stem for card in cards(result) for row in card["photos"])


def test_cover_rechecks_path_before_digest_and_releases_on_failure(api, monkeypatch):
    client, ctx = api
    path = _two_cards(ctx, monkeypatch)[0]
    stamp = library._stamp(path.lstat())
    check = library.CoverRead(path, stamp)
    try:
        assert check.run(library._dimensions)
        assert check.stream and not check.stream.closed
        original = Path.lstat

        def unavailable(p):
            if p == path:
                raise FileNotFoundError
            return original(p)

        monkeypatch.setattr(Path, "lstat", unavailable)
        with pytest.raises(FileNotFoundError):
            check.run(library._sha)
    finally:
        check.close(None)
    assert check.stream.closed


def test_abandoned_cover_releases_all_open_headers(api, monkeypatch):
    client, ctx = api
    _two_cards(ctx, monkeypatch)
    closed, lock = Event(), Lock()
    streams = []
    close, header = library.CoverRead.close, library._dimensions

    def stop(path, stamp):
        assert header(path, stamp)
        raise RuntimeError("abort cover assembly")

    def record(read, future):
        close(read, future)
        with lock:
            streams.append(read.stream)
            if len(streams) == 3:
                closed.set()

    monkeypatch.setattr(library.CoverRead, "close", record)
    monkeypatch.setattr(library, "_dimensions", stop)
    with pytest.raises(RuntimeError, match="abort cover assembly"):
        get(client, view="scene")
    assert closed.wait(5) and all(stream.closed for stream in streams)
