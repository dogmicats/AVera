import json
import sqlite3
from contextlib import contextmanager
from collections import defaultdict

import pytest

from server.ai.gallery import observations as ob


class DB:
    def __init__(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute("CREATE TABLE still_attrs(canonical_key TEXT NOT NULL, still_ref TEXT NOT NULL,"
                          "attrs_json TEXT, updated_at TEXT, PRIMARY KEY(canonical_key,still_ref))")

    @contextmanager
    def user_db(self):
        yield self.conn


def fixture():
    db = DB()
    data = json.dumps({'content_sha256':'a'*64,'gallery_v1': {
        'labels': ['office'], 'subjects': [['hotel']], 'sha256':'a'*64, 'method':'verified_still',
        'ver':3,'model':'model','first_verified':123}})
    db.conn.executemany("INSERT INTO still_attrs VALUES(?,?,?,?)", [
        ('work2', 'zz', data, 'now'), ('work1', 'bb', data.replace('office', 'hotel'), 'now'),
        ('work2', 'aa', data.replace('gallery_v1', r'ga\u006clery_v1'), 'later'),
        ('work2','xx','{"gallery_v1":', 'bad'),
        ('work3','yy',json.dumps({'gallery_v1':{'labels':['office']},'placeholder':True}), 'now'),
        ('work4','ref','{}','now')])
    db.conn.commit()
    return db, data


def expected(db):
    return group(ob._facts(db.conn.execute("SELECT * FROM still_attrs ORDER BY rowid")))


def group(rows):
    result = defaultdict(list)
    for row in rows:
        result[row[0]].append(row[1:])
    return dict(result)


def test_exact_projection_and_no_source_read_for_stable_facts(monkeypatch):
    db,_ = fixture()
    baseline = expected(db)
    assert group(ob._read(db)) == baseline
    ob.ensure_visual_facts(db.conn)
    db.conn.commit()
    assert group(ob._read(db)) == baseline
    assert len(baseline['work2']) == 2
    assert not baseline['work3'][0][-1]
    def block(*args):
        pytest.fail('clean projection should not decode source facts')
    monkeypatch.setattr(ob, '_facts', block)
    ob.ensure_visual_facts(db.conn)
    assert group(ob._read(db)) == baseline


def test_changes_reparse_only_the_single_affected_work_and_rollback(monkeypatch):
    db,data = fixture()
    c=db.conn
    ob.ensure_visual_facts(c)
    baseline=expected(db)
    observed=[]
    orig=ob._facts
    def record(source):
        rows = list(source)
        observed.extend(x[0] for x in rows)
        return orig(rows)
    monkeypatch.setattr(ob,'_facts',record)
    c.execute("INSERT OR REPLACE INTO still_attrs VALUES('work1','bb',?, 'later')",(data,))
    assert group(ob._read(db)) != baseline
    assert observed == ['work1']
    c.rollback()
    assert group(ob._read(db)) == baseline
    assert observed == ['work1']
    c.execute("UPDATE still_attrs SET canonical_key='work_new' WHERE canonical_key='work1'")
    c.execute("DELETE FROM still_attrs WHERE canonical_key='work3'")
    c.execute("UPDATE still_attrs SET attrs_json='{}' WHERE canonical_key='work2'")
    c.execute("INSERT INTO still_attrs VALUES('new','a',?, 'now')", (data,))
    assert group(ob._read(db)) == expected(db)
    assert set(group(ob._read(db))) == {'work_new','new'}
    ob.ensure_visual_facts(c)
    assert c.execute("SELECT count(*) FROM visual_work_facts").fetchone()[0]==2


def test_recovery_without_trusting_corrupt_projection(monkeypatch):
    db,_=fixture()
    c=db.conn
    ob.ensure_visual_facts(c)
    original=expected(db)
    c.execute("UPDATE visual_work_facts SET payload=zeroblob(32)")
    assert group(ob._read(db)) == original
    c.execute("DROP TRIGGER visual_fact_removed")
    c.execute("DELETE FROM still_attrs WHERE canonical_key='work2'")
    assert group(ob._read(db)) == expected(db)
    ob.ensure_visual_facts(c)
    assert 'work2' not in group(ob._read(db))
    monkeypatch.setattr(ob,'_definition',lambda:'new-format')
    assert group(ob._read(db)) == expected(db)
    ob.ensure_visual_facts(c)
    assert ob._ready(c)
