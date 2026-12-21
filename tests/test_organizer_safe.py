"""Temporary libraries only. Real HTTP handlers, filesystem and SQLite."""
from pathlib import Path
import json
import os
from xml.etree import ElementTree as ET

import pytest
from PIL import Image
from server.db.connection import utc_now_iso
from server.scraper import organize_guard, organize_journal
from test_subscription_inventory import api

ORG = "/api/v1/organizer"
KEY = "test-organize"
ARGS = {"library_key": KEY}


def seed(ctx, tmp, grant=True):
    root = tmp / "media"
    root.mkdir()
    src = root / "rough.CD1.mp4"
    src.write_bytes(b"private-test-only")
    src.with_suffix(".zh.srt").write_text("local subtitle")
    art = ctx.settings.assets_dir / "stills" / "test.png"
    art.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (240, 310), (64, 87, 123)).save(art)
    now = utc_now_iso()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,read_only,writeback_enabled,created_at,updated_at) "
                   "VALUES(?,?,'local',?,0,?,?,?)", (KEY, "隔离测试片库", str(root), int(grant), now, now))
        iid = db.execute("INSERT INTO catalog_items(canonical_key,number,title,plot,actors_json,tags_json,poster_path,"
                         "fanart_path,extrafanart_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         ("QA-001", "QA-001", "山间与海 & 归途", "Test", '["A"]', '["travel"]',
                          str(art), str(art), json.dumps([str(art)]), now, now)).lastrowid
        db.execute("INSERT INTO actors(canonical_name,avatar_path,updated_at) VALUES('A',?,?)", (str(art), now))
        db.execute("INSERT INTO catalog_sources(item_id,library_key,provider,external_id,file_path,version_tags_json,"
                   "is_online,created_at,updated_at) VALUES(?,?,'local',?,?,?,1,?,?)",
                   (iid, KEY, "test-only-id", str(src), '["4K"]', now, now))
    return src


def policy(c, **opts):
    response = c.put(f"{ORG}/policies/{KEY}", json={"enabled": True, "mode": "keep", "write_nfo": True, **opts})
    assert response.status_code == 200, response.text


def preview(c, **opts):
    response = c.post(ORG+"/preview", json={**ARGS, **opts})
    assert response.status_code == 200, response.text
    return response.json()


def execute(c, p, **opts):
    return c.post(ORG+"/execute", json={**ARGS, "token": p["token"], **opts})


def undo(c, result):
    return c.post(ORG+"/batches/"+result["batch_id"]+"/rollback")


def test_readonly_even_for_preview_and_stale_grants(api, tmp_path, monkeypatch):
    c, ctx = api
    src = seed(ctx, tmp_path, False)
    policy(c, mode="move")
    with monkeypatch.context() as m:
        def no(*a, **kw):
            pytest.fail("preview attempted a filesystem mutation")
        for method in ("write_text", "write_bytes", "unlink", "mkdir", "rename", "replace", "touch"):
            m.setattr(Path, method, no)
        p = preview(c)
        assert not p["can_execute"]
    assert execute(c, p).status_code == 403
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET writeback_enabled=1")
    p = preview(c)
    assert p["can_execute"] and not src.with_suffix(".nfo").exists()
    assert c.post(ORG+"/execute", json=ARGS).status_code == 409
    assert execute(c, p, source_ids=[]).status_code == 409
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET read_only=1")
    assert execute(c, p).status_code == 403 and src.exists()


def test_stale_preview_busy_lock_and_outside_target(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c)
    p = preview(c)
    src.write_bytes(b"new movie")
    assert execute(c, p).status_code == 409
    policy(c, mode="move", target_root=str(tmp_path / "other"))
    assert not preview(c)["can_execute"] and not (tmp_path / "other").exists()
    policy(c, target_root="")
    ctx.organizer.playback_active = lambda: True
    assert not preview(c)["can_execute"]
    ctx.organizer.playback_active = lambda: False
    p = preview(c)
    with organize_guard.exclusive(ctx.db):
        assert execute(c, p).status_code == 409
    assert not src.with_suffix(".nfo").exists()


