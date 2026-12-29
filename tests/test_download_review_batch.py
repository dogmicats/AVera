import pytest

from server.db.canonical import is_junk_ad_video
from server.downloads.dispatch import _receipt
from server.downloads.links import file_marks
from server.plugins.available.openlist_cloud.plugin import _receipt as openlist_receipt
from test_download_arrivals import received
from test_download_center import BASE, api, indexed_file, pair_library, txn, viewer


@pytest.mark.parametrize('state,detail,issue', [
    (7, '任务连接超时，无法添加到云盘', 'remote_timeout'),
    (7, 'the task has been deleted', 'remote_deleted'),
    (7, '添加失败，请重新添加', 'remote_failed'),
    (4, '', 'remote_cancelled'),
])
def test_openlist_terminal_receipts_are_sanitized(state, detail, issue):
    row = dict(creator='owner', creator_role=0, id='remote-1', state=state, error=detail)
    assert openlist_receipt(row, 'owner') == dict(state='failed', remote_id='remote-1', issue=issue)
    assert openlist_receipt(dict(row, state=6), 'owner')['state'] == 'needs_review'


def test_query_failure_requires_original_receipt():
    task = dict(remote_id='remote-1', account_ref='account', request_id='request')
    answer = dict(state='failed', remote_id='remote-1', issue='remote_timeout')
    assert _receipt(task, answer, query=True) == answer
    assert _receipt(task, dict(answer, remote_id='other'), query=True)['state'] == 'needs_review'
    assert _receipt(dict(task, remote_id=''), answer, query=True)['state'] == 'needs_review'
    assert _receipt(task, dict(answer, issue='private data'), query=True)['issue'] == 'remote_failed'


def test_ad_video_and_ad_domain_version():
    assert is_junk_ad_video('H遊戲955HG.CC.mp4')
    assert not is_junk_ad_video('H遊戲.mp4')
    assert not is_junk_ad_video('ABF-398 H遊戲955HG.CC.mp4')
    assert '4K' not in file_marks('4k688.com@DVMM-469-LTX.mp4')


def test_reconcile_owned_requires_visible_online_target_and_terminal_state(api, monkeypatch):
    from server.downloads import queue as q
    client, ctx = api
    _, task, iid = received(client, ctx)
    pair_library(client, ctx)
    sid = indexed_file(ctx, iid, 'plain')
    with txn(ctx) as c:
        q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue='remote_deleted')
    card = client.get(BASE, params={'tab': 'review'}).json()
    assert card['items'][0]['library_owned'] is True
    assert card['already_in_library_review_count'] == 1
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET target_mark='LTX' WHERE task_id=?", (task['task_id'],))
    card = client.get(BASE, params={'tab': 'review'}).json()
    assert card['items'][0]['library_any_online'] is True
    assert card['items'][0]['library_owned'] is False
    assert card['already_in_library_review_count'] == 0
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET version_tags_json='[\"LTX\"]' WHERE id=?", (sid,))
    assert client.get(BASE, params={'tab': 'review'}).json()['items'][0]['library_target_met'] is True
    monkeypatch.setattr(ctx.downloads.smart_groups, 'get_hidden_item_ids', lambda **kwargs: {iid})
    assert client.get(BASE).json()['already_in_library_review_count'] == 0
    assert client.post(BASE + '/review-batch', json={'action': 'reconcile_owned'}).json()['reconciled'] == 0
    monkeypatch.setattr(ctx.downloads.smart_groups, 'get_hidden_item_ids', lambda **kwargs: set())
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(BASE + '/review-batch', json={'action': 'reconcile_owned'}).json(), range(2)))
    assert sum(result['reconciled'] for result in results) == 1
    assert all(result['reconciled'] == result['dismissed'] for result in results)
    assert client.post(BASE + '/review-batch', json={'action': 'reconcile_owned'}).json()['reconciled'] == 0


def test_clear_failed_local_copy_hides_only_owner_terminal_records(api):
    client, ctx = api
    with txn(ctx) as c:
        for job, state, owner in [('bad', 'failed', 1), ('cancelled', 'cancelled', 1), ('waiting', 'queued', 1), ('other', 'failed', 2)]:
            c.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,label,title,target_name,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (job, job, owner, 1, 1, 'test', 'test', '', '', '', state, 'now', 'now'))
    assert client.get('/api/v1/local-copy/jobs').json()['failed_local_copy_count'] == 1
    response = client.post('/api/v1/local-copy/jobs/clear-failed')
    assert response.status_code == 200 and response.json() == {'ok': True, 'cleared': 1}
    assert client.get('/api/v1/local-copy/jobs').json()['failed_local_copy_count'] == 0
    assert client.post('/api/v1/local-copy/jobs/clear-failed').json()['cleared'] == 0
    with txn(ctx) as c:
        assert c.execute("SELECT state FROM local_copy_jobs WHERE job_id='waiting'").fetchone()[0] == 'queued'
        assert c.execute("SELECT json_extract(manifest_json,'$.attention_hidden') FROM local_copy_jobs WHERE job_id='cancelled'").fetchone()[0] is None
        assert c.execute("SELECT json_extract(manifest_json,'$.attention_hidden') FROM local_copy_jobs WHERE job_id='other'").fetchone()[0] is None


