"""The automatic winner must be the very same bytes that were scored, including after restart."""
from __future__ import annotations

from collections import Counter
import threading
import time

import pytest

from server.ai.subtitle_providers import SubtitleCandidate, sign_candidate_ref
from server.providers.base import upsert_catalog_item
from test_subscription_inventory import api


def transcript(label, *, short=False):
    # A valid sparse first scene and a complete, equally legible cut of the same film.
    frames = []
    for i in range(4 if short else 80):
        m, s = divmod(i * 15, 60)
        frames.append(f"{i+1}\n00:{m:02}:{s:02},000 --> 00:{m:02}:{s+4:02},000\n"
                      f"第{i+1}句，今天加班留在公司一起整理文件，窗外下着细雨。{label}\n")
    return "\n".join(frames).encode()


def candidate(which, *, provider="xunlei", name="FERRY-054.chs.srt"):
    return dict(provider=provider, name=name, ref=sign_candidate_ref(provider, {"cut": which}),
                score=82, lang_tag="chs", lang="简体中文", rank=0, score_kind="meta")


def setup(svc, monkeypatch, assets, candidates):
    monkeypatch.setattr(svc, "_item_meta", lambda ck: dict(number="FERRY-054", title="", runtime_sec=1200))
    monkeypatch.setattr(svc, "search_online", lambda **kw: dict(items=candidates))
    calls = Counter()

    def fetch(entry):
        k = entry["cut"]
        calls[k] += 1
        value = assets[k]
        if isinstance(value, Exception):
            raise value
        return value if calls[k] == 1 else transcript("第二次请求得到不同的文件", short=True)

    monkeypatch.setattr(svc.providers.get("xunlei"), "download", fetch)
    return calls


