"""Section choices may be reused only for an identical authorized snapshot."""
from server.ai.gallery import explorer, library
from test_gallery_explorer import _review_batch, action, cards, get
from test_perf31_fifth_gallery_covers import _two_cards
from test_source_clues import viewer
from test_subscription_inventory import api


def test_tab_revisit_skips_ranking_but_checks_every_cover_again(api, monkeypatch):
    client, ctx = api
    _two_cards(ctx, monkeypatch)
    first = get(client)
    scene = get(client, view="scene")
    assert cards(first) and cards(scene)
    checked = []
    digest = library._sha

    def read(path, stamp):
        checked.append(path.stem)
        return digest(path, stamp)

    def unexpected(*args, **kwargs):
        raise AssertionError("unchanged view performed candidate selection")

    monkeypatch.setattr(library, "_sha", read)
    monkeypatch.setattr(explorer.Gallery, "_sections", unexpected)
    for view, expected in (("featured", first), ("scene", scene)):
        checked.clear()
        assert get(client, view=view) == expected
        assert sorted(checked) == sorted(p["number"] for c in cards(expected) for p in c["photos"])


def test_plan_excludes_changed_personal_state_incognito_and_other_owner(api, monkeypatch):
    client, ctx = api
    _two_cards(ctx, monkeypatch)
    other = viewer(client)
    computed = []
    select = explorer.Gallery._sections

    def observe(self, view, *, seed):
        computed.append((self.user.user_id, view, seed))
        return select(self, view, seed=seed)

    monkeypatch.setattr(explorer.Gallery, "_sections", observe)
    first = get(client, view="scene")
    assert get(client, view="scene") == first and len(computed) == 1
    for _ in range(2):
        get(client, view="scene", incognito=True)
    assert len(computed) == 3
    get(client, view="scene", seed=1)
    assert len(computed) == 4
    action(client, "personalized", value=False)
    assert not get(client, view="scene")["preferences"]["personalized"] and len(computed) == 5
    visible = get(client, view="scene", who=other)
    assert cards(visible) and len(computed) == 6 and computed[-1][0] != computed[0][0]
    url = cards(visible)[0]["photos"][0]["url"]
    with ctx.db.user_db() as db:
        db.execute("UPDATE users SET allowed_library_ids_json='[]' WHERE username='viewer'")
    assert not cards(get(client, view="scene", who=other))
    assert client.get(url, headers=other).status_code == 404


def test_revisit_updates_freshness_and_rechecks_image_mutations(api, monkeypatch):
    client, ctx = api
    paths = _review_batch(ctx, monkeypatch, 3)
    first = get(client, view="scene")
    assert cards(first)[0]["fresh"]
    today = library.time.time()
    monkeypatch.setattr(library.time, "time", lambda: today + 8 * 86400)
    assert not cards(get(client, view="scene"))[0]["fresh"]
    paths[0].write_bytes(b"not an image")
    result = get(client, view="scene")
    assert all(p["number"] != paths[0].stem for c in cards(result) for p in c["photos"])