def test_unique_candidate_confirmation_and_batch_permissions(api):
    client, ctx = api
    _, task, iid = received(client, ctx)
    pair_library(client, ctx)
    sid = indexed_file(ctx, iid, 'plain')
    card = client.get(BASE).json()['items'][0]
    assert card['arrival_candidate']['source_id'] == sid
    assert card['can_confirm_arrival'] is True
    assert ctx.downloads.dispatch.reconcile_indexed() == 0
    other = client.post(BASE + '/review-batch', json={'action': 'confirm_arrivals'}, headers=viewer(client))
    assert other.status_code == 200 and other.json()['confirmed'] == 0
    result = client.post(BASE + '/review-batch', json={'action': 'confirm_arrivals'})
    assert result.json() == dict(action='confirm_arrivals', confirmed=1, skipped=0)
    with txn(ctx) as c:
        assert c.execute('SELECT state FROM download_tasks WHERE task_id=?', (task['task_id'],)).fetchone()[0] == 'completed'
        assert c.execute('SELECT source_id FROM download_matches WHERE task_id=?', (task['task_id'],)).fetchone()[0] == sid
    assert client.post(BASE + '/review-batch', json={'action': 'recheck_all'}).json()['checked'] == 0
    assert client.post(BASE + '/review-batch', json={'action': 'dismiss_failed'}).json()['dismissed'] == 0
    assert client.post(BASE + '/review-batch', json={'action': 'dismiss_failed', 'user_id': 2}).status_code == 422


def test_multiple_candidates_are_not_confirmable(api):
    client, ctx = api
    _, task, iid = received(client, ctx)
    pair_library(client, ctx)
    indexed_file(ctx, iid, 'plain')
    indexed_file(ctx, iid, 'another')
    card = client.get(BASE).json()['items'][0]
    assert not card.get('can_confirm_arrival')
    response = client.post(BASE + '/tasks/' + task['task_id'], json={'action': 'confirm_arrival', 'revision': task['revision']})
    assert response.status_code == 409


def test_batch_rechecks_terminal_failure_and_dismisses(api):
    from server.downloads import queue as q
    from test_download_center import attach, connect, put, now
    client, ctx = api
    receiver = attach(ctx)
    connect(client)
    task = now(ctx, put(ctx))
    with txn(ctx) as c:
        task = q.update(c, q.get_task(c, 1, task['task_id']), 'test_review', state='needs_review')
    receiver.query = dict(state='failed', remote_id='remote-1', issue='remote_timeout')
    result = client.post(BASE + '/review-batch', json={'action': 'recheck_all'})
    assert result.status_code == 200
    assert result.json()['checked'] == 1 and result.json()['failed'] == 1
    with txn(ctx) as c:
        row = q.get_task(c, 1, task['task_id'])
        assert row['state'] == 'failed' and row['issue'] == 'remote_timeout'
        assert c.execute('SELECT 1 FROM download_observations WHERE task_id=?', (task['task_id'],)).fetchone() is None
    assert client.post(BASE + '/review-batch', json={'action': 'dismiss_failed'}).json()['dismissed'] == 1
    with txn(ctx) as c:
        assert q.get_task(c, 1, task['task_id'])['state'] == 'cancelled'


def test_confirmation_serializes_competing_requests_and_ignores_ad(api):
    from concurrent.futures import ThreadPoolExecutor
    from server.downloads.inboxes import confirm_arrival
    client, ctx = api
    _, task, iid = received(client, ctx)
    pair_library(client, ctx)
    sid = indexed_file(ctx, iid, 'plain')
    indexed_file(ctx, iid, 'H遊戲955HG.CC', size=2 * 1024 * 1024)
    assert client.get(BASE).json()['items'][0]['arrival_candidate']['source_id'] == sid
    def attempt():
        try:
            return confirm_arrival(ctx.downloads, 1, task['task_id'], task['revision'])['state']
        except ValueError:
            return 'stale'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: attempt(), range(2))) == ['completed', 'stale']


def test_candidate_requires_receipt_and_current_revision(api):
    client, ctx = api
    _, task, iid = received(client, ctx)
    pair_library(client, ctx)
    indexed_file(ctx, iid, 'plain')
    url = BASE + '/tasks/' + task['task_id']
    assert client.post(url, json={'action': 'confirm_arrival', 'revision': task['revision'] + 1}).status_code == 409
    with txn(ctx) as c:
        c.execute("DELETE FROM download_receipts WHERE task_id=? AND state='downloaded'", (task['task_id'],))
    assert not client.get(BASE).json()['items'][0].get('can_confirm_arrival')
    assert client.post(url, json={'action': 'confirm_arrival', 'revision': task['revision']}).status_code == 409
