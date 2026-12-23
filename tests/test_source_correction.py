"""End-to-end corrections against isolated catalog/user databases and synthetic media."""
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from PIL import Image

from server.api.v1 import groups_router
from server.domains import creator_batches
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_cn_western_metadata_engine import _library
from test_subscription_inventory import _catalog, _login, _source, api

FOLDER = "[推广] 海风日记 2026 合集【解压说明】"


def url(sid, suffix="context"):
    return f"/api/v1/catalog/sources/{sid}/correction-{suffix}"


def undo_url(op):
    return f"/api/v1/catalog/corrections/{op}/undo"


def ok(resp):
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"]
    return data


def preview(client, sid, term="", **kwargs):
    return ok(client.post(url(sid, "preview"), json=dict(term=term, **kwargs)))


def request(view, action="set_creator", **kwargs):
    return dict(action=action, source_version=view["source_version"], item_stamp=view["item_stamp"], **kwargs)


def actor(c, name, kind="cn_selfie", aliases=(), handle=""):
    return c.execute("INSERT INTO actors(canonical_name,creator_kind,aliases_json,social_handle,updated_at) "
                     "VALUES(?,?,?,?,'')", (name, kind, json.dumps(aliases), handle)).lastrowid


def credits(c, iid, *ids, locks=()):
    c.execute("DELETE FROM item_actors WHERE item_id=?", (iid,))
    c.executemany("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", [(iid, aid) for aid in ids])
    names = [c.execute("SELECT canonical_name FROM actors WHERE id=?", (aid,)).fetchone()[0] for aid in ids]
    c.execute("UPDATE catalog_items SET actors_json=?,locked_fields_json=? WHERE id=?",
              (json.dumps(names), json.dumps(locks), iid))


def state(ctx):
    with ctx.db.catalog_db() as c:
        return ([tuple(r) for r in c.execute("SELECT id,actors_json,locked_fields_json FROM catalog_items ORDER BY id")],
                [tuple(r) for r in c.execute("SELECT item_id,actor_id FROM item_actors ORDER BY item_id,rowid")])


def test_move_last_file_preserves_original_records_rescan_and_exact_undo(api, tmp_path, monkeypatch):
    client, ctx = api
    root = tmp_path / "synthetic"
    root.mkdir()
    file = root / "REAL-451.mp4"
    file.write_bytes(b"original")
    assert ctx.local_provider.scan_library("sample", root)["scanned"] == 1
    with ctx.db.catalog_db() as c:
        sid, original, info = c.execute("SELECT id,item_id,media_info_json FROM catalog_sources").fetchone()
    dest = _catalog(ctx, "WAIT-301")
    other = _source(ctx, dest, "existing", library="second")
    third = _catalog(ctx, "TEST-991")
    with ctx.db.user_db() as u:
        u.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,'REAL-451',5,'')")
    view = preview(client, sid, "wait301")
    assert view["parsed_number"] == "WAIT-301" and not view["can_create_creator"]["allowed"]
    hit, = view["work_candidates"]
    assert hit["item_id"] == dest and hit["source_count"] == 1 and "原作品" in hit["impact_text"]
    assert "siblings" not in view
    post = url(sid, "apply")
    first = ok(client.post(post, json=request(view, "move_to_work", target_item_id=dest)))
    assert first["target_url"] == f"/item/{dest}"
    with ctx.db.catalog_db() as c:
        moved = c.execute("SELECT media_info_json FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0]
        assert json.loads(moved)["manual_assignment"] == {"from": original, "origin": "REAL-451", "to": dest}
        assert c.execute("SELECT count(*) FROM catalog_sources WHERE item_id=?", (original,)).fetchone()[0] == 0
    assert client.get(f"/api/user/item/{original}").json()["my_rating"] == 5
    ok(client.post(undo_url(first["op_id"])))
    assert client.post(undo_url(first["op_id"])).status_code == 409
    with ctx.db.catalog_db() as c:
        assert tuple(c.execute("SELECT item_id,media_info_json FROM catalog_sources WHERE id=?", (sid,)).fetchone()) == (
            original, info)
        assert c.execute("SELECT item_id FROM catalog_sources WHERE id=?", (other,)).fetchone()[0] == dest

    def move(target):
        return ok(client.post(post, json=request(preview(client, sid), "move_to_work", target_item_id=target)))

    second = move(dest)
    third_move = move(third)
    assert client.post(undo_url(second["op_id"])).status_code == 409
    ok(client.post(undo_url(third_move["op_id"])))
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT media_info_json FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0] == moved
    # A later scan preserves the link but advances updated_at, part of the strict undo fingerprint.
    last = move(third)
    monkeypatch.setattr("server.providers.local_dir.utc_now_iso", lambda: "2031-01-01T00:00:00Z")
    ctx.local_provider.scan_library("sample", root)
    source = ok(client.get(url(sid)))["source"]
    assert source["item_id"] == third and source["manual_assigned"]
    assert client.post(undo_url(last["op_id"])).status_code == 409
    assert file.read_bytes() == b"original" and client.get(f"/api/user/item/{original}").json()["my_rating"] == 5
    file.write_bytes(b"replacement of different size")
    ctx.local_provider.scan_library("sample", root)
    assert not ok(client.get(url(sid)))["source"]["manual_assigned"]