def test_metadata_only_images_and_user_change(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="move", write_images=True, avatars=True, thumb=True, stills=True)
    p = preview(c, metadata_only=True)
    assert p["items"][0]["action"] == "metadata"
    result = execute(c, p, metadata_only=True).json()
    assert result["ok"] and src.exists()
    nfo = src.with_suffix(".nfo")
    assert ET.parse(nfo).findtext("title") == "山间与海 & 归途"
    assert ET.parse(nfo).findtext("actor/name") == "A"
    for rel in ("rough.CD1-poster.jpg", "rough.CD1-fanart.jpg", "rough.CD1-thumb.jpg",
                "rough.CD1-extrafanart/fanart1.jpg", ".actors/A.jpg"):
        with Image.open(src.parent / rel) as im:
            assert im.format == "JPEG"
    assert not preview(c, metadata_only=True)["can_execute"]
    nfo.write_text("my edits")
    assert undo(c, result).status_code == 409 and nfo.read_text() == "my edits"
    assert src.with_name("rough.CD1-poster.jpg").exists()


def test_preserve_merge_force_round_trip(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    nfo = src.with_suffix(".nfo")
    original = b"<movie><title>edited</title><rating>9</rating><custom>mine</custom></movie>"
    nfo.write_bytes(original)
    policy(c)
    assert not preview(c)["can_execute"]
    policy(c, update_mode="merge")
    result = execute(c, preview(c)).json()
    assert result["ok"]
    movie = ET.parse(nfo)
    assert movie.findtext("title") == "edited" and movie.findtext("custom") == "mine"
    assert movie.findtext("plot") == "Test" and movie.findtext("rating") == "9"
    assert undo(c, result).json()["ok"] and nfo.read_bytes() == original
    policy(c, update_mode="force")
    p = preview(c)
    assert execute(c, p).status_code == 409 and nfo.read_bytes() == original
    result = execute(c, p, confirm_replace=True).json()
    assert result["ok"] and nfo.read_bytes() != original
    assert undo(c, result).json()["ok"] and nfo.read_bytes() == original


def test_conflict_and_compensation(api, tmp_path, monkeypatch):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="rename")
    dst = src.with_name("QA-001-4K-CD1.mp4")
    other = dst.with_suffix(".zh.srt")
    other.write_bytes(b"mine")
    assert not preview(c)["can_execute"] and src.exists()
    other.unlink()
    p = preview(c)
    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr(organize_journal, "_publish", fail)
    result = execute(c, p).json()
    assert not result["ok"] and not dst.exists()
    assert src.read_bytes() == b"private-test-only" and src.with_suffix(".zh.srt").exists()


def test_separate_metadata_dir_and_managed_edits(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, metadata_dir="metadata", subtitle_copy=True, update_mode="managed")
    assert execute(c, preview(c)).json()["ok"]
    out = src.parent / "metadata" / "QA-001" / "rough.CD1.nfo"
    assert out.exists() and out.with_suffix(".zh.srt").exists()
    assert not src.with_suffix(".nfo").exists()
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET title='new'")
    policy(c, metadata_dir="metadata", subtitle_copy=False, update_mode="managed")
    assert execute(c, preview(c)).json()["ok"]
    assert ET.parse(out).findtext("title") == "new"
    out.write_text("manual")
    assert not preview(c)["can_execute"] and out.read_text() == "manual"


def test_copy_and_recover_interruption(api, tmp_path, monkeypatch):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="copy")
    plan = preview(c)
    dst = Path(plan["items"][0]["dst_path"])
    result = execute(c, plan).json()
    assert result["ok"] and src.exists() and dst.read_bytes() == src.read_bytes()
    assert not os.path.samefile(src, dst)
    assert undo(c, result).json()["ok"] and src.exists() and not dst.exists()
    policy(c, mode="move")
    class Interrupted(BaseException):
        pass
    original = organize_journal._sync
    def interrupt(*_):
        raise Interrupted
    p = ctx.organizer.preview_batch(KEY, owner=1)
    with monkeypatch.context() as m:
        m.setattr(organize_journal, "_sync", interrupt)
        with pytest.raises(Interrupted):
            ctx.organizer.execute_batch(KEY, token=p["token"], owner=1)
    assert original is organize_journal._sync and not src.exists()
    batch = ctx.organizer.list_batches()[0]
    assert batch["pending_n"] == 1
    assert undo(c, batch).json()["ok"] and src.exists() and not dst.exists()



