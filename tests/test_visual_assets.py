import json
import time
from urllib.parse import quote

from PIL import Image
from test_cn_discovery import local
from test_cn_portraits import BASE, feed, jpeg
from test_subscription_inventory import api

from server.domains import cn_discovery, visual_assets
from server.domains.creators import ingest_creator_trends
from server.ingest import cn_directory, cn_portraits, creator_public


def distinct_feed(name):
    head, second = feed(name).decode().split("</item>", 1)
    return (head + "</item>" + second.replace("摄影集", "画册")).encode()


def test_unknown_author_public_index_and_private_boundary(api, monkeypatch):
    client, ctx = api
    service = ctx.creator_visuals
    monkeypatch.setattr(service, "schedule_warmup", lambda *a, **k: 0)
    name = "青山里的风"
    assert name not in cn_portraits.TAGS and name not in cn_portraits.GALLERY
    item = dict(canonical_name=name, kind="cn_selfie", platform="Twitter")
    assert ingest_creator_trends(ctx.db, [item], source_plugin="builtin_live_trends",
                                 source_kind="live_trend")["added"] == 1
    ingest_creator_trends(ctx.db, [dict(item, canonical_name="NeverSend")])
    links = []
    site = cn_portraits.SITE
    url = site + "tag/" + quote(name).lower() + "/"
    def fetch(link, limit):
        links.append(link)
        if link == site + "tags/":
            return 200, {}, f'<a href="{url}">{name} (4)</a>'.encode()
        if link == url + "feed/":
            return 200, {}, distinct_feed(name)
        if link == cn_portraits.MEDIA + quote(name) + "/1.jpg":
            return 200, {"content-type": "image/jpeg"}, jpeg()
        raise AssertionError(link)

    monkeypatch.setattr(service, "_fetch", fetch)
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE creator_discover_entries SET dismissed=1 WHERE source_kind='curated'")
        cn_directory.put(conn, cn_portraits.ENABLED, True)
    now = int(time.time())
    for i in (1, 2):
        creator_public.remember(ctx.db, [dict(hash=str(i)*40, title=f"【{name}】 日光 {i}",
                                              size_text="", pub_date="")])
        result = cn_portraits.refresh(ctx.db, service, clock=lambda: now + i*3601)
        assert result["confirmed"] == i-1
    assert len(links) == 3
    row = client.get(BASE, params={"q": name}).json()["items"][0]
    assert not row["avatar_url"] and client.get(row["preview_images"][0]).is_success
    people = cn_discovery.read(ctx.db, 1, None, service)[0]
    entry = next(e for e in people if e["kind"] == "person" and e["title"] == name)
    assert "avatar_index" not in entry and entry["images"] == row["preview_images"]
    with ctx.db.user_db() as conn:
        assert conn.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 0
        original = cn_directory.get(conn, creator_public.CACHE, [])
        cn_directory.put(conn, creator_public.CACHE, original[:1])
    assert not client.get(BASE, params={"q": name}).json()["items"][0]["preview_images"]
    with ctx.db.user_db() as conn:
        cn_directory.put(conn, creator_public.CACHE, original)
        conn.execute("UPDATE creator_discover_entries SET handles_json='[\"changed\"]' WHERE canonical_name=?", (name,))
    assert not client.get(BASE, params={"q": name}).json()["items"][0]["preview_images"]


def test_public_index_rejects_bad_routes():
    for url in ("https://other.test/tag/riverside/", cn_portraits.SITE+"tag/riverside2/",
                cn_portraits.SITE+"tag/..%2Friverside/", cn_portraits.SITE+"tag/riverside/?id=1"):
        assert not cn_portraits._public_tags(f'<a href="{url}">RiverSide (2)</a>'.encode())


def test_unseen_pack_uses_member_stills_and_respects_scope(api, tmp_path):
    client, ctx = api
    name = "未见山谷 合集"
    ids = [local(ctx, tmp_path, "own", f"scene{i}.mp4", name) for i in range(2)]
    local(ctx, tmp_path, "other", "scene0.mp4", name)
    root = ctx.settings.assets_dir / "stills"
    root.mkdir(parents=True, exist_ok=True)
    paths = [root / f"{n}.jpg" for n in range(3)]
    for j, path in enumerate(paths):
        Image.new("RGB", (240, 160), (20*j, 40, 100)).save(path)
    with ctx.db.catalog_db() as conn:
        for iid, refs in zip(ids, (paths[:2], paths[2:])):
            conn.execute("UPDATE catalog_items SET extrafanart_json=? WHERE id=?",
                         (json.dumps([str(p) for p in refs]), iid))

    def packs(libs):
        rows, _ = cn_discovery.read(ctx.db, 1, libs, None)
        return [row["images"] for row in rows if row["kind"] == "pack"]

    assert packs(set()) == []
    assert packs({"other"}) == [[]]
    assert packs({"own"}) == [[str(paths[2]), str(paths[0]), str(paths[1])]]
    result = client.get(BASE + "/stream?tab=pack").json()
    urls = next(i["images"] for i in result["items"] if i["images"])
    assert len(urls) == 3 and all(client.get(url).is_success for url in urls)
    paths[2].unlink()
    assert packs({"own"}) == [[str(p) for p in paths[:2]]]


def test_manual_image_beats_every_automatic_candidate():
    row = dict(canonical_key="work", poster_path="unrelated", fanart_path="", extrafanart_json="[]")
    visual_assets.decorate([row], {"work": ("selected", "selected", True)}, [])
    assert row["manual_art"] and row["art"] == ["selected"]


def test_reassigned_capture_defers_to_sibling(api, tmp_path):
    _, ctx = api
    a, b = [local(ctx, tmp_path, "cloud", f"clip{n}.mp4", "乡间合集") for n in range(2)]
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE libraries SET config_json=? WHERE library_key='cloud'", ('{"is_cloud_mount":true}',))
        key = c.execute("SELECT canonical_key FROM catalog_items WHERE id=?", (a,)).fetchone()[0]
    with ctx.db.user_db() as u:
        u.execute("INSERT INTO temp_cover(user_id,canonical_key,file_id,ms,ready,updated_at) VALUES(1,?,9999,0,1,'')", (key,))
    rows, _, reasons = ctx.cloud_cover_drip._queue({})
    assert [r["item_id"] for r in rows] == [b] and reasons["source_changed"] == 1
    with ctx.db.catalog_db() as c:
        c.execute("UPDATE catalog_items SET title='新名称' WHERE id=?", (b,))
    assert ctx.cloud_cover_drip._install(rows[0], tmp_path/"x", tmp_path) == "changed"


def test_unknown_reposts_and_group_credits_are_insufficient(api):
    _, ctx = api
    name = "青山里的风"
    creator_public.remember(ctx.db, [dict(hash=str(i)*40, title=f"【{name}】 相同作品", size_text="", pub_date="")
                                     for i in (1, 2)])
    with ctx.db.user_db() as conn:
        assert name not in cn_portraits._release_authors(conn)
    for raw in (feed(name), distinct_feed(name).decode().replace("摄影集", "双人合作").encode(),
                distinct_feed(name).decode().replace("画册", "同演").encode()):
        assert not cn_portraits._catalog(raw, name, indexed=True, require_distinct=True)
