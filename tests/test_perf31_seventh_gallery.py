import json
from threading import Event

from server.ai import daily_curator as daily
from server.ai.gallery import explorer, library, observations
from test_gallery_explorer import get
from test_perf31_fifth_gallery_covers import _two_cards
from test_subscription_inventory import api


def test_warm_featured_primes_only_the_selected_covers_and_never_holds_gate(api, monkeypatch):
    client, ctx = api
    paths = _two_cards(ctx, monkeypatch)
    owner = ctx.auth.principal_for_user(1, auth_mode='cookie')
    checks = []
    real = library._sha
    def record(*args):
        checks.append(args)
        return real(*args)
    monkeypatch.setattr(library, "_sha", record)
    gallery = explorer.Gallery(ctx, owner, incognito=False)
    checks.clear()
    assert gallery.warm_featured(Event())
    original = list(checks)
    assert 0 < len(original) <= 72
    assert {key[0] for key in original} == set(paths)
    before = real.cache_info()
    checks.clear()
    first = get(client, view='featured')
    assert real.cache_info().misses == before.misses
    assert len(checks) == len(original)
    assert get(client, view='featured') == first
    stopped = Event()
    stopped.set()
    checks.clear()
    assert not explorer.Gallery(ctx, owner, incognito=False).warm_featured(stopped)
    assert not checks


def test_visual_parsing_is_shared_but_facet_eligibility_is_not(api, monkeypatch):
    _, ctx = api
    raw = json.dumps({"gallery_v1": {"labels": ["office"]}})
    with ctx.db.user_db() as c:
        c.executemany("INSERT INTO still_attrs VALUES(?,?,?,'now')", [
            ('ok','a',raw), ('excluded','b',raw.replace('{"gallery', '{"placeholder":true,"gallery')),
            ('invalid','c','{"gallery_v1":'), ('_dims','d',raw)])
    calls = []
    read = observations._read
    def traced(db):
        calls.append(1)
        return read(db)
    monkeypatch.setattr(observations, '_read', traced)
    assert set(daily._parse_observations(ctx.db)) == {'ok','excluded','_dims'}
    assert set(ctx.query_builder._visual_candidates()) == {'ok'}
    assert len(calls)==1
    with ctx.db.user_db() as c:
        c.execute("DELETE FROM still_attrs WHERE canonical_key='ok'")
    assert not ctx.query_builder._visual_candidates()
    assert 'ok' not in daily._parse_observations(ctx.db)
    assert len(calls)==2


def test_legacy_hint_never_confirms_a_winning_card_or_personal_weight(api, monkeypatch):
    _,ctx = api
    path = str(ctx.settings.assets_dir / 'stills' / 'missing.jpg')
    proof = path, "a"*64
    monkeypatch.setattr(daily, '_parse_observations', lambda db:{
        'one': [(path, proof, None, frozenset({'office'}))]})
    monkeypatch.setattr(library.StillChecks, 'receipt_hint', lambda *a: True)
    checks = []
    def reject(self, p):
        checks.append(p)
        return False
    monkeypatch.setattr(library.StillChecks,'valid',reject)
    def compute():
        signals=daily.load_visual_signals(ctx.db,1,['one'])
        return [{'canonical_key':'one'}] if signals['ck_terms'].get('one') else []
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None,stamp=daily.home_inputs(ctx.db,1)):
        assert daily.checked_ranking(ctx.db,1,compute) == []
        assert checks == [proof]
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'one','now')")
    with daily.daily_evidence_scope(ctx.db, 1, allowed_library_keys=None,stamp=daily.home_inputs(ctx.db,1)):
        assert compute() == []
        assert len(checks) == 2
