from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace

from server.ingest.inventory import heal_false_offline_sources, heal_item_offline_sources


def test_mount_probe_has_no_db_and_only_visits_libraries_with_eligible_missing_files(tmp_path):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE libraries(library_key TEXT, root_path TEXT, provider TEXT);
        CREATE TABLE catalog_sources(id INTEGER, library_key TEXT, item_id INTEGER,
            file_path TEXT, provider TEXT, is_online INTEGER, is_strm INTEGER, file_size INTEGER, updated_at TEXT);
        INSERT INTO libraries VALUES ('a','a','local'),('b','b','local'),('c','c','local'),('d','d','local');
        INSERT INTO catalog_sources VALUES (1,'a',1,'ok','local',1,0,1,''),
            (2,'b',2,'found','local',0,0,0,''),(3,'c',3,'pointer','local',0,1,0,''),
            (4,'d',4,'not-local','other',0,0,0,'');
    """)
    (tmp_path / "b").mkdir()
    for f in ("found", "ok"):
        (tmp_path / f).write_bytes(b"test")
    held, opens, checked, changes = [], [], [], []

    @contextmanager
    def catalog_db():
        held.append(1)
        opens.append(1)
        try:
            yield db
        finally:
            held.pop()

    def resolve(path):
        assert not held
        checked.append(path)
        return tmp_path / path

    ctx = SimpleNamespace(db=SimpleNamespace(catalog_db=catalog_db), resolve_local_media_path=resolve,
                          query_builder=SimpleNamespace(invalidate_catalog=lambda: changes.append(1)))
    assert heal_false_offline_sources(ctx, max_checks=0) == 0 and not opens
    assert heal_false_offline_sources(ctx) == 1
    assert checked == ["b", "found"] and changes == [1]
    opens.clear()
    assert heal_item_offline_sources(ctx, 1) == 0 and len(opens) == 1
    assert checked[-1] == "ok" and changes == [1]
    db.close()
