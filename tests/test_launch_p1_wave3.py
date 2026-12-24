import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from server.ai import radar_catalogue
from server.domains.playback_history import save_progress
from test_subscription_inventory import api, _catalog, _source
from test_radar_participation import NAME, prepare


def test_p1_02_partial_scan_preserves_inventory_and_recovers(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / 'media'
    root.mkdir()
    for n in range(3):
        (root / f'ABC-10{n}.mp4').write_bytes(b'video')
    assert client.post('/api/v1/libraries', json={'library_key':'wave3','name':'wave3','provider':'local','root_path':str(root),'config':{'auto_scan_interval_sec':0}}).is_success
    assert client.post('/api/v1/libraries/wave3/scan').is_success
    with ctx.db.catalog_db() as db:
        before = db.execute("SELECT last_scan_at FROM libraries WHERE library_key='wave3'").fetchone()[0]
        count = db.execute("SELECT count(*) FROM catalog_sources WHERE library_key='wave3' AND is_online=1").fetchone()[0]
    original = Path.is_file
    def fail_one(path):
        return False if path.name == 'ABC-101.mp4' else original(path)
    with monkeypatch.context() as m:
        m.setattr(Path, 'is_file', fail_one)
        result = client.post('/api/v1/libraries/wave3/scan').json()
    assert result.get('partial') and result['mount_status'] == 'partial' and result['note'], str(result)
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT last_scan_at FROM libraries WHERE library_key='wave3'").fetchone()[0] == before
        assert db.execute("SELECT count(*) FROM catalog_sources WHERE library_key='wave3' AND is_online=1").fetchone()[0] == count == 3
    assert ctx.ingest_pipeline.local_scan_status('wave3')['last_error']
    result = client.post('/api/v1/libraries/wave3/scan').json()
    assert result['mount_status'] == 'healthy'
    assert ctx.ingest_pipeline.local_scan_status('wave3')['last_error'] == ''


def test_p1_03_home_filters_before_limit(api):
    client, ctx = api
    iid = _catalog(ctx, 'GOOD-100')
    _source(ctx, iid, 'good', library='visible')
    for n in range(13):
        iid = _catalog(ctx, f'HIDDEN-{n:03}')
        _source(ctx, iid, f'hidden{n}', library='hidden')
    user = client.post('/api/v1/users', json={'username':'limited', 'password':'LimitedPassword1!', 'role':'viewer', 'allowed_library_ids':['visible']}).json()['user']['id']
    with ctx.db.user_db() as db:
        for n in range(13):
            db.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES(?,?,10,100,?)", (user,f'HIDDEN-{n:03}',f'2026-12-{n+2:02}'))
        db.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES(?,'GOOD-100',10,100,'2025')", (user,))
        db.execute("INSERT INTO history(user_id,canonical_key,position,duration,played_at) VALUES(?,'MISSING-999',10,100,'2027')", (user,))
    token = client.post('/api/v1/auth/login', json={'username':'limited','password':'LimitedPassword1!'}).json()['bearer_token']
    response = client.get('/api/user/home?fresh=1', headers={'Authorization':'Bearer '+token})
    assert response.is_success
    assert [x['canonical_key'] for x in response.json()['continue_watching']] == ['GOOD-100']


def test_p1_04_future_clock_clamped_and_old_still_stale(api, monkeypatch):
    _, ctx = api
    _catalog(ctx, 'CLOCK-100')
    monkeypatch.setattr('server.domains.playback_history.time.time', lambda: 1000000.0)
    a = save_progress(ctx.db, 1, 'CLOCK-100', 60, 100, False, 1003600, 1003600000, '', None)
    assert a['client_ts'] == 1000000
    b = save_progress(ctx.db, 1, 'CLOCK-100', 20, 100, False, 1000001, 1000001000, '', None)
    assert b['position'] == 20 and not b.get('stale_ignored')
    old = save_progress(ctx.db, 1, 'CLOCK-100', 80, 100, False, 999999, 999999000, '', None)
    assert old['stale_ignored'] and old['position'] == 20


def test_p1_12_favorite_weight_floor(api):
    client, ctx = api
    for ck, actor in [('FAV-101','favorite actor'),('WATCH-101','watched actor')]:
        _catalog(ctx, ck)
        with ctx.db.catalog_db() as db:
            db.execute('UPDATE catalog_items SET actors_json=? WHERE canonical_key=?', (json.dumps([actor]), ck))
        with ctx.db.user_db() as db:
            db.execute('INSERT INTO history(user_id,canonical_key,position,duration,finished,plays,played_at) VALUES(1,?,?,100,0,1,?)', (ck,10 if ck.startswith('FAV') else 90,datetime.now().date().isoformat()))
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'FAV-101','now')")
    scores = {r['name']:r['count'] for r in client.get('/api/user/taste').json()['actors']}
    assert scores['favorite actor'] >= .85 > scores['watched actor'] == .8


