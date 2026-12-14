"""A memory is authored by one person about one work and, sometimes, one exact cut."""
import secrets
from pathlib import Path

from test_local_samples import edition, sample
from test_subscription_inventory import api, _catalog, _login

MEM = "/api/v1/memories"
PICKS = "/api/user/highlights"


def snap(c, iid, sid, ms=1360, **opts):
    r = c.post(f"{PICKS}/{iid}/snap", json={"ms": ms, "source_id": sid}, **opts)
    assert r.is_success and r.json()["ok"], r.text
    return r.json()


def item(c, iid, **opts):
    r = c.get(f"{MEM}/{iid}", **opts)
    assert r.is_success and "no-store" in r.headers["cache-control"]
    return r.json()["item"]


def play(c, iid, moment, **opts):
    args = {k: moment[k] for k in ("kind", "id", "source_id", "ms")}
    return c.post(f"{MEM}/{iid}/play", json=args, **opts).json()


def test_same_time_two_edits_independent_remove_promote_and_replay(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "WAVE-631")
    a, _ = edition(api, tmp_path, iid, sample, "cut-one")
    b, _ = edition(api, tmp_path, iid, sample, "cut-two")
    assert item(c, iid) is None
    assert c.get(MEM).json()["total"] == 0
    for sid in (a, b):
        assert snap(c, iid, sid)["file_key"] == f"f{sid}"
    rows = c.get(f"{PICKS}/{iid}").json()["items"]
    assert {r["file_id"] for r in rows if r["picked"]} == {a, b}
    assert {r["file_id"] for r in c.get(f"{PICKS}/{iid}?source_id={b}").json()["items"]} == {b}
    url = f"{PICKS}/{iid}/snap/1360"
    assert c.put(url, json={"still": True}).status_code == 409
    assert c.delete(url).status_code == 409
    moments = item(c, iid)["moments"]
    assert len(moments) == 2
    for m in moments:
        assert play(c, iid, m) == {"ok": True, "source_id": m["source_id"], "ms": 1360}
    assert c.put(url, json={"source_id": a, "still": True}).is_success
    assert c.put(url, json={"source_id": b, "still": False}).is_success
    assert c.delete(f"{url}?source_id={b}").is_success
    remaining, = item(c, iid)["moments"]
    assert remaining["source_id"] == a
    assert not play(c, iid, {**remaining, "source_id": b})["ok"]
    surviving, = c.get(PICKS + "/picks").json()["items"]
    assert surviving["file_id"] == a and surviving["still"]
    assert c.delete(url).is_success
    assert item(c, iid) is None


def test_replaced_offline_and_mismatched_cuts_keep_a_non_playable_record(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "WAVE-527")
    sid, path = edition(api, tmp_path, iid, sample, "film")
    snap(c, iid, sid)
    moment, = item(c, iid)["moments"]
    image = c.get(moment["url"])
    assert image.status_code == 200 and "no-store" in image.headers["cache-control"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (sid,))
    offline, = item(c, iid)["moments"]
    assert offline["status"] == "offline" and not play(c, iid, moment)["ok"]
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (sid,))
    assert play(c, iid, moment)["ok"]
    path.write_bytes(sample[::-1])  # same name and size, completely different bytes
    assert not play(c, iid, moment)["ok"]
    assert c.get(moment["url"]).content == image.content
    assert not c.post(f"{PICKS}/{iid}/snap", json={"source_id": sid, "ms": 1360}).json()["ok"]
    assert c.get(moment["url"]).content == image.content


