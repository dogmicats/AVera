import json
from collections import Counter

from server.ai.daily_curator import build_daily_decks
from server.ai.gallery import explorer
from server.ai.gallery.terms import TERMS
from server.ai.vision import WARDROBE_GALLERY_TERMS, WARDROBE_PROFILES
from server.db.connection import utc_now_iso
from test_gallery_explorer import sample
from test_subscription_inventory import api


def actor(ctx, name, gender='female'):
    with ctx.db.catalog_db() as conn:
        return conn.execute('INSERT INTO actors(canonical_name,gender,updated_at) VALUES(?,?,?)',
                            (name, gender, utc_now_iso())).lastrowid


def credit(ctx, iid, names):
    with ctx.db.catalog_db() as conn:
        conn.execute('UPDATE catalog_items SET actors_json=? WHERE id=?', (json.dumps(names), iid))
        for name in names:
            conn.execute('INSERT INTO item_actors(item_id,actor_id) SELECT ?,id FROM actors WHERE canonical_name=?', (iid, name))


def test_wardrobe_dimensions_peers_and_vocabulary(api):
    client, ctx = api
    assert {p['key'] for p in WARDROBE_PROFILES} == set(WARDROBE_GALLERY_TERMS)
    assert all(t in TERMS for values in WARDROBE_GALLERY_TERMS.values() for t in values)
    alice, bob = actor(ctx, 'Alice'), actor(ctx, 'Bob')
    a, _ = sample(ctx, 'A-001', people=[['ol', 'long-hair', 'wet-hair']])
    b, _ = sample(ctx, 'B-001', people=[['ol', 'long-hair', 'wet-hair']], i=1)
    c, _ = sample(ctx, 'C-001', people=[['ol']], i=2)
    d, _ = sample(ctx, 'D-001', people=[['ol']], i=3)
    credit(ctx, d, ['Bob'])
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title='BEST collection' WHERE id=?", (d,))
    credit(ctx, a, ['Alice']); credit(ctx, b, ['Bob']); credit(ctx, c, ['Alice', 'Bob'])
    wardrobe = client.get(f'/api/user/actors/{alice}/wardrobe').json()
    assert wardrobe['items'] == wardrobe['outfits']
    assert {x['term_id'] for x in wardrobe['dimensions']['look']} >= {'long-hair'}
    assert {x['term_id'] for x in wardrobe['dimensions']['state']} >= {'wet-hair'}
    assert any('ol' in x['term_ids'] for x in wardrobe['dimensions']['outfit'])
    for group, term in [('outfit','ol'), ('look','long-hair'), ('state','wet-hair')]:
        response = client.get(f'/api/user/actors/{alice}/wardrobe/peers', params={'group': group, 'term_ids': term})
        assert response.status_code == 200, response.text
        assert [(x['actor_id'], x['film_count']) for x in response.json()['actors']] == [(bob, 1)]
    assert ctx.vision.find_wardrobe_peers(alice, term_ids=['ol'], allowed_library_keys=set())['actors'] == []


def test_actor_wall_matches_and_sorts(api):
    client, ctx = api
    actor(ctx, 'Alice'); actor(ctx, 'Bob')
    a, _ = sample(ctx, 'W-A1', people=[['ol']]); credit(ctx, a, ['Alice'])
    a2, _ = sample(ctx, 'W-A2', people=[['ol']], i=1); credit(ctx, a2, ['Alice'])
    b, _ = sample(ctx, 'W-B', people=[['ol']], i=2); credit(ctx, b, ['Bob'])
    c, _ = sample(ctx, 'W-C', people=[['ol']], i=3); credit(ctx, c, ['Alice', 'Bob'])
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'W-B',?)", (utc_now_iso(),))
    for sort, expected in [('works','Alice'), ('favorite','Bob'), ('fresh','Alice')]:
        r = client.post('/api/v1/gallery/actors', json={'query': {'groups': [['ol']]}, 'sort': sort})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data['unattributed_photos'] == 1
        assert data['items'][0]['name'] == expected
        assert {x['name']: x['works'] for x in data['items']} == {'Alice': 2, 'Bob': 1}
        assert all(len(x['covers']) == len(x['photos']) for x in data['items'])


def test_actor_wall_checks_only_page_and_caps_covers(api, monkeypatch):
    client, ctx = api
    actor(ctx, 'Alice'); actor(ctx, 'Bob')
    for i in range(5):
        iid, _ = sample(ctx, f'W-MANY-{i}', key='W-MANY', people=[['ol']], i=i)
    credit(ctx, iid, ['Alice'])
    bob, _ = sample(ctx, 'W-OTHER', people=[['ol']], i=5)
    credit(ctx, bob, ['Bob'])
    checked = []
    original = explorer.Gallery._displayable

    def track(gallery, hit, *, focused=False):
        checked.append((gallery.photos[hit.id].solo_actor, focused))
        return original(gallery, hit, focused=focused)

    monkeypatch.setattr(explorer.Gallery, '_displayable', track)
    payload = {'query': {'groups': [['ol']]}, 'sort': 'works', 'limit': 1}
    response = client.post('/api/v1/gallery/actors', json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['total_actors'] == 2 and result['has_more']
    card = result['items'][0]
    assert card['name'] == 'Alice' and card['photo_count'] == 5
    assert len(card['covers']) == len(card['photos']) == 3
    assert checked and all(name == 'Alice' and not focused for name, focused in checked)

    checked.clear()
    response = client.post('/api/v1/gallery/actors', json={**payload, 'offset': 1})
    assert response.status_code == 200, response.text
    assert [card['name'] for card in response.json()['items']] == ['Bob']
    assert checked and all(name == 'Bob' and not focused for name, focused in checked)


def test_plot_actor_links(api):
    client, ctx = api
    alice = actor(ctx, 'Alice'); actor(ctx, 'Bob'); actor(ctx, 'Man', 'male')
    a, _ = sample(ctx, 'P-A', people=[['ol']]); credit(ctx, a, ['Alice', 'Man'])
    b, _ = sample(ctx, 'P-B', people=[['ol']], i=1); credit(ctx, b, ['Bob'])
    with ctx.db.user_db() as conn:
        for key in ['P-A', 'P-B']:
            conn.execute('INSERT INTO media_plot_tags VALUES(?,?,1,?)', (key, '剧情', utc_now_iso()))
    r = client.get('/api/user/plot-tags/剧情/media', params={'actor':'Alice'})
    assert r.status_code == 200, r.text
    data = r.json()
    assert [x['canonical_key'] for x in data['items']] == ['P-A']
    assert {x['name'] for x in data['top_actors']} == {'Alice','Bob'}
    r = client.get(f'/api/user/actors/{alice}/plot-tags')
    assert r.status_code == 200, r.text
    assert [(x['tag'], x['count']) for x in r.json()['items']] == [('剧情', 1)]
    assert ctx.subtitles.list_actor_plot_tags(alice, allowed_library_keys=set())['items'] == []