def batch(ctx, count, *, mixed=False):
    ids, sids = [], []
    with ctx.db.catalog_db() as c:
        old = actor(c, "推广")
        guest = actor(c, "合作者")
        target = actor(c, "海风日记", aliases=["海边小记"], handle="@sea_notes")
        for n in range(count):
            iid = upsert_catalog_item(c, canonical_key=f"NONSTD-{n}", title=f"片段{n}", content_type="cn_selfie")
            ids.append(iid)
            if mixed and n == 2:
                credits(c, iid, old, guest, locks=["title"])
            elif mixed and n in {0, 1}:
                credits(c, iid, guest)
            else:
                credits(c, iid, old, locks=["actors_json"] if mixed and n == 3 else [])
            rel = f"{FOLDER}/{n+1:02d}.mp4"
            sids.append(upsert_catalog_source(c, item_id=iid, provider="local", library_key="sample",
                                              file_path=f"/synthetic/{rel}", rel_path=rel))
        if mixed:
            rel = f"{FOLDER}/18.mp4"
            upsert_catalog_source(c, item_id=ids[-1], provider="local", library_key="sample",
                                  file_path=f"/synthetic/{rel}", rel_path=rel)
    return ids, sids, old, target, guest


def test_mixed_18_files_deduplicated_and_undo_with_collaborators(api):
    client, ctx = api
    ids, sids, old, target, guest = batch(ctx, 17, mixed=True)
    sid = sids[2]
    before = state(ctx)
    data = ok(client.get(url(sid)))
    assert data["suggested_term"] == "海风日记"
    assert data["source"]["file_name"] == "03.mp4" and data["source"]["folder_name"] == FOLDER
    assert data["siblings_summary"] == dict(total_other_files=17, distinct_other_items=16,
                                            has_mixed_creators=True, folder_label=FOLDER)
    assert [p["id"] for p in data["current_creators"]] == [old, guest]
    view = preview(client, sid, "海边小记", replace_creator_id=old, include_siblings=True)
    assert view["creator_candidates"][0]["creator_id"] == target
    assert "推广" in view["creator_candidates"][0]["impact_text"]
    assert not view["can_create_creator"]["allowed"] and not view["parsed_number"]
    assert not view["can_save_folder_rule"] and len(view["siblings"]) == 17
    assert sum(s["protected"] for s in view["siblings"]) == 3
    assert preview(client, sids[-1])["multi_version_warning"]
    extra = [s for s in view["siblings"] if s["item_id"] not in ids[:2]]
    body = request(view, target_creator_id=target, replace_creator_id=old,
                   extra_item_ids=[s["item_id"] for s in extra] + [ids[2], ids[4]],
                   extra_item_stamps={str(s["item_id"]): s["item_stamp"] for s in extra})
    with ctx.db.catalog_db() as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='source_correction_ops'").fetchone()
    assert client.post(url(sid, "apply"), json=dict(body, save_folder_rule=True, extra_item_ids=ids,
                                                   extra_item_stamps={})).status_code == 409
    assert state(ctx) == before
    result = ok(client.post(url(sid, "apply"), json=body))
    assert (result["changed_items"], result["unselected_items"], result["protected_items"]) == (13, 2, 2)
    assert result["receipt_text"] == "已修改 13 部作品，另 2 部未选，2 部受保护"
    after = state(ctx)
    assert json.loads(after[0][2][1]) == ["合作者", "海风日记"]
    assert json.loads(after[0][2][2]) == ["title", "actors"]
    assert (ids[2], guest) in after[1] and (ids[2], old) not in after[1]
    assert all(after[0][n] == before[0][n] for n in (0, 1, 3, 16))
    with ctx.db.catalog_db() as c:
        assert "海风日记" in c.execute("SELECT actors_text FROM catalog_fts WHERE rowid=?", (ids[2],)).fetchone()[0]
    ok(client.post(undo_url(result["op_id"])))
    assert state(ctx) == before