def test_read_your_own_notes_folders_ratings_and_not_the_catalog_reviews(api, tmp_path, sample):
    c, ctx = api
    ck = "WAVE-288"
    iid = _catalog(ctx, ck)
    sid, _ = edition(api, tmp_path, iid, sample, "public")
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT INTO catalog_comments(canonical_key,source,body,created_at,updated_at) "
                     "VALUES(?, 'scraped', 'external review', '2020', '2020')", (ck,))
    assert item(c, iid) is None
    lists = [ctx.discovery.create_collection(name)["id"] for name in ("周末", "雨天")]
    ctx.discovery.set_item_collections(ck, lists)
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,?,4,'2020')", (ck,))
    notes = ctx.media_exp
    first = notes.add_comment(ck, "片尾曲那段")
    notes.add_comment(ck, "逆光")
    info = item(c, iid)
    assert info["score"] == 4 and info["favorite"]
    assert info["canonical_key"] == ck
    assert {r["name"] for r in info["collections"]} == {"周末", "雨天"}
    assert {r["body"] for r in info["comments"]} == {"片尾曲那段", "逆光"}
    for term in ("雨天", "片尾曲", "wave-288"):
        result, = c.post(MEM + "/search", json={"q": term}).json()["items"]
        assert result["item_id"] == iid and result["comment_count"] == 2
        assert result["canonical_key"] == ck
    assert not c.post(MEM + "/search", json={"q": "external"}).json()["items"]
    ctx.discovery.set_item_collections(ck, lists[:1])
    assert [r["name"] for r in item(c, iid)["collections"]] == ["周末"]
    notes.update_comment(ck, first["id"], "光线变暗")
    assert not c.post(MEM + "/search", json={"q": "片尾"}).json()["items"]
    notes.delete_comment(ck, first["id"])
    assert item(c, iid)["comment_count"] == 1
    snap(c, iid, sid)
    record, = item(c, iid)["moments"]
    person = dict(username="another", password=secrets.token_urlsafe(22), allowed_library_ids=["public"])
    assert c.post("/api/v1/users", json=person).is_success
    other = _login(c, person)
    assert not c.get(MEM, headers=other).json()["items"]
    assert item(c, iid, headers=other) is None
    assert not play(c, iid, record, headers=other)["ok"]
    assert c.get(record["url"], headers=other).status_code == 404
    snap(c, iid, sid, headers=other)
    assert c.delete(f"{PICKS}/{iid}/snap/1360?source_id={sid}", headers=other).is_success
    assert c.get(record["url"], headers=other).status_code == 404
    assert c.get(record["url"]).is_success and play(c, iid, record)["ok"]


def test_two_open_sheets_keep_the_other_change_and_real_clip(api, tmp_path, sample):
    c, ctx = api
    ck = "WAVE-807"
    iid = _catalog(ctx, ck)
    edition(api, tmp_path, iid, sample, "film")
    a, b, d = [ctx.discovery.create_collection(n)["id"] for n in ("晴", "雨", "春")]
    url = f"/api/user/collections/of/{iid}"
    assert c.put(url, json={"ids": [a]}).json()["favorite"]
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE collection_items SET note='first',created_at='2020' WHERE collection_id=?", (a,))
        conn.execute("INSERT INTO collection_items (user_id,collection_id,canonical_key,start_ms,created_at) "
                     "VALUES (1,?,?,450,'2020')", (b, ck))
    previous = c.get(url).json()["ids"]
    assert previous == [a]
    assert c.put(url, json={"ids": [a,b], "previous_ids": previous}).json()["ids"] == [a,b]
    assert c.put(url, json={"ids": [a,d], "previous_ids": previous}).json()["ids"] == [a,b,d]
    assert c.put(url, json={"ids": [a,d], "previous_ids": [a,b,d]}).json()["ids"] == [a,d]
    assert c.put(url, json={}).status_code == 400
    with ctx.db.user_db() as conn:
        assert tuple(conn.execute("SELECT note, created_at FROM collection_items WHERE collection_id=?", (a,)).fetchone()) == ("first","2020")
        assert conn.execute("SELECT start_ms FROM collection_items WHERE collection_id=?", (b,)).fetchone()[0] == 450
    assert c.post(MEM + "/search", json={"q":"晴"}).json()["total"] == 1


