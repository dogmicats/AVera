import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_subscription_inventory import _catalog, _source, api
from server.domains import cn_assets as assets, cn_discovery as feed
from server.ingest import cn_directory as directory, creator_public

BASE = "/api/v1/creators/discover/"


def local(ctx, root, label, name, title, content=b"media"):
    folder = root / label
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    iid = _catalog(ctx, label + "-" + name)
    _source(ctx, iid, name, library=label)
    with ctx.db.catalog_db() as conn:
        conn.execute("INSERT OR IGNORE INTO libraries(library_key,name,provider,root_path,created_at,updated_at)"
                     " VALUES(?,?,'local',?,'','')", (label, label, str(folder)))
        conn.execute("UPDATE catalog_items SET title=?,content_type='cn_selfie' WHERE id=?", (title, iid))
        conn.execute("UPDATE catalog_sources SET file_path=?,file_size=? WHERE item_id=?", (str(path), len(content), iid))
    return iid


def test_scope_and_non_destructive_review(api, tmp_path):
    client, ctx = api
    for label in ("one", "two"):
        local(ctx, tmp_path, label, "a.mp4", "夏天合集")
        local(ctx, tmp_path, label, "b.mp4", "夏天合集")
    with ctx.db.catalog_db() as conn:
        conn.execute("UPDATE catalog_items SET locked_fields_json='[\"poster\"]'")
    assert len(client.get(BASE + "stream?tab=match").json()["items"]) == 2
    packs = client.get(BASE + "stream?tab=pack").json()["items"]
    assert len(packs) == 2 and all(len(p["members"]) == 2 for p in packs)
    item = packs[0]
    for _ in range(2):
        assert client.post(BASE + "pin", json={"key": item["key"], "selected": True}).is_success
    assert client.get(BASE + "stream?tab=saved").json()["total"] == 1
    for user, allowed in [(2, None), (1, set())]:
        entries, _ = feed.read(ctx.db, user, allowed, None)
        assert not any(r["pinned"] for r in entries)
    data, _ = feed.read(ctx.db, 1, {"one"}, None)
    assert not any(c["kind"] == "match" for c in data)
    result = assets.batch(ctx.db, tmp_path)
    assert result["checked"] == 4 and not result["filled"]
    assert all("一致" in i["detail"] for i in client.get(BASE + "stream?tab=match").json()["items"])
    with ctx.db.catalog_db() as conn:
        assert conn.execute("SELECT count(*) FROM catalog_items WHERE content_type='cn_selfie'").fetchone()[0] == 4
    with ctx.db.user_db() as conn:
        assert not conn.execute("SELECT 1 FROM download_tasks").fetchone()


def test_idle_and_lock(api, tmp_path, monkeypatch):
    client, ctx = api
    iid = local(ctx, tmp_path, "one", "first.mp4", "独立作品")
    monkeypatch.setattr(assets, "busy", lambda db: True)
    assert assets.batch(ctx.db, tmp_path)["state"] == "busy"
    monkeypatch.setattr(assets, "busy", lambda db: False)

    def edit(*args, **kw):
        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET poster_path='manual' WHERE id=?", (iid,))
        return "auto"

    monkeypatch.setattr(assets, "extract_smart_frame_poster", edit)
    assert assets.batch(ctx.db, tmp_path)["filled"] == 0
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT poster_path FROM catalog_items WHERE id=?", (iid,)).fetchone()[0] == "manual"


def test_publications_and_reposts(api):
    client, ctx = api
    rows = [dict(hash=ch * 40, title=t, pub_date="", size_text="2 GB", seeders=10)
            for ch, t in zip("abcd", ["城市合集", "冬日", "星光工作室", "男男题材"])]
    for _ in range(2):
        creator_public.remember(ctx.db, rows)
    for tab in ("pack", "clip"):
        response = client.get(BASE + "stream?tab=" + tab)
        assert response.is_success and response.json()["total"] == 1
        assert "magnet:" not in response.text and "a" * 40 not in response.text


