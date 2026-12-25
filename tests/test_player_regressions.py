"""HTTP and source-selection regressions for scoped playback helpers."""
from pathlib import Path

import pytest

from server.media import live_portrait, streaming
from test_story_image_scope import _pair
from test_wave123_backend import client


@pytest.fixture
def scoped(client, tmp_path, monkeypatch):
    ctx, iid, admin, viewer, _, private = _pair(client, tmp_path, monkeypatch)
    with ctx.db.catalog_db() as db:
        public = db.execute("SELECT id FROM catalog_sources WHERE item_id=? AND library_key='lib-alpha'", (iid,)).fetchone()[0]
        other = db.execute("SELECT id FROM catalog_sources WHERE item_id!=? LIMIT 1", (iid,)).fetchone()[0]
        db.execute("UPDATE catalog_sources SET duration_sec=10 WHERE id=?", (public,))
        db.execute("UPDATE catalog_sources SET duration_sec=60 WHERE id=?", (private,))
    with ctx.db.user_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username='viewer'").fetchone()[0]
        db.execute("UPDATE users SET can_edit_meta=1, can_download=1 WHERE id=?", (uid,))
    return ctx, iid, admin, viewer, public, private, other, uid


def test_stream_choices_accept_aliases_and_enforce_scope(client, scoped):
    ctx, iid, admin, viewer, public, private, other, uid = scoped
    compat = '/api/user/stream-choice'
    v1 = '/api/v1/stream-choice/ALPHA-001'
    for field in ('key', 'file_key'):
        for url, body in ((compat, {'item_id': iid, field: str(public)}), (v1, {field: f'f{public}'})):
            r = client.put(url, json=body, headers=viewer)
            assert r.status_code == 200, r.text
            assert r.json()['key'] == r.json()['file_key'] == f'f{public}'
        for url in (f'{compat}?item_id={iid}', v1):
            data = client.get(url, headers=viewer).json()
            assert data['key'] == data['file_key'] == f'f{public}'
    for bad in (private, other, 999999):
        for url, body in ((compat, {'item_id': iid, 'key': f'f{bad}'}), (v1, {'file_key': f'f{bad}'})):
            assert client.put(url, json=body, headers=viewer).status_code in (403, 404, 422)
    ctx.media_exp.set_stream_choice('ALPHA-001', f'f{private}', user_id=uid)
    for url in (f'{compat}?item_id={iid}', v1):
        data = client.get(url, headers=viewer).json()
        assert data['key'] == data['file_key'] == ''


def test_gif_export_uses_allowed_source_and_signed_access(client, scoped, monkeypatch):
    ctx, iid, admin, viewer, public, private, _, _ = scoped
    seen = []
    def export(path, outdir, **kwargs):
        seen.append(Path(path))
        outdir.mkdir(parents=True, exist_ok=True)
        target = outdir / 'gif_SECRET_123.gif'
        target.write_bytes(b'GIF89a')
        return {'filename': target.name, 'path': str(target)}
    monkeypatch.setattr(streaming, 'export_gif_clip', export)
    url = f'/api/user/clips/{iid}/export-gif'
    r = client.post(url, json={'source_id': 0}, headers=viewer)
    assert r.status_code == 200, r.text
    assert len(seen) == 1 and seen[0].name == 'ALPHA-001.mp4'
    assert 'path' not in r.json() and str(seen[0]) not in r.text
    original = live_portrait.resolve_local_item_video
    resolved = []
    def capture(*args, **kwargs):
        result = original(*args, **kwargs)
        resolved.append(result)
        return result
    monkeypatch.setattr(live_portrait, 'resolve_local_item_video', capture)
    out_of_range = client.post(url, json={'source_id': 0, 'start_sec': 58}, headers=viewer)
    assert out_of_range.status_code == 400, out_of_range.text
    assert out_of_range.json()['detail'] == '起始时间超出当前可播片源时长，请重新选择片段起点。'
    assert resolved[-1][0] == public and resolved[-1][2] == 10
    assert len(seen) == 1
    assert client.post(url, json={'source_id': private}, headers=viewer).status_code == 403
    assert client.get('/api/user/clips/gif/gif_SECRET_123.gif', headers=viewer).status_code == 403
    assert client.get(r.json()['url']).status_code == 200
    assert client.get(r.json()['download_url']).status_code == 200
    assert client.get(r.json()['url'].replace('gif_SECRET_123', 'gif_SECRET_124')).status_code != 200
    with ctx.db.catalog_db() as db:
        db.execute('UPDATE catalog_sources SET is_strm=1 WHERE id=?', (public,))
    assert client.post(url, json={'source_id': public}, headers=admin).status_code == 400
    assert len(seen) == 1