def test_purge_only_generated_previews_and_invalidate_replaced_cut(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "WAVE-690")
    sid, path = edition(api, tmp_path, iid, sample, "film")
    snap(c, iid, sid)
    image, = item(c, iid)["moments"]
    v1_url = f'/api/v1/media/highlights/pick/{sid}/1360.jpg'
    assert c.get(v1_url).content == c.get(image["url"]).content
    assert c.get(image["url"] + "&inline=true").json()["url"].startswith("data:image/jpeg;base64,")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_sources SET duration_sec=6 WHERE id=?", (sid,))
    frames = c.get(f"{PICKS}/{iid}?n=2").json()["items"]
    frame = next(f for f in frames if not f["picked"])
    payload = dict(ms=frame["ms"], revision=frame["revision"], source_id=sid)
    assert c.post(f"{MEM}/{iid}/preview", json=payload).json()["ok"]
    assert c.get(frame["url"]).is_success
    assert ctx.media_exp._build_preview_sprite(sid, path, 6)
    sprite = ctx.media_exp.get_preview_meta("WAVE-690")["url"]
    assert c.get(sprite).is_success
    path.write_bytes(sample[::-1])
    assert not c.post(f"{MEM}/{iid}/preview", json=payload).json()["ok"]
    assert c.get(frame["url"]).status_code == 404
    assert c.get(sprite).status_code == 404
    ctx.media_exp.purge_preview_cache("all")
    assert c.get(image["url"]).is_success


def test_legacy_pick_translates_only_the_proven_file_and_keeps_saved_picture(api, tmp_path, sample):
    import sqlite3
    import subprocess
    from test_migration_v3_and_golden import _build_synthetic_legacy_dir
    from test_subscription_inventory import _source
    c, ctx = api
    _source(ctx, _catalog(ctx, "SOME-990"), "another")
    legacy = _build_synthetic_legacy_dir(tmp_path / "old")
    with sqlite3.connect(legacy / "amane.db") as conn:
        conn.execute("UPDATE media_files SET id=200 WHERE id=1")
    with sqlite3.connect(legacy / "user.db") as conn:
        conn.execute("UPDATE frame_picks SET file_id=200")
        for unknown in (307, 308):
            conn.execute("INSERT INTO frame_picks VALUES(101, ?, 60000, 1, '2021')", (unknown,))
    picture = legacy / "frames" / "picks" / "200" / "60000.jpg"
    picture.parent.mkdir(parents=True)
    source = tmp_path / "old.mp4"
    source.write_bytes(sample)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-frames:v", "1", str(picture)], check=True)
    original = picture.read_bytes()
    import hashlib
    filename = hashlib.sha1(original).hexdigest() + ".jpg"
    (legacy / "photos" / filename).write_bytes(original)
    url = "/api/user/photo/" + filename
    with sqlite3.connect(legacy / "user.db") as conn:
        conn.execute("ALTER TABLE meta_override ADD COLUMN wide TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE meta_override SET cover=?,wide=?", (url, url))
    for i in range(3):
        ctx.migration.migrate(legacy, incremental=i > 0)
        with ctx.db.catalog_db() as conn:
            iid, fid = conn.execute(
                "SELECT ci.id,cs.id FROM catalog_items ci JOIN catalog_sources cs ON cs.item_id=ci.id "
                "WHERE ci.canonical_key='SSIS-406'"
            ).fetchone()
        assert fid not in (1, 200)
        assert c.get(url).content == original
        assert c.get(item(c, iid)["poster"]).is_success
        assert c.get("/api/user/photo/actor1.jpg").status_code == 404
        assert ctx.media_exp.resolve_photo_path("../" + filename) is None
        with ctx.db.user_db() as conn:
            assert conn.execute("SELECT wide FROM meta_override WHERE canonical_key='SSIS-406'").fetchone()[0] == url
        assert any(row["wide"] == url for row in ctx.backup.export_portable()["meta_overrides"])
        picks = [r for r in item(c, iid)["moments"] if r["kind"] == "pick"]
        assert len(picks) == 3
        found, = [r for r in picks if r["url"]]
        assert f"/pick/{fid}/" in found["url"]
        assert c.get(found["url"]).content == original
        assert len([r for r in picks if r["status"]=="unknown" and not r["url"]]) == 2
    assert picture.read_bytes() == original