def test_account_authority_and_update(api):
    _, ctx = api
    did = "did:plc:" + "a" * 24
    avatar = "https://cdn.bsky.app/img/avatar/plain/" + did + "/" + "b" * 32 + "@jpeg"
    row = dict(did=did, handle="sample.example", displayName="城市日记", description="男摄影师", avatar=avatar)
    assert directory.account(dict(row, avatar=avatar.replace(did, "other")))["avatar"] == ""
    assert not directory.account(dict(row, description="男摄影师 工作室"))
    assert not directory.account(dict(row, description="仅同名"))
    assert directory.account(row)["role"]

    class Public:
        def _fetch(self, url, limit):
            assert "searchActors" in url
            return 200, {}, json.dumps({"actors": [row]}).encode()

        def _cache_candidate(self, url, face, hashes, owner):
            assert owner == did and url == avatar

    assert directory.refresh(ctx.db, Public())["state"] == "off"
    with ctx.db.user_db() as c:
        directory.put(c, directory.ENABLED, True)
    assert directory.refresh(ctx.db, Public())["added"] == 1
    assert directory.refresh(ctx.db, Public())["state"] == "cooldown"
    assert sum(r["kind"] == "account" for r in feed.read(ctx.db, 1, set(), None)[0]) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local frame decoder unavailable")
def test_local_video_replay(api, tmp_path):
    client, ctx = api
    video = tmp_path / "scene.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=400x300:rate=6",
                    "-t", "5", "-c:v", "mpeg4", str(video)], check=True)
    local(ctx, tmp_path, "local-video", "sample.mp4", "十二月", video.read_bytes())
    result = assets.batch(ctx.db, ctx.creator_visuals.cache_dir.parent)
    assert result["filled"] == 1, result
    assert not assets.batch(ctx.db, ctx.creator_visuals.cache_dir.parent)["filled"]
    item = client.get(BASE + "stream?tab=clip").json()["items"][0]
    assert client.get(item["images"][0]).is_success


def test_recheck_profiles(api):
    client, ctx = api
    did = "did:plc:" + "b" * 24
    profile = dict(did=did, handle="today.example", displayName="自然光", description="男摄影师")
    class Public:
        def _fetch(self, url, limit):
            data = {"actors": [profile]} if "searchActors" in url else {"profiles": [dict(profile, displayName="新名字")]}
            return 200, {}, json.dumps(data).encode()

    with ctx.db.user_db() as c:
        directory.put(c, directory.ENABLED, True)
    import time
    now = int(time.time())
    assert directory.refresh(ctx.db, Public(), clock=lambda: now)["added"] == 1
    assert directory.refresh(ctx.db, Public(), clock=lambda: now + 86500)["added"] == 0
    items = client.get(BASE + "stream?tab=role").json()["items"]
    assert len(items) == 1 and items[0]["title"] == "新名字"


def test_no_false_duplicate_or_credit(api, tmp_path):
    client, ctx = api
    for label, content in (("first", b"123"), ("next", b"124")):
        local(ctx, tmp_path, label, "same.mp4", "城市", content)
    assert assets.batch(ctx.db, tmp_path)["checked"] == 2
    assert "待核对" in client.get(BASE + "stream?tab=match").json()["items"][0]["detail"]
    actor = dict(social_handle="sample", canonical_name="BlueSky")
    row = dict(id=1, unassigned=True, actors_json="[]", locked_fields_json="[]", rel_path="BlueSky/file.mp4",
               title="色彩 @sample")
    assert feed.suggest_handles([row], [actor]) == {1:"BlueSky"}
    assert not feed.suggest_handles([row], [actor, actor])
    assert not feed.suggest_handles([dict(row, locked_fields_json='["actors"]')], [actor])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local decoder unavailable")
def test_mounted_video(api, tmp_path, monkeypatch):
    client, ctx = api
    video = tmp_path / "scene.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=400x300:rate=6",
                    "-t", "5", "-c:v", "mpeg4", "-movflags", "+faststart", str(video)], check=True)
    local(ctx, tmp_path, "mount", "sample.mp4", "画展", video.read_bytes())
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET config_json=? WHERE library_key='mount'", ('{"is_cloud_mount":true}',))
    assert assets.batch(ctx.db, tmp_path)["attempted"] == 0
    worker = ctx.cloud_cover_drip
    with monkeypatch.context() as m:
        m.setattr(worker, "_is_user_busy", lambda: True)
        assert worker.run_one_step()["action"] == "yield_busy"
    result = worker.run_one_step()
    assert result["action"] == "extracted", result
    assert worker.run_one_step()["action"] == "idle"
    item = client.get(BASE + "stream?tab=clip").json()["items"][0]
    assert "tempcover" in item["images"][0]
    assert client.get(item["images"][0]).is_success
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT poster_path FROM catalog_items WHERE content_type='cn_selfie'").fetchone()[0] == ""


