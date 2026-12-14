"""A mixed library must grow without opening any remote footage in the background."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

import pytest

from server.providers.base import upsert_catalog_source
from test_subscription_inventory import _catalog, _item, _login, api


def library(c, root: Path, key: str, *, cloud=False):
    root.mkdir(exist_ok=True)
    assert c.post("/api/v1/libraries", json={
        "library_key": key, "provider": "local", "root_path": str(root), "is_cloud_mount": cloud,
        "name": key, "read_only": True,
    }).is_success


def test_explicit_version_wait_is_per_file_and_per_account(api, tmp_path):
    c, ctx = api
    ck = "SAMPLE-612"
    library(c, tmp_path / "shared", "shared")
    library(c, tmp_path / "private", "private")
    library(c, tmp_path / "mounted", "mounted", cloud=True)
    creds = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert c.post("/api/v1/users", json={**creds, "allowed_library_ids": ["shared"]}).is_success
    other = _login(c, creds)
    payload = {"items": [{"number": ck, "ingest_note": "私密线索"}]}
    assert c.post("/api/v1/pool/import-batch", json=payload).is_success
    assert c.post("/api/v1/pool/import-batch", headers=other, json={"items": [{"number": ck}]}).is_success
    row, plain = _item(c, ck), _item(c, ck, headers=other)
    url = f"/api/v1/pool/items/{row['id']}/target"
    target = {"require_local": True, "min_resolution": 1080, "subtitled": True}
    assert c.put(url, json={"target": target}, headers=other).status_code == 409
    assert c.put(url, json={"target": target}).json()["state"] == "wanted"
    assert c.put(url, json={"target": {"min_resolution": 75}}).status_code == 422
    assert c.post(f"/api/v1/pool/items/{plain['id']}/decide", headers=other, json={"decision": "want"}).is_success
    assert ck not in ctx.sniffer.build_wanted_rss(user_id=1)
    iid = _catalog(ctx, ck)

    def add(key, name, *, size=240000, stream=None, tags=(), online=True, width=0):
        with ctx.db.catalog_db() as db:
            return upsert_catalog_source(
                db, item_id=iid, provider="local" if stream is None else "strm",
                file_path=str(tmp_path / key / name), library_key=key, file_size=size,
                version_tags=list(tags), stream_ref=stream or "", is_strm=stream is not None,
                is_online=online, video_width=width, video_height=width * 9 // 16,
            )

    both = ["4K", "中字"]
    add("shared", "A.strm", size=0, stream="", tags=both, online=False)
    assert not _item(c, ck)["owned"]
    add("shared", "A.strm", size=0, stream="https://video.invalid/demo", tags=both)
    assert _item(c, ck, headers=other)["state"] == "fulfilled"
    assert "私密线索" not in str(_item(c, ck, headers=other))
    add("mounted", "high.mp4", tags=both)
    assert _item(c, ck)["state"] == "wanted" and not _item(c, ck)["has_local"]
    add("private", "low.mp4", tags=both, width=1280)
    add("private", "high.mp4", tags=["4K"])
    add("private", "zero.mp4", size=0, tags=both)
    state = _item(c, ck)
    assert state["has_local"] and state["state"] == "wanted" and not state["target_met"]
    assert state["wait_target"] == target
    assert not state["matched_source_id"]
    saved = add("private", "exact.mp4", tags=["1080P", "中字"])
    assert ctx.pool.reconcile_fulfilled(canonical_key=ck) == 1
    for online in [False, True, True]:
        add("private", "exact.mp4", tags=["1080P", "中字"], online=online)
        assert ctx.pool.reconcile_fulfilled(canonical_key=ck) == 0
        result = _item(c, ck)
        assert result["state"] == "fulfilled" and result["target_online"] is online
        assert result["matched_source_id"] == saved and result["matched_item_id"] == iid
        assert not _item(c, ck, headers=other)["has_local"]
    assert c.put(url, json={"target": None}).is_success
    assert _item(c, ck)["wait_target"] is None


def test_local_sidecar_without_fetching_link_and_mixed_warmup(api, tmp_path, monkeypatch):
    c, ctx = api
    ck = "STUDY-273"
    labels, mounted, local = (tmp_path / d for d in ("labels", "mounted", "local"))
    for name, path in (("labels", labels), ("mounted", mounted), ("local", local)):
        library(c, path, name, cloud=name=="mounted")
    placeholder = labels / (ck + ".strm")
    placeholder.write_text("https://video.invalid/source.mp4", encoding="utf8")
    subtitle = labels / (ck + ".zh.srt")
    subtitle.write_text("1\n00:00:00,100 --> 00:00:01,000\n示例字幕\n", encoding="utf8")
    (labels / (ck+"0.zh.srt")).write_bytes(b"unrelated")
    remote = mounted / (ck + ".mp4")
    remote.write_bytes(b"x" * 250000)
    ctx.local_provider.scan_library("labels", labels)
    ctx.local_provider.scan_library("mounted", mounted, is_cloud_mount=True)
    pipeline = ctx.ingest_pipeline
    captured = []
    def frame(path, *args, **kwargs):
        captured.append(Path(path))
        return None
    monkeypatch.setattr("server.media.fingerprint.extract_smart_frame_poster", frame)
    monkeypatch.setattr(pipeline.subtitles, "extract_embedded_subtitle", frame)
    monkeypatch.setattr(pipeline, "perceptual_dedup", None)
    job = {"canonical_key": ck, "library_key": "mounted", "file_path": str(remote)}
    assert [Path(s["path"]) for s in pipeline.subtitles.discover_subtitles(ck)] == [subtitle]
    assert pipeline._run_stage2(job, {})["cloud_guarded"] and not captured
    assert not ctx.media_exp.get_highlights(ck)["pending"]
    physical = local / (ck + ".mp4")
    physical.write_bytes(b"y" * 64000)
    ctx.local_provider.scan_library("local", local)
    assert not pipeline._run_stage2(job, {})["cloud_guarded"]
    assert captured == [physical]
    assert Path(ctx.media_exp._pick_source_for_item(ck)["file_path"]) == physical
    with ctx.db.catalog_db() as db:
        link_id = db.execute("SELECT id FROM catalog_sources WHERE is_strm=1").fetchone()[0]
    assert not ctx.media_exp.get_preview_meta(ck, source_id=link_id)["ok"]
    assert not ctx.media_exp.snap_highlight(ck, source_id=link_id)["ok"]
    assert not ctx.media_exp.get_preview_meta("OTHER-273", source_id=link_id)["ok"]


def test_nested_mount_excluded_and_local_incremental_loss(api, tmp_path, monkeypatch):
    c, ctx = api
    main, cloud = tmp_path / "main", tmp_path / "main" / "nested"
    library(c, main, "main")
    library(c, cloud, "nested", cloud=True)
    (cloud / "OTHER-271.mp4").write_bytes(b"remote")
    local_file = main / "STUDY-270.mp4"
    local_file.write_bytes(b"local")
    scan = ctx.local_provider.scan_library
    observed, previous = [], os.scandir
    def traced(path):
        observed.append(Path(path))
        return previous(path)
    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", traced)
        first = scan("main", main)
        second = scan("main", main, prev_dir_mtimes=first["dir_mtimes"])
        assert first["scanned"] == 1 and second["marked_offline"] == 0
        local_file.unlink()
        assert scan("main", main, prev_dir_mtimes=first["dir_mtimes"])["marked_offline"] == 1
        assert cloud not in observed
        with pytest.raises(PermissionError):
            scan("main", main, subpath="nested")
