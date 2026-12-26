import json

import pytest

from test_pool_sources import api, ed, insert
from test_download_center import LEFT, RIGHT, attach, connect
from server.ingest.pool import dispatch_ready_wanted_items

DISPATCH = '/api/v1/pool/wanted/dispatch-ready'


def setup_services(client, ctx):
    attach(ctx, LEFT)
    attach(ctx, RIGHT)
    connect(client, LEFT)
    connect(client, RIGHT)


def add(ctx, count):
    with ctx.db.user_db() as db:
        for n in range(1, count + 1):
            insert(db, n, link=ed(n, f'FERRY-{n:03}-1080p-'), decision='wanted')


def test_missing_route_explicit_and_repeat(api):
    client, ctx = api
    setup_services(client, ctx)
    add(ctx, 2)
    reply = client.post(DISPATCH, json={}).json()
    assert reply['dispatched'] == 0
    assert reply['skip_reasons'] == {'no_route': 2}
    assert reply['missing_route_protocols'] == ['ed2k']
    assert client.post(DISPATCH, json={'provider': 'missing'}).status_code == 400
    assert client.post(DISPATCH, json={'provider': LEFT}).json()['dispatched'] == 2
    reply = client.post(DISPATCH, json={'provider': LEFT}).json()
    assert reply['dispatched'] == 0 and reply['skip_reasons'] == {'already_queued': 2}


def test_all_pages_limit_and_ready_count(api):
    client, ctx = api
    setup_services(client, ctx)
    add(ctx, 5)
    for offset in (0, 2, 4):
        reply = client.get('/api/v1/pool/items', params={'state': 'wanted', 'limit': 2, 'offset': offset}).json()
        assert reply['ready_wanted_count'] == 5
    first = client.post(DISPATCH, json={'limit': 2, 'provider': LEFT}).json()
    assert first['dispatched'] == 2 and first['has_more'] is True
    second = client.post(DISPATCH, json={'limit': 500, 'provider': LEFT}).json()
    assert second['dispatched'] == 3 and second['has_more'] is False
    assert client.get('/api/v1/pool/items', params={'state': 'wanted', 'limit': 1}).json()['ready_wanted_count'] == 0


def test_auto_requires_route_and_opt_in(api):
    client, ctx = api
    setup_services(client, ctx)
    add(ctx, 2)
    with ctx.db.user_db() as db:
        row = db.execute('SELECT meta_json FROM subscription_pool_items WHERE id=1').fetchone()
        meta = json.loads(row[0]); meta['auto_download'] = True
        db.execute('UPDATE subscription_pool_items SET meta_json=? WHERE id=1', (json.dumps(meta),))
    result = dispatch_ready_wanted_items(ctx, 1, only_auto_download=True)
    assert result['dispatched'] == 0 and result['skip_reasons'] == {'no_route': 1}
    with pytest.raises(ValueError):
        dispatch_ready_wanted_items(ctx, 1, only_auto_download=True, provider=LEFT)
    assert client.post('/api/v1/downloads/routes', json={'protocol': 'ed2k', 'provider': LEFT, 'previous': ''}).is_success
    assert dispatch_ready_wanted_items(ctx, 1, only_auto_download=True)['dispatched'] == 1


def test_skip_reasons_and_count_respect_target(api):
    client, ctx = api
    setup_services(client, ctx)
    add(ctx, 3)
    with ctx.db.user_db() as db:
        db.execute("UPDATE subscription_pool_items SET meta_json='{}' WHERE id=1")
        row = db.execute('SELECT meta_json FROM subscription_pool_items WHERE id=2').fetchone()
        meta = json.loads(row[0]); meta['wait_target'] = {'min_resolution': 2160}
        db.execute('UPDATE subscription_pool_items SET meta_json=? WHERE id=2', (json.dumps(meta),))
    assert client.get('/api/v1/pool/items', params={'state': 'wanted', 'limit': 1}).json()['ready_wanted_count'] == 1
    result = client.post(DISPATCH, json={'provider': LEFT}).json()
    assert result['dispatched'] == 1
    assert result['skip_reasons'] == {'no_links': 1, 'wait_target_unmet': 1}


def test_single_service_fallback_and_blocked_preview(api, monkeypatch):
    client, ctx = api
    attach(ctx, LEFT)
    connect(client, LEFT)
    add(ctx, 2)
    planner = ctx.downloads.planning
    original = planner.preview
    calls = []

    def blocked(uid, picks):
        calls.append(picks[0])
        if picks[0]['item_id'] == 1:
            return {'items': [{'can_confirm': False, 'note': '目标不可用'}]}
        return original(uid, picks)

    monkeypatch.setattr(planner, 'preview', blocked)
    result = client.post(DISPATCH, json={}).json()
    assert result['dispatched'] == 1 and result['skip_reasons'] == {'preview_blocked': 1}
    assert result['preview_note'] == '目标不可用'
    assert all(p['provider'] == LEFT and p['use_route'] is False for p in calls)
