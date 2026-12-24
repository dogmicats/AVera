import json
import pytest

from test_subscription_inventory import api, _catalog, _source
from server.domains.library_traits import saved_params, stock_matches


def test_stock_and_saved_guard():
    assert stock_matches('no_local', {'count': 1, 'kinds': {'strm'}})
    assert not stock_matches('no_local', {'count': 0, 'kinds': set()})
    assert not stock_matches('no_local', {'count': 2, 'kinds': {'local', 'remote'}})
    assert stock_matches('local', {'count': 2, 'kinds': {'local', 'remote'}})
    with pytest.raises(ValueError, match='个人记录'):
        saved_params({'library_query': {'has_picks': '1'}})
    assert saved_params({'library_query': {'has_picks': '1'}}, allow_personal=True)
    params = {'group_key': 'existing', 'state': 'unfinished', 'exclude_studio': 'studio', 'exclude_series': 'series', 'marks': '4K', 'multi': '1', 'myrating': '4', 'min_score': '7', 'visual_terms': 'ol', 'plot_tags': 'tag', 'stock': 'no_local'}
    assert saved_params({'library_query': params}) == params


def test_unfinished_and_studio_series_exclusions(api):
    client, ctx = api
    ids = [_catalog(ctx, f'UF-{i}') for i in range(4)]
    for i, iid in enumerate(ids):
        _source(ctx, iid, f'UF-{i}')
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET studio='Studio Keep',series='Series Keep' WHERE id IN (?,?)", ids[:2])
        conn.execute("UPDATE catalog_items SET studio='Studio Block',series='Series Keep' WHERE id=?", (ids[2],))
        conn.execute("UPDATE catalog_items SET studio='Studio Keep',series='Series Block' WHERE id=?", (ids[3],))
    with ctx.db.user_db() as conn:
        for i in range(4):
            conn.execute("INSERT INTO history(user_id,canonical_key,position,duration,finished,plays,played_at,client_ts) VALUES(1,?,?,100,0,1,'now',0)", (f'UF-{i}', 10 if i == 1 else 20))
    result = ctx.query_builder.query_items({'state': 'unfinished', 'exclude_studio': 'BLOCK', 'exclude_series': 'block'}, user_id=1, card_style='membership')
    assert result['items'] == [ids[0]]
    group = ctx.smart_groups.create_group(name='unfinished scope', include_keys=['UF-0', 'UF-2'])
    result = ctx.query_builder.query_items({'state': 'unfinished', 'group_key': group['group_key'],
                                            'exclude_studio': 'block', 'exclude_series': 'block'}, user_id=1, card_style='membership')
    assert result['items'] == [ids[0]]


def test_queries_and_facets(api):
    client, ctx = api
    for ck in ('ADV-1', 'ADV-2', 'ADV-3'):
        iid = _catalog(ctx, ck)
        _source(ctx, iid, ck)
    with ctx.db.user_db() as conn:
        for ck, labels in [('ADV-1', ['ol', 'black-stockings']), ('ADV-2', ['ol']), ('ADV-3', ['black-stockings'])]:
            conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', (ck, 'still', json.dumps({'gallery_v1': {'labels': labels, 'subjects': []}}), 'now'))
        for ck, tag in [('ADV-1','剧情甲'), ('ADV-1','剧情乙'), ('ADV-2','剧情甲'), ('ADV-3','剧情乙')]:
            conn.execute('INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES(?,?,?)', (ck,tag,'now'))
        conn.execute("INSERT INTO story_scripts(canonical_key,pages_json,updated_at) VALUES('ADV-1','[1]','now')")
        conn.execute("INSERT INTO media_chapters(canonical_key,chapters_json,updated_at) VALUES('ADV-1','[1]','now')")
        for date in ('2026-01-01','2026-01-02'):
            conn.execute("INSERT INTO user_satisfactions(user_id,canonical_key,marked_date,created_at) VALUES(1,'ADV-1',?,'now')", (date,))
        conn.execute("INSERT INTO frame_picks(user_id,canonical_key,ms,created_at) VALUES(1,'ADV-1',1,'now')")
    def keys(**params):
        result = ctx.query_builder.query_items(params, user_id=1, card_style='membership')
        return set(result['items'])
    with ctx.db.catalog_db() as conn:
        ids = dict(conn.execute('SELECT canonical_key,id FROM catalog_items'))
    assert keys(visual_terms='ol,black-stockings') == {ids['ADV-1']}
    assert keys(visual_terms='ol,black-stockings', visual_mode='or') == set(ids.values())
    assert keys(visual_terms='ol', exclude_visual_terms='black-stockings') == {ids['ADV-2']}
    assert keys(plot_tags='剧情甲,剧情乙', has_story='1', has_chapters='true') == {ids['ADV-1']}
    assert keys(plot_tags='剧情甲,剧情乙', plot_mode='or', exclude_plot_tags='剧情乙') == {ids['ADV-2']}
    assert keys(min_satisfaction='2', has_picks='1') == {ids['ADV-1']}
    assert ctx.query_builder.query_items({'satisfied':'1'}, user_id=2, card_style='membership')['items'] == []
    response = client.get('/api/v1/filter/facets')
    assert response.is_success, response.text
    result = response.json()
    assert result['counts']['has_visual'] == 3
    assert result['counts']['has_story'] == result['counts']['has_chapters'] == 1
    assert result['counts']['satisfied'] == result['counts']['has_picks'] == 1
    assert next(x['count'] for x in result['visual']['outfit'] if x['id'] == 'ol') == 2
    assert result['plot_tags'][0]['count'] == 2
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE still_attrs SET attrs_json=? WHERE canonical_key='ADV-2'", (json.dumps({'gallery_v1': {'labels': ['black-stockings']}}),))
    assert keys(visual_terms='ol') == {ids['ADV-1']}