def test_draft_never_saves_or_executes_and_preset_beats_stale_form(api, tmp_path):
    c,ctx = api
    src = seed(ctx, tmp_path)
    form = {"enabled": True, "mode": "move", "preset": "actor_hierarchy",
            "template": "{number}/{number}{version_suffix}{disc_part}"}
    draft = preview(c, draft=form)
    assert not draft["can_execute"] and not draft["token"]
    assert not ctx.organizer.get_policy(KEY)["enabled"]
    assert Path(draft["items"][0]["dst_path"]) == src.parent / "A/QA-001/QA-001-4K-CD1.mp4"
    policy(c, **form)
    p = preview(c)
    assert p["items"][0]["dst_path"] == draft["items"][0]["dst_path"]
    assert execute(c, draft).status_code == 409
    assert src.exists()


def test_busy_download_nested_library_and_permission_loss(api, tmp_path, monkeypatch):
    c,ctx = api
    src = seed(ctx, tmp_path)
    policy(c)
    now = utc_now_iso()
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,created_at,updated_at)"
                   " VALUES(1,'fake-test','work','QA-001','test','test','running',?,?)", (now, now))
    assert not preview(c)["can_execute"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE download_tasks SET state='completed'")
    with monkeypatch.context() as m:
        m.setattr(organize_guard, "is_heavy_ffmpeg_busy", lambda: True)
        assert not preview(c)["can_execute"]
    result = execute(c, preview(c)).json()
    assert result["ok"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET writeback_enabled=0")
    assert undo(c, result).status_code == 403 and src.with_suffix(".nfo").exists()
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET writeback_enabled=1")
        db.execute("INSERT INTO libraries(library_key,name,provider,root_path,read_only,created_at,updated_at) "
                   "VALUES('nested','nested','local',?,1,?,?)",(str(src.parent / "private"),now,now))
    assert undo(c,result).json()["ok"]
    policy(c, mode="move", target_root="private")
    assert not preview(c)["can_execute"] and not (src.parent / "private").exists()


def test_selected_source_and_two_parts_reversal(api,tmp_path):
    c,ctx=api
    src=seed(ctx,tmp_path)
    second=src.with_name("rough.CD2.mp4")
    second.write_bytes(b"part2")
    now=utc_now_iso()
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO catalog_sources(item_id,library_key,provider,external_id,file_path,version_tags_json,"
                   "is_online,created_at,updated_at) SELECT item_id,library_key,'local','test-second',?,version_tags_json,"
                   "1,?,? FROM catalog_sources LIMIT 1",(str(second),now,now))
    policy(c,mode="move",write_images=True,avatars=True)
    p=preview(c)
    assert p["summary"]["ready"]==2
    one = execute(c,p,source_ids=[p["items"][1]["source_id"]]).json()
    assert one["ok"] and one["executed"]==1 and src.exists() and not second.exists()
    assert undo(c,one).json()["ok"] and second.exists()
    full=execute(c,preview(c)).json()
    assert full["ok"] and full["executed"]==2
    assert undo(c,full).json()["restored"]==2
    assert src.exists() and second.exists()


def test_preserve_suffix_when_long_and_no_second_archive(api,tmp_path):
    from server.scraper.organizer import render_target_relpath
    path=render_target_relpath("{number}/{title} {title}{version_suffix}{disc_part}",
                               number="A001", title="长"*130, version_tags=["4K"],src_path="xxx-CD2.mp4")
    assert len(path.name.encode())<=180 and path.name.endswith("-4K-CD2")
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c,mode="copy",conflict_policy="dedupe_suffix")
    result=execute(c,preview(c)).json()
    assert result["ok"] and not preview(c)["can_execute"]
    assert len(list(src.parent.rglob("*.mp4")))==2
    assert undo(c,result).json()["ok"]


def test_ambiguous_rollback_leaves_new_original_intact(api,tmp_path):
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c,mode="move")
    p=preview(c)
    dst=Path(p["items"][0]["dst_path"])
    result=execute(c,p).json()
    src.write_bytes(b"new-file-at-old-path")
    assert undo(c,result).status_code==409
    assert src.read_bytes()==b"new-file-at-old-path" and dst.read_bytes()==b"private-test-only"


def test_unauthorized_and_expired(api,tmp_path):
    from test_source_clues import viewer
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c)
    p=preview(c)
    who = viewer(c)
    assert c.post(ORG+"/execute",json={**ARGS,"token":p["token"]},headers=who).status_code==403
    assert c.get(ORG+"/policies",headers=who).status_code==403
    assert c.get(ORG+"/ledger",headers=who).status_code==403
    assert c.post(ORG+"/preview",json=ARGS,headers=who).status_code==403
    assert c.post(ORG+"/batches/test/rollback",headers=who).status_code==403
    assert execute(c,p,token="1."+p["token"].split(".")[1]).status_code==409
    assert not src.with_suffix(".nfo").exists()



