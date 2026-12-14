"""The motion switch is usable even with no photo. Retrying advances to other works."""
from io import BytesIO
import secrets

from PIL import Image

from server.media import live_portrait as live
from server.providers.base import upsert_catalog_source
from test_scene_art import seed
from test_subscription_inventory import _catalog, _login, _source, api


def clip(ctx, aid):
    path = live._destination(ctx.settings.assets_dir, aid)
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = [Image.effect_noise((300, 400), 28).convert("RGB") for _ in range(4)]
    frames[0].save(path, "WEBP", save_all=True, append_images=frames[1:], duration=120)
    assert path.stat().st_size > 4096
    return path


def test_paused_portrait_is_not_a_reference_or_photo(api, tmp_path):
    client, ctx = api
    _, aid = seed(ctx, tmp_path)
    path = clip(ctx, aid)
    files = list(path.parent.iterdir())
    detail = f"/api/user/actors/{aid}"
    for endpoint in (detail, f"/api/v1/actors/{aid}"):
        row = client.get(endpoint).json()
        assert not row["avatars"] and not row["photos"]
        assert row["avatar"] and row["avatar"] != row["live_portrait"]
        assert "still=" in row["avatar"] and "sig=" in row["avatar"]
        static = client.get(row["avatar"])
        motion = client.get(row["live_portrait"])
        assert static.status_code == motion.status_code == 200
        with Image.open(BytesIO(static.content)) as image:
            assert image.size == (300, 400) and image.n_frames == 1
        assert motion.content == path.read_bytes()
        assert list(path.parent.iterdir()) == files
    with ctx.db.catalog_db() as conn:
        assert not conn.execute("SELECT avatar_path FROM actors WHERE id=?", (aid,)).fetchone()[0]
        original = ctx.settings.assets_dir / "stills" / "poster.png"
        conn.execute("UPDATE actors SET avatar_path=? WHERE id=?", (str(original), aid))
    row = client.get(detail).json()
    assert client.get(row["avatar"]).content == original.read_bytes()
    assert client.get(row["live_portrait"]).content == path.read_bytes()


def test_generated_avatar_counts_before_filter_and_eviction(api, tmp_path):
    client, ctx = api
    _, aid = seed(ctx, tmp_path)

    def visible(has_image: bool) -> bool:
        data = client.get("/api/user/actors", params={"has_image": has_image}).json()
        rows = {c["id"]: c for c in data["items"]}
        if aid in rows:
            assert bool(rows[aid]["avatar"]) == has_image
        return aid in rows

    assert not visible(True) and visible(False)
    path = clip(ctx, aid)
    assert visible(True) and not visible(False)
    assert client.get("/api/v1/actors?has_image=true&limit=1").json()["total"] >= 1
    path.unlink()
    assert not visible(True) and visible(False)


def test_local_portrait_requires_access_to_its_possible_sources(api, tmp_path):
    client, ctx = api
    iid, aid = seed(ctx, tmp_path)
    _source(ctx, iid, "one", library="local")
    path = clip(ctx, aid)
    credentials = {"username": "limited", "password": secrets.token_urlsafe(20)}
    assert client.post("/api/v1/users", json={**credentials, "allowed_library_ids": ["local"]}).is_success
    limited = _login(client, credentials)
    uri = f"/api/user/actors/{aid}"
    assert client.get(uri, headers=limited).json()["live_portrait"]
    _source(ctx, iid, "two", library="other")
    for root in ["/api/user/actors", "/api/v1/actors"]:
        detail = client.get(f"{root}/{aid}", headers=limited).json()
        assert not detail["can_generate_live_portrait"] and not detail["live_portrait"] and not detail["avatar"]
        cards = client.get(root, headers=limited).json()["items"]
        assert not next(c for c in cards if c["id"] == aid)["live_portrait"]
        assert client.get(f"{root}/{aid}").json()["live_portrait"]
        assert aid not in {c["id"] for c in client.get(root + "?has_image=true", headers=limited).json()["items"]}
        assert aid in {c["id"] for c in client.get(root + "?has_image=true").json()["items"]}
    for method in ("get", "post", "delete"):
        assert getattr(client, method)(uri + "/live-portrait", headers=limited).status_code == 403
    assert path.exists()


def test_next_six_films_do_not_repeat_the_first_six_or_their_extra_versions(api, tmp_path):
    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    ids = []
    for n in range(13):
        iid = _catalog(ctx, f"SHOW-{100+n}")
        ids.append(iid)
        with ctx.db.catalog_db() as conn:
            conn.execute("INSERT INTO item_actors(item_id,actor_id) VALUES(?,?)", (iid, aid))
            for k in range(2):
                media = tmp_path / f"{n}-{k}.mp4"
                media.write_bytes(b"sample")
                upsert_catalog_source(conn, item_id=iid, library_key="local", provider="local", file_path=str(media))
    for batch, expected in enumerate((ids[:6], ids[6:12], ids[12:] + ids[:5])):
        picked = live.local_actor_films(ctx.db, aid, limit=6, batch=batch)
        assert [iid for iid, _, _ in picked] == expected


def test_retry_survives_restart_without_marking_a_failed_rotation_successful(api, tmp_path, monkeypatch):
    from server.domains import discovery

    _, ctx = api
    _, aid = seed(ctx, tmp_path)
    attempts = []
    monkeypatch.setattr(discovery, "local_actor_films", lambda *a: True)
    monkeypatch.setattr(ctx.discovery, "_get_actor_ref_features", lambda *a: [])

    def generate(*args, seed_offset, **kwargs):
        attempts.append(seed_offset)
        return {"ok": False, "reason": "no_match"}

    monkeypatch.setattr(discovery, "generate_actor_live_portrait", generate)
    for regenerate in [False, False, True]:
        ctx.discovery._live_seeds.clear()
        assert not ctx.discovery.generate_live_portrait(aid, regenerate)["ok"]
        assert ctx.discovery._load_live_rotation_state()[str(aid)]["rotated_at"] == 0
    assert attempts == [0, 1, 2]