def test_folding_and_brand_collision(api, tmp_path):
    from server.domains.creators import ingest_creator_trends
    client, ctx = api
    for lib in ("alpha", "beta"):
        local(ctx, tmp_path, lib, "record.mp4", "城中日记")
    assert client.get(BASE + "stream?tab=clip").json()["total"] == 2
    assert assets.batch(ctx.db, tmp_path)["checked"] == 2
    cards = client.get(BASE + "stream?tab=clip").json()["items"]
    assert len(cards) == 1 and len(cards[0]["members"]) == 2
    with ctx.db.catalog_db() as c:
        assert c.execute("SELECT count(*) FROM catalog_sources").fetchone()[0] == 2
    entry = dict(canonical_name="UrbanAlbum", kind="cn_studio", handles=["@city"])
    assert ingest_creator_trends(ctx.db, [entry])["added"] == 1
    assert ingest_creator_trends(ctx.db, [dict(entry, kind="cn_selfie")])["rejected"] == 1
    assert ingest_creator_trends(ctx.db, [dict(entry, handles=["@town"])])["rejected"] == 1
    assert client.get(BASE[:-1]+"?category=people&q=UrbanAlbum").json()["total"] == 0
    assert client.get(BASE[:-1]+"?category=cn_studio&q=UrbanAlbum").json()["total"] == 1


def test_wrong_ready_id_never_supplies_art(api, tmp_path):
    client, ctx = api
    iid = local(ctx, tmp_path, "album", "sample.mp4", "旧图")
    with ctx.db.catalog_db() as conn:
        key = conn.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (iid,)).fetchone()[0]
    with ctx.db.user_db() as c:
        c.execute("INSERT INTO temp_cover(user_id,canonical_key,file_id,ms,ready,updated_at) VALUES(1,?,9999,0,1,'')", (key,))
    assert not client.get(BASE+"stream?tab=clip").json()["items"][0]["images"]


def test_pack_cover_queue_shares_identity_and_retries_sibling(api, tmp_path):
    import time
    _, ctx = api
    local(ctx, tmp_path, "cloud", "one.mp4", "春日合辑")
    local(ctx, tmp_path, "cloud", "two.mp4", "春日合辑")
    local(ctx, tmp_path, "cloud", "three.mp4", "夏日合集", b"different")
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET config_json=? WHERE library_key='cloud'", ('{"is_cloud_mount":true}',))
    worker = ctx.cloud_cover_drip
    rows, _, _ = worker._queue({"attempts": 0})
    first = rows[0]
    retry = {first["token"]: {"reason": "unsupported", "retry": time.time()+86400}}
    again, _, _ = worker._queue({"attempts": 2, "errors": retry})
    assert again[0]["pack"] == first["pack"] and again[0]["item_id"] != first["item_id"]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET poster_path='user' WHERE id=?", (first["item_id"],))
    waiting, _, _ = worker._queue({"attempts": 4})
    assert waiting[0]["pack"] != first["pack"]
    assert any(r["pack"] == first["pack"] for r in waiting)


def archive_row(handle="springlight", **kw):
    data = dict(id="12345", name="SpringLight", screen_name=handle,
                avatar_url=f"/api/media?key=avatars%2F{handle}_400x400.jpg",
                is_blocked=0, is_suspended=0)
    return {**data, **kw}


def test_x_archive_rejects_conflicts_and_other_media():
    from server.ingest.cn_archive import accounts
    good = archive_row()
    assert len(list(accounts([good]))) == 1
    assert not list(accounts([good, archive_row("imposter")]))
    assert not list(accounts([good, archive_row(id="55555")]))
    for change in (dict(name="名字工作室"), dict(is_suspended=1), dict(is_blocked=1),
                   dict(avatar_url="https://example.org/p.png"), dict(screen_name="swapped"),
                   dict(avatar_url="/api/media?key=avatars%2F..%2Fprivate")):
        assert not list(accounts([archive_row(**change)]))