def test_same_name_race_and_missing_mount(api,tmp_path,monkeypatch):
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c,mode="rename")
    p=preview(c)
    dst=Path(p["items"][0]["dst_path"])
    dst.write_bytes(b"foreign")
    result=execute(c,p)
    assert result.status_code==409
    assert dst.read_bytes()==b"foreign" and src.exists()
    dst.unlink()
    with monkeypatch.context() as m:
        m.setattr(organize_guard,"is_mount_read_only",lambda _:True)
        assert execute(c,p).status_code==403
    src.parent.rename(tmp_path/"detached")
    assert not preview(c)["can_execute"] and not src.parent.exists()


def test_fill_missing_metadata_for_correctly_named_file(api,tmp_path):
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c,mode="move",write_nfo=False)
    p=preview(c)
    result=execute(c,p).json()
    dst=Path(p["items"][0]["dst_path"])
    assert result["ok"] and not dst.with_suffix(".nfo").exists()
    original=dst.stat().st_ino
    policy(c,mode="move",write_nfo=True)
    p=preview(c)
    assert p["items"][0]["action"]=="metadata"
    assert p["summary"]["missing"]==1
    meta=execute(c,p).json()
    assert meta["ok"] and dst.with_suffix(".nfo").exists() and dst.stat().st_ino==original
    assert undo(c,meta).json()["ok"] and dst.exists()
    assert undo(c,result).json()["ok"] and src.exists()


def test_subfolder_and_paging(api,tmp_path):
    c,ctx=api
    src=seed(ctx,tmp_path)
    policy(c)
    assert not preview(c,folder="other")["items"]
    assert not preview(c,canonical_keys=["absent"])["items"]
    assert not preview(c,offset=1)["items"]
    assert c.post(ORG+"/preview", json={**ARGS,"folder":"../outside"}).status_code==409
    assert src.exists()


def test_reject_links_outside_library(api,tmp_path):
    import subprocess
    c,ctx=api
    src=seed(ctx,tmp_path)
    outside=tmp_path/"outside"
    outside.mkdir()
    junction=src.parent/"linked"
    if os.name=="nt":
        subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",
                        "New-Item -ItemType Junction -Path $env:QA_LINK -Target $env:QA_TARGET -ErrorAction Stop"],
                       env={**os.environ,"QA_LINK":str(junction),"QA_TARGET":str(outside)},check=True,capture_output=True)
    else:
        junction.symlink_to(outside,target_is_directory=True)
    policy(c,mode="move",target_root="linked")
    assert not preview(c)["can_execute"]
    assert not list(outside.iterdir()) and src.exists()


def test_auto_only_moves_the_new_verified_source(api, tmp_path):
    c, ctx = api
    old = seed(ctx, tmp_path)
    newer = old.with_name("new.CD2.mp4")
    newer.write_bytes(b"new-part")
    with ctx.db.catalog_db() as db:
        db.execute("INSERT INTO catalog_sources(item_id,library_key,provider,external_id,file_path,version_tags_json,"
                   "is_online,created_at,updated_at) SELECT item_id,library_key,'local','new-part',?,version_tags_json,"
                   "1,created_at,updated_at FROM catalog_sources LIMIT 1", (str(newer),))
    policy(c, mode="move", auto_on_tier0=True, write_nfo=False)
    job = dict(canonical_key="QA-001", library_key=KEY, file_path=str(newer), has_nfo=True)
    result = ctx.ingest_pipeline._run_stage1(job, {})
    assert result["organized"] and not newer.exists()
    assert old.is_file() and old.with_suffix(".zh.srt").is_file()
    assert undo(c, ctx.organizer.list_batches()[0]).json()["ok"]
    assert not ctx.ingest_pipeline._run_stage1(job, {})["organized"]
    assert old.is_file() and newer.is_file()


def test_auto_does_not_move_unidentified_or_triaged_file(api, tmp_path, monkeypatch):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="move", auto_on_tier0=True)
    job = dict(canonical_key="QA-001", library_key=KEY, file_path=str(src), has_nfo=False)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET title=number, poster_path='', content_type='jav'")
    monkeypatch.setattr(ctx.ingest_pipeline.scraper, "scrape_number", lambda *a, **kw: {"ok": False, "status": "triage"})
    result = ctx.ingest_pipeline._run_stage1(job, {})
    assert result["triage_routed"] and not result["organized"]
    assert src.exists() and not ctx.organizer.list_batches()


