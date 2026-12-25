"""Regressions for upgrade snapshots and detail access/overrides."""
import sqlite3
from contextlib import closing

import pytest

from server.db.connection import DatabaseManager, SchemaUpgradeError
from server.db.schema import CATALOG_MIGRATIONS
from test_audit_hardening_batch_b import api


def test_upgrade_snapshot_precedes_compat_columns_and_restores(tmp_path, monkeypatch):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate(catalog_migrations=[m for m in CATALOG_MIGRATIONS if m[0] <= 1])
    with closing(sqlite3.connect(db.catalog_path)) as conn:
        before = [r[1] for r in conn.execute('PRAGMA table_info(catalog_items)')]
        assert 'media_orientation' not in before
    ensured = []
    original = db._ensure_table_columns
    def observe_columns(conn, specs):
        original(conn, specs)
        ensured.extend(row[1] for row in conn.execute('PRAGMA table_info(catalog_items)'))
    monkeypatch.setattr(db, '_ensure_table_columns', observe_columns)
    failing = [(2, 'interrupted', 'CREATE TABLE partial_change (id INTEGER); INVALID SQL;')]
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(catalog_migrations=failing)
    assert 'media_orientation' in ensured
    snapshots = list(db.backups_dir.glob('pre_upgrade_catalog_v1_*.db'))
    assert len(snapshots) == 1
    with closing(sqlite3.connect(db.catalog_path)) as conn, closing(sqlite3.connect(snapshots[0])) as snap:
        assert [r[1] for r in conn.execute('PRAGMA table_info(catalog_items)')] == before
        assert [r[1] for r in snap.execute('PRAGMA table_info(catalog_items)')] == before
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='partial_change'").fetchone() is None
        assert conn.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] == 1
    db.init_and_migrate()
    assert len(list(db.backups_dir.glob('pre_upgrade_catalog_v1_*.db'))) == 2


def test_snapshot_retention(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    with closing(sqlite3.connect(db.catalog_path)) as conn:
        conn.execute('CREATE TABLE test (n INTEGER)')
    paths = [db._snapshot_before_upgrade(db.catalog_path, 'catalog', 1) for _ in range(12)]
    assert paths[-1].exists()
    assert len(list(db.backups_dir.glob('pre_upgrade_catalog_*.db'))) == 10


def test_detail_subroutes_enforce_library_access(api):
    client, headers, iid = api.client, api.viewer, api.items['DENY-002']
    for method, path, body in [
        ('get', f'/api/user/item/{iid}/cast', None),
        ('get', f'/api/user/meta_override/{iid}', None),
        ('post', f'/api/user/highlights/{iid}/snap', {'t': 1}),
        ('post', '/api/user/stills/like', {'metadata_id': iid, 'url': 'https://example.invalid/still.jpg'}),
    ]:
        result = client.request(method, path, headers=headers, json=body)
        assert result.status_code in (403, 404), (path, result.text)
    with api.ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM still_likes WHERE user_id=?", (api.uid,)).fetchone()[0] == 0


def test_override_filters_and_cast(api):
    client, headers, iid = api.client, api.admin, api.items['ALLOW-001']
    with api.ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET studio='OldStudio', series='OldSeries', release_date='2001-01-01', actors_json=?, tags_json=? WHERE id=?", ('["OldActor"]', '["OldTag"]', iid))
    api.ctx.query_builder.invalidate_catalog()
    result = client.put(f'/api/user/meta_override/{iid}', headers=headers, json={
        'studio': 'NewStudio', 'series': 'NewSeries', 'tags': ['NewTag'],
        'actors': ['NewActor'], 'release': '2022-01-01',
    })
    assert result.status_code == 200, result.text
    for params, found in [
        ({'studio': 'NewStudio'}, True), ({'studio': 'OldStudio'}, False),
        ({'series': 'NewSeries'}, True), ({'series': 'OldSeries'}, False),
        ({'tag_names': 'NewTag'}, True), ({'tag_names': 'OldTag'}, False),
        ({'actor': 'NewActor'}, True), ({'actor': 'OldActor'}, False),
        ({'facet_kind': 'studio', 'facet_name': 'OldStudio'}, False),
        ({'facet_kind': 'studio', 'facet_name': 'NewStudio'}, True),
        ({'facet_kind': 'series', 'facet_name': 'NewSeries'}, True),
        ({'facet_kind': 'tag', 'facet_name': 'NewTag'}, True),
        ({'facet_kind': 'actor', 'facet_name': 'NewActor'}, True),
        ({'year_from': 2020, 'year_to': 2023}, True), ({'year_to': 2005}, False),
        ({'exclude_studio': 'NewStudio'}, False), ({'exclude_series': 'NewSeries'}, False),
        ({'exclude_tag_names': 'NewTag'}, False),
    ]:
        response = client.get('/api/user/browse', params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert (iid in [item['id'] for item in response.json()['items']]) == found, params
    viewer = client.get('/api/user/browse', params={'studio': 'OldStudio'}, headers=api.viewer).json()
    assert iid in [item['id'] for item in viewer['items']]
    detail = client.get(f'/api/user/item/{iid}', headers=headers).json()
    assert [actor['name'] for actor in detail['actor_details']] == ['NewActor']


def test_still_like_survives_signature_rotation_and_unlike(api, monkeypatch):
    client, headers, iid = api.client, api.admin, api.items['ALLOW-001']
    with api.ctx.db.catalog_db() as conn:
        conn.execute('UPDATE catalog_items SET extrafanart_json=? WHERE id=?',
                     ('["https://example.invalid/still.jpg"]', iid))
    import server.media.signing as signing
    monkeypatch.setattr(signing.time, 'time', lambda: 1800000000)
    first = client.get(f'/api/user/item/{iid}', headers=headers).json()['stills'][0]
    assert client.post('/api/user/stills/like', headers=headers, json={'metadata_id': iid, 'url': first}).status_code == 200
    monkeypatch.setattr(signing.time, 'time', lambda: 1800000000 + signing.IMAGE_BUCKET_SEC)
    detail = client.get(f'/api/user/item/{iid}', headers=headers).json()
    current = detail['stills'][0]
    assert first != current
    assert current in detail['still_likes']
    assert client.post('/api/user/stills/like', headers=headers, json={'metadata_id': iid, 'url': current, 'liked': False}).status_code == 200
    assert not client.get(f'/api/user/item/{iid}', headers=headers).json()['still_likes']
