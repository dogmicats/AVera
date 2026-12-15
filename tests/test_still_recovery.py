"""Still cards must remain bound to the selected library and the right detail page."""

import secrets

from server.db.connection import utc_now_iso
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import _login, api


def test_stills_keep_identity_across_clients_and_library_switches(api):
    client, ctx = api
    libraries = {}
    items = {}
    now = utc_now_iso()
    with ctx.db.catalog_db() as conn:
        for key in ("archive + A", "studio"):
            libraries[key] = conn.execute(
                "INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
                "VALUES(?,?,'local',?,?,?)", (key, key, f"/{key}", now, now),
            ).lastrowid
        for i, key in enumerate(("first", "second", "shared")):
            items[key] = upsert_catalog_item(
                conn, canonical_key=key, title=key, number="SAME-01",
                extrafanart=[f"https://fixture.invalid/{key}.jpg"],
            )
            for j, library in enumerate(libraries):
                if i == j or i == 2:
                    upsert_catalog_source(
                        conn, item_id=items[key], provider="local", library_key=library,
                        file_path=f"/{library}/{key}.mp4",
                    )

    def query(*, viewer=None, legacy=False, **params):
        url = "/api/user/stills" if legacy else "/api/v1/stills"
        response = client.get(url, params=params, headers=viewer)
        assert response.is_success
        data = response.json()
        cards = data["items"]
        assert data["candidates"] == len(cards)
        for card in cards:
            assert card["number"] == "SAME-01"
            assert items[card["canonical_key"]] == card["id"]
            assert card["url"] and card["ratio"] == 0
        return {card["canonical_key"] for card in cards}

    assert query(scope="all", limit=30) == set(items)
    assert query(scope="library", name="archive + A", limit=30) == {"first", "shared"}
    assert query(legacy=True, scope="library", id=libraries["studio"]) == {"second", "shared"}
    assert not query(scope="library", name="missing")
    assert not query(legacy=True, scope="library", id=9999)
    credentials = {"username": "viewer", "password": secrets.token_urlsafe(18)}
    assert client.post("/api/v1/users", json={
        **credentials, "allowed_library_ids": [str(libraries["archive + A"])],
    }).is_success
    user = _login(client, credentials)
    assert query(viewer=user, scope="all") == {"first", "shared"}
    assert query(legacy=True, viewer=user) == {"first", "shared"}
    assert not query(viewer=user, scope="library", name="studio")
    assert not query(legacy=True, viewer=user, scope="library", id=libraries["studio"])
