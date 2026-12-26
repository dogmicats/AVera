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


def test_five_dimensions_catalog_cues_and_late_single_image(api, monkeypatch):
    from server.media import wardrobe_portrait as wd
    client, ctx = api
    alice, bob = actor(ctx, 'Five Alice'), actor(ctx, 'Five Bob')
    iid, path = sample(ctx, 'FIVE-A', labels=['office', 'pov', 'portrait', 'all-stills'], people=[['long-hair']])
    bid, _ = sample(ctx, 'FIVE-B', labels=[], people=[], i=1)
    credit(ctx, iid, ['Five Alice']); credit(ctx, bid, ['Five Bob'])
    late = ctx.settings.assets_dir / 'five-late.webp'
    late.write_bytes(path.read_bytes())
    with ctx.db.catalog_db() as conn:
        conn.execute('UPDATE catalog_items SET extrafanart_json=?, tags_json=? WHERE id=?',
                     (json.dumps([str(path)] * 6 + [str(late)]), json.dumps(['黒髪', 'ホテル']), iid))
        conn.execute('UPDATE catalog_items SET tags_json=? WHERE id=?', (json.dumps(['ホテル']), bid))
    monkeypatch.setattr(ctx.vision, '_kick_actor_wardrobe_bg', lambda *args: None)
    dims = client.get(f'/api/user/actors/{alice}/wardrobe').json()['dimensions']
    assert set(dims) == {'outfit', 'look', 'state', 'scene', 'angle'}
    assert {'office', 'hotel'} <= {x['term_id'] for x in dims['scene']}
    assert 'pov' in {x['term_id'] for x in dims['angle']}
    assert 'black-hair' in {x['term_id'] for x in dims['look']}
    assert not {'portrait', 'all-stills'} & {x['term_id'] for group in ('scene', 'angle') for x in dims[group]}
    peer = ctx.vision.find_wardrobe_peers(alice, group='scene', term_ids=['hotel'])
    assert [p['actor_id'] for p in peer['actors']] == [bob]
    args = {'src': wd.source_id(str(late)), 'actor_id': alice, 'item_id': iid, 'mode': 'wardrobe-full'}
    assert client.get('/api/user/vision/portrait', params=args).status_code == 200
    assert client.get('/api/user/vision/portrait', params={**args, 'actor_id': bob}).status_code == 403
    with ctx.db.user_db() as conn:
        attrs = json.loads(conn.execute('SELECT attrs_json FROM still_attrs WHERE still_ref=?', (str(path),)).fetchone()[0])
    assert 'black-hair' not in str(attrs.get('gallery_v1', {})) and 'hotel' not in str(attrs.get('gallery_v1', {}))


def test_male_wardrobe_has_all_five_empty_dimensions(api):
    client, ctx = api
    aid = actor(ctx, 'Five Man', 'male')
    assert client.get(f'/api/user/actors/{aid}/wardrobe').json()['dimensions'] == {
        group: [] for group in ('outfit', 'look', 'state', 'scene', 'angle')}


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


def test_male_suit_terms_do_not_enter_wardrobe(api):
    client, ctx = api
    alice = actor(ctx, "Suit Alice")
    for i, term in enumerate(("suit", "white-shirt")):
        iid, path = sample(ctx, f"SUIT-{i}", people=[[term]], i=i)
        credit(ctx, iid, ["Suit Alice"])
        with ctx.db.user_db() as conn:
            row = conn.execute("SELECT attrs_json FROM still_attrs WHERE still_ref=?", (str(path),)).fetchone()
            attrs = json.loads(row[0])
            attrs["outfit_tags"] = []
            attrs["picture_outfits"] = []
            attrs["tags"] = []
            conn.execute("UPDATE still_attrs SET attrs_json=? WHERE still_ref=?", (json.dumps(attrs), str(path)))
    result = client.get(f"/api/user/actors/{alice}/wardrobe").json()
    assert WARDROBE_GALLERY_TERMS["ol"] == ("ol", "pencil-skirt")
    assert not ({"\u897f\u88c5", "\u767d\u886c\u886b", "\u804c\u573a OL"} & {o["name"] for o in result["dimensions"]["outfit"]})
    assert not any({"suit", "white-shirt"} & set(o.get("term_ids", [])) for o in result["dimensions"]["outfit"])


def test_dimensions_filter_and_frame_stills(api):
    client, ctx = api
    alice = actor(ctx, "Frame Alice")
    cases = [(["ol", "long-hair", "wet-hair"], {}),
             (["nurse", "long-hair"], {"clean_score": 0.44}),
             (["maid"], {"dup_of": "other"}),
             (["police", "bikini", "wet-hair"], {"skin_ratio": 0.7})]
    for i, (terms, overrides) in enumerate(cases):
        iid, path = sample(ctx, f"FRAME-{i}", people=[terms], i=i)
        credit(ctx, iid, ["Frame Alice"])
        with ctx.db.user_db() as conn:
            attrs = json.loads(conn.execute("SELECT attrs_json FROM still_attrs WHERE still_ref=?", (str(path),)).fetchone()[0])
            attrs.update(overrides)
            conn.execute("UPDATE still_attrs SET attrs_json=? WHERE still_ref=?", (json.dumps(attrs), str(path)))
    dimensions = client.get(f"/api/user/actors/{alice}/wardrobe").json()["dimensions"]
    for group, term in (("outfit", "ol"), ("look", "long-hair"), ("state", "wet-hair")):
        entry = next(o for o in dimensions[group] if term in o["term_ids"])
        assert entry["cover"].startswith("/api/user/vision/portrait?") and "mode=wardrobe" in entry["cover"]
        assert all(s["portrait_url"].startswith("/api/user/vision/portrait?") and "mode=wardrobe" in s["portrait_url"] for s in entry["stills"])
    outfit_terms = {t for o in dimensions["outfit"] for t in o.get("term_ids", [])}
    assert not {"nurse", "maid", "police"} & outfit_terms
    assert "bikini" in outfit_terms
    long_hair = next(o for o in dimensions["look"] if "long-hair" in o["term_ids"])
    assert long_hair["film_count"] == 2


def test_gallery_actor_attribution_excludes_men(api):
    from server.ai.gallery import library
    client, ctx = api
    actor(ctx, "Gallery Alice")
    actor(ctx, "Gallery Man", " M ")
    actor(ctx, "Gallery Bob")
    actor(ctx, "Gallery Man Chinese", "\u7537")
    assert library._solo_actor(json.dumps(["Gallery Man"]), {"Gallery Man"}) == ""
    assert library._solo_actor(json.dumps(["Gallery Alice", "Gallery Man"]), {"Gallery Man"}) == "Gallery Alice"
    assert library._solo_actor(json.dumps(["Gallery Alice", "Gallery Bob", "Gallery Man"]), {"Gallery Man"}) == ""
    for i, names in enumerate((["Gallery Man"], ["Gallery Alice", "Gallery Man"], ["Gallery Alice", "Gallery Bob"], ["Gallery Man Chinese"])):
        iid, _ = sample(ctx, f"GENDER-{i}", people=[["ol"]], i=i)
        credit(ctx, iid, names)
    response = client.post("/api/v1/gallery/actors", json={"query": {"groups": [["ol"]]}})
    assert response.status_code == 200, response.text
    result = response.json()
    assert [(item["name"], item["works"]) for item in result["items"]] == [("Gallery Alice", 1)]
    assert result["unattributed_photos"] == 3