def test_archive_overlay_and_withdrawal(api, monkeypatch):
    import io
    import time
    from PIL import Image
    from server.domains.creators import ingest_creator_trends
    from server.ingest import cn_archive as arc
    client, ctx = api
    service = ctx.creator_visuals
    body = io.BytesIO()
    Image.new("RGB", (320, 320), (40, 90, 110)).save(body, "JPEG")
    calls = []

    def fetch(url, limit):
        calls.append(url)
        if url == arc.URL:
            return 200, {}, json.dumps([archive_row()]).encode()
        assert url == arc.CDN + "avatars/springlight_400x400.jpg"
        return 200, {"content-type": "image/jpeg"}, body.getvalue()

    monkeypatch.setattr(service, "_fetch", fetch)
    monkeypatch.setattr(service, "schedule_discovery", lambda: True)
    assert arc.refresh(ctx.db, service)["state"] == "off" and not calls
    assert client.post(BASE+"directory", json={"source":"x", "enabled":True}).is_success
    assert client.post(BASE+"directory", json={"source":"evil", "enabled":True}).status_code == 422
    ingest_creator_trends(ctx.db,[dict(canonical_name="SpringLight", handles=["@springlight"], kind="twitter_creator")])
    now = time.time()
    assert arc.refresh(ctx.db, service)["confirmed"] == 1
    assert client.get(BASE+"stream?tab=account").json()["total"] == 1
    url = BASE[:-1]+"?category=people&q=SpringLight"
    assert client.get(client.get(url).json()["items"][0]["avatar_url"]).is_success
    with ctx.db.user_db() as c:
        assert c.execute("SELECT avatar_url FROM creator_discover_entries WHERE canonical_name='SpringLight'").fetchone()[0] == ""
        c.execute("UPDATE creator_discover_entries SET handles_json='[]' WHERE canonical_name='SpringLight'")
    assert not client.get(url).json()["items"][0]["avatar_url"]
    assert arc.refresh(ctx.db, service, clock=lambda:now+3700)["confirmed"] == 0
    monkeypatch.setattr(service, "_fetch", lambda *a:(503, {}, b""))
    assert arc.refresh(ctx.db, service, clock=lambda:now+7400)["state"] == "failed"
    assert client.get(BASE+"stream?tab=account").json()["total"] == 1
    assert client.post(BASE+"directory", json={"source":"x", "enabled":False}).is_success
    assert not client.get(BASE+"stream?tab=account").json()["items"]


def test_archive_disable_during_fetch(api,monkeypatch):
    from server.ingest import cn_archive as arc
    _, ctx = api
    with ctx.db.user_db() as c:
        directory.put(c, arc.ENABLED, True)

    def withdraw(*args):
        with ctx.db.user_db() as c:
            directory.put(c, arc.ENABLED, False)
        return 200, {}, json.dumps([archive_row()]).encode()

    monkeypatch.setattr(ctx.creator_visuals, "_fetch", withdraw)
    assert arc.refresh(ctx.db, ctx.creator_visuals)["state"] == "off"
    with ctx.db.user_db() as c:
        assert not directory.get(c, arc.INDEX, {})


def test_public_avatar_crosscheck(api, monkeypatch):
    import io
    import time
    from PIL import Image
    from server.ingest import cn_identity as identity
    from server.domains.creators import ingest_creator_trends
    client, ctx = api
    service = ctx.creator_visuals
    monkeypatch.setattr(service, "schedule_discovery", lambda: False)
    monkeypatch.setattr(identity, "PUBLIC", {})
    image = io.BytesIO()
    Image.new("RGB", (320, 320), (43, 66, 88)).save(image, "JPEG")
    calls = []
    status = {"uid": "123456", "fail": False}

    def fetch(url, limit):
        calls.append(url)
        if url.startswith("https://cdn3.fansly.com/"):
            return 200, {"content-type": "image/jpeg"}, image.getvalue()
        assert url == "https://api.fansly.com/api/v1/account?usernames=springlight"
        if status["fail"]:
            return 503, {}, b""
        uid = status["uid"]
        photo = dict(id="654321", accountId=uid, status=1, type=1,
                     locations=[dict(location=f"https://cdn3.fansly.com/{uid}/654321.jpg?temporary=1")])
        user = dict(username="SpringLight", id=uid, statusId=3, avatar=photo,
                    profileSocials=[dict(providerId="1", handle="springlight")])
        return 200, {}, json.dumps(dict(success=True, response=[user])).encode()

    monkeypatch.setattr(service, "_fetch", fetch)
    ingest_creator_trends(ctx.db, [dict(canonical_name=n, kind="onlyfans", platform="Fansly")
                                   for n in ("SpringLight", "NeverSent")],
                           source_kind="live_trend", source_plugin="builtin_live_trends")
    def release(idx):
        return dict(hash=str(idx)*40, title=f"Fansly - SpringLight - Season {idx}", size_text="", pub_date="")
    creator_public.remember(ctx.db, [release(1), release(1)])
    assert identity.refresh(ctx.db, service)["state"] == "off" and not calls
    assert client.post(BASE+"directory", json={"source": "identity", "enabled": True}).is_success
    now = int(time.time())
    def run(day):
        return identity.refresh(ctx.db, service, clock=lambda: now+identity.DAY*day)

    assert run(0)["confirmed"] == 0 and not calls
    creator_public.remember(ctx.db, [release(2)])
    assert identity.refresh(ctx.db, service, clock=lambda: now+4000, stop=lambda: True)["state"] == "paused"
    assert not calls and run(1)["confirmed"] == 1
    assert run(1)["state"] == "cooldown" and len(calls) == 2

    def picture():
        return client.get(BASE.rstrip("/"), params={"q": "SpringLight"}).json()["items"][0]["avatar_url"]

    img = picture()
    assert img and client.get(img).is_success
    with ctx.db.user_db() as conn:
        assert "temporary" not in str(directory.get(conn, identity.INDEX, {}))
        assert conn.execute("select count(*) from download_tasks").fetchone()[0] == 0
    status["fail"] = True
    assert run(2)["confirmed"] == 1 and picture() == img
    status.update(uid="111111", fail=False)
    assert run(3)["confirmed"] == run(4)["confirmed"] == 0 and not picture()
    status.update(uid="123456")
    assert run(5)["confirmed"] == 1
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE creator_discover_entries SET handles_json='[\"@different\"]' "
                     "WHERE canonical_name='SpringLight'")
    assert not picture() and run(6)["confirmed"] == 0