def test_portable_backup_cannot_turn_a_changed_source_into_a_match(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "WAVE-447")
    sid, path = edition(api, tmp_path, iid, sample, "sample")
    snap(c,iid,sid)
    moment, = item(c, iid)["moments"]
    assert play(c, iid, moment)["ok"]
    snapshot = ctx.backup.export_portable()
    ctx.backup.import_portable(snapshot, mode="replace", dry_run=False)
    assert play(c, iid, moment)["ok"]
    path.write_bytes(sample[::-1])
    ctx.backup.import_portable(snapshot, mode="replace", dry_run=False)
    assert not play(c, iid, moment)["ok"]


def test_foreign_server_ids_are_not_remapped_by_their_number(api, tmp_path, sample):
    c, ctx = api
    iid = _catalog(ctx, "WAVE-348")
    sid, _ = edition(api, tmp_path, iid, sample, "sample")
    snap(c, iid, sid)
    foreign = ctx.backup.export_portable()
    row, = foreign["frame_picks"]
    row.update(source_ref="foreign", source_stamp="", file_revision="")
    ctx.backup.import_portable(foreign, mode="replace", dry_run=False)
    m, = item(c, iid)["moments"]
    assert m["status"] == "unknown" and not m["url"] and not m["source_id"]
    assert c.get(f"{PICKS}/pick/{sid}/{m['ms']}.jpg").status_code == 404


def test_stale_edit_never_overwrites_newer_rating_or_text_across_clients(api):
    from test_subscription_inventory import _source

    c, ctx = api
    key = "WAVE-443"
    iid = _catalog(ctx, key)
    _source(ctx, iid, "one")
    stars = f"/api/user/ratings/{iid}"
    other = f"/api/v1/ratings/{key}"
    assert c.put(stars, json={"score": 4, "previous_score": 0}).is_success
    assert c.put(other, json={"score": 3, "previous_score": 0}).status_code == 409
    assert c.put(other, json={"score": 4, "previous_score": 0}).is_success
    assert c.put(other, json={"score": 5, "previous_score": 4}).is_success
    assert c.delete(stars + "?previous_score=4").status_code == 409
    assert c.put(f"/api/v1/user/ratings/{key}", json={"score": 1, "previous_score": 4}).status_code == 409
    assert c.get(stars).json()["score"] == 5
    assert c.delete(stars + "?previous_score=5").is_success
    assert c.get(other).json()["score"] == 0
    # An older client can still submit the original payload.
    assert c.put(stars, json={"score": 2}).is_success
    n = f"/api/user/item/{iid}/comment"
    old = "原稿\n第二行"
    cid = c.post(n, json={"body": old}).json()["id"]
    here, there = f"{n}/{cid}", f"/api/v1/comments/{key}/{cid}"
    assert c.put(there, json={"body": "第一次更新", "previous_body": old}).is_success
    stale = c.put(here, json={"body": "随手新稿", "previous_body": old})
    assert stale.status_code == 409 and "no-store" in stale.headers["cache-control"]
    assert "新稿" not in stale.text and "第一次更新" not in stale.text
    assert c.request("DELETE", here, json={"previous_body": old}).status_code == 409
    assert c.request("DELETE", there, json={"previous_body": old}).status_code == 409
    assert c.post(MEM + "/search", json={"q": "第一次更新"}).json()["total"] == 1
    assert c.request("DELETE", here, json={"previous_body": "第一次更新"}).is_success
    assert c.put(there, json={"body": "后来的改动", "previous_body": "第一次更新"}).status_code == 409
    assert c.put(there, json={"body": "旧端"}).status_code == 404
    assert c.delete(there).is_success
    assert item(c, iid)["comment_count"] == 0


def test_two_simultaneous_edits_have_one_winner(api):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from server.domains.discovery import ConcurrentMemoryEdit

    _, ctx = api
    key = "WAVE-455"
    _catalog(ctx, key)
    cid = ctx.media_exp.add_comment(key, "原稿")["id"]
    barrier = Barrier(2, timeout=10)

    def compete(call):
        barrier.wait()
        try:
            return call()["ok"]
        except ConcurrentMemoryEdit:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        for actions in (
            [lambda: ctx.discovery.set_rating(key, 4, previous_score=0),
             lambda: ctx.discovery.set_rating(key, 5, previous_score=0)],
            [lambda: ctx.media_exp.update_comment(key, cid, "甲", previous_body="原稿"),
             lambda: ctx.media_exp.update_comment(key, cid, "乙", previous_body="原稿")],
        ):
            assert sorted(pool.map(compete, actions)) == [False, True]


