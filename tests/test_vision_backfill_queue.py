import datetime as dt
import json
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from server.ai.palette import PaletteService
from server.ai.vision import VisionIntelligenceService
from server.db.connection import DatabaseManager, utc_now_iso


@pytest.fixture
def setup(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    svc = VisionIntelligenceService(db, PaletteService(db))
    svc.palettes.get_or_extract = MagicMock(return_value={})
    return db, svc


def seed(db, key, refs):
    now = utc_now_iso()
    with db.catalog_db() as conn:
        cur = conn.execute("INSERT INTO catalog_items(canonical_key,number,title,extrafanart_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                           (key, key, key, json.dumps(refs), now, now))
        conn.execute("INSERT INTO catalog_sources(item_id,library_key,provider,file_path,is_online,created_at,updated_at) VALUES(?,'local_jav','local',?,1,?,?)",
                     (cur.lastrowid, f'/media/{key}.mp4', now, now))


def test_automatic_skips_uncached_remote_and_selects_local(setup, tmp_path):
    db, svc = setup
    local = tmp_path / 'local.jpg'
    local.write_bytes(b'local')
    seed(db, 'local', [str(local)])
    seed(db, 'remote', ['http://example.invalid/dead.jpg'])
    svc.get_ml_config = MagicMock(return_value={'enabled': False})
    svc.local_encoder.status = MagicMock(return_value={'ready': True})
    run, batch = svc._prepare_vision_batch(25, automatic=True)
    assert run and batch['total'] == 1
    svc.probe_image_dims = MagicMock()
    svc.index_item_stills = MagicMock(return_value={'ok': True, 'indexed': 1})
    svc.browse_priority = MagicMock(return_value=([], []))
    svc.yield_to_playback = MagicMock()
    run()
    assert svc.index_item_stills.call_args.args == ('local',)
    assert svc.index_item_stills.call_args.kwargs['allow_remote'] is False


def test_failed_remote_cooldown_and_status(setup):
    db, svc = setup
    ref = 'http://example.invalid/dead.jpg'
    seed(db, 'dead', [ref])
    svc.image_bytes = MagicMock(return_value=None)
    assert svc.index_item_stills('dead', allow_remote=True)['indexed'] == 0
    with db.user_db() as conn:
        attrs = json.loads(conn.execute('SELECT attrs_json FROM still_attrs WHERE canonical_key=?', ('dead',)).fetchone()[0])
        assert conn.execute('SELECT count(*) FROM still_embeddings').fetchone()[0] == 0
    assert attrs['fetch_failed_at'] and attrs['fetch_fail_count'] == 1
    assert not svc._vision_candidates('', 25, allow_remote=True)[0]
    status = svc.vision_status()
    assert status['indexed_attrs'] == status['indexed_stills'] == status['indexed_movies'] == 0
    with db.user_db() as conn:
        attrs['fetch_failed_at'] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).isoformat()
        conn.execute('UPDATE still_attrs SET attrs_json=?', (json.dumps(attrs),))
    assert 'dead' in svc._vision_candidates('', 25)[0]
    svc.index_item_stills('dead', allow_remote=True)
    with db.user_db() as conn:
        attrs = json.loads(conn.execute('SELECT attrs_json FROM still_attrs').fetchone()[0])
        assert attrs['fetch_fail_count'] == 2
        attrs['fetch_failed_at'] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).isoformat()
        conn.execute('UPDATE still_attrs SET attrs_json=?', (json.dumps(attrs),))
    assert not svc._vision_candidates('', 25)[0]
    with db.user_db() as conn:
        attrs['fetch_failed_at'] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=31)).isoformat()
        conn.execute('UPDATE still_attrs SET attrs_json=?', (json.dumps(attrs),))
    assert 'dead' in svc._vision_candidates('', 25)[0]


def test_priority_untouched_local_before_remote_tail(setup, tmp_path):
    db, svc = setup
    local = tmp_path / 'local.jpg'
    local.write_bytes(b'local')
    seed(db, 'new', [str(local)])
    seed(db, 'partial', ['http://example.invalid/done.jpg', 'http://example.invalid/tail.jpg'])
    with db.user_db() as conn:
        conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', ('partial', 'http://example.invalid/done.jpg', json.dumps({'clean_score': 0.05}), utc_now_iso()))
    selected, reserve, _ = svc._vision_candidates('', 1)
    assert list(selected) == ['new']
    assert list(reserve) == ['partial']


def test_interrupted_fetch_is_not_recorded_and_existing_attrs_preserved(setup):
    db, svc = setup
    ref = 'http://example.invalid/a.jpg'
    seed(db, 'item', [ref])
    with db.user_db() as conn:
        conn.execute('INSERT INTO still_attrs VALUES(?,?,?,?)', ('item', ref, json.dumps({'quality_score': 0.8}), utc_now_iso()))
    cancel = threading.Event()
    def interrupted(*args, **kwargs):
        cancel.set()
        return None
    svc.image_bytes = interrupted
    svc.index_item_stills('item', allow_remote=True, cancel=cancel)
    with db.user_db() as conn:
        assert json.loads(conn.execute('SELECT attrs_json FROM still_attrs').fetchone()[0]) == {'quality_score': 0.8}
    svc.image_bytes = MagicMock(return_value=None)
    svc.index_item_stills('item', allow_remote=True)
    with db.user_db() as conn:
        attrs = json.loads(conn.execute('SELECT attrs_json FROM still_attrs').fetchone()[0])
    assert attrs['quality_score'] == 0.8 and attrs['fetch_fail_count'] == 1


def test_missing_local_is_cooled_down_and_cached_remote_is_eligible(setup, tmp_path):
    db, svc = setup
    missing = str(tmp_path / 'missing.jpg')
    cached_ref = 'https://example.invalid/cached.jpg'
    seed(db, 'missing', [missing])
    seed(db, 'cached', [cached_ref])
    cache_path = svc.portrait_cache_path(cached_ref, '', 'raw')
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(b'cached')
    assert set(svc._vision_candidates('', 10, allow_remote=False)[0]) == {'missing', 'cached'}
    assert svc.index_item_stills('missing', allow_remote=False)['indexed'] == 0
    assert set(svc._vision_candidates('', 10, allow_remote=False)[0]) == {'cached'}
