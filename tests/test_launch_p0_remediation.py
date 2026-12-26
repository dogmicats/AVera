from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
import zipfile
import threading

import httpx
import pytest

from server.ai.llm_core import LLMConfig, LLMCore, LLMFuseTrippedError
from server.config import ProxyRouter
from server.db.backup import BackupManager
from server.db.connection import DatabaseManager
from server.downloads.editions import source_marks
from server.providers.local_dir import has_zh_companion
from server.providers.base import compute_marks
from test_subscription_inventory import _catalog, _source, api
from test_migration_v3_and_golden import _build_synthetic_legacy_dir


def test_scoped_backup_export_filters_chapters_and_work_details(api):
    client, ctx = api
    item = _catalog(ctx, "DEMO-101")
    _source(ctx, item, "one", library="alpha")
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO media_chapters(canonical_key,summary,updated_at) VALUES('DEMO-101','private plot','2026')")
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'DEMO-101','2026')")
    assert ctx.backup.export_portable(allowed_library_keys=set())["ai_chapters"] == []
    assert ctx.backup.export_portable(allowed_library_keys=set())["items"] == []
    assert len(ctx.backup.export_portable(allowed_library_keys={"alpha"})["ai_chapters"]) == 1
    assert len(ctx.backup.export_portable()["ai_chapters"]) == 1
    created = client.post('/api/v1/users', json={'username':'limited', 'password':'LimitedPassword1!', 'role':'viewer'})
    assert created.is_success
    uid = created.json()['user']['id']
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE id=?", (uid,))
    login = client.post('/api/v1/auth/login', json={'username':'limited', 'password':'LimitedPassword1!'})
    headers = {'Authorization': 'Bearer ' + login.json()['bearer_token']}
    for route in ('/api/v1/backup/export', '/api/user/backup/export'):
        response = client.get(route, headers=headers)
        assert response.is_success and response.json()['ai_chapters'] == []
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE users SET allowed_library_ids_json='[\"alpha\"]' WHERE id=?", (uid,))
    for route in ('/api/v1/backup/export', '/api/user/backup/export'):
        assert len(client.get(route, headers=headers).json()['ai_chapters']) == 1


def test_clear_history_removes_derived_stats_only_for_user(api):
    client, ctx = api
    for uid in (1, 2):
        with ctx.db.user_db() as conn:
            conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(?, 'DEMO-101','2026')", (uid,))
        for pos in (10, 20, 30):
            ctx.search_stats_tier.add_play_sample("DEMO-101", position=pos, duration=100, user_id=uid)
        ctx.search_stats_tier.rebuild_stats(user_id=uid)
    assert client.delete('/api/user/history').is_success
    with ctx.db.user_db() as conn:
        for table in ('history', 'history_versions', 'play_progress', 'stats_daily', 'stats_hour', 'stats_heat', 'stats_meta'):
            assert conn.execute(f'SELECT count(*) FROM {table} WHERE user_id=1').fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM play_progress WHERE user_id=2').fetchone()[0] == 3
        assert conn.execute('SELECT count(*) FROM favorites').fetchone()[0] == 2


