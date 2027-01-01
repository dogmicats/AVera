"""The vision prompt must never wait for reader-specific catalogue coverage."""

from contextlib import closing, contextmanager

from fastapi.testclient import TestClient

from server.ai import still_index
from test_gallery_explorer import sample
from test_source_clues import viewer
from test_subscription_inventory import api


ENGINE = "/api/user/vision/engine"


def _local():
    return {
        "hardware": {"best_tier_label": "CPU", "tiers": ["cpu"], "reason": "internal"},
        "free_mb": 123.75, "download": {"downloading": False}, "ready": False, "files_ready": False,
    }


def test_hint_requires_login_and_skips_index_and_catalogue_for_all_readers(api, monkeypatch):
    client, ctx = api
    with closing(TestClient(client.app)) as anonymous:
        assert anonymous.get(ENGINE + "?onboarding_only=1").status_code == 401
    sample(ctx, "PUBLIC", ["office"], group="open")
    sample(ctx, "PRIVATE", ["office"], group="hidden")
    other = viewer(client)
    with ctx.db.user_db() as db:
        db.execute("""UPDATE users SET allowed_library_ids_json='["open"]' WHERE username='viewer'""")
    vision = ctx.vision
    monkeypatch.setattr(vision.local_encoder, "status", lambda enabled: _local())
    monkeypatch.setattr(vision, "_default_ml_base_url", "")
    monkeypatch.setattr(vision, "_vision_bf_state", {"running": True, "current_number": "PRIVATE"}, raising=False)
    full = client.get(ENGINE).json()
    scoped = client.get(ENGINE + "/status?onboarding_only=0", headers=other).json()
    assert full["indexed_movies"] == 2 and full["backfilling"]
    assert scoped["indexed_movies"] == 1 and not scoped["backfilling"]
    assert scoped["backfill"]["current_number"] == ""
    assert full["need_onboarding"] and scoped["need_onboarding"]

    def heavy(*args, **kwargs):
        raise AssertionError("The onboarding request entered progress reporting")

    monkeypatch.setattr(vision, "vision_reader_status", heavy)
    monkeypatch.setattr(vision, "vision_status", heavy)
    monkeypatch.setattr(still_index, "coverage", heavy)
    monkeypatch.setattr("server.ai.vision.idle_stats", heavy)
    queried = set()
    real = ctx.db._track_writes

    def trace(sql):
        for table in ("libraries", "catalog_items", "catalog_sources", "still_attrs", "still_embeddings"):
            if table in sql.lower():
                queried.add(table)

    @contextmanager
    def tracked(conn, **kwargs):
        conn.set_trace_callback(trace)
        with real(conn, **kwargs) as db:
            yield db

    monkeypatch.setattr(ctx.db, "_track_writes", tracked)
    for path, headers, detail in ((ENGINE, {}, full), (ENGINE + "/status", other, scoped)):
        response = client.get(path + "?onboarding_only=1", headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            "need_onboarding": detail["need_onboarding"], "free_mb": detail["free_mb"],
            "hardware": {"best_tier_label": detail["hardware"]["best_tier_label"]},
        }
    assert queried == {"libraries"}  # Numeric/literal grants are still resolved.


def test_onboarding_tracks_every_prompt_condition_without_a_stale_decision(api, monkeypatch):
    client, ctx = api
    vision = ctx.vision
    local = _local()
    settings = {"enabled": True, "onboard_dismissed": False}
    ml = {"enabled": False}

    def config(*, include_secret):
        assert not include_secret
        return ml

    def hardware(enabled):
        assert enabled == settings["enabled"]
        return local

    monkeypatch.setattr(vision, "get_ml_config", config)
    monkeypatch.setattr(vision, "get_vision_engine_settings", lambda: settings)
    monkeypatch.setattr(vision.local_encoder, "status", hardware)
    for source, key, value in (
        (settings, "enabled", False), (settings, "onboard_dismissed", True),
        (ml, "enabled", True), (local, "files_ready", True),
        (local["hardware"], "tiers", []), (local["download"], "downloading", True),
    ):
        with monkeypatch.context() as patch:
            patch.setitem(source, key, value)
            assert client.get(ENGINE + "?onboarding_only=1").json()["need_onboarding"] is False
            assert client.get(ENGINE).json()["need_onboarding"] is False
    assert client.get(ENGINE + "?onboarding_only=1").json()["need_onboarding"] is True
