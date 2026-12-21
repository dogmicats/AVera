"""Series playback and arrivals work on a fresh server with no configured site."""
import json
from pathlib import Path

from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api
from test_source_clues import viewer
from test_file_facts import library

BASE = "/api/v1/short-dramas/library"


def add(ctx, n, *, edition="", season=0, mounted=False, online=True):
    with ctx.db.catalog_db() as c:
        ck = f"DRV-{season}-{n:04d}"
        iid = upsert_catalog_item(c,canonical_key=ck,title=f"通勤 {n}",series="通勤",
                                  episode_no=f"S{season:02d}E{n:02d}" if season else f"E{n:02d}",
                                  content_type="comic_3d")
        label = f"通勤 S{season:02d}E{n:02d}" if season else f"通勤 第{n}集"
        source=upsert_catalog_source(c,item_id=iid,provider="local",library_key="cloud" if mounted else "home",
                                    file_path=f"/短剧/通勤/{label}{edition}.mp4",is_online=online,
                                    file_size=200000,duration_sec=150)
    return iid,source


def inventory(client, **kwargs):
    result=client.get(BASE, **kwargs)
    assert result.is_success and "no-store" in result.headers["cache-control"]
    assert "file_path" not in result.text and ":// " not in result.text
    return result.json()["items"]


def test_local_watch_uses_exact_episode_version_and_separate_arrival_marker(api):
    client,ctx=api
    assert not inventory(client)
    with ctx.db.catalog_db() as c:
        library(c,"home")
        library(c,"cloud","/mounted",True)
    one,first=add(ctx,1)
    _,ten=add(ctx,10,mounted=True)
    item,second=add(ctx,2)
    assert item!=one and second!=first
    group,=inventory(client)
    assert group["first"]["source_id"]==first and group["available"]==3
    assert [e["number"] for e in group["episodes"] if e["versions"]]==[1,2,10]
    assert "3–9" in group["missing"]
    assert group["episodes"][-1]["versions"][0]["where"]=="网盘"
    assert not group["following"] and not group["unread"]
    def save(iid, sid, pos, stamp, done=False):
        assert client.post("/api/user/history",json=dict(metadata_id=iid,file_key=f"f{sid}",position=pos,
                           duration=150,finished=done,client_ts=stamp)).is_success
    save(one,first,40,101)
    assert inventory(client)[0]["resume"]["position"]==40
    key=group["key"]
    assert client.post(BASE+"/follow",json=dict(key=key,enabled=True)).json()["items"][0]["following"]
    save(one,first,150,102,True)
    assert inventory(client)[0]["next"]["source_id"] == second
    _,alt=add(ctx,2,edition=" 1080p",mounted=True)
    versions,=inventory(client)
    assert versions["next"] is None and len(versions["episodes"][1]["versions"])==2
    assert not versions["unread"]
    save(item,alt,32.5,103)
    versions,=inventory(client)
    assert versions["resume"]["source_id"]==alt and versions["resume"]["position"]==32.5
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=0 WHERE id=?", (alt,))
    assert not inventory(client)[0]["resume"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_sources SET is_online=1 WHERE id=?", (alt,))
    save(item,alt,150,104,True)
    before,=inventory(client)
    assert not before["next"] and "3–9" in before["missing"]
    _,new=add(ctx,3)
    after,=inventory(client)
    assert after["next"]["source_id"]==new and after["unread"]==1
    assert client.post(BASE+"/seen",json=dict(key=key,revision=before["revision"])).status_code==409
    assert client.post(BASE+"/seen",json=dict(key=key,revision=after["revision"])).json()["unread"]==0
    assert inventory(client)[0]["next"]["source_id"]==new
    other=viewer(client)
    rows=inventory(client,headers=other)
    assert not rows or not any(r["following"] or r["unread"] or r["resume"] for r in rows)
    with ctx.db.user_db() as c:
        assert not c.execute("SELECT 1 FROM drama_tracking").fetchone()
        assert not c.execute("SELECT 1 FROM download_tasks").fetchone()


def test_local_import_no_online_provider_ignores_trailer_and_compilation(api,tmp_path):
    client,ctx=api
    root=tmp_path/"短剧"
    with ctx.db.catalog_db() as c:
        library(c,"shelf",root)
    for name in ("通勤/第一季/01","通勤/第一季/02","通勤/第二季/01","通勤/第二季/预告","另一剧 第1-5集"):
        file=root/(name+".mp4")
        file.parent.mkdir(exist_ok=True,parents=True)
        file.write_bytes(name.encode()*20)
    assert ctx.local_provider.scan_library("shelf",root)["ok"]
    group,=inventory(client)
    assert group["title"]=="通勤"
    assert [(e["season"],e["number"]) for e in group["episodes"]]==[(1,1),(1,2),(2,1)]
    assert len({v["item_id"] for e in group["episodes"] for v in e["versions"]})==3
    assert not group["missing"] and not group["unread"]


def test_personal_drama_hub_includes_site_prefixed_files_and_temp_cover(api):
    client, ctx = api
    series = "【AI短剧】狼人游戏1-6"
    with ctx.db.catalog_db() as c:
        for n in (1, 2, 3):
            iid = upsert_catalog_item(c, canonical_key=f"WEREWOLF-EP{n}", number=f"WEREWOLF-EP{n}",
                                      title=f"狼人游戏 第{n}集", series=series, content_type="comic_3d",
                                      episode_no=f"E{n:02d}", episode_group_key="werewolf-1-6", poster_path="")
            upsert_catalog_source(c, item_id=iid, provider="local", library_key="home",
                                  file_path=f"/短剧/{series}/97d.org@狼人游戏 ({n}).mp4",
                                  is_online=True, file_size=200000, duration_sec=150)
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO temp_cover(user_id, canonical_key, file_id, ms, ready, updated_at) "
                  "VALUES(1, 'WEREWOLF-EP1', 10, 5000, 1, '2026-11-01T00:00:00Z')")
    item, = inventory(client)
    assert item["title"] == series
    assert item["total"] == 3 and item["available"] == 3
    assert [e["number"] for e in item["episodes"]] == [1, 2, 3]
    assert item["poster_url"] and "tempcover" in item["poster_url"] and "WEREWOLF-EP1" in item["poster_url"]