def test_backup_merge_keeps_newer_shared_and_personal_data(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backups')
    with db.user_db() as conn:
        conn.execute("INSERT INTO media_chapters(canonical_key,summary,updated_at) VALUES('DEMO-1','NEW','2026')")
        conn.execute("INSERT INTO meta_override(user_id,canonical_key,fields_json,updated_at) VALUES(1,'DEMO-1','{\"title\":\"NEW\"}','2026')")
        conn.execute("INSERT INTO cover_override(user_id,kind,key,url,updated_at) VALUES(1,'item','DEMO-1','NEW','2026')")
    bm.import_portable({'items': [], 'ai_chapters': [{'canonical_key':'DEMO-1','summary':'OLD','updated_at':'2023'}],
                        'meta_overrides':[{'canonical_key':'DEMO-1','fields_json':'{}','updated_at':'2023'}],
                        'cover_overrides':[{'kind':'item','key':'DEMO-1','url':'OLD','updated_at':'2023'}]})
    with db.user_db() as conn:
        assert conn.execute('SELECT summary FROM media_chapters').fetchone()[0] == 'NEW'
        assert 'NEW' in conn.execute('SELECT fields_json FROM meta_override').fetchone()[0]
        assert conn.execute('SELECT url FROM cover_override').fetchone()[0] == 'NEW'
    bm.import_portable({'items': []}, mode='replace')
    with db.user_db() as conn:
        assert conn.execute('SELECT count(*) FROM media_chapters').fetchone()[0] == 1


def test_undo_import_preserves_subsequent_favorite_and_shared_chapter(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backups')
    with db.user_db() as conn:
        conn.execute("INSERT INTO media_chapters(canonical_key,summary,updated_at) VALUES('SHARED-1','shared','2026')")
    bm.import_portable({'collection_definitions': [{'name': 'A'}],
                        'items': [{'canonical_key':'DEMO-1','collections':['A']}]})
    with db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'NEW-2','2026')")
    result = bm.rollback_last_import()
    assert result['ok']
    with db.user_db() as conn:
        assert conn.execute('SELECT count(*) FROM collections').fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM collection_items').fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM favorites WHERE canonical_key='NEW-2'").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM media_chapters WHERE canonical_key='SHARED-1'").fetchone()[0] == 1


def test_replace_omitted_categories_are_preserved(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backups')
    with db.user_db() as conn:
        conn.execute("INSERT INTO favorites(user_id,canonical_key,created_at) VALUES(1,'KEEP-1','2026')")
        conn.execute("INSERT INTO moment_playlists(user_id,name,created_at,updated_at) VALUES(1,'keep','2026','2026')")
    bm.import_portable({'ai_chapters': []}, mode='replace')
    with db.user_db() as conn:
        assert conn.execute('SELECT count(*) FROM favorites').fetchone()[0] == 1
        assert conn.execute('SELECT count(*) FROM moment_playlists').fetchone()[0] == 1


def test_undo_does_not_delete_list_with_newer_members(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backups')
    bm.import_portable({'collection_definitions': [{'name':'A'}],
                        'items': [{'canonical_key':'OLD-1','collections':['A']}]})
    with db.user_db() as conn:
        cid = conn.execute("SELECT id FROM collections WHERE name='A'").fetchone()[0]
        conn.execute("INSERT INTO collection_items(user_id,collection_id,canonical_key,created_at) VALUES(1,?,'NEW-2','2026')", (cid,))
    result = bm.rollback_last_import()
    assert not result['ok'] and result['skipped'] >= 1
    with db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM collections WHERE name='A'").fetchone()[0] == 1
        assert conn.execute("SELECT canonical_key FROM collection_items").fetchone()[0] == 'NEW-2'


def test_incremental_migration_preserves_later_personal_choices(api, tmp_path):
    _, ctx = api
    legacy = _build_synthetic_legacy_dir(tmp_path / 'old')
    ctx.migration.migrate(legacy, include_resources=False)
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM favorites WHERE user_id=1 AND canonical_key='SSIS-406'")
        conn.execute("UPDATE subtitle_choice SET subtitle_id='',updated_at='2030' WHERE user_id=1 AND canonical_key='SSIS-406'")
        conn.execute("UPDATE user_ratings SET score=5,updated_at='2030' WHERE user_id=1 AND canonical_key='SSIS-406'")
        conn.execute("UPDATE meta_override SET fields_json='{\"title\":\"NEW\"}',updated_at='2030' WHERE user_id=1 AND canonical_key='SSIS-406'")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET title='NEW',locked_fields_json='[\"title\"]' WHERE canonical_key='SSIS-406'")
    for _ in range(2):
        ctx.migration.migrate(legacy, include_resources=False, incremental=True)
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT 1 FROM favorites WHERE user_id=1 AND canonical_key='SSIS-406'").fetchone() is None
        assert conn.execute("SELECT subtitle_id FROM subtitle_choice WHERE user_id=1 AND canonical_key='SSIS-406'").fetchone()[0] == ''
        assert conn.execute("SELECT score FROM user_ratings WHERE user_id=1 AND canonical_key='SSIS-406'").fetchone()[0] == 5
        assert 'NEW' in conn.execute("SELECT fields_json FROM meta_override WHERE user_id=1 AND canonical_key='SSIS-406'").fetchone()[0]
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT title FROM catalog_items WHERE canonical_key='SSIS-406'").fetchone()[0] == 'NEW'


def test_concurrent_hot_backups_are_distinct_valid_archives(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    bm = BackupManager(db, tmp_path / 'backups')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: bm.create_hot_backup(), range(2)))
    assert len({r['filename'] for r in results}) == 2
    for result in results:
        with zipfile.ZipFile(bm.backups_dir / result['filename']) as archive:
            assert archive.testzip() is None
    assert not list(bm.backups_dir.glob('*.tmp'))


def test_backup_clean_defaults_to_three_archives(api):
    _, ctx = api
    root = ctx.search_stats_tier.backups_dir
    root.mkdir(parents=True, exist_ok=True)
    sizes = []
    for i in range(5):
        path = root / ctx.backup.create_hot_backup()['filename']
        sizes.append(path.stat().st_size)
        os.utime(path, (1000 + i, 1000 + i))
    (root / 'unrelated.txt').write_text('keep')
    (root / 'unrelated.zip').write_bytes(b'keep')
    result = ctx.search_stats_tier.clean_storage('backup')
    assert result['ok'] and result['removed'] == 2 and result['kept'] == 3
    assert result['freed_bytes'] == sum(sizes[:2])
    assert (root / 'unrelated.txt').exists()
    assert (root / 'unrelated.zip').exists()


def test_english_sidecar_does_not_meet_chinese_edition():
    assert has_zh_companion('DEMO-101', ['demo-101.zh'])
    assert not has_zh_companion('DEMO-101', ['demo-101.en'])
    assert '中字' not in compute_marks([], has_external_sub=True)
    row = {'version_tags_json': json.dumps(['中字'], ensure_ascii=False), 'file_path': '/demo/DEMO-101.mp4',
           'provider': 'local', 'has_external_sub': 1, 'media_info_json': '{"zh_subtitle": 0}'}
    assert '中字' not in source_marks(row)
    row['media_info_json'] = '{"zh_subtitle": 1}'
    assert '中字' in source_marks(row)


def test_llm_pause_rechecks_after_queue_and_budget_uses_exact_work_key(tmp_path):
    db = DatabaseManager(tmp_path / 'db', tmp_path / 'backups')
    db.init_and_migrate()
    core = LLMCore(db, ProxyRouter())
    core.cfg = LLMConfig(base_url='https://fixture.invalid/v1', model='fixture', daily_backfill_item_limit=1,
                         daily_backfill_token_limit=100)
    entered, release, queued = threading.Event(), threading.Event(), threading.Event()
    sends = []

    def post(*args):
        sends.append(1)
        entered.set()
        assert release.wait(5)
        return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}}],
                                         'usage': {'prompt_tokens': 50, 'completion_tokens': 50}})

    core._post_chat = post
    original_slot = core._chat_slot
    @contextmanager
    def observed_slot(*, interactive_search):
        if entered.is_set():
            queued.set()
        with original_slot(interactive_search=interactive_search):
            yield
    core._chat_slot = observed_slot
    def request(key):
        return core.chat_complete('a', 'b', item_key=key, ignore_window=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(request, 'ABC-1000')
        assert entered.wait(5)
        second = pool.submit(request, 'ABC-100')
        assert queued.wait(5)
        core.set_paused(True)
        release.set()
        assert first.result()['tok_in'] + first.result()['tok_out'] == 100
        with pytest.raises(LLMFuseTrippedError):
            second.result()
    assert len(sends) == 1

    core.set_paused(False)
    core.cfg.daily_backfill_token_limit = 1000
    for key in ('ABC-100', 'ABC-101'):
        with pytest.raises(LLMFuseTrippedError):
            request(key)
    assert len(sends) == 1
