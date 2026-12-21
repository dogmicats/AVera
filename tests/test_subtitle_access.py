"""Two visible edits can share a title without sharing local subtitle tracks."""
import sqlite3

import pytest

from test_story_image_scope import _pair
from test_wave123_backend import client


def srt(line: str) -> bytes:
    return f"1\n00:00:02,000 --> 00:00:05,000\n{line}\n\n".encode()


@pytest.fixture
def cuts(client, tmp_path, monkeypatch):
    ctx, iid, admin, reader, _, second = _pair(client, tmp_path, monkeypatch)
    key = "ALPHA-001"
    path = tmp_path / "media_beta" / "ALPHA-001.mp4"
    path.write_bytes(b"simulated second cut")
    path.with_suffix(".ass.srt").write_bytes(srt("仅在乙厅放映"))
    path.with_suffix(".srt").write_bytes(srt("第二版同名文件"))
    with ctx.db.catalog_db() as db:
        first = db.execute("SELECT id FROM catalog_sources WHERE item_id=? AND library_key='lib-alpha'", (iid,)).fetchone()[0]
        db.execute("UPDATE catalog_sources SET file_path=? WHERE id=?", (str(path), second))
    return ctx, key, iid, admin, reader, first, second


def test_restricted_listing_and_local_reads_filter_before_scanning(client, cuts, monkeypatch):
    ctx, key, iid, _, reader, first, _ = cuts
    import os
    scandir = os.scandir
    paths = []

    def watch(path):
        paths.append(str(path))
        return scandir(path)
    monkeypatch.setattr(os, "scandir", watch)
    data = client.get(f"/api/user/subtitles?item_id={iid}", headers=reader).json()
    assert [s["name"] for s in data["local"]] == ["ALPHA-001.srt"]
    assert not any("media_beta" in path for path in paths)
    ai = client.get(f"/api/v1/ai/subtitles/{key}", headers=reader)
    assert ai.is_success and "media_beta" not in ai.text and "media_alpha" not in ai.text
    other = "ALPHA-001.ass.srt"
    assert client.get(f"/api/user/subtitles/local?item_id={iid}&name={other}", headers=reader).status_code == 404
    assert client.post("/api/v1/subtitles/local", json={"canonical_key": key, "filename": other},
                       headers=reader).status_code == 404
    assert not any("media_beta" in path for path in paths)
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_item WHERE canonical_key=?", (key,)).fetchone()[0] == 0


def test_analyses_and_original_track_lookup_respect_the_same_grants(client, cuts, monkeypatch):
    from server.ai.subtitle_translation import tracks
    ctx, key, iid, admin, _, first, second = cuts
    with ctx.db.user_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username='viewer'").fetchone()[0]
    local = f"/api/user/subtitles/local?item_id={iid}&name="
    hidden = client.get(local + f"ALPHA-001.ass.srt&source_id={second}", headers=admin).json()["id"]
    good = client.get(local + f"ALPHA-001.srt&source_id={first}", headers=admin).json()["id"]
    ctx.subtitles.set_choice(key, hidden, user_id=uid)
    monkeypatch.setattr(ctx.llm, "chat_complete", lambda *a, **kw: pytest.fail("only read the inventory"))
    assert set(tracks(ctx.subtitles, key, user=uid, local=False)) == {good}
    cues, _, _, used = ctx.subtitles.load_cues_with_source(key, user_id=uid)
    assert "阿尔法" in cues[0].text and used["source"] != "choice"
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE id=?", (uid,))
    assert tracks(ctx.subtitles, key, user=uid) == {}
    assert not ctx.subtitles.load_cues_with_source(key, user_id=uid)[0]


