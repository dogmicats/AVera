"""Actor and shorts permissions on isolated catalog data."""
import json

from test_subscription_inventory import api, _catalog, _source, _login


def test_actor_library_scope_and_short_feedback(api):
    c, ctx = api
    with ctx.db.catalog_db() as db:
        for key in ('lib_pub', 'lib_priv'):
            db.execute("INSERT INTO libraries(library_key,name,provider,root_path,config_json,created_at,updated_at) VALUES(?,?, 'local','/sample','{}','','')", (key, key))
        pub_id = db.execute("SELECT id FROM libraries WHERE library_key='lib_pub'").fetchone()[0]
        ids = {}
        for name in ('Shared', 'Private', 'Public Costar', 'Private Costar', 'Five', 'Three', 'Unrated'):
            ids[name] = db.execute("INSERT INTO actors(canonical_name,updated_at) VALUES(?, '')", (name,)).lastrowid
    public, private = _catalog(ctx, 'PUB-1'), _catalog(ctx, 'PRIV-901')
    _source(ctx, public, 'pub', library='lib_pub')
    _source(ctx, public, 'pub-copy', library='lib_pub')
    _source(ctx, private, 'priv', library='lib_priv')
    with ctx.db.catalog_db() as db:
        for iid, names, series in [(public, ['Shared', 'Public Costar', 'Five', 'Three', 'Unrated'], 'Public Series'), (private, ['Shared', 'Private', 'Private Costar'], 'Private Series')]:
            db.execute('UPDATE catalog_items SET series=?, actors_json=?, poster_path=?, release_date=? WHERE id=?', (series, json.dumps(names), '/poster.jpg', '2025-01-01', iid))
            db.executemany('INSERT INTO item_actors(item_id, actor_id) VALUES(?,?)', [(iid, ids[name]) for name in names])
    data = {'username': 'restricted', 'password': 'Password123!', 'role': 'viewer', 'allowed_library_ids': [pub_id], 'can_edit_meta': False}
    created = c.post('/api/v1/users', json=data)
    assert created.is_success, created.text
    uid = created.json()['user']['id']
    headers = _login(c, data)
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO actor_favorites(user_id,actor_key,created_at) VALUES(?,?,'')", (uid, 'Shared'))
        for name, stars in [('Five', 5), ('Three', 3)]:
            db.execute("INSERT INTO facet_rating(user_id,kind,facet_key,stars,updated_at) VALUES(?,'actor',?,?,'')", (uid, name, stars))
    for base in ('/api/user/actors', '/api/v1/actors'):
        listing = c.get(base, headers=headers).json()
        by_name = {x['name']: x for x in listing['items']}
        assert 'Private' not in by_name and by_name['Shared']['count'] == 1
        assert next(x for x in c.get(base).json()['items'] if x['name']=='Shared')['count'] == 2
        favorites = c.get(base, params={'favorite': 1}, headers=headers).json()['items']
        assert {p['id'] for a in favorites for p in a['posters']} == {public}
        assert c.get(f'{base}/{ids["Private"]}', headers=headers).status_code == 404
        assert c.get(base+'/lookup', params={'name':'Private'}, headers=headers).json()['id'] == 0
        series = c.get(f'{base}/{ids["Shared"]}/series', headers=headers).json()['items']
        assert [x['name'] for x in series] == ['Public Series']
        co = c.get(f'{base}/{ids["Shared"]}/co-actors', headers=headers).json()['items']
        assert 'Private Costar' not in [x['name'] for x in co]
        assert next(x for x in co if x['name']=='Public Costar')['shared'] == 1
        for suffix in ('gallery', 'gallery/upload'):
            assert c.post(f'{base}/{ids["Shared"]}/{suffix}', json={}, headers=headers).status_code == 403
        assert c.delete(f'{base}/{ids["Shared"]}/gallery', headers=headers).status_code == 403
    assert c.post(f'/api/user/actors/{ids["Shared"]}/gallery/fetch', json={}, headers=headers).status_code == 403
    assert c.get(f'/api/user/actors/{ids["Shared"]}', headers=headers).json()['count'] == 1
    media = c.get(f'/api/user/actors/{ids["Shared"]}/media', headers=headers).json()
    assert all(x.get('canonical_key') != 'PRIV-901' for x in media['items'])
    assert c.get('/api/v1/actors/Private/universe', headers=headers).status_code == 404
    universe = c.get('/api/v1/actors/Shared/universe', headers=headers).json()
    assert [x['canonical_key'] for x in universe['films']] == ['PUB-1']
    assert 'Private Costar' not in [x['name'] for x in universe['costars']]
    feedback = '/api/v1/shorts/feedback'
    assert c.post(feedback, json={'canonical_key':'PRIV-901','action':'like'}, headers=headers).status_code in (403,404)
    assert c.post(feedback, json={'canonical_key':'PUB-1','action':'like'}, headers=headers).status_code == 200
    with ctx.db.user_db() as db:
        assert db.execute("SELECT COUNT(*) FROM shorts_feedback WHERE canonical_key='PRIV-901'").fetchone()[0] == 0
    for rating, expected in [('4', {'Five'}), ('3', {'Five','Three'}), ('5', {'Five'}), ('none', {'Shared','Public Costar','Unrated'})]:
        got = {x['name'] for x in c.get('/api/user/actors', params={'rating':rating}, headers=headers).json()['items']}
        assert got == expected
    for suffix in ('favorite', 'stills', 'wardrobe', 'wardrobe/peers', 'plot-tags', 'contrast-box', 'sns', 'gallery', 'media'):
        path = f'/api/user/actors/{ids["Private"]}/{suffix}'
        result = c.post(path, json={}, headers=headers) if suffix == 'favorite' else c.get(path, headers=headers)
        assert result.status_code == 404, (path, result.text)
    for suffix in ('favorite', 'stills', 'gallery'):
        path = f'/api/v1/actors/{ids["Private"]}/{suffix}'
        result = c.post(path, json={}, headers=headers) if suffix == 'favorite' else c.get(path, headers=headers)
        assert result.status_code == 404, (path, result.text)
    assert c.patch(f'/api/v1/users/{uid}', json={'can_edit_meta': True}).is_success
    for base in ('/api/user/actors', '/api/v1/actors'):
        for suffix in ('gallery', 'gallery/upload'):
            assert c.post(f'{base}/{ids["Private"]}/{suffix}', json={}, headers=headers).status_code == 404
        assert c.delete(f'{base}/{ids["Private"]}/gallery', headers=headers).status_code == 404
    assert c.post(f'/api/user/actors/{ids["Private"]}/gallery/fetch', json={}, headers=headers).status_code == 404
    # A source reassignment invalidates cached actor pages even without an actor edit.
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET library_key='lib_priv' WHERE item_id=?", (public,))
    assert c.get('/api/user/actors', headers=headers).json()['total'] == 0
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET library_key='lib_pub' WHERE item_id=?", (public,))
    assert c.get('/api/user/actors', headers=headers).json()['total'] > 0
    assert c.patch(f'/api/v1/users/{uid}', json={'allowed_library_ids': []}).is_success
    assert c.get('/api/user/actors', headers=headers).json()['total'] == 0
    assert c.get('/api/v1/actors', headers=headers).json()['total'] == 0