def test_creator_readonly_rescan_manual_name_and_rule(api, tmp_path):
    client, ctx = api
    root = tmp_path / "media"
    _library(ctx.db, root, "cn_selfie")
    folder = root / "HarborStation"
    folder.mkdir()
    video = folder / "03.mp4"
    video.write_bytes(b"synthetic video")
    with ctx.db.catalog_db() as c:
        old = actor(c, "HarborStation")
    ctx.local_provider.scan_library("library", root)
    with ctx.db.catalog_db() as c:
        sid, iid = c.execute("SELECT id,item_id FROM catalog_sources").fetchone()
        credits(c, iid, old)
    before = state(ctx)
    def disk():
        return [(p.name, p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()]
    unchanged = disk()
    view = preview(client, sid, " 海风日记 ")
    assert view["can_save_folder_rule"] and view["can_create_creator"]["allowed"]
    result = ok(client.post(url(sid, "apply"), json=request(view, create_creator_name=" 海风日记 ",
                                                           save_folder_rule=True)))
    assert disk() == unchanged
    with ctx.db.catalog_db() as c:
        rule = c.execute("SELECT actor_id FROM creator_exact_rules WHERE package=?", (view["folder_package_key"],)).fetchone()
        assert tuple(c.execute("SELECT creator_kind,profile_source,locked_fields_json FROM actors WHERE id=?",
                               (rule[0],)).fetchone()) == ("cn_selfie", "manual", '["canonical_name"]')
    ctx.local_provider.scan_library("library", root)
    with ctx.db.catalog_db() as c:
        creator_batches.apply_rules(c, "library", ctx.creators)
        assert not ctx.creators._bind_creator_to_item(c, iid, old, "HarborStation", "")
        assert [r[0] for r in c.execute("SELECT actor_id FROM item_actors WHERE item_id=?", (iid,))] == [rule[0]]
    assert json.loads(state(ctx)[0][0][1]) == ["海风日记"]
    ok(client.post(undo_url(result["op_id"])))
    with ctx.db.catalog_db() as c:
        assert not c.execute("SELECT 1 FROM creator_exact_rules").fetchone()
    assert state(ctx) == before and disk() == unchanged


def job(ctx, sid, iid):
    with ctx.db.user_db() as u:
        u.execute("INSERT INTO local_copy_jobs(job_id,identity,user_id,item_id,source_id,target_key,choice,"
                  "label,title,target_name,state,created_at,updated_at) "
                  "VALUES('job','job',1,?,?,'','','','','','copying','','')", (iid, sid))


def test_stale_replacement_active_copy_and_concurrent_moves(api):
    client, ctx = api
    iid = _catalog(ctx, "REAL-451")
    sid = _source(ctx, iid, "original")
    targets = [_catalog(ctx, key) for key in ("NEW-111", "NEW-222")]
    post = url(sid, "apply")
    body = request(preview(client, sid), "move_to_work", target_item_id=targets[0])
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET file_size=100 WHERE id=?", (sid,))
    assert client.post(post, json=body).status_code == 409
    view = preview(client, sid)
    body = request(view, "move_to_work", target_item_id=targets[0])
    job(ctx, sid, iid)
    blocked = client.post(post, json=body)
    assert blocked.status_code == 409 and "正在保存到本地库" in blocked.text
    with ctx.db.user_db() as u:
        u.execute("UPDATE local_copy_jobs SET state='done'")
    barrier = Barrier(2)

    def race(dest):
        barrier.wait(timeout=10)
        return client.post(post, json=dict(body, target_item_id=dest))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, targets))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner, = [ok(r) for r in results if r.is_success]
    with ctx.db.user_db() as u:
        u.execute("UPDATE local_copy_jobs SET state='queued',local_source_id=source_id,source_id=9999")
    assert client.post(undo_url(winner["op_id"])).status_code == 409
    with ctx.db.user_db() as u:
        u.execute("UPDATE local_copy_jobs SET state='done'")
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET oshash='replaced' WHERE id=?", (sid,))
    assert client.post(undo_url(winner["op_id"])).status_code == 409
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT count(*) FROM source_correction_ops WHERE undone_at IS NULL").fetchone()[0] == 1


