"""A specific file can be corrected without merging its old entry or user data."""

import secrets

from test_subscription_inventory import api, _login, _catalog


def test_manual_file_confirmation_rescan_and_undo(api, tmp_path):
    c, ctx = api
    dest = _catalog(ctx, "WAIT-301")
    root = tmp_path / "source"
    root.mkdir()
    movie = root / "REAL-451.mp4"
    movie.write_bytes(b"day one")
    ctx.local_provider.scan_library("from", root)
    url = f"/api/v1/catalog/items/{dest}/files"
    res = c.get(url, params={"q": "REAL-451"})
    assert res.is_success, res.text
    listing = res.json()
    entry, = listing["items"]
    assert entry["file"] == movie.name and str(root) not in res.text
    other = entry["owner_id"]
    assert other != dest
    source_key = entry["number"]
    with ctx.db.user_db() as db:
        db.execute("INSERT INTO user_ratings(user_id,canonical_key,score,updated_at) VALUES(1,?,5,'2026-02-01')",
                   (source_key,))
    request = {"source_id": entry["id"], "target": listing["target"], "version": entry["version"]}
    assert c.post(url, json={**request, "target": "WRONG"}).status_code == 409
    moved = c.post(url, json=request)
    assert moved.is_success, moved.text
    assert c.post(url, json=request).status_code == 409
    for _ in range(2):
        ctx.local_provider.scan_library("from", root)
        assert c.get(f"/api/user/item/{dest}").json()["source_count"] == 1
        original = c.get(f"/api/user/item/{other}").json()
        assert original["source_count"] == 0 and original["my_rating"] == 5
    paired, = c.get(url).json()["assigned"]
    undo = dict(request, version=paired["version"], undo=True)
    assert c.post(url, json=undo).is_success
    assert c.get(f"/api/user/item/{other}").json()["source_count"] == 1
    assert c.get(f"/api/user/item/{dest}").json()["source_count"] == 0
    assert movie.read_bytes() == b"day one" and list(root.iterdir()) == [movie]
    paired, = c.get(url, params={"q": "451"}).json()["items"]
    assert c.post(url, json=dict(request, version=paired["version"])).is_success
    movie.write_bytes(b"new unmatched video")
    ctx.local_provider.scan_library("from", root)
    assert c.get(url).json()["assigned"] == []
    assert c.get(f"/api/user/item/{dest}").json()["source_count"] == 0
    visitor = dict(username="observer", password=secrets.token_urlsafe(18))
    assert c.post("/api/v1/users", json=visitor).is_success
    h = _login(c, visitor)
    assert c.get(url, headers=h).status_code == 403
    assert c.post(url, json=request, headers=h).status_code == 403
