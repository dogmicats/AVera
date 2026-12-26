from contextlib import contextmanager
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from server.ingest.inventory import heal_false_offline_sources, heal_item_offline_sources
from server.media.streaming import CloudBlockCache, build_transcode_command


def test_heal_only_nonempty_local_files(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    good = media / "good.mp4"
    good.write_bytes(b"video")
    empty = media / "empty.mp4"
    empty.touch()
    dbfile = tmp_path / "catalog.db"
    with sqlite3.connect(dbfile) as conn:
        conn.executescript("""
            CREATE TABLE libraries (library_key TEXT, root_path TEXT, provider TEXT);
            CREATE TABLE catalog_sources (id INTEGER, item_id INTEGER, library_key TEXT,
                provider TEXT, is_online INTEGER, is_strm INTEGER, file_path TEXT,
                file_size INTEGER, updated_at TEXT);
        """)
        conn.execute("INSERT INTO libraries VALUES (?, ?, ?)", ("lib", str(media), "local"))
        conn.executemany("INSERT INTO catalog_sources VALUES (?, 1, 'lib', ?, 0, 0, ?, 0, '')", [
            (1, "local", str(good)), (2, "local", str(empty)), (3, "remote", str(good))])
    @contextmanager
    def catalog_db():
        conn = sqlite3.connect(dbfile)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
    updates = []
    ctx = SimpleNamespace(db=SimpleNamespace(catalog_db=catalog_db), resolve_local_media_path=Path,
                          query_builder=SimpleNamespace(invalidate_catalog=lambda: updates.append(1)))
    assert heal_item_offline_sources(ctx, 1) == 1
    assert heal_item_offline_sources(ctx, 1) == 0
    assert heal_false_offline_sources(ctx) == 0
    with catalog_db() as conn:
        assert [tuple(r) for r in conn.execute("SELECT is_online,file_size FROM catalog_sources ORDER BY id")] == [(1, 5), (0, 0), (0, 0)]
    assert updates == [1]


def test_short_ranges_reuse_cloud_blocks(tmp_path):
    data = bytes(range(256)) * 1500
    source = tmp_path / "video.mp4"
    source.write_bytes(data)
    cache = CloudBlockCache(tmp_path / "cache", block_size=65536)
    for _ in range(2):
        assert b"".join(cache.iter_range(source, len(data), 0, 130000, 4000)) == data[130000:134000]
    assert cache.upstream_reads == 2
    assert cache.cache_hits == 2


def test_transcode_is_h264(monkeypatch, tmp_path):
    monkeypatch.setattr("server.media.streaming.shutil.which", lambda _: "ffmpeg")
    cmd = build_transcode_command(tmp_path / "video.mp4", 3.5, is_cloud_mount=True)
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert cmd[cmd.index("-pix_fmt") + 1] == "yuv420p"
    assert cmd[cmd.index("-ss") + 1] == "3.500"



def test_cn_feed_cache_is_not_mutated_and_only_page_is_signed(monkeypatch):
    from copy import deepcopy
    from server.cache import TTLCache
    from server.domains.cn_influencer_engine import CnInfluencerEngine

    rows = [
        dict(id=1, canonical_key="one", title="one", actors_json="[]", tags_json="[]",
             poster_path="one.jpg", fanart_path="", runtime_sec=100, updated_at="2026-03",
             src_dur=100, max_h=1080, max_size=10, arrived_at="2026-03"),
        dict(id=2, canonical_key="two", title="two", actors_json="[]", tags_json="[]",
             poster_path="two.jpg", fanart_path="", runtime_sec=200, updated_at="2026-02",
             src_dur=200, max_h=1080, max_size=20, arrived_at="2026-02"),
        dict(id=3, canonical_key="three", title="three", actors_json="[]", tags_json="[]",
             poster_path="", fanart_path="", runtime_sec=300, updated_at="2026-01",
             src_dur=300, max_h=0, max_size=30, arrived_at="2026-01"),
    ]
    queries = []

    class Connection:
        def execute(self, sql, params):
            queries.append(sql)
            return SimpleNamespace(fetchall=lambda: rows if "FROM catalog_items ci" in sql else [])

    @contextmanager
    def catalog_db():
        yield Connection()

    monkeypatch.setattr("server.domains.library_art.cached_stills", lambda db, ids: {})
    engine = CnInfluencerEngine.__new__(CnInfluencerEngine)
    engine.db = SimpleNamespace(catalog_db=catalog_db, version=lambda *args: 1)
    engine.creators = SimpleNamespace(_pub_url=lambda path: f"public/{path}")
    engine._feed_cache = TTLCache(60, 32)
    signed_ids = []

    def sign(item_id):
        signed_ids.append(item_id)
        return {"thumb_sm": f"signed/{item_id}"}

    first = engine.list_cn_feed(sort="latest", limit=1, sign_fn=sign)
    cached = next(iter(engine._feed_cache._entries.values()))[2]
    snapshot = deepcopy(cached)
    second = engine.list_cn_feed(sort="duration_desc", offset=1, limit=1, sign_fn=sign)

    assert len(queries) == 2  # One catalog query and one actor query; second call is a cache hit.
    assert first["total"] == second["total"] == 3
    assert [first["items"][0]["id"], second["items"][0]["id"]] == [1, 2]
    assert signed_ids == [1, 2]
    assert [first["items"][0]["poster"], second["items"][0]["poster"]] == ["signed/1", "signed/2"]
    assert all("_sign_poster" not in item for item in first["items"] + second["items"])
    assert cached == snapshot
    assert [item["_sign_poster"] for item in cached] == [True, True, False]
    assert [item["poster"] for item in cached] == ["public/one.jpg", "public/two.jpg", ""]