def test_public_avatar_id_and_media_boundaries(api, monkeypatch):
    from server.ingest import cn_identity as identity
    _, ctx = api
    service = ctx.creator_visuals
    user = dict(id="123456", screen_name="springlight", protected=False,
                avatar_url="https://pbs.twimg.com/profile_images/1234/avatar_normal.jpg")
    monkeypatch.setattr(identity, "_request", lambda *_: dict(user=user))
    assert identity._twitter(service, "SpringLight", "123456", "SpringLight")[1].endswith("_400x400.jpg")
    for change in (dict(id="123457"), dict(protected=True), dict(screen_name="someoneelse"),
                   dict(avatar_url="https://pbs.twimg.com.example.org/profile_images/1234/avatar.jpg")):
        monkeypatch.setattr(identity, "_request", lambda *_: dict(user={**user, **change}))
        with pytest.raises(identity.Conflict):
            identity._twitter(service, "SpringLight", "123456", "SpringLight")
    profile = dict(id="123456", username="springlight", statusId=3,
                   profileSocials=[dict(providerId="1", handle="springlight")],
                   avatar=dict(accountId="123456", id="654321", status=1, type=1,
                               locations=[dict(location="https://cdn3.fansly.com/222222/654321.png")]))
    monkeypatch.setattr(identity, "_request", lambda *_: dict(success=True, response=[profile]))
    with pytest.raises(identity.Conflict):
        identity._fansly(service, "springlight", "123456", "springlight")


def test_public_profile_requires_exact_backlink(api, monkeypatch):
    from server.ingest import cn_identity as identity
    _, ctx = api
    user = dict(id="123456", screen_name="springlight", protected=False,
                avatar_url="https://pbs.twimg.com/profile_images/1234/avatar_normal.jpg")
    monkeypatch.setattr(identity, "_request", lambda *_: dict(user=user))
    for url in ("", "https://onlyfans.com/springlight2", "https://onlyfans.com.evil.test/springlight",
                "https://example.org/?redirect=https://onlyfans.com/springlight"):
        user["website"] = {"url": url}
        with pytest.raises(identity.Conflict):
            identity._twitter(ctx.creator_visuals, "springlight", "", "springlight")
    user["website"] = {"url": "https://onlyfans.com/SpringLight/"}
    assert identity._twitter(ctx.creator_visuals, "springlight", "", "springlight")[0] == "x:123456"


