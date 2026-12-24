from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace

import server.compat.router as compat_router

import pytest

from test_m3_audit_18_fixes import _login_headers, _make_app_client


def test_visual_scope_cache_and_mutations(tmp_path, monkeypatch):
    _, ctx = _make_app_client(tmp_path)
    vision = ctx.vision
    vision._auto_backfill_kicked = True
    original = vision._load_visual_channels
    calls = []
    def counted(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)
    monkeypatch.setattr(vision, '_load_visual_channels', counted)
    first = vision.list_visual_channels(user_id=1)
    assert vision.list_visual_channels(user_id=1) == first
    assert len(calls) == 1
    created = vision.create_visual_channel(name='Cache test', prompt_text='test', user_id=1)
    assert any(x['id'] == created['id'] for x in vision.list_visual_channels(user_id=1))
    vision.delete_visual_channel(created['id'], user_id=1)
    assert all(x['id'] != created['id'] for x in vision.list_visual_channels(user_id=1))
    assert len(calls) == 3
    vision.list_visual_channels(user_id=2, with_previews=False)
    vision.list_visual_channels(user_id=1, with_previews=False)
    assert len(calls) == 5


def test_daily_invalidation_keeps_snapshot(tmp_path):
    _, ctx = _make_app_client(tmp_path)
    service = ctx.search_curate
    loads = []
    assert service._daily_snapshot_cache.get_or_create((1,), lambda: loads.append('snapshot') or 1) == 1
    assert service._daily_cache.get_or_create((1, 'test'), lambda: loads.append('daily') or 2) == 2
    service.invalidate_daily_recommendations_cache(1)
    assert service._daily_snapshot_cache.get_or_create((1,), lambda: loads.append('snapshot') or 3) == 1
    assert service._daily_cache.get_or_create((1, 'test'), lambda: loads.append('daily') or 4) == 4
    assert loads == ['snapshot', 'daily', 'daily']


@pytest.mark.parametrize('query', ['', '?fresh=1', '?refresh=1'])
def test_home_concurrent_identical_requests_coalesce(tmp_path, monkeypatch, query):
    client, ctx = _make_app_client(tmp_path)
    headers = _login_headers(client)
    original = ctx.discovery.build_banners
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    class FlightEvent:
        def __init__(self):
            self.event = threading.Event()
        def wait(self):
            waiting.set()
            return self.event.wait()
        def set(self):
            self.event.set()
    monkeypatch.setattr(compat_router, 'threading', SimpleNamespace(Event=FlightEvent))
    calls = []
    def blocked(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(ctx.discovery, 'build_banners', blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, '/api/user/home' + query, headers=headers)
        try:
            assert entered.wait(10)
            second = pool.submit(client.get, '/api/user/home' + query, headers=headers)
            assert waiting.wait(10)
        finally:
            release.set()
        responses = [first.result(timeout=30), second.result(timeout=30)]
    assert [r.status_code for r in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    assert len(calls) == 1
    assert not ctx._home_snapshot_flights


def test_home_failure_releases_waiters_and_allows_retry(tmp_path, monkeypatch):
    client, ctx = _make_app_client(tmp_path)
    headers = _login_headers(client)
    original = ctx.discovery.build_banners
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    class FlightEvent:
        def __init__(self):
            self.event = threading.Event()
        def wait(self):
            waiting.set()
            return self.event.wait()
        def set(self):
            self.event.set()
    monkeypatch.setattr(compat_router, 'threading', SimpleNamespace(Event=FlightEvent))
    def fail(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        raise ValueError('test failure')
    monkeypatch.setattr(ctx.discovery, 'build_banners', fail)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, '/api/user/home?fresh=1', headers=headers)
        try:
            assert entered.wait(10)
            second = pool.submit(client.get, '/api/user/home?fresh=1', headers=headers)
            assert waiting.wait(10)
        finally:
            release.set()
        for future in (first, second):
            with pytest.raises(ValueError, match='test failure'):
                future.result(timeout=30)
    assert not ctx._home_snapshot_flights
    monkeypatch.setattr(ctx.discovery, 'build_banners', original)
    assert client.get('/api/user/home?fresh=1', headers=headers).status_code == 200
