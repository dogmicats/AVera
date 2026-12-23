import io
import json
from urllib.parse import quote

from PIL import Image, ImageDraw
from test_subscription_inventory import api

from server.domains.creators import ingest_creator_trends, load_cn_creators_seed
from server.ingest import cn_portraits as provider, creator_public
from server.ingest.cn_directory import get

BASE = "/api/v1/creators/discover"


def feed(name, *, title="", path="", posts=("one", "two")):
    title = title or f"{name} 摄影集"
    image = provider.MEDIA + (path or name + "/1.jpg")
    items = [f"""<item><title>{title}</title><link>{provider.SITE}{slug}/</link>
              <category>{name}</category><content:encoded><![CDATA[
              <img src="{image}" title="{title} 1"/>]]></content:encoded></item>""" for slug in posts]
    return ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
            + "".join(items) + "</channel></rss>").encode()


def test_tagged_cover_requires_consistent_subject():
    name = "小桃酱"
    assert provider._catalog(feed(name), name) == provider.MEDIA + quote(name) + "/1.jpg"
    for changes in [dict(posts=("one", "one")), dict(title=name+"、其他演员"), dict(title=name+"小鸟酱"),
                    dict(path="其他人/1.jpg"), dict(path=name+"/../0.jpg"), dict(title=name+"偷拍")]:
        assert not provider._catalog(feed(name, **changes), name)
    assert not provider._catalog(feed("private"), "private")


def card(handle, template, *, link=None):
    person = {"@type": "Person", "image": template.format(handle),
              "sameAs": ["https://onlyfans.com/" + (link or handle)]}
    return (f'<title>Creator (@{handle})</title><meta property="og:image" content="{template.format(handle)}">'
            f'<script type="application/ld+json">{json.dumps(person)}</script>').encode()


def test_profile_link_and_image_must_match():
    template = provider.DIRECTORIES[0][1]
    assert provider._profile(card("spring", template), "spring", template)
    for html in (card("spring", template, link="spring2"), card("spring", "https://example.org/logo"),
                 card("spring2", template), card("spring", template) + card("spring", "https://example.org/evil")):
        assert not provider._profile(html, "spring", template)


def jpeg(color="red"):
    buf = io.BytesIO()
    img = Image.new("RGB", (320, 320), "white")
    ImageDraw.Draw(img).ellipse((40, 40, 250, 260), fill=color)
    img.save(buf, "JPEG")
    return buf.getvalue()


def test_secondary_art_and_withdrawal(api, monkeypatch):
    client, ctx = api
    svc = ctx.creator_visuals
    monkeypatch.setattr(svc, "schedule_discovery", lambda: False)
    monkeypatch.setattr(svc, "schedule_warmup", lambda *a, **kw: 0)
    name = "小桃酱"
    seed = next(s for s in load_cn_creators_seed() if s["canonical_name"] == name)
    monkeypatch.setattr(provider, "TAGS", {name})
    monkeypatch.setattr(provider, "GALLERY", {})
    ingest_creator_trends(ctx.db, [seed], source_kind="curated")
    ingest_creator_trends(ctx.db, [dict(canonical_name="SpringLight", kind="onlyfans", platform="OnlyFans")],
                           source_kind="live_trend", source_plugin="builtin_live_trends")
    ingest_creator_trends(ctx.db, [dict(canonical_name="DoNotSend", kind="onlyfans", platform="OnlyFans")])
    creator_public.remember(ctx.db, [dict(hash=str(i)*40, title=f"OnlyFans - SpringLight - Season {i}",
                                          size_text="", pub_date="") for i in (1, 2)])
    calls = []

    def fetch(url, limit):
        calls.append(url)
        if url.startswith(provider.SITE):
            return 200, {}, feed(name)
        for root, template in provider.DIRECTORIES:
            if url == root+"springlight":
                return 200, {}, card("springlight", template)
        assert url.startswith(provider.MEDIA) or url in [t.format("springlight") for _, t in provider.DIRECTORIES]
        return 200, {"content-type": "image/jpeg"}, jpeg("blue" if url.startswith(provider.MEDIA) else "red")

    monkeypatch.setattr(svc, "_fetch", fetch)
    assert provider.refresh(ctx.db, svc)["state"] == "off" and not calls
    assert client.post(BASE+"/directory", json={"source": "portraits", "enabled": True}).is_success
    assert client.get(BASE+"/stream?tab=account").json()["portraits"]
    assert provider.refresh(ctx.db, svc, stop=lambda: True)["state"] == "paused" and not calls
    assert provider.refresh(ctx.db, svc)["confirmed"] == 2
    assert provider.refresh(ctx.db, svc)["state"] == "cooldown"

    def read(q):
        return client.get(BASE, params={"q": q}).json()["items"][0]

    portrait = read("SpringLight")
    cover = read(name)
    assert not cover["avatar_url"] and len(cover["preview_images"]) == 1
    assert client.get(cover["preview_images"][0]).is_success
    assert client.get(portrait["avatar_url"]).is_success and not portrait["preview_images"]
    with ctx.db.user_db() as conn:
        assert "https://" not in str(get(conn, provider.INDEX, {}))
        assert conn.execute("SELECT count(*) FROM download_tasks").fetchone()[0] == 0
        conn.execute("UPDATE creator_discover_entries SET handles_json='[\"@other\"]' "
                     "WHERE canonical_name='SpringLight'")
    assert not read("SpringLight")["avatar_url"]
    assert client.post(BASE+"/directory", json={"source": "portraits", "enabled": False}).is_success
    assert not read(name)["preview_images"]


def test_same_layout_different_picture_is_rejected():
    assert provider._same_picture(io.BytesIO(jpeg()), io.BytesIO(jpeg()))
    assert not provider._same_picture(io.BytesIO(jpeg()), io.BytesIO(jpeg("blue")))


def test_album_uses_captioned_cover_only():
    subject = "鱼子酱"
    path = "/wp-content/uploads/2026/06/yu-zi-jiang-fish_1.jpg"
    raw = (f'<meta property="og:image" content="{provider.ART}{path}">'
           f'<meta property="og:title" content="鱼子酱fish角色写真">'
           f'<img src="{path}" alt="鱼子酱Fish 写真图片 1"/>')
    assert provider._album(raw.encode(), subject) == provider.ART + path
    for wrong in (raw.replace("Fish ", "Fish同框 "), raw.replace("fish角色", "角色"),
                  raw.replace('src="/', 'src="/other/'), raw.replace("tujianshe.com", "tujianshe.com.test")):
        assert not provider._album(wrong.encode(), subject)
