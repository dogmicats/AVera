"""The Harmony refresh action can reach every eligible still, with stable keys."""
import secrets

from server.ai import vision
from server.providers.base import upsert_catalog_item, upsert_catalog_source
from test_subscription_inventory import api, _login


def _seed(api, monkeypatch):
    client, ctx = api
    monkeypatch.setattr(ctx.vision, "text_embeddings", lambda *_: ("", []))
    monkeypatch.setattr(ctx.vision, "image_url_fn", lambda raw: "/signed/image/" + raw.rsplit("/", 1)[-1])
    credentials = {"username": "reader", "password": secrets.token_urlsafe(20)}
    added = client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["visible"]})
    assert added.is_success
    headers = _login(client, credentials)
    refs = {}
    with ctx.db.catalog_db() as db:
        for n in range(75):
            key = f"SAMPLE-{n+100}"
            raw = f"/assets/{n}.jpg"
            item = upsert_catalog_item(db, canonical_key=key, number=key,
                                       title="Unrelated" if n == 73 else "Bluebird", extrafanart=[raw])
            upsert_catalog_source(db, item_id=item, provider="local", file_path=f"/sample/{n}.mkv",
                                  library_key="private" if n == 74 else "visible")
            if n < 73:
                refs[item] = raw
    url = "/api/user/visual-channels"
    ch = client.post(url, headers=headers, json={"name": "Sky", "prompt_text": "Bluebird"}).json()
    return f"{url}/{ch['id']}/stills", headers, refs


def test_refresh_shuffles_authorized_matches_before_limiting(api, monkeypatch):
    c, _ = api
    url, headers, refs = _seed(api, monkeypatch)
    drawn = []

    def reverse(rows):
        drawn.append(len(rows))
        rows.reverse()

    monkeypatch.setattr(vision, "_shuffle_stills", reverse)

    def fetch(**options):
        response = c.get(url, headers=headers, params={"limit": 60, **options})
        assert response.is_success and "no-store" in response.headers["cache-control"]
        result = response.json()
        assert result["total"] == 73 and len(result["items"]) == 60
        for row in result["items"]:
            mid = row["metadata_id"]
            assert mid in refs and row["url"].startswith("/signed/image/")
            assert row["still_key"] == vision._still_key(mid, refs[mid])
        return [row["metadata_id"] for row in result["items"]]

    initial = fetch()
    assert fetch(shuffle=0) == initial
    refreshed = fetch(shuffle=1)
    assert drawn == [73]
    assert len(set(refreshed)) == 60 and set(initial + refreshed) == set(refs)
    assert fetch() == initial
    empty = c.get(url, headers=headers, params={"shuffle": 1, "group_key": "missing"}).json()
    assert empty["total"] == 0 and empty["items"] == []
    print("73 matches, original 60 + controlled refresh covers all 73, unrelated and private excluded")
