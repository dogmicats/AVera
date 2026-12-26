"""Regression coverage for peripheral page authorization and offline mode."""
import json

from test_radar_and_downloads_regressions import radar_data
from test_subscription_inventory import api


def test_personal_and_facet_visibility(radar_data, monkeypatch):
    c, ctx, ids, uid, h = radar_data
    with ctx.db.catalog_db() as db:
        rows = db.execute("SELECT id, canonical_key FROM catalog_items WHERE canonical_key IN ('Public-Actor','Private-Actor')").fetchall()
        items = {r['canonical_key']: r['id'] for r in rows}
        for ck in items:
            db.execute("UPDATE catalog_items SET series=?, tags_json=?, poster_path=?, trailer_urls_json=? WHERE id=?",
                       (ck + '-series', '[\"shared\"]', '/poster.jpg', '[\"https://example.org/trailer\"]', items[ck]))
    with ctx.db.user_db() as db:
        for ck in items:
            db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(?,?,?)", (uid, ck, 'now'))
            db.execute("INSERT INTO history(user_id,canonical_key,played_at,finished) VALUES(?,?,?,1)", (uid, ck, 'now'))
            db.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(?,?,?,?)", (uid, ck, json.dumps({'series': ck + '-virtual'}), 'now'))
        cid = db.execute("INSERT INTO collections(user_id,name,kind,rule_json,created_at) VALUES(?, 'test', 'static', '{}', 'now')", (uid,)).lastrowid
        for ck in items:
            db.execute("INSERT INTO collection_items(user_id,collection_id,canonical_key,created_at) VALUES(?,?,?,?)", (uid, cid, ck, 'now'))
    with ctx.db.catalog_db() as db:
        libs = {r['library_key']: r['id'] for r in db.execute("SELECT id, library_key FROM libraries WHERE library_key IN ('lib_pub','lib_priv')")}
    with ctx.db.user_db() as db:
        db.execute('UPDATE users SET allowed_library_ids_json=? WHERE id=?', (json.dumps(list(libs.values())), uid))
    assert c.get('/api/user/favorites', headers=h).json()['total'] == 2
    with ctx.db.user_db() as db:
        db.execute('UPDATE users SET allowed_library_ids_json=? WHERE id=?', (json.dumps([libs['lib_pub']]), uid))
    assert c.get('/api/user/favorites', headers=h).json()['total'] == 1
    assert c.get('/api/user/favorites/ids', headers=h).json()['canonical_keys'] == ['Public-Actor']
    collections = c.get('/api/user/collections', headers=h).json()
    assert collections['items'][0]['n'] == collections['placed'] == collections['favorites'] == 1
    stats = c.get('/api/user/stats', headers=h).json()
    assert stats['favorites'] == stats['history'] == stats['finished'] == stats['library_items'] == 1
    assert c.get('/api/user/taste', headers=h).json()['samples']['favorites'] == 1
    for path in ('/api/v1/facets/series/by-tags', '/api/user/facets/series/by-tags'):
        response = c.get(path, params={'tags': 'shared'}, headers=h)
        assert response.status_code == 200
        assert [x['name'] for x in response.json()['items']] == ['Public-Actor-series']
    monkeypatch.setattr(ctx.settings, 'trailers_enabled', True)
    trailers = c.get('/api/user/trailers', headers=h).json()
    assert [x['canonical_key'] for x in trailers['items']] == ['Public-Actor']
    monkeypatch.setattr(ctx.smart_groups, 'get_hidden_item_ids', lambda **kw: {items['Public-Actor']})
    assert c.get('/api/user/trailers', headers=h).json()['items'] == []
    assert c.get('/api/v1/facets/series/by-tags', params={'tags': 'shared'}, headers=h).json()['items'] == []
    monkeypatch.undo()
    facets = c.get('/api/user/facets/series', headers=h).json()['items']
    assert 'Private-Actor-virtual' not in [x['name'] for x in facets]
    vf = next(x for x in facets if x['name'] == 'Public-Actor-virtual')
    assert vf['id'] != 0
    assert c.post(f"/api/user/facets/series/{vf['id']}/favorite", json={'favorite': True}, headers=h).status_code == 200
    vf = next(x for x in c.get('/api/user/facets/series', headers=h).json()['items'] if x['name'] == vf['name'])
    assert vf['favorite'] and vf['is_favorite'] and vf['isFavorite']
    assert c.post('/api/v1/facets/series/0/favorite', json={'name': vf['name'], 'favorite': False}, headers=h).status_code == 200
    assert c.post('/api/v1/facets/series/0/favorite', json={'name': 'Private-Actor-virtual'}, headers=h).status_code == 404


def test_viewer_guards_and_creator_subscribe(radar_data):
    c, ctx, ids, uid, h = radar_data
    for name, aid in ids.items():
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE actors SET creator_kind='onlyfans' WHERE id=?", (aid,))
    assert c.post(f"/api/v1/creators/{ids['Public Actor']}/subscribe", json={'subscribed': True}, headers=h).status_code == 200
    assert c.post(f"/api/v1/creators/{ids['Private Actor']}/subscribe", json={'subscribed': True}, headers=h).status_code == 404
    assert c.post('/api/v1/subtitles/save', json={'canonical_key': 'Public-Actor'}, headers=h).status_code == 403
    assert c.post('/api/v1/subtitles/queue/add', json={'canonical_keys': ['Public-Actor']}, headers=h).status_code == 403
    assert c.post('/api/v1/stills/like', json={'canonical_key': 'Private-Actor', 'url': 'https://example.org/x'}, headers=h).status_code in (403, 404)


def test_offline_background_guards(radar_data, monkeypatch):
    _, ctx, _, _, _ = radar_data
    def fail(*args, **kwargs):
        raise AssertionError('offline mode attempted network')
    monkeypatch.setattr('server.domains.discovery.public_fetch', fail)
    assert ctx.discovery._gf_index(blocking=True) == {}
    assert ctx.discovery._filter_live_gf_urls(['https://example.org/x'], blocking=True) == []
    ctx.discovery._probe_gf_urls_worker(['https://example.org/x'])
    assert ctx.creator_visuals.schedule_warmup(['test']) == 0
    assert ctx.creator_visuals.schedule_discovery() is False
    with ctx.drama_tracker._lock:
        assert ctx.drama_tracker._enqueue(('test', 'test'), fail, fail) is False