def test_automatic_avatar_yields_to_edit_or_disable(api, monkeypatch):
    from server.ingest import cn_identity as identity
    from server.domains.creators import ingest_creator_trends
    _, ctx = api
    service = ctx.creator_visuals
    monkeypatch.setattr(identity, "PUBLIC", {})
    ingest_creator_trends(ctx.db, [dict(canonical_name="SpringLight", kind="onlyfans", platform="OnlyFans")],
                           source_kind="live_trend", source_plugin="builtin_live_trends")
    creator_public.remember(ctx.db, [dict(hash=str(i)*40, title=f"OnlyFans - SpringLight - Season {i}",
                                           size_text="", pub_date="") for i in (1, 2)])
    with ctx.db.user_db() as conn:
        directory.put(conn, identity.ENABLED, True)

    def disable(*args, **kwargs):
        with ctx.db.user_db() as conn:
            directory.put(conn, identity.ENABLED, False)
        return "x:123456", "unused"

    monkeypatch.setattr(identity, "_twitter", disable)
    monkeypatch.setattr(service, "_cache_candidate", lambda *a, **k: pytest.fail("disabled"))
    assert identity.refresh(ctx.db, service)["state"] == "off"
    with ctx.db.user_db() as conn:
        directory.put(conn, identity.ENABLED, True)
    monkeypatch.setattr(identity, "_twitter", lambda *a, **kw: ("x:123456", "unused"))

    def edit(*a, **kw):
        with ctx.db.user_db() as conn:
            conn.execute("UPDATE creator_discover_entries SET avatar_url='manual-change' "
                         "WHERE canonical_name='SpringLight'")
        return "discard", 0

    monkeypatch.setattr(service, "_cache_candidate", edit)
    assert identity.refresh(ctx.db, service)["confirmed"] == 0
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT avatar_url FROM creator_discover_entries WHERE canonical_name='SpringLight'").fetchone()[0] == "manual-change"


def test_verified_fallback_requires_fresh_stable_account(api, monkeypatch):
    import time
    from server.ingest import cn_identity as identity
    from server.domains import creators
    _, ctx = api
    svc = ctx.creator_visuals
    profile = dict(canonical_name="SpringLight", kind="twitter_creator", platform="X", handles=[])
    monkeypatch.setattr(creators, "load_cn_creators_seed", lambda: [profile])
    monkeypatch.setattr(identity, "PUBLIC", {"SpringLight": ("SpringLight", "123456", "", "")})
    creators.ingest_creator_trends(ctx.db, [profile], source_kind="curated")
    with ctx.db.user_db() as conn:
        directory.put(conn, identity.ENABLED, True)
    now = int(time.time())
    fallback = dict(screen_name="SpringLight", id="123456", protected=False, fetched_on=now,
                    profile_image_url="https://pbs.twimg.com/profile_images/1234/avatar_normal.jpg")
    primary = {}
    calls = []

    def fetch(url, limit):
        calls.append(url)
        if url == "https://api.fxtwitter.com/SpringLight":
            return (200, {}, json.dumps({"user": primary}).encode()) if primary else (404, {}, b"")
        assert url == "https://api.vxtwitter.com/SpringLight"
        return 200, {}, json.dumps(fallback).encode()

    monkeypatch.setattr(svc, "_fetch", fetch)
    monkeypatch.setattr(svc, "_cache_candidate", lambda *a, **kw: ("photo", 0))
    assert identity.refresh(ctx.db, svc)["confirmed"] == 1 and len(calls) == 2
    primary.update(fallback, id="999999")
    assert identity.refresh(ctx.db, svc, clock=lambda: now + 90000)["confirmed"] == 0 and len(calls) == 3
    fallback.update(fetched_on=now - 8*86400)
    with pytest.raises(ValueError):
        identity._twitter(svc, "SpringLight", "123456", "SpringLight", backup=True)


def test_stream_uses_explicit_avatar_slot_before_filtering(api, monkeypatch):
    client, ctx = api
    urls = {"face": "/signed/portrait", "art": "/signed/cover"}
    monkeypatch.setattr(type(ctx), "public_image_url", lambda self, ref: urls.get(ref, ""))
    rows = [
        {"images": ["gone", "face", "art", "face"], "avatar_index": 1},
        {"images": ["gone", "art"], "avatar_index": 0},
        {"images": ["art"]},
        {"images": ["art"], "avatar_index": -1},
    ]
    monkeypatch.setattr(feed, "page", lambda *args: {"items": rows})
    cards = client.get(BASE + "stream?tab=account").json()["items"]
    assert cards[0]["images"] == [urls["face"], urls["art"], urls["face"]]
    assert [c["avatar_url"] for c in cards] == [urls["face"], "", "", ""]
    assert all(c["preview_images"] == [urls["art"]] and "avatar_index" not in c for c in cards)
