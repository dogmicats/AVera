import json
import shutil
import time
from pathlib import Path

import pytest

from server.db.backup import BackupManager
from server.db.connection import DatabaseManager
from server.domains.file_facts import Evidence
from server.domains.query_builder import UnifiedQueryBuilder
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from tools.check_version import check_versions
from test_subscription_inventory import api, _catalog, _source


def test_large_catalog_lazy_and_complex_equivalence(tmp_path, monkeypatch):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backup')
    db.init_and_migrate()
    with db.catalog_db() as conn:
        for i in range(2000):
            ck = f'DEMO-{i:05}'
            iid = upsert_catalog_item(conn, canonical_key=ck, number=ck, title=ck,
                actors=['Alice' if i % 2 else 'Bob'], tags=['special' if i % 5 == 0 else 'other'],
                release_date=f'{2020 + i % 6}-01-01')
            upsert_catalog_source(conn, item_id=iid, provider='local', library_key='a' if i % 2 else 'b',
                file_path=f'/sample/{ck}.mp4', file_size=i+100, video_width=1920, video_height=1080,
                version_tags=['1080P'])
    qb = UnifiedQueryBuilder(db)
    calls = 0
    expanded = 0
    original_json = json.loads
    def counted_json(value, *args, **kwargs):
        nonlocal expanded
        if value in ('["Alice"]', '["Bob"]', '["special"]', '["other"]'):
            expanded += 1
        return original_json(value, *args, **kwargs)
    monkeypatch.setattr(json, 'loads', counted_json)
    original = Evidence.measure
    def counted(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Evidence, 'measure', counted)
    start = time.perf_counter()
    first = qb.query_items({'limit': 40}, card_style='v1', allowed_library_keys={'a'})
    print(f'2000-item cold query: {(time.perf_counter()-start)*1000:.1f} ms; measured sources: {calls}')
    assert first['total'] == 1000 and len(first['items']) == 40 and calls == 40
    assert expanded == 80
    second = qb.query_items({'limit': 40, 'offset': 40}, card_style='v1', allowed_library_keys={'a'})
    assert not {i['id'] for i in first['items']} & {i['id'] for i in second['items']}
    # Compare the optimized path to the original full snapshot for sorting, scope and pagination.
    full = qb._catalog_snapshot(allowed={'a'}, owner=1)
    for params in ({'limit': 40}, {'sort':'title', 'order':'asc', 'offset':40, 'limit':40},
                   {'tag':'special', 'sort':'release'}, {'actor':'Alice', 'file_min_bytes':'1000'},
                   {'marks':'1080P', 'file_min_bytes':'1000'}, {'group_key':'missing'}):
        actual = qb._query_items_uncached(params, card_style='v1', allowed_library_keys={'a'})
        expected = qb._query_items_uncached(params, card_style='v1', allowed_library_keys={'a'}, snapshot=full)
        assert actual['total'] == expected['total']
        assert actual['items'] == expected['items']
    filtered = qb._query_items_uncached({'tag':'special'}, allowed_library_keys={'a'})
    assert filtered['total'] == 200
    filtered = qb._query_items_uncached({'actor':'Alice', 'file_min_bytes':'1000'}, allowed_library_keys={'a'})
    assert filtered['total'] == 550
    assert all(row['file_fact']['bytes'] >= 1000 for row in filtered['items'])
    assert all(row['file_fact']['resolution'] == '1920' + chr(215) + '1080' for row in filtered['items'])
    class Groups:
        def get_hidden_item_ids(self, **kwargs):
            return set()
        def get_group_member_ids(self, key):
            return ({'key': key}, {2, 4, 6})
    qb.smart_groups = Groups()
    grouped = qb._query_items_uncached({'group_key':'g', 'sort':'number'}, allowed_library_keys={'a'})
    assert grouped['total'] == 3
    assert [row['id'] for row in grouped['items']] == [2, 4, 6]