def test_inaccessible_cached_local_never_becomes_a_shared_track(client, cuts):
    ctx, key, iid, admin, reader, first, second = cuts
    outer = f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.ass.srt&source_id={second}"
    answer = client.get(outer, headers=admin)
    assert answer.is_success
    sid = answer.json()["id"]
    for prefix in ("/api/user", "/api/v1"):
        link = f"{prefix}/subtitle/{sid}?format=vtt"
        assert "仅在乙厅" in client.get(link, headers=admin).text
        assert client.get(link, headers=reader).status_code in (403, 404)
        assert client.head(link, headers=reader).status_code in (403, 404)
        chosen = client.put(f"{prefix}/subtitles/choice", json={"canonical_key": key, "item_id": iid, "subtitle_id": sid},
                            headers=reader)
        assert chosen.status_code in (403, 404)
    for link in [f"/api/user/subtitles?item_id={iid}", f"/api/user/subtitles/owned?item_id={iid}",
                 f"/api/v1/subtitles/owned?canonical_key={key}", "/api/v1/subtitles/owned",
                 f"/api/user/subtitles/versions?item_id={iid}", f"/api/v1/subtitles/versions?canonical_key={key}"]:
        result = client.get(link, headers=reader)
        assert result.is_success and sid not in result.text and "仅在乙厅" not in result.text and ".ass.srt" not in result.text
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_choice WHERE canonical_key=?", (key,)).fetchone()[0] == 0


def test_same_filenames_require_a_visible_source_and_repeat_is_idempotent(client, cuts):
    ctx, key, iid, admin, reader, first, second = cuts
    path = f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt"
    one = client.get(path + f"&source_id={first}", headers=reader).json()["id"]
    two = client.get(path + f"&source_id={second}", headers=admin).json()["id"]
    assert one != two
    assert client.get(path + f"&source_id={second}", headers=reader).status_code in (403, 404)
    assert client.get(path, headers=admin).status_code == 409
    assert client.get(path, headers=reader).json()["id"] == one
    assert client.get(path, headers=reader).json()["id"] == one
    assert "阿尔法" in client.get(f"/api/user/subtitle/{one}", headers=reader).text
    assert "第二版" in client.get(f"/api/user/subtitle/{two}", headers=admin).text
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_version WHERE canonical_key=?", (key,)).fetchone()[0] == 2


def test_playback_never_offers_analysis_only_or_unrelated_track(client, cuts):
    ctx, key, iid, admin, reader, first, _ = cuts
    save = ctx.subtitles.save_uploaded_subtitle
    only = save(key, "analysis.srt", srt("仅供拆解"), analysis_only=True)["subtitle_id"]
    other = save("BETA-002", "elsewhere.srt", srt("其他作品"), analysis_only=False)["subtitle_id"]
    listed = client.get(f"/api/user/subtitles?item_id={iid}", headers=reader).json()
    assert all(s.get("id") not in (only, other) for s in listed["items"])
    assert only in {s["id"] for s in listed["cached"]}
    for track in (only, other):
        denied = client.put("/api/user/subtitles/choice", json={"item_id": iid, "subtitle_id": track}, headers=reader)
        assert denied.status_code in (403, 404, 409, 422)
    assert client.get(f"/api/user/subtitle/{other}", headers=reader).status_code in (403, 404)
    assert client.get(f"/api/v1/subtitle/{other}", headers=reader).status_code in (403, 404)


def test_revoke_after_loading_and_hidden_track_choice(client, cuts):
    ctx, key, iid, admin, reader, first, _ = cuts
    path = f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt"
    sid = client.get(path, headers=reader).json()["id"]
    url = f"/api/user/subtitle/{sid}?format=vtt"
    before = client.get(url, headers=reader)
    assert before.is_success and "no-store" in before.headers["cache-control"]
    choice = {"item_id": iid, "subtitle_id": sid}
    assert client.put("/api/user/subtitles/choice", json=choice, headers=reader).is_success
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    for query in (url, path, f"/api/user/subtitles/choice?item_id={iid}", f"/api/v1/subtitles/choice?canonical_key={key}"):
        assert client.get(query, headers=reader).status_code in (403, 404)
    assert client.put("/api/user/subtitles/choice", json={**choice, "subtitle_id": ""}, headers=reader).status_code == 403
    assert client.get(url, headers=admin).is_success
    with ctx.db.user_db() as db:
        assert db.execute("SELECT subtitle_id FROM subtitle_choice WHERE canonical_key=?", (key,)).fetchone()[0] == sid


