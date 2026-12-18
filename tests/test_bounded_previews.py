"""Built from a synthetic, independently decodable set of frames; no cloud, accounts or real media."""
from contextlib import contextmanager, closing
from io import BytesIO
import json
import shutil
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from server.media import preview_frames, preview_store
from server.media.preview_frames import Previews
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from server.providers.source_facts import source_record, scope, fingerprint
from test_subscription_inventory import api

BASE = "/api/v1/preview-limits"
FOCUS = "/api/v1/experience/focus"
PLUGIN = "example-previews"


@pytest.fixture(scope="module")
def segments(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for testing independent segments")
    result = []
    work = tmp_path_factory.mktemp("frames")
    for color in ("red", "lime", "blue"):
        path = work / (color + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=192x108:r=10",
                        "-t", "1", "-c:v", "mpeg4", "-movflags", "+faststart", str(path)], check=True)
        raw = path.read_bytes()
        result.append(raw + bytes(65536-len(raw)))
    return result


class MemoryReader:
    enforces_bounds = True
    hook = None
    requests = 0
    consumed = 0
    status = 206
    retry_after_seconds = 1070
    content_type = "video/mp4"
    encoding = "identity"

    @contextmanager
    def once(self, f, deadline):
        self.requests += 1
        self.length = f.length
        self.extent = f.offset, f.offset + f.length - 1, f.size
        self.revision = f.revision
        self.data = BytesIO(self.segments[f.at_ms // 1000])
        yield self

    def read(self, n):
        data = self.data.read(n)
        self.consumed += len(data)
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        return data


def activate(ctx, root, keys=("demo-a", "demo-b")):
    plug = root / "plugins" / PLUGIN
    plug.mkdir(parents=True, exist_ok=True)
    (plug / "manifest.json").write_text(json.dumps({
        "id": PLUGIN, "slot": "sources", "name": "Test previews", "version": "1.0", "default_enabled": False}))
    config = []
    for name in keys:
        with ctx.db.catalog_db() as c:
            lib = c.execute("SELECT * FROM libraries WHERE library_key=?", (name,)).fetchone()
            signature = json.loads(c.execute("SELECT media_info_json FROM catalog_sources WHERE library_key=?",
                                             (name,)).fetchone()[0])["_original"]["revision"]
        config.append((name, dict(owner=1, scope=scope(lib), provider=fingerprint("demo"),
                                  account=fingerprint("demo-account"), authorization=fingerprint("first"),
                                  label="Test drive", limits=dict(requests=6, bytes=393216, per_file=3,
                                                                  per_read=65536, interval=1, timeout=4),
                                  ranges={signature: [(800000, i*100000, 65536, i*1000) for i in range(3)]})))
    (plug / "plugin.py").write_text(
        "from test_bounded_previews import MemoryReader\nreader=MemoryReader()\ndef setup(api):\n"
        "    for library, cfg in " + repr(config) + ":\n"
        "        api.register_bounded_preview(library,reader,**cfg)\n", encoding="utf8")
    ctx.plugins.reload_all()
    assert PLUGIN not in ctx.plugins._loaded_modules
    ctx.plugins.update_plugin(PLUGIN, enabled=True)
    return ctx.plugins._loaded_modules[PLUGIN].reader


def media(client, ctx, tmp_path, names=("demo-a", "demo-b")):
    pairs = []
    for num, name in enumerate(names):
        root = tmp_path / name
        root.mkdir()
        ref = root / f"DEMO-{840+num}.strm"
        link = "https://media.invalid/clip.mp4?temporary=private"
        ref.write_text(link)
        created = client.post("/api/v1/libraries",
                              json=dict(library_key=name, name=name, provider="strm", root_path=str(root)))
        assert created.is_success, created.status_code
        with ctx.db.catalog_db() as c:
            item = upsert_catalog_item(c, canonical_key=ref.stem, title="Sample " + str(num), number=ref.stem)
            record = source_record("directory", "demo", "item-" + name, "3", {"bytes": 800000, "seconds": 4},
                                   original_stream=True)
            src = upsert_catalog_source(c, item_id=item, provider="strm", library_key=name,
                                        file_path=ref.as_posix(), external_id=ref.as_posix(), is_strm=True,
                                        stream_ref=link, file_size=0, media_info={"strm_zero_probe": True},
                                        original_facts=record)
            pairs.append((item, src))
    return pairs


def state(client, key="demo-a"):
    resp = client.get(BASE)
    assert resp.is_success, resp.text
    assert "private, no-store" in resp.headers["cache-control"]
    return next(it for it in resp.json()["items"] if it["library_key"] == key)


def change(client, action, key="demo-a", *, rev=None):
    return client.post(BASE, json={"library_key": key, "action": action, "revision": rev or state(client, key)["revision"]})


def pictures(client, source):
    reply = client.get(f"{BASE}/sources/{source}")
    assert reply.is_success, reply.text
    assert "no-store" in reply.headers["cache-control"]
    return reply.json()["items"]


def focus(client, item=None, visible=(), *, number=1, playing=False, view="one"):
    result = client.post(FOCUS, json=dict(view_id=view, sequence=number, visible_ids=list(visible),
                                          active_id=item, playing=playing))
    assert result.is_success, result.text


@pytest.fixture
def ready(api, tmp_path, segments, monkeypatch):
    client, ctx = api
    pairs = media(client, ctx, tmp_path)
    assert not state(client)["available"]
    assert not ctx.previews.path.exists()
    assert change(client, "light").status_code == 409
    assert not ctx.previews.path.exists()
    reader = activate(ctx, tmp_path)
    reader.segments = segments
    assert state(client)["available"]
    # Deterministic clock for the queue. The HTTP and decoder paths are unchanged.
    monkeypatch.setattr(Previews, "_loop", lambda self: None)
    clock = [5000]
    from server.media import preview_budget
    timer = SimpleNamespace(time=lambda: clock[0], time_ns=lambda: clock[0]*10**9, monotonic=lambda: clock[0])
    for module in (preview_budget, preview_store, preview_frames):
        monkeypatch.setattr(module, "time", timer)
    return client, ctx, pairs, reader, clock


def test_defaults_idle_visible_priority_and_exact_cache(ready):
    from base64 import b64decode
    client, ctx, ((a, src), (b, other)), reader, clock = ready
    service = ctx.previews
    focus(client, a)
    clock[0] += 10
    assert not service.once() and reader.requests == 0 and not service.path.exists()
    original = state(client)
    assert change(client, "light", rev=original["revision"]).is_success
    assert change(client, "deep", rev=original["revision"]).status_code == 409
    focus(client, visible=[a, b], number=2)
    clock[0] += 1
    assert not service.once()
    focus(client, b, visible=[b], number=3)
    clock[0] += 4
    assert not service.once() and reader.requests == 0
    focus(client, a, visible=[b], number=4)
    clock[0] += 2
    assert service.once() and reader.requests == 1 and reader.consumed == 65536
    assert state(client)["usage"]["bytes"] == 65536
    assert pictures(client, other) == []
    clock[0] += 2
    assert not service.once() and reader.requests == 1
    assert change(client, "deep").is_success
    assert not service.once()  # A tab opened before consent cannot add work.
    focus(client, a, view="fresh")
    for i in (2, 3):
        clock[0] += 3
        assert service.once() and reader.requests == i
    found = pictures(client, src)
    assert [item["at_ms"] for item in found] == [0, 1000, 2000]
    for idx, item in enumerate(found):
        with Image.open(BytesIO(b64decode(item["data_url"].split(",")[1], validate=True))) as image:
            color = image.convert("RGB").getpixel((3, 3))
            assert color[idx] > 225 and sum(color) - color[idx] <= 20
    ctx.previews = Previews(ctx)
    assert pictures(client, src) == found and state(client)["usage"]["requests"] == 3
    assert change(client, "off").is_success
    assert pictures(client, src) == [] and reader.requests == 3
    assert b"temporary=private" not in service.path.read_bytes()


@pytest.mark.parametrize("status", [200, 302, 401, 403, 429])
def test_invalid_upstream_has_zero_body_across_libraries_and_restart(ready, status):
    client, ctx, ((a, src), (b, other)), reader, clock = ready
    assert change(client, "light").is_success
    assert change(client, "light", key="demo-b").is_success
    reader.status = status
    focus(client, a)
    clock[0] += 3
    assert not ctx.previews.once()
    assert reader.requests == 1 and reader.consumed == 0
    ctx.previews = Previews(ctx)
    focus(client, b, view="another")
    clock[0] += 5
    assert not ctx.previews.once() and not pictures(client, src) and not pictures(client, other)
    assert reader.requests == 1
    if status == 429:
        assert state(client, "demo-b")["usage"]["until"] > clock[0] + 1000


@pytest.mark.parametrize("stop", ["off", "pause", "logout", "replace", "play", "disable", "move", "scroll"])
def test_interrupt_stops_and_disallows_late_images(ready, stop):
    client, ctx, ((item, src), _), reader, clock = ready
    assert change(client, "deep").is_success
    focus(client, item)
    clock[0] += 3
    def interrupt():
        if stop in ("off", "pause"):
            assert change(client, stop).is_success
        elif stop == "play":
            focus(client, item, number=2, playing=True)
        elif stop == "scroll":
            focus(client, number=2)
        elif stop == "disable":
            ctx.plugins.update_plugin(PLUGIN, enabled=False)
        elif stop == "logout":
            with ctx.db.user_db() as c:
                c.execute("UPDATE device_sessions SET revoked_at=datetime('now')")
        else:
            with ctx.db.catalog_db() as c:
                if stop == "move":
                    c.execute("UPDATE libraries SET root_path='changed' WHERE library_key='demo-a'")
                else:
                    c.execute("UPDATE catalog_sources SET stream_ref='new' WHERE id=?", (src,))
    reader.hook = interrupt
    assert not ctx.previews.once()
    assert reader.requests == 1 and reader.consumed == 32768
    with closing(sqlite3.connect(ctx.previews.path)) as db:
        assert db.execute("SELECT count(*) FROM pictures").fetchone()[0] == 0
        assert db.execute("SELECT actual,outcome FROM charges").fetchone() == (32768, "withdrawn")


def test_pause_reload_capability_loss_and_no_implicit_rearm(ready):
    client, ctx, ((a, sid), _), reader, clock = ready
    assert change(client, "light").is_success
    focus(client, a)
    clock[0] += 2
    assert ctx.previews.once() and len(pictures(client, sid)) == 1
    rev = state(client)["revision"]
    ctx.plugins.update_plugin(PLUGIN, enabled=False)
    assert state(client)["paused"] and not state(client)["available"]
    assert state(client)["revision"] != rev
    assert not pictures(client, sid)
    assert change(client, "deep", rev=rev).status_code == 409
    ctx.plugins.update_plugin(PLUGIN, enabled=True)
    assert state(client)["needs_confirmation"] and not pictures(client, sid)
    assert change(client, "resume").status_code == 409
    assert change(client, "off").is_success
    assert not ctx.previews.once()
    assert reader.requests == 1


def test_cross_account_no_implicit_activity(ready):
    client, ctx, ((a, sid), _), reader, clock = ready
    assert change(client, "light").is_success
    assert state(client)["shared_libraries"] == 2
    focus(client, a)
    clock[0] += 2
    assert ctx.previews.once()
    assert ctx.previews.pictures(2, "no-session", sid)["items"] == []
    assert not any(x["available"] or x["mode"] != "off" or x["usage"]["requests"]
                   for x in ctx.previews.snapshot(2)["items"])
    client.headers.clear()
    client.cookies.clear()
    assert client.get(BASE).status_code == 401
    assert client.get(f"{BASE}/sources/{sid}").status_code == 401
    assert reader.requests == 1


def test_only_session_owner_and_no_expansion_from_capability(ready):
    client, ctx, ((a, sid), (b, other)), reader, clock = ready
    rev = state(client)["revision"]
    assert client.post(BASE, json=dict(library_key="demo-a", revision=rev, action="deep",
                                       url="https://example.invalid/")).status_code == 422
    assert client.post(BASE+"?force=1", json=dict(library_key="demo-a", revision=rev,
                                                  action="deep")).status_code == 400
    assert change(client, "deep").is_success
    focus(client, b)
    clock[0] += 2
    assert not ctx.previews.once()
    with ctx.db.user_db() as c:
        c.execute("UPDATE users SET role='viewer' WHERE id=1")
    assert client.get(BASE).status_code in (401,403)
    assert client.get(f"{BASE}/sources/{sid}").status_code in (401,403)
    assert reader.requests == 0


def test_supplied_cached_reply_never_survives_revision_or_link_change(ready):
    client, ctx, ((a, sid), _), reader, clock = ready
    assert change(client, "light").is_success
    focus(client, a)
    clock[0] += 2
    assert ctx.previews.once() and len(pictures(client, sid)) == 1
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE catalog_sources SET media_info_json=json_set(media_info_json,'$._original.revision',?)",
                   ("0"*64,))
    assert not pictures(client, sid) and not ctx.previews.once()
    assert reader.requests == 1


def test_no_inherited_reader_after_root_change(ready):
    client, ctx, ((item, sid), _), reader, clock = ready
    assert change(client, "light").is_success
    with ctx.db.catalog_db() as db:
        old = db.execute("SELECT root_path FROM libraries WHERE library_key='demo-a'").fetchone()[0]
        db.execute("UPDATE libraries SET root_path='replacement' WHERE library_key='demo-a'")
    ctx.previews.refresh_registry()
    assert state(client)["needs_confirmation"]
    with ctx.db.catalog_db() as db:
        db.execute("UPDATE libraries SET root_path=? WHERE library_key='demo-a'", (old,))
    ctx.previews.refresh_registry()
    assert state(client)["paused"] and state(client)["needs_confirmation"]
    focus(client, item)
    clock[0] += 2
    assert not ctx.previews.once() and reader.requests == 0


def test_cache_cap_only_drops_own_oldest_result(ready, monkeypatch):
    client, ctx, ((a, sid), _), reader, clock = ready
    assert change(client, "deep").is_success
    focus(client, a)
    clock[0] += 2
    assert ctx.previews.once()
    with closing(sqlite3.connect(ctx.previews.path)) as c:
        size = c.execute("SELECT length(content) FROM pictures").fetchone()[0]
    monkeypatch.setattr(preview_store, "MAX_CACHE", int(size*1.5))
    clock[0] += 3
    assert ctx.previews.once()
    assert [i["at_ms"] for i in pictures(client, sid)] == [1000]
    clock[0] += 3
    assert ctx.previews.once()
    assert reader.requests == 3
    assert [i["at_ms"] for i in pictures(client, sid)] == [2000]
    with ctx.db.catalog_db() as db:
        path = db.execute("SELECT file_path FROM catalog_sources WHERE id=?", (sid,)).fetchone()[0]
    from pathlib import Path
    assert Path(path).is_file()

def test_foreground_does_not_wait_for_preview_writer(ready):
    from threading import Event, Thread
    client, ctx, ((item, _), _), reader, clock = ready
    assert change(client, "light").is_success
    focus(client, item)
    clock[0] += 4
    service = ctx.previews
    store = service.storage()
    returned = Event()
    def playback():
        service.observe()
        returned.set()
    with store._locked():
        caller = Thread(target=playback)
        caller.start()
        assert returned.wait(.5)
        assert not service.once()
        assert service._foreground_until > clock[0]
    caller.join(2)
    worker = service._signal_thread
    if worker:
        worker.join(3)
    assert not service._stop.is_set()
    assert service._signal_thread is None
    assert state(client)["reason"] == "foreground"
    independent = Previews(ctx)
    assert independent.storage()
    assert independent.snapshot(1)["items"][0]["reason"] == "foreground"
    assert reader.requests == 0
    clock[0] += 36
    focus(client, item, number=2)
    clock[0] += 3
    assert service.once() and reader.requests == 1


def test_pre_consent_tab_cannot_skip_new_tab_visibility_delay(ready):
    client, ctx, ((a, _), (b, _)), reader, clock = ready
    assert change(client, "light", key="demo-b").is_success
    focus(client, a, view="old", number=1)
    clock[0] += 4
    assert change(client, "light").is_success
    focus(client, visible=[a], view="fresh")
    assert not ctx.previews.once()
    clock[0] += 2
    assert not ctx.previews.once() and reader.requests == 0
    clock[0] += 2
    assert ctx.previews.once() and reader.requests == 1


def test_copy_preempts_fragment_and_verified_result_stays_preferred(ready, tmp_path, segments, monkeypatch):
    from threading import Event
    from server.ingest import copy_files
    from server.providers.source_facts import attach
    from test_local_copies import prepare, select, accept, finish
    client, ctx, _, _, clock = ready
    original_bytes = segments[1].ljust(800000, b"\x00")
    origin, _, item, source = prepare((client, ctx), tmp_path, original_bytes)
    with ctx.db.catalog_db() as db:
        attach(db, source, source_record("directory", "demo", "item-from", "3",
                                         {"bytes": len(original_bytes), "seconds": 1}, original_stream=True))
    ctx.plugins.update_plugin(PLUGIN, enabled=False)
    reader = activate(ctx, tmp_path, keys=("from",))
    reader.segments = segments
    assert change(client, "deep", key="from").is_success
    request = select(client, item, source)
    focus(client, item)
    clock[0] += 4
    started, proceed = Event(), Event()
    original = copy_files.receive
    def hold(*args, **kwargs):
        started.set()
        assert proceed.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(copy_files, "receive", hold)
    def take_copy():
        accept(client, request)
        assert started.wait(5)
    reader.hook = take_copy
    try:
        assert not ctx.previews.once()
        assert started.is_set() and reader.requests == 1 and reader.consumed == 32768
    finally:
        proceed.set()
    job = finish(ctx, item)
    assert job["state"] == "ready"
    assert origin.read_bytes() == original_bytes
    with ctx.db.catalog_db() as db:
        proof = db.execute("SELECT * FROM local_copy_proofs WHERE origin_source_id=?", (source,)).fetchone()
        assert proof["bytes"] == len(original_bytes) and proof["same_cut"] == 1
        local = proof["local_source_id"]
        assert db.execute("SELECT item_id FROM catalog_sources WHERE id=?", (local,)).fetchone()[0] == item
    for seq, available in enumerate([1, 0, 1], 2):
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET is_online=? WHERE id=?", (available, local))
        focus(client, item, number=seq)
        clock[0] += 4
        assert not ctx.previews.once() and reader.requests == 1
    with closing(sqlite3.connect(ctx.previews.path)) as db:
        assert db.execute("SELECT actual, outcome FROM charges").fetchall() == [(32768, "withdrawn")]


def test_status_is_metadata_only_bound_to_source_and_rechecks_enabled(ready):
    client, ctx, ((a, src), _), reader, clock = ready
    url = f"{BASE}/sources/{src}"
    def verify():
        response = client.get(url + "/status")
        assert response.is_success and "no-store" in response.headers["cache-control"]
        assert response.json()["items"] == [] and "data:image" not in response.text
        return response.json()
    assert verify() == dict(state="empty", items=[])
    assert change(client, "light").is_success
    before = verify()
    assert before["more"] and len(before["preview_ref"]) == 64 and reader.requests == 0
    assert verify() == before
    focus(client, a)
    clock[0] += 4
    assert ctx.previews.once()
    now = verify()
    assert not now["more"] and now["version"] != before["version"]
    assert now["preview_ref"] == before["preview_ref"]
    payload = client.get(url).json()
    assert payload["version"] == now["version"] and payload["items"][0]["data_url"].startswith("data:image")
    assert len(payload["items"]) == 1
    assert change(client, "pause").is_success
    assert verify() == dict(state="empty", items=[])
    assert not pictures(client, src) and reader.requests == 1
