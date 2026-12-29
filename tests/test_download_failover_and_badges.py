"""Ordinary dispatch failover and activity counts with isolated receivers."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.downloads import order_routes, queue as q
from test_download_center import BASE, ED, attach, connect, txn
from test_subscription_inventory import _catalog, _source, api


@pytest.fixture
def receivers(api):
    client, ctx = api
    thunder, backup = attach(ctx, "thunder"), attach(ctx, "115")
    connect(client, "thunder")
    connect(client, "115")
    with txn(ctx) as c:
        c.execute("UPDATE download_destinations SET name='破解' WHERE provider='thunder'")
        c.execute("INSERT INTO download_destinations SELECT user_id,provider,account_ref,'pojie','7','破解' FROM download_accounts WHERE provider='thunder'")
        c.execute("INSERT INTO download_destinations SELECT user_id,provider,account_ref,'manual','8','JAV' FROM download_accounts WHERE provider='thunder'")
        c.execute("UPDATE download_destinations SET destination_key='manual',name='jav' WHERE provider='115'")
        c.execute("INSERT INTO download_destinations SELECT user_id,provider,account_ref,'pojie','7','破解' FROM download_accounts WHERE provider='115'")
        c.execute("UPDATE download_accounts SET state='waiting_quota',quota_left=0 WHERE provider='115'")
    ctx.downloads.dispatch.enabled = True
    return client, ctx, thunder, backup


def add(ctx, n, key='default', *, ed=False):
    link = ED.replace('c' * 32, f'{n:032x}') if ed else 'magnet:?xt=urn:btih:' + f'{n:040x}'
    with txn(ctx) as c:
        return q.enqueue(c, dict(user_id=1, canonical_key=f'TST-{n:03}', provider='thunder',
                                 source='manual', destination_key=key, uri=link), origin='example')


def step(ctx, task):
    with txn(ctx) as c:
        c.execute('UPDATE download_tasks SET not_before=0 WHERE task_id=?', (task['task_id'],))
    return ctx.downloads.dispatch.step(1, task['task_id'])


@pytest.mark.parametrize('ed', [False, True])
@pytest.mark.parametrize('key,expected', [('default', 'manual'), ('pojie', 'pojie'), ('manual', 'manual')])
def test_submit_failure_and_later_backup_submission(receivers, ed, key, expected):
    _, ctx, thunder, backup = receivers
    thunder.result = dict(state='failed', accepted=False, reason='add_failed')
    task = add(ctx, 11, key, ed=ed)
    moved = step(ctx, task)
    assert (moved['provider'], moved['destination_key'], moved['state']) == ('115', expected, 'waiting_quota')
    with txn(ctx) as c:
        c.execute("UPDATE download_accounts SET state='ready' WHERE provider='115'")
    submitted = step(ctx, moved)
    assert submitted['provider'] == '115' and submitted['state'] == 'submitted'
    assert len([x for x in backup.calls if x[0] == 'submit']) == 1
    backup.query = dict(state='failed', remote_id='remote-1', issue='remote_failed')
    failed = step(ctx, submitted)
    assert failed['provider'] == '115' and failed['state'] == 'failed'
    assert step(ctx, failed)['provider'] == '115'


def test_query_timeout_updates_intent_and_never_reuses_old_receipt(receivers):
    _, ctx, thunder, _ = receivers
    task = add(ctx, 12)
    with txn(ctx) as c:
        c.execute("INSERT INTO download_intents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (task['task_id'], 1, 'manual', 'wanted', 'manual', '[]', '', None,
                   'default', '', '', '', '', 'now'))
    submitted = step(ctx, task)
    thunder.query = dict(state='failed', remote_id='remote-1', issue='remote_timeout', observed_at=int(time.time()))
    moved = step(ctx, submitted)
    assert (moved['provider'], moved['state'], moved['remote_id'], moved['request_id']) == ('115', 'waiting_quota', '', '')
    with txn(ctx) as c:
        intent = c.execute('SELECT * FROM download_intents WHERE task_id=?', (task['task_id'],)).fetchone()
        assert intent['folder_key'] == 'manual' and intent['folder_name'] == 'jav'
        assert c.execute("SELECT count(*) FROM download_receipts WHERE task_id=? AND event='auto_failover'", (task['task_id'],)).fetchone()[0] == 1
        assert not order_routes.can_failover_thunder_to_115(ctx.downloads, c, moved)


def test_ambiguous_submit_is_not_failed_over(receivers):
    _, ctx, thunder, backup = receivers
    thunder.result = dict(state='failed')
    result = step(ctx, add(ctx, 13))
    assert result['provider'] == 'thunder'
    assert not [x for x in backup.calls if x[0] == 'submit']


def test_heal_and_manual_backup(receivers):
    client, ctx, _, _ = receivers
    timeout, owned, deleted = [add(ctx, n) for n in (21, 22, 23)]
    with txn(ctx) as c:
        for task, issue in ((timeout, 'remote_timeout'), (owned, 'remote_deleted'), (deleted, 'remote_deleted')):
            q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue=issue, remote_id='old')
    iid = _catalog(ctx, owned['canonical_key'])
    sid = _source(ctx, iid, 'already-owned')
    with ctx.db.catalog_db() as c:
        c.execute('UPDATE catalog_sources SET file_size=100 WHERE id=?', (sid,))
    assert ctx.downloads.dispatch.heal_failed_tasks() == dict(moved=1, reconciled=1)
    with txn(ctx) as c:
        assert q.get_task(c, 1, timeout['task_id'])['state'] == 'waiting_quota'
        assert q.get_task(c, 1, owned['task_id'])['state'] == 'cancelled'
        old = q.get_task(c, 1, deleted['task_id'])
        assert old['state'] == 'failed'
    listing = client.get(BASE, params={'tab': 'review'}).json()
    assert next(x for x in listing['items'] if x['task_id'] == deleted['task_id'])['can_move_to_backup']
    assert ctx.downloads.change(1, deleted['task_id'], 'move_to_backup', old['revision'])['state'] == 'waiting_quota'


def test_waiting_quota_is_active_and_badge_counts_only_failures(receivers):
    client, ctx, _, _ = receivers
    for n in range(30, 43):
        add(ctx, n)
    with txn(ctx) as c:
        c.execute("UPDATE download_tasks SET provider='115',state='waiting_quota'")
    response = client.get(BASE + '/activity').json()
    assert response['active'] == 13 and response['attention'] == 0 and 'failed_count' not in response
    details = client.get(BASE + '/activity', params={'details': True}).json()
    assert all(x['bucket'] == 'active' and not x['problem'] for x in details['items'])
    failed = [add(ctx, n)['task_id'] for n in (50, 51)]
    with txn(ctx) as c:
        c.executemany("UPDATE download_tasks SET state='failed' WHERE task_id=?", [(tid,) for tid in failed])
    response = client.get(BASE + '/activity').json()
    assert response['failed_count'] == 2 and response['attention'] == 2 and response['active'] == 13


@pytest.mark.parametrize('guard', ['legacy', 'hold', 'paused', 'cancel', 'receipt', 'recovery',
                                    'wrong_resource', 'no_destination', 'wrong_plugin', 'disabled_user', 'order_route'])
def test_failover_guards_do_not_mutate_task(receivers, guard):
    _, ctx, _, _ = receivers
    task = add(ctx, 81)
    tid = task['task_id']
    with txn(ctx) as c:
        if guard == 'legacy':
            c.execute('UPDATE download_tasks SET legacy_order=1 WHERE task_id=?', (tid,))
        elif guard == 'hold':
            c.execute('UPDATE download_tasks SET migration_hold=1 WHERE task_id=?', (tid,))
        elif guard == 'paused':
            c.execute('UPDATE download_tasks SET paused=1 WHERE task_id=?', (tid,))
        elif guard == 'cancel':
            c.execute("INSERT INTO download_cancel_requests VALUES(?, 'binding', 'intermediate', 'pending', 1)", (tid,))
        elif guard == 'receipt':
            q.update(c, q.get_task(c, 1, tid), 'backup_after_stop', issue='remote_failed')
        elif guard == 'recovery':
            c.execute("INSERT INTO download_recoveries(user_id,task_id,revision,provider,request_id,remote_id,binding,resource_id,confirmed_at) VALUES(1,?,0,'thunder','request','remote','binding','resource','now')", (tid,))
        elif guard == 'wrong_resource':
            c.execute("UPDATE download_tasks SET resource_id='wrong' WHERE task_id=?", (tid,))
        elif guard == 'no_destination':
            c.execute("DELETE FROM download_destinations WHERE provider='115'")
        elif guard == 'wrong_plugin':
            ctx.plugins._download_providers['115']['plugin_id'] = 'different-plugin'
        elif guard == 'disabled_user':
            c.execute('UPDATE users SET is_disabled=1 WHERE id=1')
        elif guard == 'order_route':
            c.execute("INSERT INTO download_order_routes(task_id,user_id,grant_id,signature,primary_json,backup_json,changed_at) VALUES(?,1,'grant','sig','{}','{}','now')", (tid,))
        before = q.get_task(c, 1, tid)
        assert order_routes.failover_thunder_to_115(ctx.downloads, c, before, 'test') is None
        assert q.get_task(c, 1, tid) == before


def test_healing_scans_past_unmovable_failed_rows(receivers):
    _, ctx, _, _ = receivers
    first, second = add(ctx, 91), add(ctx, 92)
    with txn(ctx) as c:
        for task, issue in ((first, 'remote_deleted'), (second, 'remote_timeout')):
            q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue=issue)
    assert ctx.downloads.dispatch.heal_failed_tasks(limit=1)['moved'] == 0
    assert ctx.downloads.dispatch.heal_failed_tasks(limit=1)['moved'] == 1


def test_tick_heals_failed_orders(receivers):
    _, ctx, _, backup = receivers
    task = add(ctx, 94)
    with txn(ctx) as c:
        q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue='remote_timeout')
    ctx.downloads.dispatch.tick()
    with txn(ctx) as c:
        moved = q.get_task(c, 1, task['task_id'])
        assert (moved['provider'], moved['state']) == ('115', 'waiting_quota')
    assert not [x for x in backup.calls if x[0] == 'submit']


def test_healing_preserves_owned_order_with_scoped_route(receivers):
    _, ctx, _, _ = receivers
    task = add(ctx, 93)
    with txn(ctx) as c:
        failed = q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue='remote_timeout')
        c.execute("INSERT INTO download_order_routes(task_id,user_id,grant_id,signature,primary_json,backup_json,changed_at) VALUES(?,1,'grant','sig','{}','{}','now')", (task['task_id'],))
    iid = _catalog(ctx, task['canonical_key'])
    sid = _source(ctx, iid, 'already-owned')
    with ctx.db.catalog_db() as c:
        c.execute('UPDATE catalog_sources SET file_size=100 WHERE id=?', (sid,))
    assert ctx.downloads.dispatch.heal_failed_tasks() == dict(moved=0, reconciled=0)
    with txn(ctx) as c:
        assert q.get_task(c, 1, task['task_id']) == failed


def test_batch_manual_backup_skips_protected_orders(receivers):
    client, ctx, _, _ = receivers
    first, second = add(ctx, 101), add(ctx, 102)
    with txn(ctx) as c:
        for task in (first, second):
            q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue='remote_deleted')
        c.execute('UPDATE download_tasks SET migration_hold=1 WHERE task_id=?', (second['task_id'],))
    response = client.post(BASE + '/review-batch', json={'action': 'move_to_backup'})
    assert response.json() == dict(action='move_to_backup', moved=1, skipped=0)
    with txn(ctx) as c:
        assert q.get_task(c, 1, first['task_id'])['provider'] == '115'
        assert q.get_task(c, 1, second['task_id'])['provider'] == 'thunder'


def test_manual_and_healing_compete_for_one_failover(receivers):
    _, ctx, _, _ = receivers
    task = add(ctx, 103)
    with txn(ctx) as c:
        failed = q.update(c, q.get_task(c, 1, task['task_id']), 'test', state='failed', issue='remote_timeout')
    def manual():
        try:
            return ctx.downloads._move_to_backup(1, task['task_id'], failed['revision'])
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(manual), pool.submit(ctx.downloads.dispatch.heal_failed_tasks)]
        for result in results:
            result.result()
    with txn(ctx) as c:
        assert q.get_task(c, 1, task['task_id'])['provider'] == '115'
        assert c.execute("SELECT count(*) FROM download_receipts WHERE task_id=? AND event IN ('auto_failover','backup_after_stop')", (task['task_id'],)).fetchone()[0] == 1
