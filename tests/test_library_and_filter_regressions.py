import pytest

from test_subscription_inventory import api, _catalog, _source
from server.domains.smart_groups import _duration_matches


def ids(ctx, **params):
    return set(ctx.query_builder.query_items(params, user_id=1, card_style='membership')['items'])


def test_duration_buckets_and_invalid_http(api):
    client, ctx = api
    seconds = [0, 1, 599, 600, 1799, 1800, 2699, 2700, 5399, 5400, 9000, 9001]
    items = {}
    for n in seconds:
        iid = _catalog(ctx, f'DUR-{n}')
        _source(ctx, iid, f'DUR-{n}')
        with ctx.db.catalog_db() as c:
            c.execute('UPDATE catalog_items SET runtime_sec=? WHERE id=?', (n, iid))
        items[n] = iid
    buckets = {
        'short': lambda x: 0 < x < 600, 'medium': lambda x: 600 <= x < 2700,
        'feature': lambda x: 2700 <= x <= 9000, 'long': lambda x: x > 9000,
        'under_30m': lambda x: 0 < x < 1800, '30_90m': lambda x: 1800 <= x < 5400,
        '90_150m': lambda x: 5400 <= x <= 9000, 'over_150m': lambda x: x > 9000,
        'epic': lambda x: x > 9000,
    }
    for bucket, predicate in buckets.items():
        assert ids(ctx, duration_bucket=bucket) == {items[n] for n in seconds if predicate(n)}
        assert all(_duration_matches(n, bucket) == predicate(n) for n in seconds)
    response = client.get('/api/user/browse', params={'duration_bucket': '30_90m'})
    assert response.status_code == 200
    assert {item['id'] for item in response.json()['items']} == {items[n] for n in seconds if 1800 <= n < 5400}
    response = client.get('/api/user/browse', params={'duration_bucket': 'invalid'})
    assert response.status_code == 400
    assert '\u65e0\u6548\u7684\u65f6\u957f\u5206\u6bb5\u53c2\u6570' in response.text


def test_subtitle_filters_and_matching_file(api):
    client, ctx = api
    external, marked, plain, contradicted = [_catalog(ctx, f'SUB-{n}') for n in range(4)]
    _source(ctx, external, 'external', sub=True)
    _source(ctx, marked, 'marked-C', tags=['\u4e2d\u5b57'])
    _source(ctx, plain, 'plain')
    _source(ctx, contradicted, 'contradicted', tags=['SUB'])
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET media_info_json='{\"zh_subtitle\":true}' WHERE item_id=?", (external,))
        c.execute("UPDATE catalog_sources SET media_info_json='{\"zh_subtitle\":false}' WHERE item_id=?", (contradicted,))
    assert ids(ctx, sub='zh') == {external, marked}
    assert ids(ctx, sub='any') == {external, marked}
    assert ids(ctx, sub='none') == {plain, contradicted}
    response = client.get('/api/user/browse', params={'sub': 'zh'})
    assert response.status_code == 200
    assert {item['id'] for item in response.json()['items']} == {external, marked}
    # File constraints must be satisfied by the same edition as the subtitle.
    with ctx.db.catalog_db() as c:
        c.execute('UPDATE catalog_sources SET file_size=100 WHERE item_id=?', (external,))
        c.execute('UPDATE catalog_sources SET file_size=200 WHERE item_id=?', (marked,))
        c.execute('UPDATE catalog_sources SET file_size=300 WHERE item_id=?', (plain,))
        c.execute('UPDATE catalog_sources SET file_size=100 WHERE item_id=?', (contradicted,))
    assert ids(ctx, sub='zh', file_min_bytes='50') == {external, marked}
    assert ids(ctx, sub='zh', file_min_bytes='150') == {marked}
    assert ids(ctx, sub='none', file_min_bytes='250') == {plain}


def test_text_filters_keep_facet_exact(api):
    client, ctx = api
    one, two = [_catalog(ctx, f'TEXT-{n}') for n in range(2)]
    _source(ctx, one, 'text1'); _source(ctx, two, 'text2')
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET studio='S1 NO.1 STYLE', series='A Long Series' WHERE id=?", (one,))
        c.execute("UPDATE catalog_items SET studio='IdeaPocket', series='Other' WHERE id=?", (two,))
    assert ids(ctx, studio='S1') == {one}
    response = client.get('/api/user/browse', params={'studio': 'S1'})
    assert response.status_code == 200
    assert {item['id'] for item in response.json()['items']} == {one}
    assert ids(ctx, studio='ideapocket') == {two}
    assert ids(ctx, series='long ser') == {one}
    assert ids(ctx, facet_kind='studio', facet_name='S1') == set()
    assert ids(ctx, facet_kind='studio', facet_name='S1 NO.1 STYLE') == {one}


@pytest.mark.parametrize('visibility', ['normal', 'hide_home', 'private'])
@pytest.mark.parametrize('criterion,value', [
    ('watchlater', '1'), ('satisfied', '1'), ('min_satisfaction', '1'), ('has_picks', '1'),
])
def test_smart_groups_reject_personal_criteria_across_all_visibilities(api, visibility, criterion, value):
    _, ctx = api
    flt = {'library_query': {criterion: value}}
    service = ctx.smart_groups
    with pytest.raises(ValueError):
        service.create_group(name='personal', visibility_mode=visibility, filter_spec=flt)
    group = service.create_group(name='valid', visibility_mode=visibility, filter_spec={})
    with pytest.raises(ValueError):
        service.update_group(group['group_key'], filter_spec=flt)
    # Preview has no visibility argument and enforces the same invariant universally.
    with pytest.raises(ValueError):
        service.preview_filter(flt)