def test_portable_scope_subtitles_and_rollback(api, tmp_path):
    client, ctx = api
    iid = _catalog(ctx, 'DEMO-101')
    _source(ctx, iid, 'one', library='alpha')
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO subtitle_choice VALUES(1,'DEMO-101','','2026')")
        conn.execute("INSERT INTO personal_tags VALUES(1,'DEMO-101','mine','manual',0,'2026')")
    exported = ctx.backup.export_portable(allowed_library_keys={'alpha'})
    assert exported['subtitle_choices'][0]['disabled'] is True
    assert exported['personal_tags'][0]['name'] == 'mine'
    assert not ctx.backup.export_portable(allowed_library_keys=set())['subtitle_choices']
    assert not ctx.backup.export_portable(allowed_library_keys=set())['personal_tags']
    created_user = client.post('/api/v1/users', json={'username':'limited-wave', 'password':'LimitedPassword1!', 'role':'viewer'})
    uid = created_user.json()['user']['id']
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE id=?", (uid,))
        conn.execute("INSERT INTO subtitle_choice VALUES(?, 'DEMO-101', '', '2026')", (uid,))
        conn.execute("INSERT INTO personal_tags VALUES(?, 'DEMO-101', 'private', 'manual', 0, '2026')", (uid,))
    token = client.post('/api/v1/auth/login', json={'username':'limited-wave', 'password':'LimitedPassword1!'}).json()['bearer_token']
    for route in ('/api/v1/backup/export', '/api/user/backup/export'):
        scoped = client.get(route, headers={'Authorization': 'Bearer ' + token}).json()
        assert scoped['subtitle_choices'] == [] and scoped['personal_tags'] == []
    scope = exported['scope_manifest']
    assert scope['kind'] == 'portable_user_json'
    assert {'subtitle_choices', 'personal_tags', 'visible_library_chapters'} <= set(scope['included'])
    assert {'original_video_files', 'external_subtitle_files', 'thumbnail_and_animation_cache'} <= set(scope['excluded'])
    db = DatabaseManager(tmp_path / 'target', tmp_path / 'backup2')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backup2')
    old_preview = bm.import_portable({'items': []}, dry_run=True)
    assert 'subtitle_choices' not in old_preview['scope_manifest']['included']
    preview = bm.import_portable(exported, dry_run=True)
    assert preview['warnings'] and preview['scope_manifest'] == scope
    bm.import_portable(exported)
    with db.user_db() as conn:
        assert conn.execute('SELECT subtitle_id FROM subtitle_choice').fetchone()[0] == ''
        assert conn.execute('SELECT name FROM personal_tags').fetchone()[0] == 'mine'
    assert bm.rollback_last_import()['ok']
    with db.user_db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM subtitle_choice').fetchone()[0] == 0
        conn.execute("INSERT INTO subtitle_choice VALUES(1,'DEMO-101','new','2030')")
    preview = bm.import_portable(exported, dry_run=True)
    assert preview['skipped']['subtitle_choices'] == 1 and 'Skipped' in preview['warnings'][-1]
    bm.import_portable(exported, mode='replace')
    with db.user_db() as conn:
        assert conn.execute('SELECT subtitle_id FROM subtitle_choice').fetchone()[0] == 'new'
    created = bm.create_hot_backup()
    assert created['scope_manifest']['kind'] == 'server_hot_zip'
    assert bm.list_backups()[0]['scope_manifest'] == created['scope_manifest']


def _version_fixture(root):
    source = Path(__file__).resolve().parents[1]
    for name in ('VERSION', 'pyproject.toml', 'CHANGELOG.md', 'CHANGELOG.user.md', 'release-manifest.json',
                 'apps/web/package.json', 'apps/desktop/src-tauri/tauri.conf.json',
                 'apps/mobile/pubspec.yaml', 'apps/harmony/AppScope/app.json5'):
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)


def test_release_gate_samples(tmp_path):
    _version_fixture(tmp_path)
    assert check_versions(tmp_path) == 0
    assert check_versions(tmp_path, release_mode=True) == 1
    path = tmp_path / 'release-manifest.json'
    manifest = json.loads(path.read_text())
    manifest['channel'] = 'rc'
    path.write_text(json.dumps(manifest))
    assert check_versions(tmp_path) == 1
    manifest['channel'] = 'dev'
    manifest['min_server'] = '0.3.6'
    path.write_text(json.dumps(manifest))
    assert check_versions(tmp_path) == 1
    manifest['min_server'] = '0.3.5'
    path.write_text(json.dumps(manifest))
    mobile = tmp_path / 'apps/mobile/pubspec.yaml'
    mobile.write_text(mobile.read_text().replace('0.4.0+4','0.4.0+9'))
    harmony = tmp_path / 'apps/harmony/AppScope/app.json5'
    harmony.write_text(harmony.read_text().replace('0.4.0-m4','0.4.0-m9'))
    assert check_versions(tmp_path) == 0
