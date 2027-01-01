"""Synthetic shared and account-only art in discovery samples."""
import json
import re

from PIL import Image

from server.db.personal_catalog import FIRST_PERSONAL_ID
from server.providers.base import upsert_catalog_item
from test_subscription_inventory import _source, api
from test_work_library import feed, full, second


def shared(ctx, key, year, *, poster="", fanart="", series="Shared"):
    with ctx.db.catalog_db() as db:
        iid = upsert_catalog_item(
            db, canonical_key=key, number=key, actors=full()["actors"], studio=full()["studio"],
            series=series, release_date=f"{year}-01-01", poster_path=poster, fanart_path=fanart,
        )
    _source(ctx, iid, key)
    return iid


def private(client, ctx):
    remote = "https://pics.dmm.co.jp/digital/video/pier120/pier120pl.jpg"
    feed(client, [dict(full(), poster_url=remote)])
    with ctx.db.user_db() as db:
        iid, poster = db.execute(
            "SELECT id,json_extract(fields_json,'$.cover') FROM personal_works WHERE user_id=1 AND canonical_key=?",
            (full()["number"],),
        ).fetchone()
    assert iid >= FIRST_PERSONAL_ID and re.fullmatch(f"/api/v1/pool/art/{iid}/[0-9a-f]{{32}}", poster)
    return iid, poster, remote


def test_facet_art_preserves_order_and_owner_after_catalogue_merge(api, tmp_path, monkeypatch):
    client, ctx = api
    other = second(client)
    image = tmp_path / "local.jpg"
    Image.new("RGB", (320, 180), (120, 150, 190)).save(image)
    fetched = []

    def fetch(url, context, *, public_art_only):
        assert context is ctx and public_art_only
        fetched.append(url)
        return image, "image/jpeg"

    monkeypatch.setattr("server.media.image_proxy.fetch_remote_image_cached", fetch)
    pid, cover, remote = private(client, ctx)
    newest = shared(ctx, "SHARED-001", 2034, poster="/fixture.jpg")
    shared(ctx, "EMPTY-002", 2033)
    older = [shared(ctx, f"SHARED-{i}", 2031 - i, poster="/fixture.jpg") for i in range(3, 6)]

    def studio(headers=None):
        result = client.get("/api/user/facets/studio", headers=headers or {})
        assert result.status_code == 200 and remote not in result.text
        card, = result.json()["items"]
        assert card["posters"] == [sample["url"] for sample in card["posterItems"]]
        return card

    card = studio()
    assert card["count"] == 6
    assert [p["id"] for p in card["posterItems"]] == [newest, pid, *older[:2]]
    assert card["posters"][1] == cover
    assert card["posters"][0].startswith(f"/api/v1/media/thumb/{newest}?")
    assert cover not in studio(other)["posters"]
    assert client.get(cover, headers=other).status_code == 404 and not fetched
    assert client.get(cover).content == image.read_bytes() and fetched == [remote]

    # A merged item navigates by the shared ID but retains its owner's original art address.
    merged = shared(ctx, full()["number"], 2032)
    assert studio()["posterItems"][1] == {"id": merged, "url": cover}
    assert cover not in studio(other)["posters"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET role='viewer',allowed_library_ids_json=? WHERE id=1",
                   (json.dumps(["sample"]),))
    assert cover not in studio()["posters"]
    assert client.get(cover).status_code == 404 and fetched == [remote]


def test_actor_series_and_favorites_skip_missing_covers_and_retain_private_art(api):
    client, ctx = api
    pid, cover, _ = private(client, ctx)
    shared(ctx, "EMPTY-101", 2028)
    shared(ctx, "EMPTY-102", 2029, series="No art")
    landscape = shared(ctx, "HORIZON-103", 2030, fanart="/wide.jpg")
    with ctx.db.catalog_db() as db:
        aid = db.execute("SELECT id FROM actors WHERE canonical_name=?", (full()["actors"][0],)).fetchone()[0]
    service = ctx.discovery
    service.set_actor_favorite(aid, True)

    def sign(iid):
        assert iid == landscape
        return {"thumb_md": "shared-thumb"}

    actor, = service.list_actors(favorite=True, user_id=1, sign_fn=sign)["items"]
    assert actor["posters"] == [{"id": pid, "url": cover}, {"id": landscape, "url": "shared-thumb"}]
    series = service.get_actor_series(aid, user_id=1, sign_fn=sign)["items"]
    assert {row["name"]: (row["count"], row["poster"]) for row in series} == {
        "Shared": (2, "shared-thumb"), "No art": (1, ""), full()["series"]: (1, cover),
    }
    assert service.series_by_tags("纪实", user_id=1, sign_fn=sign)["items"][0]["poster"] == cover
    assert service.get_actor_series(aid, user_id=1, sign_fn=sign, allowed_library_keys=set())["items"] == []


def test_private_sample_never_forwards_malformed_or_remote_references(api):
    client, ctx = api
    _, cover, remote = private(client, ctx)

    def forbidden(iid):
        raise AssertionError("A personal work has no public thumbnail")

    for address in (cover + "?unexpected=value", remote, ""):
        with ctx.db.user_db() as db:
            db.execute("UPDATE personal_works SET fields_json=json_set(fields_json,'$.cover',?)", (address,))
        card, = ctx.discovery.list_facets("studio", user_id=1, sign_fn=forbidden)["items"]
        assert card["count"] == 1 and card["posters"] == card["posterItems"] == []
