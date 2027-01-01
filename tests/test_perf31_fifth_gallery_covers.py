"""Only selected gallery covers may overlap the next card calculation."""
from threading import Event

from server.ai.gallery import explorer, library
from test_gallery_explorer import ROOT, _review_batch, cards, get
from test_subscription_inventory import api


def _two_cards(ctx, monkeypatch):
    paths = _review_batch(ctx, monkeypatch, 6)
    with ctx.db.user_db() as db:
        db.executemany("UPDATE still_attrs SET attrs_json=json_set(attrs_json,'$.gallery_v1.labels[0]',"
                       "'hotel') WHERE still_ref=?", ((str(path),) for path in paths[3:]))
    return paths


def test_selected_cover_checks_overlap_next_card_and_keep_order(api, monkeypatch):
    client, ctx = api
    _two_cards(ctx, monkeypatch)
    ranking = explorer.Gallery.ranking
    digest = library._sha
    started, second = Event(), Event()
    count, observed = [], []

    def rank(*args, **kwargs):
        count.append(1)
        if len(count) == 2:
            assert started.wait(4)
            second.set()
        return ranking(*args, **kwargs)

    def read(path, stamp):
        started.set()
        assert second.wait(4)
        observed.append(path.stem)
        return digest(path, stamp)

    with monkeypatch.context() as patch:
        patch.setattr(explorer.Gallery, "ranking", rank)
        patch.setattr(library, "_sha", read)
        result = get(client, view="scene")
    assert second.is_set() and len(observed) == 6
    assert sorted(observed) == sorted(p["number"] for card in cards(result) for p in card["photos"])
    assert result == get(client, view="scene")


def test_changed_during_queued_cover_check_is_never_returned(api, monkeypatch):
    client, ctx = api
    paths = _two_cards(ctx, monkeypatch)
    changed = paths[0]
    digest = library._sha

    def replace(path, stamp):
        result = digest(path, stamp)
        if path == changed:
            path.write_bytes(b"not an image")
        return result

    monkeypatch.setattr(library, "_sha", replace)
    response = client.post(ROOT + "/browse", json={"view": "scene"})
    assert response.status_code in (200, 409) and changed.stem not in response.text
