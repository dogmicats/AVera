"""Search results and receiver dispatch with a private test database."""
from concurrent.futures import ThreadPoolExecutor

from test_download_intents import BASE, LEFT, planned, confirm
from test_download_selection import grant, bind, scoped, sent, wake
from test_subscription_inventory import api


def test_exact_discovery_confirmation(scoped):
    client, ctx, receiver, _ = scoped
    grant(ctx)
    bind(client)
    uri = "magnet:?xt=urn:btih:" + "f"*40 + "&dn=sample.mp4"
    result = ctx.downloads.links.offer_discovery(1, {"items": [{"uri": uri, "source": "chart_archive"}]})
    data = dict(origin="discovery", title="sample", selected_uri=uri,
                download_ticket=result["items"][0]["download_ticket"])
    path = BASE + "/links/save"
    assert not client.post(path, json={**data, "selected_uri": uri + "&tr=changed"}).is_success
    assert not client.post(path, json={**data, "download_ticket": "0"*32}).is_success
    assert not sent(receiver)
    link = client.post(path, json=data).json()["id"]
    assert client.post(path, json=data).json()["id"] == link
    draft = dict(link_id=link, provider=LEFT,
                 selection_revision=client.get(BASE + "/choices").json()["selection"]["revision"])
    view = planned(client, draft)
    assert view.get("resource_only") and not view["number"] and view["can_confirm"], view
    assert not view["auto_submit"] and not sent(receiver)
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: confirm(client, draft, view), range(2)))
    assert sorted(r.status_code for r in replies) == [200, 409], [r.text for r in replies]
    wake(ctx)
    wake(ctx)
    assert len(sent(receiver)) == 1
    assert not planned(client, draft)["can_confirm"]


def test_select_only_owned_legacy_and_preserve_manual(api):
    import io
    import json
    import base64
    from PIL import Image
    from test_creator_profiles import board
    from server.domains.creator_visuals import _owner_prefix, qualified_image
    client, ctx = api
    board(ctx.db)
    vis = ctx.creator_visuals
    key = "harborstation"
    buf = io.BytesIO()
    Image.new("RGB", (144, 144), "#abbcde").save(buf, format="WEBP")
    legacy = ["c3" + _owner_prefix(x)[2:] + "f"*24 + ".webp" for x in (key, "unknown")]
    for name in legacy:
        (vis.cache_dir / name).write_bytes(buf.getvalue())
    with ctx.db.user_db() as conn:
        conn.execute("UPDATE creator_discover_entries SET preview_images_json=? WHERE canonical_key=?",
                     (json.dumps([vis.asset_url(x) for x in legacy]), key))
    root = "/api/v1/creators/discover"
    def post(**fields):
        return client.post(root + "/picture", json=dict(key=key, **fields))
    choices = post().json()
    assert choices["candidates"] == [vis.asset_url(legacy[0])]
    assert post(revision=choices["revision"], candidate=vis.asset_url(legacy[1])).status_code == 409
    assert post(revision=choices["revision"], candidate=choices["candidates"][0]).is_success
    assert post(revision=choices["revision"], upload=base64.b64encode(buf.getvalue()).decode()).status_code == 409
    assert post().json()["manual"]
    forced = vis.fetch_visuals_for_entry(key, force=True)
    assert forced["skipped"] and qualified_image(forced["avatar_url"], key)
    assert client.get(forced["avatar_url"]).status_code == 404
    url = client.get(root, params=dict(q=key)).json()["items"][0]["avatar_url"]
    assert "sig=" in url and client.get(url).content[:4] == b"RIFF"
    revision = post().json()["revision"]
    assert post(revision=revision, upload="bm90IGFuIGltYWdl").status_code == 409
    assert post(revision=revision, upload=base64.b64encode(buf.getvalue()).decode()).is_success


def test_display_keeps_real_titles_and_filters_before_presentation():
    from server.ingest.discovery_search import drama_display, allowed_listing
    listing = dict(source="net", title="小城：男同学放学回家")
    assert allowed_listing(listing) and drama_display(listing) == ("小城", "男同学放学回家")
    for changes in [dict(source="ai"), dict(manual=True), dict(locked_fields=["title"]),
                    dict(title="小城：第二季风起时")]:
        row = {**listing, **changes}
        assert drama_display(row) == (row["title"], "")
    for category in ("ＧＡＹ", "男×男", "耽美", "Boys Love", "G.A.Y"):
        assert not allowed_listing(dict(title="小城", tags=[category]))
    assert allowed_listing(dict(title="Blue Harbor"))


def test_expired_foreign_and_ed2k_search(scoped):
    from test_download_selection import RIGHT, ED
    client, ctx, other, _ = scoped
    shelf = ctx.downloads.links
    path = BASE + "/links/save"
    def offer(uid):
        item = dict(uri=ED, source="chart_archive", title="sample")
        return shelf.offer_discovery(uid, dict(items=[item]))["items"][0]["download_ticket"]
    data = dict(origin="discovery", selected_uri=ED, title="sample")
    assert not client.post(path, json=dict(data, download_ticket=offer(2))).is_success
    expired = offer(1)
    uid, uri, _, title = shelf._offers[expired]
    shelf._offers[expired] = (uid, uri, 0, title)
    assert not client.post(path, json=dict(data, download_ticket=expired)).is_success
    grant(ctx)
    bind(client, RIGHT)
    link = client.post(path, json=dict(data, download_ticket=offer(1))).json()["id"]
    draft = dict(link_id=link, provider=RIGHT,
                 selection_revision=client.get(BASE + "/choices").json()["selection"]["revision"])
    view = planned(client, draft)
    assert view["can_confirm"] and view["resource_only"] and not view["auto_submit"]
    grant(ctx, enabled=False)
    assert not confirm(client, draft, view).is_success
    wake(ctx)
    assert not sent(other) and not sent(ctx.plugins._download_providers[RIGHT]["handler"])