def test_disabled_automatic_network(api, monkeypatch):
    _, ctx = api
    def unexpected(*args, **kwargs):
        raise AssertionError('unexpected automatic network access')
    monkeypatch.setattr('server.domains.discovery.public_fetch', unexpected)
    assert ctx.discovery._enrich_actor_sns_from_avbase(1, 'Test') == 0
    assert ctx.discovery._kick_gallery_autofill(1, 1) is False



def test_facet_rating_thresholds(api):
    c, ctx = api
    with ctx.db.catalog_db() as db:
        for n, studio in enumerate(('Studio Five', 'Studio Three', 'Studio None')):
            from server.providers.base import upsert_catalog_item
            iid = upsert_catalog_item(db, canonical_key=f'RATING-{n}', number=f'RATING-{n}', title='Film')
            db.execute('UPDATE catalog_items SET studio=? WHERE id=?', (studio, iid))
    with ctx.db.user_db() as db:
        for name, stars in [('Studio Five', 5), ('Studio Three', 3)]:
            db.execute("INSERT INTO facet_rating(user_id,kind,facet_key,stars,updated_at) VALUES(1,'studio',?,?,'')", (name, stars))
    for rating, expected in [('4', {'Studio Five'}), ('3+', {'Studio Five', 'Studio Three'}), ('5', {'Studio Five'}), ('none', {'Studio None'})]:
        result = c.get('/api/v1/facets/studio', params={'rating': rating})
        assert result.is_success, result.text
        assert {x['name'] for x in result.json()['items']} == expected