def test_receipt_scope_and_portable_round_trip_including_first_frame_clip(api):
    from test_subscription_inventory import _source

    c, ctx = api
    key = "WAVE-909"
    iid = _catalog(ctx, key)
    _source(ctx, iid, "scene")
    url = f"/api/user/item/{iid}/comment"
    post = {"body": "光线", "client_id": secrets.token_hex(16)}
    original = c.post(url, json=post).json()
    assert c.post(url, json=post).json() == original
    assert c.post(url, json={**post, "body": "代替原稿"}).status_code == 409
    assert c.post(url, json={"body": "光线"}).json()["id"] != original["id"]
    assert item(c, iid)["comment_count"] == 2
    cid = ctx.discovery.create_collection("清晨")["id"]
    ctx.discovery.create_collection("刚建的清单")
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,?,5,'1999')", (key,))
        conn.execute("INSERT INTO collection_items(user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at) "
                     "VALUES(1,?,?,0,12053,'片头','2003')", (cid, key))
        conn.execute("INSERT INTO cover_override(user_id,kind,key,url,wide,updated_at) "
                     "VALUES(1,'actor','灯','/api/user/photo/abcdef12.jpg','/api/user/photo/abc12345.jpg','2018')")
    shelf = f"/api/user/collections/of/{iid}"
    assert not c.get(shelf).json()["ids"] and not item(c, iid)["collections"]
    assert c.put(shelf, json={"ids": [cid]}).json()["ids"] == [cid]
    assert len(item(c, iid)["collections"]) == 1
    assert not c.put(shelf, json={"ids": []}).json()["ids"]
    with ctx.db.user_db() as conn:
        assert tuple(conn.execute("SELECT start_ms,end_ms,note FROM collection_items").fetchone()) == (0, 12053, "片头")
    saved = c.get("/api/v1/backup/export").json()
    assert not saved["items"][0]["collections"] and len(saved["items"][0]["collection_entries"]) == 1
    assert not any(r.get("client_id") for r in saved["user_comments"])
    with ctx.db.user_db() as conn:
        conn.execute("DELETE FROM collections")
        conn.execute("DELETE FROM cover_override")
    for mode in ("replace", "merge"):
        assert c.post("/api/v1/backup/import", json={**saved, "mode": mode}).is_success
        again = ctx.backup.export_portable()
        assert again["collection_definitions"] == saved["collection_definitions"]
        assert again["items"][0]["collection_entries"] == saved["items"][0]["collection_entries"]
        assert again["cover_overrides"] == saved["cover_overrides"]
        assert again["items"][0]["rating_at"] == "1999"
        assert len(again["user_comments"]) == 2
        assert not item(c, iid)["collections"]
    assert c.post("/api/v1/backup/import", json={
        "items": [{"canonical_key": key, "collections": ["旧清单"]}], "mode": "replace", "tables": ["collections"],
    }).is_success
    assert ctx.backup.export_portable()["cover_overrides"] == saved["cover_overrides"]
    assert [f["name"] for f in item(c, iid)["collections"]] == ["旧清单"]


def test_edit_a_migrated_note_then_import_the_unchanged_source_again(api, tmp_path):
    from test_migration_v3_and_golden import _build_synthetic_legacy_dir
    c, ctx = api
    legacy = _build_synthetic_legacy_dir(tmp_path / "old")
    ctx.migration.migrate(legacy)
    record, = c.post(MEM + "/search", json={"q": "个人五星收藏"}).json()["items"]
    iid = record["item_id"]
    comment, = record["comments"]
    new = "重新看时喜欢上了开场"
    url = f"/api/user/item/{iid}/comment/{comment['id']}"
    assert c.put(url, json={"body": new, "previous_body": comment["body"]}).is_success
    for turn in range(2):
        if turn:
            ctx.backup.import_portable(ctx.backup.export_portable(), mode="replace")
        ctx.migration.migrate(legacy, incremental=True)
        assert [r["body"] for r in item(c, iid)["comments"]] == [new]