def test_private_and_library_isolation_and_admin_only(api, monkeypatch):
    client, ctx = api
    ids, sids, old, target, guest = batch(ctx, 3)
    other = _catalog(ctx, "HIDDEN-991")
    other_sid = _source(ctx, other, "other", library="elsewhere")
    poster = ctx.settings.assets_dir / "fixture.jpg"
    Image.new("RGB", (12, 12), "blue").save(poster)
    with ctx.db.catalog_db() as c:
        credits(c, ids[-1], guest)
        gid = c.execute("INSERT INTO smart_groups(group_key,name,visibility_mode,created_at,updated_at) "
                        "VALUES('private','private','private','','')").lastrowid
        c.execute("INSERT INTO group_members(group_id,item_id) VALUES(?,?)", (gid, ids[-1]))
        c.execute("UPDATE catalog_items SET poster_path=? WHERE id=?", (str(poster), ids[1]))
    sid = sids[0]
    visitor = dict(username="observer", password=secrets.token_urlsafe(18))
    assert client.post("/api/v1/users", json=visitor).is_success
    headers = _login(client, visitor)
    assert client.get(url(sid), headers=headers).status_code == 403
    assert client.post(url(sid, "preview"), json={"term": ""}, headers=headers).status_code == 403
    assert client.post(undo_url(1), headers=headers).status_code == 403
    monkeypatch.setattr(groups_router, "resolve_allowed_library_keys", lambda *_: {"sample"})
    with monkeypatch.context() as guard:
        guard.setattr(ctx, "resolve_local_media_path", lambda *_: pytest.fail("preview probed a file"))
        view = preview(client, sid, "合作者", include_siblings=True)
    assert view["creator_candidates"] == [] and not view["can_save_folder_rule"]
    assert len(view["siblings"]) == 1 and "sig=" in view["siblings"][0]["poster_url"]
    assert client.get(view["siblings"][0]["poster_url"]).content == poster.read_bytes()
    assert ok(client.get(url(sid)))["siblings_summary"]["total_other_files"] == 1
    assert preview(client, sid, "HIDDEN-991")["work_candidates"] == []
    assert preview(client, sid, "片段2")["work_candidates"] == []
    body = request(view, target_creator_id=target)
    assert client.post(url(sid, "apply"), json=body, headers=headers).status_code == 403
    assert client.post(url(sid, "apply"), json=request(view, target_creator_id=guest)).status_code == 409
    for hidden_sid, dest in ((sids[-1], ids[-1]), (other_sid, other)):
        assert client.get(url(hidden_sid)).status_code == 409
        assert client.post(url(hidden_sid, "preview"), json={"term": "test"}).status_code == 409
        assert client.post(url(hidden_sid, "apply"), json=body).status_code == 409
        move = request(view, "move_to_work", target_item_id=dest)
        assert client.post(url(sid, "apply"), json=move).status_code == 409
        assert client.post(url(sid, "apply"), json=dict(body, extra_item_ids=[dest])).status_code == 409
    result = ok(client.post(url(sid, "apply"), json=body))
    monkeypatch.setattr(groups_router, "resolve_allowed_library_keys", lambda *_: set())
    assert client.post(undo_url(result["op_id"])).status_code == 409


def test_batch_guards_aliases_exact_rules_and_stale_undo(api):
    client, ctx = api
    ids, sids, old, target, guest = batch(ctx, 3)
    sid = sids[0]
    post = url(sid, "apply")
    with ctx.db.catalog_db() as c:
        actor(c, "同名演员", "jav_actor", ["另一别名"])
    for term in ("@sea_notes", "sea_notes", "海边小记", "海风日记", "另一别名", "同名演员", FOLDER, "  "):
        view = preview(client, sid, term)
        assert not view["can_create_creator"]["allowed"]
        assert client.post(post, json=request(view, create_creator_name=term)).status_code == 409
    view = preview(client, sid, "sea_notes", include_siblings=True)
    assert view["creator_candidates"][0]["creator_id"] == target
    assert view["can_save_folder_rule"]
    before = state(ctx)
    stamps = {str(s["item_id"]): s["item_stamp"] for s in view["siblings"]}
    body = request(view, target_creator_id=target, extra_item_ids=ids[1:], extra_item_stamps=stamps)
    assert client.post(post, json=dict(body, extra_item_ids=[], save_folder_rule=True)).status_code == 409
    assert client.post(post, json=dict(body, extra_item_stamps={str(ids[1]): "stale"})).status_code == 409
    with ctx.db.catalog_db() as c:
        c.execute("INSERT INTO creator_exact_rules VALUES(?,'earlier',?,'','')", (view["folder_package_key"], old))
    assert not preview(client, sid)["can_save_folder_rule"]
    assert client.post(post, json=dict(body, save_folder_rule=True)).status_code == 409
    assert state(ctx) == before
    result = ok(client.post(post, json=body))
    assert client.post(post, json=body).status_code == 409
    with ctx.db.catalog_db() as c:
        credits(c, ids[-1], guest)
    after = state(ctx)
    assert client.post(undo_url(result["op_id"])).status_code == 409
    assert state(ctx) == after