def test_r1_p1_09_recent_actor_search_and_seed(api):
    _, ctx = api
    now = datetime.now(timezone.utc)
    for n in range(4):
        ck = f'STORY-{n:03}'
        iid = _catalog(ctx, ck)
        _source(ctx, iid, ck)
        with ctx.db.catalog_db() as db:
            db.execute('UPDATE catalog_items SET actors_json=? WHERE id=?', (json.dumps(['演员甲' if n == 0 else '其他'], ensure_ascii=False), iid))
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO media_chapters(canonical_key,chapters_json,summary,status,updated_at) VALUES(?, '[]','', 'ok', ?)", (ck,(now-timedelta(days=2 if n == 0 else 40)).isoformat()))
    service = ctx.subtitles
    data = service.list_analyzed_films(exclude_story=True, include_counts=True, user_id=1)
    assert data['mood_counts']['recent'] == 1
    recent = service.list_analyzed_films(exclude_story=True, mood='recent', user_id=1)
    assert [x['canonical_key'] for x in recent['items']] == ['STORY-000']
    assert [x['canonical_key'] for x in service.list_analyzed_films(q='演员甲')['items']] == ['STORY-000']
    whole = service.list_analyzed_films(sort='random',seed=23,limit=4)['items']
    pages = service.list_analyzed_films(sort='random',seed=23,limit=2)['items'] + service.list_analyzed_films(sort='random',seed=23,limit=2,offset=2)['items']
    assert [x['canonical_key'] for x in whole] == [x['canonical_key'] for x in pages]


def test_r2_p1_04_missing_and_owned_identity(api, monkeypatch):
    client, ctx = api
    prepare(ctx, monkeypatch)
    iid = _catalog(ctx, 'OWN-101')
    _source(ctx, iid, 'owned')
    with ctx.db.user_db() as db:
        radar_catalogue.store(db, 1, NAME, [('OWN-101','javdb','owned','2021-01-01',0,''), ('NEW-101','javdb','new','2021-01-01',0,''), ('OLD-101','javdb','old','2019-01-01',0,''), ('COMP-101','javdb','comp','2021-01-01',1,'')], 'now')
    data = client.get('/api/v1/radar/catalogue', params={'name':NAME,'view':'missing'}).json()
    assert {x['number'] for x in data['items']} == {'NEW-101','OLD-101'}
    assert data['matched'] == data['counts']['recent'] + data['counts']['history'] == 2
    owned = client.get('/api/v1/radar/catalogue', params={'name':NAME,'view':'owned'}).json()['items'][0]
    assert (owned['canonical_key'], owned['metadata_id'], owned['released']) == ('OWN-101', iid, '2021-01-01')





def test_future_updated_ms_through_history_api(api):
    client, ctx = api
    _catalog(ctx, 'CLOCK-API-1')
    now = int(time.time() * 1000)
    def send(position, stamp):
        response = client.post('/api/v1/user/history', json={'canonical_key':'CLOCK-API-1', 'position':position, 'duration':100, 'updated_ms':stamp})
        assert response.is_success, response.text
        return response.json()
    assert send(60, now + 3600000)['position'] == 60
    with ctx.db.user_db() as db:
        saved = db.execute("SELECT client_ts FROM history WHERE user_id=1 AND canonical_key='CLOCK-API-1'").fetchone()[0]
    assert saved < (now + 10000) / 1000
    assert send(20, now + 2000)['position'] == 20
    assert send(80, now - 1000)['stale_ignored']


def test_analyzed_seed_and_actor_via_api(api):
    client, ctx = api
    for n in range(3):
        ck = f'API-STORY-{n}'
        iid = _catalog(ctx, ck)
        _source(ctx, iid, ck)
        with ctx.db.catalog_db() as db:
            db.execute('UPDATE catalog_items SET actors_json=? WHERE id=?', (json.dumps(['\u6f14\u5458\u7532']), iid))
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO media_chapters(canonical_key,chapters_json,summary,status,updated_at) VALUES(?, '[]','', 'ok', ?)", (ck,datetime.now(timezone.utc).isoformat()))
    def page(offset, limit):
        response = client.get('/api/v1/ai/analyzed', params={'q':'\u6f14\u5458\u7532', 'sort':'random', 'seed':42, 'offset':offset, 'limit':limit})
        assert response.is_success, response.text
        return [row['canonical_key'] for row in response.json()['items']]
    assert len(page(0, 3)) == 3
    assert page(0, 3) == page(0, 1) + page(1, 2)


def test_strm_read_error_stays_partial_and_incremental_rescan_retries(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / 'strm-library'
    root.mkdir()
    stream = root / 'STREAM-101.strm'
    stream.write_text('https://example.invalid/STREAM-101.mp4', encoding='utf8')
    assert client.post('/api/v1/libraries', json={'library_key':'strm-wave','name':'strm-wave','provider':'local','root_path':str(root),'config':{'auto_scan_interval_sec':0}}).is_success
    assert client.post('/api/v1/libraries/strm-wave/scan').json()['mount_status'] == 'healthy'
    initial = ctx.local_provider.scan_library('strm-wave', str(root))
    original = Path.open
    def fail_stream(path, *args, **kwargs):
        if path == stream:
            raise PermissionError('temporary')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path, 'open', fail_stream)
        partial = ctx.local_provider.scan_library('strm-wave', str(root), prev_dir_mtimes=initial['dir_mtimes'])
    assert partial['partial'] and partial['mount_status'] == 'partial'
    assert 0 in partial['dir_mtimes'].values()
    with ctx.db.catalog_db() as db:
        assert db.execute("SELECT is_online FROM catalog_sources WHERE library_key='strm-wave'").fetchone()[0] == 1
    restored = ctx.local_provider.scan_library('strm-wave', str(root), prev_dir_mtimes=partial['dir_mtimes'])
    assert restored['mount_status'] == 'healthy' and restored['scanned'] == 1
