"""Optional sources can offer a list without shipping client code or authorizing downloads."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from server.plugins.manager import PluginManifestError, validate_plugin_manifest
from test_download_shelf import ED, HINT, KEY, BASE, shelf
from test_plugin_removal import _change, _find
from test_source_clues import viewer
from test_subscription_inventory import api

LISTS = "/api/v1/candidate-lists"


def manifest(mode="selection"):
    return dict(id="local_lab",version="1.0",name="测试选片",slot="actions",default_enabled=False,
                actions=[{"id":a,"requires_admin":True} for a in ("overview","browse","decide","manage","check")],
                review={"label":"每日备选","mode":mode,"links":mode=="selection"})


def prepare(ctx, mode="selection"):
    dest=ctx.plugins.plugins_dir/"local_lab"
    dest.mkdir(parents=True,exist_ok=True)
    (dest/"manifest.json").write_text(json.dumps(manifest(mode)),encoding="utf8")
    (dest/"plugin.py").write_text(f"""
MODE = {mode!r}
UID = 1
K = {KEY!r}
links = [dict(label='高清',uri={HINT!r}),dict(label='原版',uri={ED!r})]
writes = []
state = 'review'
rev = 0
def setup(api):
    def handle(action,data):
        global state, rev
        assert data['user_id'] == UID
        meta = dict(owner=UID, mode=MODE, ready=True, dispatch=False, version='1.0',total=1)
        if action=='overview':
            return meta
        if action=='browse':
            row=dict(k=K, rev=rev, state=state, title='午后散步',actors=['小叶','https://invalid.test'],
                     kind='短片', links=links, uri=links[0]['uri'], raw='private row', locked=False,canUndo=rev>0)
            return dict(**meta,items=[row])
        assert data['k']==K and data['rev']==rev
        try:
            api.enqueue_download(None,dict(user_id=UID))
        except PermissionError: pass
        else: raise ValueError('must refuse')
        writes.append(data['op'])
        rev+=1
        state = data['op'] if action=='decide' else 'review'
        return dict(k=K, state=state, rev=rev, canUndo=state!='review', submitted=False)
    for action in ['overview','browse','decide','manage','check']:
        api.register_action(action, lambda data, op=action: handle(op,data))
""",encoding="utf8")
    ctx.plugins.reload_all()
    assert "local_lab" not in ctx.plugins._loaded_modules
    ctx.plugins.update_plugin("local_lab",enabled=True)
    return ctx.plugins._loaded_modules["local_lab"]


def call(c, page, action="browse", payload=None, **options):
    response=c.post(LISTS+"/"+page["id"],json=dict(
        owner=page["owner"],revision=page["revision"],action=action,payload=payload or {},
    ),**options)
    assert all(x not in response.text for x in ("magnet:?","ed2k://","invalid.test","private row"))
    if response.is_success:
        assert "no-store" in response.headers["cache-control"]
    return response


def pages(c):
    res=c.get(LISTS)
    assert res.is_success and "no-store" in res.headers["cache-control"]
    return res.json()["items"]


def test_only_bookmark_exact_selected_resource_lifecycle(api):
    c,ctx=api
    assert not pages(c)
    mod=prepare(ctx)
    page,=pages(c)
    assert page["owner"]==1 and not page["forward_wanted"]
    assert c.get(LISTS,headers=viewer(c)).status_code==403
    assert call(c,{**page,"owner":2}).status_code==403
    row,=call(c,page).json()["result"]["items"]
    assert len(row["links"])==2 and row["actors"]==["小叶"]
    data=dict(k=KEY,rev=row["rev"],ref=row["links"][1]["ref"])
    assert call(c,page,"save",{**data,"ref":"bogus"}).status_code==409
    assert call(c,page,"save",data).json()["result"]["created"]
    assert not call(c,page,"save",data).json()["result"]["created"]
    mod.links.pop()
    assert call(c,page,"save",data).status_code==409
    assert not mod.writes
    assert not c.get("/api/v1/pool/items").json()["items"]
    assert not c.get(BASE).json()["total"]
    assert c.post("/api/v1/plugins/local_lab/actions/decide",json={"payload":{}}).status_code==403
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes=list(pool.map(lambda _:call(c,page,"decide",dict(k=KEY,rev=0,op="later")).status_code,range(2)))
    assert sorted(writes)==[200,409]
    assert mod.writes==["later"]
    assert call(c,page,"manage",dict(k=KEY,rev=1,op="undo")).json()["result"]["state"]=="review"
    assert call(c,page,"decide",dict(k=KEY,rev=2,op="want")).is_success
    assert c.get(BASE).json()["total"]==0 and not c.get("/api/v1/pool/items").json()["items"]
    ctx.plugins.reload_all()
    assert call(c,page).status_code==409
    fresh,=pages(c)
    assert page["revision"] != fresh["revision"]
    ctx.plugins.update_plugin("local_lab",enabled=False)
    assert not pages(c)
    assert call(c,fresh).status_code==409
    pid="local_lab"
    old=_find(c,pid)
    assert not old["actions"]
    gone=_change(c,pid,old["removal_revision"])
    assert gone.is_success
    assert not pages(c)
    restore=next(p for p in c.get("/api/v1/plugins").json()["removed"] if p["id"]==pid)
    assert _change(c,pid,restore["revision"],True).is_success
    assert not pages(c)
    saved=shelf(c,"list")["items"][0]
    assert saved["source"]=="插件清单" and shelf(c,"copy",ids=[saved["id"]])["uris"]==[ED]
    assert not c.get(BASE).json()["total"]


def test_readonly_and_explicit_declaration(api):
    c,ctx=api
    mod=prepare(ctx,"shadow")
    page,=pages(c)
    row,=call(c,page).json()["result"]["items"]
    assert row["locked"] and not row["links"]
    assert call(c,page,"decide",dict(k=KEY,op="want",rev=0)).status_code==403
    assert call(c,page,"manage",dict(k=KEY,op="restore",rev=0)).status_code==403
    mod.UID=2
    assert not pages(c)
    assert not call(c,page).is_success and not mod.writes
    for key,val in (("html","forbidden"),("mode","live"),("label","https://invalid.test"),("forward_wanted",1)):
        doc=manifest()
        doc["review"][key]=val
        with pytest.raises(PluginManifestError):
            validate_plugin_manifest(doc)
    bad=manifest()
    bad["actions"][0]["requires_admin"]=False
    with pytest.raises(PluginManifestError):
        validate_plugin_manifest(bad)