def test_dynamic_shared_group_and_scope(api):
    client, ctx = api
    first = _catalog(ctx, 'DYN-1')
    _source(ctx, first, 'DYN-1', library='sample')
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET provider='remote' WHERE item_id=?", (first,))
    with ctx.db.user_db() as conn:
        conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', ('DYN-1','s', json.dumps({'gallery_v1': {'labels':['ol']}}), 'now'))
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('DYN-1','tag','now')")
        conn.execute("INSERT INTO story_scripts(canonical_key,pages_json,updated_at) VALUES('DYN-1','[1]','now')")
    query = {'visual_terms':'ol', 'plot_tags':'tag', 'stock':'no_local', 'has_story':'1'}
    group = ctx.smart_groups.create_group(name='dynamic', filter_spec={'library_query':query})
    assert group['item_count'] == 1
    second = _catalog(ctx, 'DYN-2')
    _source(ctx, second, 'DYN-2', library='other')
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET provider='remote' WHERE item_id=?", (second,))
    with ctx.db.user_db() as conn:
        conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', ('DYN-2','s',json.dumps({'gallery_v1': {'subjects':[['ol']]}}),'now'))
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('DYN-2','tag','now')")
        conn.execute("INSERT INTO story_scripts(canonical_key,pages_json,updated_at) VALUES('DYN-2','[1]','now')")
    assert ctx.smart_groups.recompute_group(group['id']) == 2
    restricted = ctx.query_builder.filter_facets(user_id=1, allowed_library_keys={'sample'})
    assert restricted['counts']['has_story'] == restricted['counts']['no_local'] == 1
    assert restricted['visual']['outfit'][0]['count'] == 1
    assert restricted['plot_tags'] == [{'name':'tag','count':1}]
    with pytest.raises(ValueError, match='个人记录'):
        ctx.smart_groups.create_group(name='shared-personal', filter_spec={'library_query': {'satisfied':'1'}})


def test_exclusions_and_false_flags(api):
    client, ctx = api
    first = _catalog(ctx, 'EXC-1')
    second = _catalog(ctx, 'EXC-2')
    _source(ctx, first, 'EXC-1')
    _source(ctx, second, 'EXC-2')
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET tags_json='[\"blocked\"]' WHERE id=?", (first,))
    query = ctx.query_builder
    assert query.query_items({'exclude_tag_names':'BLOCKED'}, card_style='membership')['items'] == [second]
    assert set(query.query_items({'has_visual':'false', 'has_story':'false', 'has_chapters':'false'}, card_style='membership')['items']) == {first, second}


def test_facets_omit_hidden_metadata(api):
    from server.domains.catalog_visibility import remember
    client, ctx = api
    iid = _catalog(ctx, 'HIDDEN-1')
    with ctx.db.user_db() as conn:
        conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', ('HIDDEN-1','s',json.dumps({'gallery_v1': {'labels':['ol']}}),'now'))
        conn.execute("INSERT INTO media_plot_tags(canonical_key,tag_name,created_at) VALUES('HIDDEN-1','tag','now')")
    assert client.get('/api/v1/filter/facets').json()['counts']['has_visual'] == 1
    with ctx.db.user_db() as user, ctx.db.catalog_db() as catalog:
        user.execute('BEGIN IMMEDIATE')
        assert remember(user, catalog, 1, [(iid, 'HIDDEN-1')]) == 1
    result = client.get('/api/v1/filter/facets').json()
    assert result['counts']['has_visual'] == 0
    assert not result['visual']['outfit'] and not result['plot_tags']