def test_remember_local_and_explicit_off_without_changing_anyone_else(client, cuts):
    ctx, key, iid, admin, reader, first, second = cuts
    listing = f"/api/user/subtitles?item_id={iid}&source_id={first}"
    mine, = client.get(listing, headers=reader).json()["items"]
    assert not mine["playback_disabled"] and not mine["selected"]
    choose = dict(item_id=iid, subtitle_id=mine["id"])
    assert client.put("/api/user/subtitles/choice", json=choose, headers=reader).is_success
    after = client.get(listing, headers=reader).json()
    assert len(after["items"]) == 1 and after["items"][0]["selected"]
    assert not client.get(listing, headers=admin).json()["items"][0]["selected"]
    off = {"item_id": iid, "subtitle_id": "", "disabled": True}
    assert client.put("/api/user/subtitles/choice", json=off, headers=reader).is_success
    assert client.get(listing, headers=reader).json()["items"][0]["playback_disabled"]
    assert not client.get(listing, headers=admin).json()["items"][0]["playback_disabled"]
    assert client.put("/api/user/subtitles/choice", json={**off, "disabled": False}, headers=reader).is_success
    assert client.get(listing, headers=reader).json()["choice"] is None


def test_rebinding_and_historical_cut_do_not_resurrect_unsafe_cache(client, cuts):
    ctx, key, iid, admin, reader, first, _ = cuts
    sid = client.get(f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt", headers=reader).json()["id"]
    legacy = ctx.subtitles._store_cached_subtitle(
        srt("旧库来源不明"), canonical_key=key, filename="old.srt", source="local",
    )["id"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_path=file_path||'.changed' WHERE id=?", (first,))
    for blocked in (sid, legacy):
        assert client.get(f"/api/user/subtitle/{blocked}", headers=reader).status_code == 403
        assert blocked not in client.get(f"/api/user/subtitles?item_id={iid}", headers=reader).text
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_item WHERE canonical_key=?", (key,)).fetchone()[0] == 2


def test_same_bytes_never_supply_another_works_display_name(client, cuts):
    ctx, key, iid, _, reader, _, _ = cuts
    raw = srt("两份字幕内容一致")
    a = ctx.subtitles.save_uploaded_subtitle(key, "own.srt", raw)["id"]
    b = ctx.subtitles.save_uploaded_subtitle("BETA-002", "not-visible.srt", raw)["id"]
    assert a == b
    for url in (f"/api/user/subtitles?item_id={iid}", f"/api/v1/subtitles/owned?canonical_key={key}"):
        result = client.get(url, headers=reader)
        assert "own.srt" in result.text and "not-visible.srt" not in result.text


def test_file_bound_to_different_library_root_cannot_be_scanned(client, cuts, tmp_path, monkeypatch):
    import os
    ctx, key, iid, _, reader, first, _ = cuts
    outside = tmp_path / "media_beta" / "other-file.mp4"
    outside.write_bytes(b"not the selected film")
    outside.with_suffix(".srt").write_bytes(srt("不可见的另一座片库"))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_path=? WHERE id=?", (str(outside), first))
    scan = os.scandir

    def watch(path):
        assert "media_beta" not in str(path)
        return scan(path)

    monkeypatch.setattr(os, "scandir", watch)
    listing = client.get(f"/api/user/subtitles?item_id={iid}", headers=reader)
    assert listing.is_success and not listing.json()["local"]


def test_source_moved_during_cached_read_is_not_returned(client, cuts, monkeypatch):
    ctx, key, iid, _, reader, first, _ = cuts
    local = client.get(f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt", headers=reader).json()["id"]
    original = ctx.subtitles.get_subtitle_content

    def move(*args, **kwargs):
        data = original(*args, **kwargs)
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET library_key='lib-beta' WHERE id=?", (first,))
        return data

    monkeypatch.setattr(ctx.subtitles, "get_subtitle_content", move)
    result = client.get(f"/api/user/subtitle/{local}", headers=reader)
    assert result.status_code == 403 and "阿尔法" not in result.text


def test_parallel_loads_link_the_same_source_once(client, cuts):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    ctx, key, iid, _, reader, first, _ = cuts
    path = f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt&source_id={first}"
    gate = Barrier(3)

    def read(_):
        gate.wait(timeout=10)
        return client.get(path, headers=reader).json()["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert len(set(pool.map(read, range(3)))) == 1
    with ctx.db.user_db() as db:
        for table in ("subtitle_item", "subtitle_sidecars", "subtitle_owned", "subtitle_version"):
            assert db.execute(f"SELECT count(*) FROM {table} WHERE canonical_key=?", (key,)).fetchone()[0] == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_same_directory_longest_video_name_and_no_other_number(client, cuts, tmp_path):
    ctx, key, iid, admin, reader, first, second = cuts
    folder = tmp_path / "media_alpha"
    sibling = folder / "ALPHA-001_HD.mp4"
    sibling.write_bytes(b"alternate")
    sibling.with_suffix(".zh.srt").write_bytes(srt("仅属于另一个剪辑"))
    (folder / "ALPHA-0015.srt").write_bytes(srt("邻近编号"))
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET file_path=?,library_key='lib-alpha' WHERE id=?",
                   (str(sibling), second))
    for source, expected in [(first, "ALPHA-001.srt"), (second, "ALPHA-001_HD.zh.srt")]:
        data = client.get(f"/api/user/subtitles?item_id={iid}&source_id={source}", headers=reader).json()
        assert [item["name"] for item in data["items"]] == [expected]
    denied = client.get(f"/api/user/subtitles/local?item_id={iid}&source_id={first}&name=ALPHA-001_HD.zh.srt",
                        headers=admin)
    assert denied.status_code == 404


def test_established_cloud_boundary_never_probes_a_remote_folder(client, cuts, monkeypatch):
    import os
    ctx, key, iid, _, reader, first, _ = cuts
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET config_json=? WHERE library_key='lib-alpha'", ('{"is_cloud_mount":true}',))
    scan = os.scandir

    def guarded(path):
        assert "media_alpha" not in str(path)
        return scan(path)

    monkeypatch.setattr(os, "scandir", guarded)
    listing = client.get(f"/api/user/subtitles?item_id={iid}&source_id={first}", headers=reader)
    assert listing.is_success and not listing.json()["items"]
    assert client.get(f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001.srt", headers=reader).status_code == 404


def test_native_retry_keeps_one_track_and_reader_preference(client, cuts):
    ctx, key, iid, admin, reader, first, _ = cuts
    payload = {"canonical_key": key, "filename": "ALPHA-001.srt", "source_id": first}
    call = lambda: client.post("/api/v1/subtitles/local", json=payload, headers=reader)
    local = call().json()["id"]
    assert call().json()["id"] == local
    assert client.put("/api/v1/subtitles/choice", headers=reader,
                      json={"canonical_key": key, "subtitle_id": local}).is_success
    assert client.get(f"/api/user/subtitles/choice?item_id={iid}", headers=reader).json()["subtitle_id"] == local
    disabled = {"item_id": iid, "subtitle_id": local, "disabled": True}
    assert client.put("/api/user/subtitles/choice", json=disabled, headers=reader).status_code == 422
    assert client.get(f"/api/v1/subtitles/choice?canonical_key={key}", headers=reader).json()["subtitle_id"] == local
    assert not client.get(f"/api/v1/subtitles/choice?canonical_key={key}", headers=admin).json()


def test_subtitle_binding_v41_failed_upgrade_restores_then_preserves_choices(tmp_path):
    from server.db.connection import DatabaseManager, SchemaUpgradeError
    from server.db.schema import USER_MIGRATIONS
    db = DatabaseManager(tmp_path / "db", tmp_path / "backup")
    old = [m for m in USER_MIGRATIONS if m[0] <= 41]
    assert db.init_and_migrate(user_migrations=old)["user_version"] == 41
    sid, key = "f" * 24, "ALPHA-001"
    with db.user_db() as conn:
        conn.execute("INSERT INTO subtitle_choice VALUES(?,?,?,?)", (1, key, sid, "then"))
        conn.execute("INSERT INTO subtitle_item VALUES(?,?,?)", (sid, key, "then"))
        conn.execute("INSERT INTO subtitle_owned VALUES(?,?,?,?,?,?)", (key, sid + ".srt", "local", "", 0, "then"))
    broken = [*old, (42, "interrupted", "DELETE FROM subtitle_choice; INSERT INTO missing_table VALUES(1);")]
    with pytest.raises(SchemaUpgradeError):
        db.init_and_migrate(user_migrations=broken)
    with db.user_db() as conn:
        assert conn.execute("SELECT subtitle_id FROM subtitle_choice").fetchone()[0] == sid
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name='subtitle_sidecars'").fetchall()
    assert db.init_and_migrate()["user_version"] >= 42
    backup = next(db.backups_dir.glob("pre_upgrade_user_v41_*.db"))
    with sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True) as previous:
        assert previous.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert previous.execute("SELECT subtitle_id FROM subtitle_choice").fetchone()[0] == sid
    with db.user_db() as conn:
        assert not conn.execute("SELECT * FROM subtitle_sidecars").fetchall()
        conn.execute("INSERT INTO subtitle_sidecars VALUES(?,?,?,?,?,?)", (sid, key, 2, "lib", "rev", "f.srt"))
    assert db.init_and_migrate()["user_version"] >= 42
    with db.user_db() as conn:
        assert conn.execute("SELECT subtitle_id FROM subtitle_choice").fetchone()[0] == sid
        assert conn.execute("SELECT count(*) FROM subtitle_sidecars").fetchone()[0] == 1
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        conn.execute("DELETE FROM subtitle_item WHERE canonical_key=?", (key,))
        assert not conn.execute("SELECT * FROM subtitle_sidecars").fetchall()


def test_manual_save_and_local_load_on_hardsub_remain_visible_and_selectable(client, cuts, tmp_path, monkeypatch):
    """Manual online save & local sidecar load on a -C hardsub film must NOT vanish as analysis_only."""
    ctx, key, iid, admin, reader, first, _ = cuts
    hardsub_mp4 = tmp_path / "media_alpha" / "ALPHA-001-C.mp4"
    hardsub_mp4.write_bytes(b"hardsub video")
    sidecar = tmp_path / "media_alpha" / "ALPHA-001-C.cht.srt"
    sidecar.write_bytes(srt("本地旁挂繁体字幕"))
    with ctx.db.catalog_db() as db:
        db.execute(
            "UPDATE catalog_sources SET file_path=?, version_tags_json='[\"中字\"]', has_external_sub=0 WHERE id=?",
            (str(hardsub_mp4), first),
        )
    assert ctx.subtitles._item_has_hardsub_zh(key) is True

    # 1) Background auto-match STILL keeps analysis_only=1 (not offered in playback items)
    auto_raw = srt("后台自动匹配的字幕")
    auto_res = ctx.subtitles._store_cached_subtitle(
        auto_raw, canonical_key=key, filename="ALPHA-001.chs.srt",
        source="online", provider="xunlei", auto_match=True,
    )
    assert auto_res["analysis_only"] is True
    listed = client.get(f"/api/user/subtitles?item_id={iid}&source_id={first}", headers=admin).json()
    assert all(s["id"] != auto_res["id"] for s in listed["items"])

    # 2) User manual online save promotes even an identical previously analysis_only track to playable
    from server.ai.subtitle_providers import sign_candidate_ref
    class _FakeProv:
        def download(self, _ref):
            return auto_raw
    orig_get = ctx.subtitles.providers.get
    monkeypatch.setattr(ctx.subtitles.providers, "get", lambda p: _FakeProv() if p == "fake_prov" else orig_get(p))
    ref = sign_candidate_ref("fake_prov", {"url": "https://example.test/sub.srt"})
    manual = ctx.subtitles.save_online_subtitle(
        canonical_key=key, provider="fake_prov", ref=ref, lang="chs", name="ALPHA-001.chs.srt"
    )
    assert manual["ok"] is True
    assert manual["analysis_only"] is False

    listed_after = client.get(f"/api/user/subtitles?item_id={iid}&source_id={first}", headers=admin).json()
    assert any(s["id"] == manual["subtitle_id"] for s in listed_after["items"])
    choose = client.put(
        "/api/user/subtitles/choice",
        json={"item_id": iid, "subtitle_id": manual["subtitle_id"]},
        headers=admin,
    )
    assert choose.is_success

    # 3) Loading an existing local sidecar on the -C film stays visible and selectable too
    loc = client.get(
        f"/api/user/subtitles/local?item_id={iid}&name=ALPHA-001-C.cht.srt&source_id={first}",
        headers=admin,
    )
    assert loc.is_success
    loc_id = loc.json()["id"]
    listed_loc = client.get(f"/api/user/subtitles?item_id={iid}&source_id={first}", headers=admin).json()
    assert any(s["id"] == f"local:{first}:ALPHA-001-C.cht.srt" for s in listed_loc["items"])
    assert client.put(
        "/api/user/subtitles/choice",
        json={"item_id": iid, "subtitle_id": loc_id},
        headers=admin,
    ).is_success


def test_restored_video_and_zero_padded_code_discover_existing_sidecar(client, cuts, tmp_path):
    """Replacing an original cut with *_restored.mp4 (even on 2-digit codes like SPSF-09 vs SPSF-009) keeps finding sidecars."""
    from server.providers.local_dir import _has_companion_subtitle, has_zh_companion

    ctx, _, _, admin, _, _, _ = cuts
    folder = tmp_path / "media_alpha" / "spsf09"
    folder.mkdir(parents=True, exist_ok=True)
    old_vid = folder / "SPSF-09-C タイムリープヒロイン2.mp4"
    new_vid = folder / "SPSF-09-C タイムリープヒロイン2_restored.mp4"
    new_vid.write_bytes(b"restored video")
    sub_file = folder / "SPSF-09-C タイムリープヒロイン2.chs.srt"
    sub_file.write_bytes(srt("破解版沿用原旁挂字幕"))
    short_sub = folder / "SPSF-09.cht.srt"
    short_sub.write_bytes(srt("两位番号简称字幕"))

    with ctx.db.catalog_db() as db:
        cur = db.execute(
            "INSERT INTO catalog_items(canonical_key, number, title, created_at, updated_at) VALUES('SPSF-009','SPSF-009','SPSF-009','2026-01-01','2026-01-01')"
        )
        new_iid = int(cur.lastrowid)
        db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, has_external_sub, created_at, updated_at) "
            "VALUES(?, 'lib-alpha', 'local', ?, 0, 0, 1, '2026-01-01', '2026-01-01')",
            (new_iid, str(old_vid)),
        )
        cur2 = db.execute(
            "INSERT INTO catalog_sources(item_id, library_key, provider, file_path, is_online, is_strm, has_external_sub, created_at, updated_at) "
            "VALUES(?, 'lib-alpha', 'local', ?, 1, 0, 0, '2026-01-01', '2026-01-01')",
            (new_iid, str(new_vid)),
        )
        new_sid = int(cur2.lastrowid)

    # 1) Runtime subtitle discovery finds both the full-stem sidecar and 2-digit code sidecar
    resp = client.get(f"/api/user/subtitles?item_id={new_iid}&source_id={new_sid}", headers=admin).json()
    names = {item["name"] for item in resp["items"]}
    assert "SPSF-09-C タイムリープヒロイン2.chs.srt" in names
    assert "SPSF-09.cht.srt" in names

    # 2) Library scanner companion subtitle helper recognizes the sidecar for _restored.mp4 too
    assert _has_companion_subtitle(new_vid) is True
    assert has_zh_companion(new_vid.stem, [sub_file.stem.lower()]) is True
