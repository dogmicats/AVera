"""Synthetic subtitles only. No language service, real media or credentials."""
import json
import threading
import time

import pytest

from server.ai.subtitle_translation import accept_batch, compare, parse, tracks, timestamp
from test_subscription_inventory import api, _catalog


class Translator:
    def __init__(self):
        self.calls = []
        self.release = threading.Event()
        self.release.set()
        self.bad = False

    def is_configured(self):
        return True

    def chat_complete(self, system, text, **kw):
        assert kw["task_type"] == "subtitle_translate"
        req = json.loads(text)
        self.calls.append(list(req))
        assert self.release.wait(12)
        if self.bad:
            self.bad = False
            return {"text":json.dumps({"0":"早上好","1":req["1"],"3":""})}
        return {"text":json.dumps({k:"早上好"+k for k in req}),"tok_in":10,"tok_out":12}


def fixture(ctx, n=5):
    ck = "SPRING-01"
    iid = _catalog(ctx, ck)
    source = srt([(i*4000,i*4000+2200,"おはよう"+str(i)) for i in range(n)])
    sid = ctx.subtitles._store_cached_subtitle(source, canonical_key=ck,filename="spring.chs.srt",source="local")["id"]
    ctx.subtitles.set_choice(ck,sid,user_id=1)
    model = ctx.subtitles.llm = Translator()
    return iid, ck, sid, model


def srt(cues):
    return "\n\n".join(f"{i+1}\n{timestamp(a)} --> {timestamp(b)}\n{s}" for i,(a,b,s) in enumerate(cues)).encode()


def test_coverage():
    jp = parse(srt([(i*4100, i*4100+3000, "お元気ですか") for i in range(100)]))
    merged = parse(srt([(i*4100+2500,i*4100+9600,"天气不错") for i in range(0,100,2)]))
    assert compare(jp,merged)["state"] == "covered"
    assert compare(jp,merged[:8]+merged[-8:])["state"] == "gaps"
    assert compare(jp,merged[:3])["state"] == "uncertain"
    assert compare([],merged)["state"] == "uncertain"


@pytest.mark.parametrize("bad",['{"0":"早","0":"晚"}','{"1":"晚","0":"早"}','{"7":"错"}',
                                '{"0":"行きます"}','{"0":""}','{"0":"朝"}','{"0":null}','no'])
def test_integrity(bad):
    assert not accept_batch(bad, {"0":"朝","1":"夜"})


def wait(c,url):
    for _ in range(100):
        j=c.get(url).json()["job"]
        if j and j["state"] not in ("running","queued"):
            return j
        time.sleep(.03)
    raise AssertionError("job did not stop")


def test_resume_and_bilingual(api):
    c, ctx = api
    iid,ck,sid,model = fixture(ctx)
    url = f"/api/v1/subtitles/translation/{iid}"
    original = ctx.subtitles._find_cached_file(sid).read_bytes()
    request = {"source_sid":sid,"mode":"zh"}
    model.bad = True
    model.release.clear()
    assert c.post(url,json={"source_sid":"0"*24}).status_code == 400
    assert c.post(url,json=request).is_success
    assert c.post(url,json=request).status_code == 400
    model.release.set()
    j=wait(c,url)
    assert (j["state"],j["done"],j["required"]) == ("partial",1,5),j
    assert len(ctx.subtitles.list_item_subtitles(ck)["cached"])==1
    assert c.post(url,json=request).is_success
    j=wait(c,url)
    assert j["state"]=="complete",j
    assert model.calls[1]==["1","2","3","4"]
    sid2=j["subtitle_id"]
    assert sid2!=sid
    for mode in ["bilingual","zh"]:
        assert c.post(url,json=dict(request,mode=mode)).is_success
        j=wait(c,url)
        assert j["state"]=="complete" and j["cached"] and len(model.calls)==2
        rows=parse(ctx.subtitles._find_cached_file(j["subtitle_id"]).read_bytes())
        assert len(rows)==5 and rows[-1].start_ms==16000
        assert ("おはよう" in rows[0].text)==(mode=="bilingual")
    assert ctx.subtitles.get_choice(ck,user_id=1)["subtitle_id"]==sid
    assert ctx.subtitles._find_cached_file(sid).read_bytes()==original


def test_partial_cache_and_choice(api):
    c, ctx = api
    iid,ck,sid,model = fixture(ctx, n=46)
    svc = ctx.subtitles
    import hashlib
    raw = svc._find_cached_file(sid).read_bytes()
    previous = hashlib.sha256(raw+b"::zh::v1").hexdigest()[:24]
    (svc.subtitles_dir/(previous+".srt")).write_bytes(raw)
    res = svc.translate_subtitle_on_demand(canonical_key=ck,source_sid=sid,max_chunks=1)
    assert not res["ok"] and res["done"]==40 and res["state"]=="partial"
    res = svc.translate_subtitle_on_demand(canonical_key=ck,source_sid=sid)
    assert res["ok"] and len(model.calls[1])==6
    assert len(tracks(svc,ck))==1


def test_selected_revision_rejected_and_interrupted_job_can_continue(api):
    from server.ai.subtitle_translation import _get, persist
    c, ctx = api
    iid,ck,sid,model = fixture(ctx, n=43)
    url = f"/api/v1/subtitles/translation/{iid}"
    assert c.post(url,json={"source_sid":sid,"revision":"changed"}).status_code == 400
    assert not model.calls
    svc = ctx.subtitles
    assert not svc.translate_subtitle_on_demand(canonical_key=ck,source_sid=sid,max_chunks=1)["ok"]
    job = _get(svc,1,ck)
    job["state"] = "running"
    persist(svc,1,ck,job)
    assert c.get(url).json()["job"]["state"] == "partial"
    assert c.post(url,json={"source_sid":sid}).is_success
    assert wait(c,url)["state"] == "complete"
    assert [len(batch) for batch in model.calls] == [40,3]


def test_automatic_retry_once_and_no_source_fallback(api):
    c, ctx = api
    iid,ck,sid,model = fixture(ctx)
    url = f"/api/v1/subtitles/translation/{iid}"
    model.bad=True
    assert c.post(url,json={"source_sid":sid,"auto_retry":True}).is_success
    assert wait(c,url)["state"] == "complete"
    assert [len(batch) for batch in model.calls] == [5,4]
    assert c.post("/api/v1/subtitles/translate",json={"canonical_key":ck,"source_sid":"other"}).status_code==400
    assert len(model.calls)==2