def test_one_film_auto_matches_manual_even_when_first_name_is_best(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    items = [candidate("short"), candidate("full", name="FERRY-054.繁体字幕.srt")]
    assets = {"short": transcript("开头", short=True), "full": transcript("完整版")}
    calls = setup(svc, monkeypatch, assets, items)
    checked = svc.score_candidates(items, canonical_key="FERRY-054")["items"]
    assert checked[0]["ref"] == items[1]["ref"]
    assert checked[0]["score"] > checked[1]["score"] and checked[1]["content"] <= 45
    calls.clear()
    winner = svc.auto_match_one("FERRY-054", min_score=75)
    assert winner["ok"]
    assert svc._find_cached_file(winner["subtitle_id"]).read_bytes() == assets["full"]
    assert winner["score"] == checked[0]["score"] and winner["score_kind"] == "full"
    assert calls == {"short": 1, "full": 1}


@pytest.mark.parametrize("bad", [b"", b"<html>503</html>", RuntimeError("provider not responding")])
def test_empty_broken_or_failed_body_cannot_win_on_metadata(api, monkeypatch, bad):
    _, ctx = api
    svc = ctx.subtitles
    items = [candidate("short"), candidate("bad")]
    setup(svc, monkeypatch, {"short": transcript("只在开头", short=True), "bad": bad}, items)
    res = svc.auto_match_one("FERRY-054", min_score=75)
    assert not res["ok"] and not res["saved"]
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM subtitle_owned WHERE canonical_key='FERRY-054'").fetchone()


def test_caretaker_stop_while_checking_prevents_further_download_and_save(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    stop = threading.Event()
    items = [candidate("one"), candidate("two")]
    calls = []
    def fetch(entry):
        calls.append(entry["cut"])
        stop.set()
        return transcript("已停止")

    setup(svc, monkeypatch, {}, items)
    monkeypatch.setattr(svc.providers.get("xunlei"), "download", fetch)
    result = svc.auto_match_one("FERRY-054", stop_event=stop)
    assert not result["ok"] and not result["saved"] and calls == ["one"]
    assert not list(svc.subtitles_dir.glob("*.srt"))


def test_automatic_does_not_turn_fallback_or_unchecked_candidates_into_success(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    skipped = candidate("not-checked")
    items = [candidate(str(i)) for i in range(14)] + [skipped]
    calls = setup(svc, monkeypatch, {str(i): b"not a subtitle" for i in range(14)}, items)
    assert not svc.auto_match_one("FERRY-054", min_score=30)["saved"]
    assert calls["not-checked"] == 0 and sum(calls.values()) <= 14


def test_cache_failure_or_interruption_removes_only_its_own_staging_file(api, monkeypatch):
    from pathlib import Path

    _, ctx = api
    svc = ctx.subtitles
    stored = svc._store_cached_subtitle(transcript("原稿"), canonical_key="FERRY-054")
    cache = svc.subtitles_dir
    original = cache / stored["stored_name"]
    before = set(cache.iterdir())

    def fail(tmp, target):
        assert Path(tmp).parent == cache and Path(tmp).is_file()
        raise OSError("storage full")

    with monkeypatch.context() as m:
        m.setattr("server.ai.subtitles.os.replace", fail)
        with pytest.raises(OSError):
            svc._store_cached_subtitle(transcript("未写完"), canonical_key="FERRY-054")
    assert set(cache.iterdir()) == before
    assert original.read_bytes() == transcript("原稿")
    with ctx.db.user_db() as db:
        assert db.execute("SELECT count(*) FROM subtitle_version").fetchone()[0] == 1


def test_commit_failure_does_not_leave_candidates_or_remove_reused_track(api, monkeypatch):
    from contextlib import contextmanager

    _, ctx = api
    svc = ctx.subtitles
    cache = svc.subtitles_dir
    svc._store_cached_subtitle(transcript("原稿"), canonical_key="FERRY-054")
    before = {p: p.read_bytes() for p in cache.iterdir() if p.is_file()}
    connect = ctx.db.user_db

    @contextmanager
    def fail_commit():
        with connect() as db:
            yield db
            raise OSError("cannot commit")

    with monkeypatch.context() as m:
        m.setattr(ctx.db, "user_db", fail_commit)
        for name in ("原稿", "不该留下的文件"):
            with pytest.raises(OSError):
                svc._store_cached_subtitle(transcript(name), canonical_key="FERRY-055", analysis_only=False)
            assert {p: p.read_bytes() for p in cache.iterdir() if p.is_file()} == before
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM subtitle_owned WHERE canonical_key='FERRY-055'").fetchone()


def test_restart_sweeps_only_own_stale_cache_files(api):
    import os
    from server.ai.subtitles import SubtitlePlotService

    _, ctx = api
    svc = ctx.subtitles
    cache = svc.subtitles_dir
    owned = cache / (".avera-sub-" + "0" * 32 + ".part")
    fresh = cache / (".avera-sub-" + "1" * 32 + ".part")
    unrelated = cache / "other.part"
    track = cache / ("0" * 24 + ".srt")
    outside = cache.parent / owned.name
    for path in (owned, unrelated, fresh, track, outside):
        path.write_bytes(b"test")
        if path != fresh:
            os.utime(path, (time.time() - 7200,) * 2)
    SubtitlePlotService(ctx.db, svc.llm, cache)
    assert not owned.exists()
    assert all(path.read_bytes() == b"test" for path in (fresh, unrelated, track, outside))


def test_only_score_signed_distinct_candidates_for_the_intended_film(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    unsigned = candidate("unsigned")
    unsigned["ref"] = unsigned["ref"].split(".")[0]
    foreign = candidate("foreign", name="FERRY-0547.chs.srt")
    valid = candidate("same")
    assets = {key: transcript(key) for key in ("unsigned", "foreign", "same")}
    calls = setup(svc, monkeypatch, assets, [unsigned, foreign, valid, valid])
    result = svc.auto_match_one("FERRY-054", min_score=60)
    assert result["saved"] and calls == {"same": 1}
    assert svc._find_cached_file(result["subtitle_id"]).read_bytes() == assets["same"]


def test_interruption_before_rename_removes_staging_and_progress(api):
    _, ctx = api
    svc = ctx.subtitles
    probes = []
    before = set(svc.subtitles_dir.iterdir())

    def check():
        probes.append(1)
        if any(svc.subtitles_dir.glob(".avera-sub-*.part")):
            raise InterruptedError

    with pytest.raises(InterruptedError):
        svc._store_cached_subtitle(transcript("临时"), canonical_key="FERRY-054", check_active=check)
    assert len(probes) == 2
    assert set(svc.subtitles_dir.iterdir()) == before
    with ctx.db.user_db() as db:
        assert not db.execute("SELECT 1 FROM subtitle_version").fetchone()


def test_automatic_pipeline_and_batch_match_manual_http_score(api):
    client, ctx = api
    svc = ctx.subtitles
    a, b = "FERRY-054", "FERRY-055"
    with ctx.db.catalog_db() as db:
        for key in (a, b):
            upsert_catalog_item(db, canonical_key=key, title="河岸的来信", number=key, runtime_sec=1200)
    assets = {"A": transcript("开头", short=True), "B": transcript("完整版")}
    requests = Counter()

    def search(query):
        # Searching with two spellings returns the same two provider records.
        # The request identity belongs to the cut, not the search string.
        prefix, digits = query.split("-")
        key = f"{prefix}-{digits.zfill(3)}"
        return [SubtitleCandidate(
            "xunlei", f"{key}.chs-{cut}.srt", "简体中文", "srt", ref_payload={"cut": cut, "key": key},
        ) for cut in ("A", "B")]

    def download(obj):
        ident = (obj["key"], obj["cut"])
        requests[ident] += 1
        if requests[ident] != 1:
            raise AssertionError("do not fetch the selected subtitle twice")
        return assets[obj["cut"]]

    for p in svc.providers.all():
        p.search = lambda query: []
    src = svc.providers.get("xunlei")
    src.search, src.download = search, download

    url = "/api/v1/subtitles/"
    found = client.get(url + "search", params={"canonical_key": a}).json()["items"]
    assert len(found) == 2
    assert found[0]["name"].endswith("A.srt") and found[0]["score_kind"] == "meta"
    scored = client.post(url + "score", json={"canonical_key": a, "items": found}).json()["items"]
    assert scored[0]["name"].endswith("B.srt") and scored[0]["detail"]["seg_hits"] == 10
    assert scored[0]["score"] >= 75 > scored[1]["score"]
    assert not list(svc.subtitles_dir.iterdir())

    requests.clear()
    result = ctx.ingest_pipeline._run_stage3({"canonical_key": a}, {})
    assert result["matched"]
    assert ctx.ingest_pipeline._run_stage3({"canonical_key": a}, {})["reason"] == "subtitle_already_present"
    tid = client.post(url + "auto", json={"canonical_keys": [b], "min_score": 75}).json()["task_id"]
    for _ in range(100):
        task = client.get(url + "auto/task", params={"id": tid}).json()
        if task["state"] == "done":
            break
        time.sleep(0.03)
    assert task["ok_count"] == 1 and task["done"] == 1
    receipt = task["results"][0]
    assert receipt["score_kind"] == "full" and receipt["score"] == scored[0]["score"]
    assert receipt["subtitle_id"] == result["subtitle_id"]
    assert requests == {(k, c): 1 for k in (a, b) for c in ("A", "B")}
    assert [f.read_bytes() for f in svc.subtitles_dir.iterdir()] == [assets["B"]]


def test_batch_fallback_checks_japanese_body_only_after_primary_fails(api, monkeypatch):
    _, ctx = api
    svc = ctx.subtitles
    checks = []
    sub = candidate("ja", provider="avsubtitles", name="FERRY-054.jpn.srt")
    sub.update(lang="日语", lang_tag="jpn")
    searched = []

    def search(*, canonical_key, provider_ids, **kwargs):
        searched.append(provider_ids)
        return {"items": [sub] if provider_ids == ["avsubtitles"] else [candidate("short")]}

    setup(svc, monkeypatch, {"short": transcript("片头", short=True)}, [])
    monkeypatch.setattr(svc, "search_online", search)

    def japanese(obj):
        checks.append(obj)
        return transcript("雨の降る日、私たちは一緒に手紙を読んでいます。")

    monkeypatch.setattr(svc.providers.get("avsubtitles"), "download", japanese)
    tid = svc.auto_create_task(["FERRY-054"], min_score=65)["task_id"]
    for _ in range(100):
        result = svc.auto_get_task(tid)
        if result["state"] == "done":
            break
        time.sleep(0.03)
    assert result["done"] == result["ok_count"] == 1
    assert result["results"][0]["provider"] == "avsubtitles"
    assert result["results"][0]["score_kind"] == "full"
    assert checks == [{"cut": "ja"}] and len(searched) == 2 and searched[1] == ["avsubtitles"]
    assert len(list(svc.subtitles_dir.iterdir())) == 1


@pytest.mark.parametrize("batch", [False, True])
def test_known_language_survives_default_when_the_provider_is_not_avsubtitles(api, monkeypatch, batch):
    _, ctx = api
    svc = ctx.subtitles
    sub = candidate("jp", name="FERRY-054.jpn.srt")
    sub.update(lang="日语", lang_tag="jpn")
    calls = setup(svc, monkeypatch, {"jp": transcript("雨の降る日、私たちは一緒に手紙を読んでいます。")}, [sub])
    if batch:
        tid = svc.auto_create_task(["FERRY-054"], min_score=60)["task_id"]
        for _ in range(100):
            task = svc.auto_get_task(tid)
            if task["state"] == "done":
                break
            time.sleep(.03)
        assert task["ok_count"] == 1
    else:
        assert svc.auto_match_one("FERRY-054", min_score=60)["saved"]
    assert calls == {"jp": 1}
    with ctx.db.user_db() as db:
        assert db.execute("SELECT filename FROM subtitle_version WHERE canonical_key='FERRY-054'").fetchone()[0] == "FERRY-054.jpn.srt"