@pytest.mark.parametrize("user_edit", [False, True])
def test_copy_interruption_before_publication(api, tmp_path, monkeypatch, user_edit):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="copy", write_nfo=False)
    plan = ctx.organizer.preview_batch(KEY, owner=1)
    class PowerLoss(BaseException):
        pass

    def stop(_):
        raise PowerLoss

    with monkeypatch.context() as m:
        m.setattr(organize_journal.os, "fsync", stop)
        with pytest.raises(PowerLoss):
            ctx.organizer.execute_batch(KEY, token=plan["token"], owner=1)
    batch = ctx.organizer.list_batches()[0]
    assert batch["pending_n"] == 1
    partial, = src.parent.rglob(".avera-*.tmp")
    assert partial.read_bytes() == src.read_bytes()
    if user_edit:
        partial.write_bytes(b"my-own-file")
        assert undo(c, batch).status_code == 409
        assert partial.read_bytes() == b"my-own-file" and ctx.organizer.list_batches()[0]["pending_n"] == 1
    else:
        assert undo(c, batch).json()["ok"] and not partial.exists()
    assert src.read_bytes() == b"private-test-only"


def test_target_directory_changes_and_pending_download_block_execution(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c, mode="move", target_root="new-dir")
    plan = preview(c)
    (src.parent / "new-dir").mkdir()
    assert execute(c, plan).status_code == 409 and src.is_file()
    now = utc_now_iso()
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO download_tasks(user_id,task_id,work_key,canonical_key,provider,origin,state,created_at,updated_at)"
                   " VALUES(1,'test','work','QA-001','test','test','downloaded',?,?)", (now, now))
    assert not preview(c)["can_execute"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE download_tasks SET state='queued'")
    assert not preview(c)["can_execute"]


def test_organizer_mixed_names_and_overlapping_subtitle_prefix(api, tmp_path):
    c, ctx = api
    src = seed(ctx, tmp_path)
    other = src.with_suffix(".mkv")
    other.write_bytes(b"other-cut")
    policy(c)
    assert not preview(c)["can_execute"] and not src.with_suffix(".nfo").exists()
    other = other.rename(src.with_name(src.stem + ".extended.mkv"))
    sub = other.with_suffix(".zh.srt")
    sub.write_bytes(b"extended-only")
    policy(c, mode="move")
    p = preview(c)
    assert p["summary"]["sidecars"] == 1
    result = execute(c, p).json()
    assert result["ok"] and other.exists() and sub.read_bytes() == b"extended-only"
    assert undo(c, result).json()["ok"]


def test_same_admin_new_session_and_grant_revision_need_new_preview(api, tmp_path):
    from test_subscription_inventory import _login
    import secrets
    c, ctx = api
    src = seed(ctx, tmp_path)
    policy(c)
    plan = preview(c)
    password = secrets.token_urlsafe(27)
    ctx.auth.reset_password(1, password, revoke_sessions=False)
    c.headers.update(_login(c, {"username": "admin", "password": password}))
    assert execute(c, plan).status_code == 409
    plan = preview(c)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET updated_at='2099-01-01T00:00:00Z'")
    assert execute(c, plan).status_code == 409 and not src.with_suffix(".nfo").exists()
    assert execute(c, preview(c)).json()["ok"]


def test_export_fresh_local_provider_readback_has_no_private_fields(api, tmp_path):
    from server.providers.local_dir import parse_nfo_file
    c, ctx = api
    src = seed(ctx, tmp_path)
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_items SET original_title='Original', studio='海岸', director='B', series='航线', "
                   "release_date='2025-03-01', runtime_sec=5400")
    policy(c)
    result = execute(c, preview(c)).json()
    assert result["ok"]
    nfo = src.with_suffix(".nfo")
    assert {node.tag for node in ET.parse(nfo).getroot()} == {
        "num", "title", "originaltitle", "plot", "premiered", "studio", "director", "set", "runtime", "actor", "tag"
    }
    assert parse_nfo_file(nfo) == dict(number="QA-001", title="山间与海 & 归途", original_title="Original",
                                        plot="Test", actors=["A"], tags=["travel"], studio="海岸", series="航线",
                                        director="B", release_date="2025-03-01", runtime_sec=5400, publisher="", scores={})
    assert undo(c, result).json()["ok"] and not nfo.exists()