def test_gif_export_reports_ffmpeg_busy_safely(client, scoped, monkeypatch):
    from server.media.ffmpeg_guard import FFmpegBusyError

    _, iid, _, viewer, _, _, _, _ = scoped
    def busy(*args, **kwargs):
        try:
            raise FFmpegBusyError('internal details')
        except FFmpegBusyError as exc:
            raise RuntimeError('当前后台视频任务正忙，请稍候 3 秒再截取 GIF。') from exc
    monkeypatch.setattr(streaming, 'export_gif_clip', busy)
    response = client.post(f'/api/user/clips/{iid}/export-gif', json={'source_id': 0}, headers=viewer)
    assert response.status_code == 503
    assert response.json()['detail'] == '当前后台视频任务正忙，请稍候 3 秒再截取 GIF。'


def test_live_cover_and_actor_source_selection_is_scoped(client, scoped, monkeypatch):
    ctx, iid, admin, viewer, public, private, _, _ = scoped
    with ctx.db.catalog_db() as db:
        aid = db.execute("INSERT INTO actors(canonical_name, updated_at) VALUES('Actor','now')").lastrowid
        db.execute('INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)', (iid, aid))
    original = live_portrait.resolve_local_item_video
    calls = []
    def capture(db, item_id, source_id=0, **kw):
        found = original(db, item_id, source_id=source_id, **kw)
        calls.append((source_id, kw, found))
        return None  # stop before encoding; assert the real selected source below
    monkeypatch.setattr(live_portrait, 'resolve_local_item_video', capture)
    for target in ('item_cover', 'actor_portrait'):
        url = f'/api/user/clips/{iid}/apply'
        assert client.post(url, json={'target': target, 'actor_id': aid, 'source_id': private}, headers=viewer).status_code == 403
        if target == 'actor_portrait':
            assert client.post(url, json={'target': target, 'actor_id': aid}, headers=viewer).status_code == 403
            # Isolate source propagation behind the stricter shared-portrait guard.
            monkeypatch.setattr(live_portrait, 'allowed_portrait_ids', lambda db, ids, libraries: set(ids))
        r = client.post(url, json={'target': target, 'actor_id': aid}, headers=viewer)
        assert r.status_code == 400, r.text
        assert calls[-1][1]['allowed_keys'] == {'lib-alpha'}
        assert calls[-1][2][0] == public
    r = client.post(f'/api/user/items/{iid}/live-cover/ensure', json={'regenerate': True}, headers=viewer)
    assert r.status_code == 200
    assert calls[-1][2][0] == public
    assert client.get(f'/api/user/preview/{iid}?source_id={private}', headers=viewer).status_code == 403
    # An explicitly selected nonlocal source must not fall back to another local file.
    assert original(ctx.db, iid, source_id=999999, exact=True, allowed_keys={'lib-alpha'}) is None


def test_owned_subtitle_deletion_by_sid_and_name(client, scoped):
    ctx, iid, admin, viewer, _, _, _, uid = scoped
    def add(name):
        path = ctx.subtitles.subtitles_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('subtitle', encoding='utf-8')
        with ctx.db.user_db() as db:
            db.execute("INSERT INTO subtitle_owned(canonical_key,filename,source,provider,created_at) VALUES(?,?,'test','','now')", ('ALPHA-001', name))
        return path
    for param, name in (('sid=abcdef', 'abcdef.srt'), ('name=legacy.srt', 'legacy.srt')):
        path = add(name)
        r = client.delete(f'/api/user/subtitles/owned?item_id={iid}&{param}', headers=viewer)
        assert r.status_code == 200 and not path.exists(), r.text
    path = add('blocked.srt')
    with ctx.db.user_db() as db:
        db.execute('UPDATE users SET can_edit_meta=0 WHERE id=?', (uid,))
    for param in ('sid=blocked', 'name=blocked.srt'):
        assert client.delete(f'/api/user/subtitles/owned?item_id={iid}&{param}', headers=viewer).status_code == 403
    assert path.exists()
    assert client.delete('/api/v1/subtitles/owned?canonical_key=ALPHA-001&sid=blocked', headers=admin).status_code == 200
