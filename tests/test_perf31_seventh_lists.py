"""Exercise actor, radar and work list reads against the ordinary API fixtures."""
import json
from server.ingest import work_cards
from server.ingest.work_index import WorkIndex
from test_subscription_inventory import api


def seed(ctx, n):
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO subscription_pool_items(user_id,canonical_key,channel,decision,meta_json,"
                       "created_at,updated_at) VALUES(1,?,'actor_radar','pending',?,'now','now')",
                       [(f'DOC-{i:05}', json.dumps({'title':'Paris' if i%7==0 else 'fixture',
                         'actors':['Alex'] if i%2 else ['Blair']})) for i in range(n)])


def test_actor_list_shares_unfiltered_index_without_spreading_filters(api, monkeypatch):
    client, ctx = api
    seed(ctx, 1200)
    calls = []
    def make(*args, **kw):
        calls.append(args[1])
        return WorkIndex(*args, **kw)
    monkeypatch.setattr(work_cards, 'WorkIndex', make)
    def compare(names, keys, window=''):
        with work_cards._listing_read(ctx.pool, 1, '', '', keys, names, window) as (c, view):
            old = WorkIndex(c, 1, actor_keys=keys, actor_names=names)
            assert view.matches == old.matches
            assert [g.key for g in view.view()] == [g.key for g in old.view()]
            assert view.counts == old.counts
            view.matches.clear()
    with work_cards.indexed_read(ctx.pool,1) as (_, base):
        assert len(base.groups) == 1200
    compare({'alEX'}, {'DOC-00010'})
    compare({'PARIS'}, set())
    compare({'Blair'}, set())
    assert calls == [1]
    compare({'Alex'},set(),'past')
    assert calls == [1,1]
    with ctx.db.user_db() as db:
        db.execute("UPDATE subscription_pool_items SET meta_json='{}' WHERE user_id=1")
    compare({'Blair'}, set())
    assert calls == [1,1,1]
    with work_cards.indexed_read(ctx.pool,1) as (_,base):
        assert base.matches is None
    a = client.get('/api/v1/pool/items', params={'limit':20}).raise_for_status().json()
    b = client.get('/api/v1/pool/items', params={'limit':20}).raise_for_status().json()
    assert a == b


def test_partial_visual_index_uses_exact_escape_aware_predicate(api):
    _, ctx = api
    sql = ("SELECT canonical_key,still_ref,attrs_json,updated_at FROM still_attrs "
           "WHERE instr(attrs_json,'gallery_v1') OR instr(attrs_json,'\\u')")
    with ctx.db.user_db() as db:
        db.executemany("INSERT INTO still_attrs VALUES(?,?,?,'now')", [
            ('A', 'a', '{"gallery_v1":1}'), ('B','b', r'{"gallery_\u00761":2}'),('C','c','{}')])
        plan = ' '.join(r[3] for r in db.execute('EXPLAIN QUERY PLAN ' + sql))
        assert 'idx_still_visual_subset' in plan
        assert [x[0] for x in db.execute(sql)] == ['A','B']
        db.execute("UPDATE still_attrs SET attrs_json='{}' WHERE canonical_key='B'")
        assert [x[0] for x in db.execute(sql)] == ['A']
