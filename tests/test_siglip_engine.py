"""Hardware selection, safe opt-in weights, and compatible single-picture recall."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import struct
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

np = pytest.importorskip("numpy")

from server.ai import siglip_engine as se
from server.ai import siglip_models as sm
from server.ai import still_index
from server.ai.retrieval import _match_vectors, _still_words
from server.media.image_proxy import b64url_encode
from test_still_exploration import film, groups
from test_subscription_inventory import _login, api

ENGINE = "/api/user/vision/engine"
GIB = 1024 ** 3


def _capable(monkeypatch):
    monkeypatch.setattr(se, "_providers", lambda: (("CPUExecutionProvider",), True))
    monkeypatch.setattr(se, "_capacity", lambda: (8*GIB, 6*GIB, 4))


def test_capacity_respects_containers_and_drivers(monkeypatch, tmp_path):
    _capable(monkeypatch)
    (tmp_path / "memory.max").write_text(str(3*GIB))
    (tmp_path / "memory.current").write_text(str(2*GIB))
    (tmp_path / "cpu.max").write_text("250000 100000")
    got = se._limits(16*GIB, 10*GIB, 8, tmp_path)
    assert got == (3*GIB, GIB, 2)
    monkeypatch.setattr(se, "_capacity", lambda: got)
    assert se.detect_hardware()["best_tier"] == se.FALLBACK
    assert "空闲" in se.detect_hardware()["reason"]
    monkeypatch.setattr(se, "_capacity", lambda: (2*GIB, 2*GIB, 2))
    assert "内存上限" in se.detect_hardware()["reason"]
    _capable(monkeypatch)
    assert se.detect_hardware()["tiers"] == ["cpu"]
    monkeypatch.setattr(se.platform, "system", lambda: "Windows")
    monkeypatch.setattr(se, "_providers", lambda: (("DmlExecutionProvider", "CPUExecutionProvider"), True))
    assert se.detect_hardware()["tiers"] == ["dml", "cpu"]
    monkeypatch.setattr(se, "_providers", lambda: (("CPUExecutionProvider",), False))
    assert not se.detect_hardware()["tiers"]


def _samples(monkeypatch):
    data = {Path(name).name: (b"ok" + bytes([i])) for i, (name, *_) in enumerate(sm.MODEL_FILES)}
    manifest = tuple((n, len(b), hashlib.sha256(b).hexdigest()) for n, b in data.items())
    monkeypatch.setattr(sm, "MODEL_FILES", manifest)
    monkeypatch.setattr(sm, "TOTAL", sum(map(len, data.values())))
    return data


def finish(store):
    store._worker.join(5)
    assert not store._worker.is_alive() and not store.progress["downloading"]
    assert not list(store.root.glob(".avera-install-*"))


def test_download_is_explicit_admin_only_verified_and_does_not_remove_library(api, monkeypatch):
    c, ctx = api
    _capable(monkeypatch)
    samples = _samples(monkeypatch)
    store = ctx.vision.local_encoder.store
    calls = []

    def serve(req):
        assert req.method == "GET" and sm.REVISION in req.url.path
        calls.append(req.url.host)
        return httpx.Response(200, content=samples[Path(req.url.path).name])

    store.transport = httpx.MockTransport(serve)
    assert c.get(ENGINE).json()["dim"] == 64
    assert not c.post(ENGINE + "/enable", json={}).json()["files_ready"]
    assert c.post(ENGINE + "/idle-warmup", json={"enabled": False}).json()["idle_warmup"] is False
    assert c.post(ENGINE + "/idle-warmup", json={"enabled": "false"}).status_code == 400
    profile = dict(username="limited", password=secrets.token_urlsafe(17), allowed_library_ids=["lit"])
    assert c.post("/api/v1/users", json=profile).is_success
    limited = _login(c, profile)
    for cmd in ("install", "stop-download", "uninstall", "enable", "settings", "backfill", "idle-warmup"):
        assert c.post(ENGINE + "/" + cmd, headers=limited, json={}).status_code == 403
    assert not calls
    assert c.post(ENGINE + "/install", json={}).json()["ok"]
    finish(store)
    assert len(calls) == 3 and store.locate(verify=True)[1] == "managed"
    assert c.get(ENGINE).json()["dim"] == 768
    assert c.post(ENGINE + "/install", json={}).json()["ready"] and len(calls) == 3
    assert not c.post(ENGINE + "/disable", json={}).json()["ready"]
    assert c.post(ENGINE + "/enable", json={}).json()["ready"]
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO still_embeddings VALUES ('PIC','ref','legacy_sem',?,'2026')", (b"abc",))
    assert c.post(ENGINE + "/uninstall", json={}).json()["ok"]
    assert not store.installed.exists()
    assert c.get(ENGINE).json()["indexed_embeddings"] == 1
    assert not c.post(ENGINE + "/uninstall", json={}).json()["ok"]


def test_cancel_or_bad_hash_leaves_no_weights_or_parts(tmp_path, monkeypatch):
    data = _samples(monkeypatch)
    asset = tmp_path / "assets"
    asset.mkdir()
    store = sm.ModelStore(asset, transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"bad")))
    assert store.start_download()
    finish(store)
    assert store.progress["error"] and not store.locate()
    assert not any(store.root.iterdir())

    def interrupt(req):
        store.stop()
        return httpx.Response(200, content=data[Path(req.url.path).name])

    store.transport = httpx.MockTransport(interrupt)
    assert store.start_download()
    finish(store)
    assert store.progress["pct"] == 0 and not store.progress["error"]
    assert not any(store.root.iterdir())
    monkeypatch.setattr(store, "free_mb", lambda: 0)
    assert not store.start_download() and "空间" in store.progress["error"]


def test_only_stale_owned_staging_and_verified_managed_files_can_be_removed(tmp_path, monkeypatch):
    data = _samples(monkeypatch)
    root = tmp_path / "models" / "siglip2"
    old = root / (".avera-install-" + "a"*32)
    active = root / (".avera-install-" + "b"*32)
    private = root / "other"
    for d in (old, active, private, root):
        d.mkdir(parents=True, exist_ok=True)
        for k, content in data.items():
            (d / k).write_bytes(content)
    unrelated = old / "user.srt"
    unrelated.write_text("mine")
    os.utime(old, (0, 0))
    os.utime(private, (0, 0))
    store = sm.ModelStore(tmp_path)
    assert list(old.iterdir()) == [unrelated]
    assert {p.name for p in private.iterdir()} == {p.name for p in active.iterdir()} == data.keys()
    assert store.locate(verify=True)[1] == "existing"
    with pytest.raises(ValueError):
        store.uninstall()
    assert not store.start_download()
    (root / next(iter(data))).write_bytes(b"bad")
    assert not store.locate(verify=True)
    assert not store.locate()
    assert unrelated.read_text() == "mine"


def _blob(index):
    vec = [0.] * se.DIM
    vec[index] = 1.
    return se.pack_sem_vec(vec)


def _image():
    out = io.BytesIO()
    im = Image.new("RGB", (640, 360))
    im.putdata([((x * 7) % 256, (y * 5) % 256, (x + y) % 256) for y in range(360) for x in range(640)])
    im.save(out, "JPEG", quality=95)
    return out.getvalue()


def test_inference_switches_to_cpu_on_error_and_releases_when_memory_is_low(tmp_path, monkeypatch):
    _capable(monkeypatch)
    store = sm.ModelStore(tmp_path)
    monkeypatch.setattr(store, "locate", lambda **kw: (["a", "b", "c"], "existing", "int8", 12))
    monkeypatch.setattr(se.platform, "system", lambda: "Windows")
    monkeypatch.setattr(se, "_providers", lambda: (("DmlExecutionProvider", "CPUExecutionProvider"), True))
    calls = []

    def start(path, hw, tiers):
        tier = tiers[0]
        calls.append(tier)

        def run(_, feeds):
            assert feeds["image"].shape == (1, 3, 224, 224)
            if tier == "dml":
                raise RuntimeError("GPU")
            return [np.ones((1, se.DIM), np.float32)]

        return SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="image")], run=run), tier, se._PROVIDERS[tier]

    monkeypatch.setattr(se, "_create_session", start)
    engine = se.SiglipEngine(store)
    assert not engine.encode_image_bytes(b"bad")
    assert not calls
    vec = engine.encode_image_bytes(_image())
    assert len(vec) == 768 and calls == ["dml", "cpu"] and np.isclose(np.linalg.norm(vec), 1)
    assert engine.status(True)["active_tier"] == "cpu"
    monkeypatch.setattr(se, "_capacity", lambda: (8*GIB, GIB, 4))
    assert not engine.encode_image_bytes(_image())
    assert not engine.status(True)["loaded"]
    assert engine.status(True)["active_tier"] == se.FALLBACK
    _capable(monkeypatch)
    assert len(engine.encode_image_bytes(_image())) == 768
    engine.unload()
    assert engine._timer is None and not engine.status(True)["loaded"]


def test_legacy_hashes_require_one_verifiable_current_ref_and_compatible_model(api):
    c, ctx = api
    iid = film(ctx, "VIS-500", ["林"], 2014, "春")
    film(ctx, "VIS-501", ["江"], 2014, "夏")
    film(ctx, "VIS-502", ["杜"], 2014, "秋")
    old = "https://cdn.example.com/frame.jpg"
    url = "/img?b=" + b64url_encode(old)
    key = "300_" + hashlib.md5(("300:" + url).encode()).hexdigest()[:12]
    digest = hashlib.sha256(old.encode()).hexdigest()[:16]
    live = f"/app/resources/{digest[:2]}/{digest}.webp"
    attrs = json.dumps({"url": url, "visual_tags": ["cool"], "clean_score": .89})
    assert still_index.resolve(key, attrs, {live}) == live
    assert not still_index.resolve(key, attrs, {live, "/other" + live})
    assert not still_index.resolve("3_" + key[4:], attrs, {live})
    assert not still_index.resolve(key, "{", {live})
    assert not still_index.decode(se.MODEL, b"x")
    assert not still_index.decode(se.LEGACY, struct.pack("<768e", *([float("nan")] * 768)))
    assert still_index.external_name(se.MODEL) != se.MODEL
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?", (json.dumps([live]), iid))
    with ctx.db.user_db() as conn:
        conn.execute("INSERT INTO still_attrs VALUES ('VIS-500',?,?,'2021')", (key, attrs))
        same = np.zeros(se.DIM, np.float32)
        same[0] = .92
        same[1] = .35
        conn.executemany("INSERT INTO still_embeddings VALUES (?,?,?,?,'2021')", [
            ("VIS-500", key, se.LEGACY, _blob(0)),
            ("VIS-501", "VIS-501-1.jpg", se.MODEL, se.pack_sem_vec(same)),
            ("VIS-502", "VIS-502-1.jpg", "external_clip", same.tobytes()),
            ("VIS-502", "VIS-502-0.jpg", se.MODEL, _blob(3)),
        ])
    assert groups(c, iid, 0) == {"similar": ["VIS-501"]}
    q = ctx.vision.find_similar_stills(metadata_id=iid, still_url=ctx.public_image_url(live))
    assert [r["number"] for r in q["items"]] == ["VIS-501"]
    assert not ctx.vision.find_similar_stills(metadata_id=iid, still_url=live, allowed_library_keys=set())["items"]
    assert not ctx.vision.find_similar_stills(metadata_id=iid, still_url="VIS-501-1.jpg")["items"]


def test_frame_text_requires_all_terms_on_one_current_frame_and_never_movie_tags(api, monkeypatch):
    c, ctx = api
    assert not _still_words({"tags":["蓝天"], "mood":"夏日"})
    assert not _still_words({"outfit_tags":["正装"], "dup_of":"first"})
    assert "冷色调" in _still_words({"visual_tags":["cool"]})
    assert "浴衣" in _still_words({"outfit_tags":["浴衣"]})
    for code in ("SKY-511", "SKY-512"):
        film(ctx, code, ["云"], 2017, "蓝天")
    a = np.eye(1, se.DIM)[0]
    b = np.roll(a, 1)
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda labels: (se.MODEL, [a.tolist(), b.tolist()]))
    with ctx.db.user_db() as conn:
        conn.executemany("INSERT INTO still_embeddings VALUES (?,?,?,?,'2021')", [
            ("SKY-511", "SKY-511-0.jpg", se.MODEL, se.pack_sem_vec(a + b)),
            ("SKY-512", "SKY-512-0.jpg", se.MODEL, se.pack_sem_vec(a)),
            ("SKY-512", "SKY-512-1.jpg", se.MODEL, se.pack_sem_vec(b)),
        ])
    result = {}
    _match_vectors(ctx.vision, ["SKY-511","SKY-512"],
                   [SimpleNamespace(label=t) for t in ("圆圈", "红色")], result)
    assert set(result) == {"SKY-511"} and result["SKY-511"][2] == "SKY-511-0.jpg"


def test_reanalysis_after_lightweight_mode_and_empty_backfill(api, monkeypatch):
    c, ctx = api
    _capable(monkeypatch)
    film(ctx, "GLOW-583", ["灯"], 2019, "暖色")
    svc = ctx.vision
    image = _image()
    monkeypatch.setattr(svc, "_read_local_or_cached_still_bytes", lambda *a, **kw: image)
    monkeypatch.setattr(svc, "probe_image_dims", lambda *a, **kw: (640, 360))
    monkeypatch.setattr(svc, "browse_priority", lambda: (["GLOW-583"], []))
    assert svc.index_item_stills("GLOW-583")["mode"] == "local_visual_64d"
    assert svc.start_vision_backfill()["nothing_to_do"]
    monkeypatch.setattr(svc.local_encoder.store, "locate", lambda **kw: (["a", "b", "c"], "existing", "int8", 12))
    vec = np.eye(1, se.DIM)[0].tolist()
    monkeypatch.setattr(svc.local_encoder, "encode_image_bytes", lambda raw: vec)
    after = c.post(ENGINE + "/backfill", json={"limit": 1}).json()
    assert after["backfill"]["total"] == 1
    for _ in range(100):
        if not svc.vision_status()["backfilling"]:
            break
        time.sleep(.02)
    assert not svc.vision_status()["backfilling"]
    assert svc.vision_status()["sem_stills"] == 1
    assert svc.start_vision_backfill()["nothing_to_do"]
    assert svc.set_vision_engine_settings(enabled=False)["dim"] == 64
    svc.index_item_stills("GLOW-583")
    assert svc.vision_status()["sem_stills"] == 1
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT vector_blob FROM still_embeddings WHERE model=?", (se.MODEL,)).fetchone()[0] == _blob(0)


def test_dominant_shared_background_is_not_enough_to_recommend():
    rng = np.random.default_rng(904)
    common = np.zeros(se.DIM, dtype=np.float32)
    common[0] = 14
    sample = se.np.float32(rng.normal(size=(256, se.DIM)) * .1 + common)
    transform = still_index._common_directions(sample)
    assert transform is not None
    identical = sample[16]
    rare = identical + rng.normal(size=se.DIM) * .015
    frame = np.array([identical, rare, *sample[22:]], dtype=np.float32)
    before = still_index._unit(frame)
    after = still_index._relative(frame, transform)
    assert np.median(before[2:] @ before[0]) > .9
    assert np.median(after[2:] @ after[0]) < .1
    assert after[0].dot(after[1]) > .96
    assert still_index._common_directions(sample[:32]) is None
    assert still_index._common_directions([identical] * 145) is None


def test_same_picture_not_wrong_owner_from_cache_and_fallback_to_style(api):
    _, ctx = api
    v = ctx.vision
    from test_still_exploration import annotate

    anchor = film(ctx, "PIC-701", ["晨"], 2024, "红色")
    film(ctx, "PIC-702", ["晨"], 2024, "黄色", key="blue")
    film(ctx, "PIC-703", ["夜"], 2023, "红色", key="red")
    for code in ("PIC-701", "PIC-702", "PIC-703"):
        annotate(ctx, code, 0, "晨间柔光")
    args = dict(metadata_id=anchor, still_url="PIC-701-0.jpg")
    for allowed, number in [({"lit", "red"}, "PIC-703"), ({"lit", "blue"}, "PIC-702")]:
        rows = v.find_similar_stills(**args, allowed_library_keys=allowed)["items"]
        assert [(r["number"], r["mode"]) for r in rows] == [(number, "still_elements")]
    assert not v.find_similar_stills(**args, allowed_library_keys={"lit"})["items"]
    with ctx.db.user_db() as conn:
        for i, code in enumerate(("PIC-701", "PIC-702", "PIC-703")):
            vec = np.eye(1, se.DIM)[0]
            vec[i+1] = .30
            conn.execute("INSERT INTO still_embeddings VALUES (?,?,?,?,'2021')",
                         (code, code + "-0.jpg", se.MODEL, se.pack_sem_vec(vec)))
    for allowed, number in [({"lit", "red"}, "PIC-703"), ({"lit", "blue"}, "PIC-702")]:
        rows = v.find_similar_stills(**args, allowed_library_keys=allowed)["items"]
        assert [(r["number"], r["mode"]) for r in rows] == [(number, "embedding")]
    assert not v.find_similar_stills(**args, allowed_library_keys={"lit"})["items"]


def test_concurrent_opt_in_installs_coalesce(tmp_path, monkeypatch):
    data = _samples(monkeypatch)
    started = threading.Event()
    release = threading.Event()

    def wait(req):
        started.set()
        assert release.wait(3)
        return httpx.Response(200, content=data[Path(req.url.path).name])

    store = sm.ModelStore(tmp_path, transport=httpx.MockTransport(wait))
    assert store.start_download()
    try:
        assert started.wait(2)
        assert not store.locate() and not store.start_download()
        with pytest.raises(ValueError):
            store.uninstall()
    finally:
        release.set()
        finish(store)
    assert store.locate(verify=True)


def test_coverage_counts_current_unique_frames_and_obeys_reader_scope(api):
    c, ctx = api
    from test_still_exploration import annotate

    v = ctx.vision
    film(ctx, "VIS-951", ["甲"], 2024, "湖水")
    film(ctx, "VIS-952", ["乙"], 2023, "大海", key="sea")
    for code in ("VIS-951", "VIS-952"):
        annotate(ctx, code, 0, "清晨")
        annotate(ctx, code, 1, "晚霞", dup_of="first")
        annotate(ctx, code, 2, "已换掉")
        with ctx.db.user_db() as conn:
            for idx in range(3):
                conn.execute("INSERT INTO still_embeddings VALUES (?,?,?,?,'2022')",
                             (code, f"{code}-{idx}.jpg", se.MODEL,
                              se.pack_sem_vec(np.eye(1, se.DIM)[0])))
    assert v.vision_status()["sem_stills"] == 6
    status = c.get(ENGINE).json()
    assert status["indexed_movies"] == status["indexed_stills"] == status["linked_sem_stills"] == 2
    assert status["sem_stills"] == 6
    limited = v.vision_reader_status({"sea"})
    assert limited["indexed_movies"] == limited["sem_stills"] == 1
    assert limited["catalog_items_with_stills"] == limited["indexed_stills"] == 1
    assert v.vision_reader_status(set())["indexed_stills"] == 0
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET extrafanart_json='[]' WHERE canonical_key='VIS-952'")
    assert v.vision_reader_status({"sea"})["indexed_movies"] == 0
    assert c.get(ENGINE).json()["linked_sem_stills"] == 1


def test_verified_old_graph_needs_the_256_grid_and_224_stays_224(tmp_path, monkeypatch):
    _capable(monkeypatch)
    store = sm.ModelStore(tmp_path)
    variant = ["fp16"]
    monkeypatch.setattr(store, "locate", lambda **kw: (["t", variant[0], "z"], "existing", variant[0], 123))
    monkeypatch.setattr(se, "_providers", lambda: (("CPUExecutionProvider",), True))
    shapes = []

    def start(path, hw, tiers):
        def run(_, feeds):
            n, ch, h, w = feeds["pixel_values"].shape
            shapes.append((path, n, ch, h, w))
            assert h == w == (256 if path == "fp16" else 224)
            return [np.ones((n, se.DIM), np.float32)]
        return SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="pixel_values")], run=run), "cpu", "CPUExecutionProvider"

    monkeypatch.setattr(se, "_create_session", start)
    svc = se.SiglipEngine(store)
    try:
        rows = svc.encode_images_bytes([_image(), b"bad", _image()])
        assert shapes == [("fp16", 2, 3, 256, 256)]
        assert rows[1] is None and len(rows[0]) == len(rows[2]) == 768
        assert svc.status(True)["model_repo"].endswith("256-ONNX")
        assert svc.model_id == se.MODEL_256
        variant[0] = "int8"
        assert len(svc.encode_image_bytes(_image())) == 768
        assert shapes[-1] == ("int8", 1, 3, 224, 224)
        assert svc.status(True)["model_repo"] == sm.MODEL_REPO
        assert svc.model_id == se.MODEL
    finally:
        svc.unload()


def test_pinned_sibling_and_legacy_index_keep_their_labels_and_float16(api):
    _c, ctx = api
    for code in ("SIG-701", "SIG-702", "SIG-703"):
        film(ctx, code, [], 2018, "云")
    with ctx.db.user_db() as u:
        for i, model in enumerate([se.LEGACY, se.MODEL_256, se.MODEL], 1):
            ck = f"SIG-70{i}"
            ref = f"{ck}-0.jpg"
            u.execute("INSERT INTO still_attrs VALUES (?,?,?,'2024')", (ck, ref, '{"clean_score":0.88}'))
            u.execute("INSERT INTO still_embeddings VALUES (?,?,?,?,'2024')", (ck, ref, model, _blob(2)))
    refs = {ck: {ck+"-0.jpg"} for ck in ("SIG-701", "SIG-702", "SIG-703")}
    for model in (se.MODEL, se.MODEL_256):
        vec = still_index.decode(model, _blob(2))
        assert len(vec) == se.DIM and vec[2] == 1
        assert not still_index.decode(model, np.zeros(768, np.float32).tobytes())
        assert len(still_index.similar(ctx.db, refs, model, vec)) == 3
        assert len(still_index.scores(ctx.db, refs, model, [vec], text=True)) == 3
    assert still_index.external_name(se.MODEL_256) != se.MODEL_256


def test_vision_backfill_responds_to_a_new_screen_without_extra_work(api, monkeypatch):
    _, ctx = api
    svc = ctx.vision
    for i in range(10):
        film(ctx, f"VIEW-{i}", ["灯"], 2018, "蓝")
    pause, proceed, finished = threading.Event(), threading.Event(), threading.Event()
    order = []

    def process(key, **_kwargs):
        order.append(key)
        if len(order) == 1:
            pause.set()
            assert proceed.wait(timeout=5)
        if len(order) == 5:
            finished.set()
        return {"ok": True, "indexed": 1}

    monkeypatch.setattr(svc, "probe_image_dims", lambda *args, **kwargs: (180, 300))
    monkeypatch.setattr(svc, "index_item_stills", process)
    started = svc.start_vision_backfill(limit=5)
    try:
        assert pause.wait(timeout=5)
        assert started["backfill"]["total"] == 5
        ctx.ingest_pipeline.update_focus(7, "library", "VIEW-0", ["VIEW-2", "VIEW-1", "VIEW-3", "VIEW-4"])
    finally:
        proceed.set()
    assert finished.wait(timeout=5)
    for _ in range(100):
        if not svc.vision_status()["backfilling"]:
            break
        time.sleep(.01)
    assert not svc.vision_status()["backfilling"]
    assert order == ["VIEW-9", "VIEW-0", "VIEW-2", "VIEW-1", "VIEW-8"]
    assert svc.vision_status()["backfill"]["done"] == 5
