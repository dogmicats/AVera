"""An unreadable source field does not remove a work or break its neighbours."""
import secrets

from test_subscription_inventory import api, _catalog, _source, _login


def test_damaged_source_in_and_out_of_page(api, caplog):
    c, ctx = api
    for n in range(101, 111):
        key = f"SYN-{n}"
        _source(ctx, _catalog(ctx, key), key, library="west" if n == 101 else "east", tags=["4K"])
    creds = dict(username="limited", password=secrets.token_urlsafe(18))
    ctx.auth.create_user(**creds, allowed_library_ids=["east"])
    east = _login(c, creds)
    paths = ("/api/v1/catalog/items", "/api/user/browse")

    def pages():
        result = []
        for path in paths:
            for offset in (0, 8):
                data = c.get(path, params=dict(limit=2, offset=offset)).json()
                result.append((data["total"], [row["id"] for row in data["items"]]))
            east_page = c.get(path, headers=east).json()
            assert east_page["total"] == 9 and 1 not in [row["id"] for row in east_page["items"]]
        return result

    expected = pages()
    assert expected[:2] == [(10, [10, 9]), (10, [2, 1])]
    for duration, tags in [(90, '["4K"]'), ("unknown", "null"), (120, '["'), (90, '["4K"]')]:
        with ctx.db.catalog_db() as db:
            db.execute("UPDATE catalog_sources SET duration_sec=?, version_tags_json=? WHERE item_id=1",
                       (duration, tags))
        assert pages() == expected
        source = c.get("/api/v1/catalog/items/SYN-101").json()["sources"][0]
        assert source["duration_sec"] == (duration if isinstance(duration, int) else 0)
        assert source["version_tags"] == (["4K"] if tags == '["4K"]' else [])
        assert c.get("/api/user/item/1").is_success
        numbers = ["SYN-101", "SYN-102"]
        batch = c.post("/api/v1/catalog/check-batch", json={"numbers": numbers}).json()["results"]
        assert [batch[key]["item_id"] for key in numbers] == [1, 2]
    assert "id=1 invalid duration_sec" in caplog.text and "invalid version_tags_json" in caplog.text
    assert "/sample/" not in caplog.text
