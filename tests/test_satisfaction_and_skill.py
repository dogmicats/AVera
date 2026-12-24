"""Tests for personal satisfaction ("社保") check-ins, stats, D03 calibration, and plugin-builder validator."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.db.connection import utc_now_iso


def _seed_catalog(ctx, *, library_key: str = "lib_main") -> tuple[str, str]:
    now = utc_now_iso()
    with ctx.db.catalog_db() as cconn:
        cconn.execute(
            "INSERT INTO catalog_items "
            "(canonical_key, number, title, original_title, release_date, actors_json, tags_json, studio, created_at, updated_at) "
            "VALUES ('ABC-001', 'ABC-001', '深夜神作', '深夜神作', '2026-01-10', ?, ?, 'S1', ?, ?)",
            (json.dumps(["三上悠亜"]), json.dumps(["剧情", "反差"]), now, now),
        )
        i1 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_sources (item_id, provider, library_key, file_path, is_online, created_at, updated_at) "
            "VALUES (?, 'local_dir', ?, '/media/ABC-001.mp4', 1, ?, ?)",
            (i1, library_key, now, now),
        )
        cconn.execute(
            "INSERT INTO catalog_items "
            "(canonical_key, number, title, original_title, release_date, actors_json, tags_json, studio, created_at, updated_at) "
            "VALUES ('XYZ-002', 'XYZ-002', '五星吃灰片', '五星吃灰片', '2026-02-15', ?, ?, 'MOODYZ', ?, ?)",
            (json.dumps(["河北彩伽"]), json.dumps(["纯爱"]), now, now),
        )
        i2 = int(cconn.execute("SELECT last_insert_rowid()").fetchone()[0])
        cconn.execute(
            "INSERT INTO catalog_sources (item_id, provider, library_key, file_path, is_online, created_at, updated_at) "
            "VALUES (?, 'local_dir', ?, '/media/XYZ-002.mp4', 1, ?, ?)",
            (i2, library_key, now, now),
        )
        cconn.commit()
    return "ABC-001", "XYZ-002"


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    csrf = r.json().get("csrf_token") or client.cookies.get("avera_csrf") or ""
    return {"X-AVera-CSRF": csrf} if csrf else {}


def test_satisfaction_lifecycle_stats_and_isolation(tmp_path: Path):
    app = create_app(AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        sandbox_mode=True,
        sandbox_limit=0,
        signing_secret="satisfaction-test-secret-0123456789",
        cookie_secure=False,
        watchdog_interval_sec=3600,
    ))
    ctx = app.state.ctx
    ck1, ck2 = _seed_catalog(ctx)

    with TestClient(app) as client:
        # Bootstrap default admin password
        r_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "admin-pass-1234"})
        assert r_setup.status_code in (200, 409)
        hdrs = _login(client, "admin", "admin-pass-1234")
        r_bob = client.post(
            "/api/v1/users",
            json={"username": "bob", "password": "bob-pass-1234", "role": "viewer", "allowed_library_ids": ["lib_other"]},
            headers=hdrs,
        )
        assert r_bob.status_code in (200, 201), r_bob.text

        # Empty stats initially
        r_empty = client.get("/api/v1/stats/satisfaction")
        assert r_empty.status_code == 200
        assert r_empty.json()["ok"] is False
        assert r_empty.json()["data"]["total_count"] == 0

        # Set ratings to trigger both sides of paradox ("口嫌体正直" + "五星吃灰")
        assert client.put(f"/api/v1/ratings/{ck1}", json={"score": 3}, headers=hdrs).status_code == 200
        assert client.put(f"/api/v1/ratings/{ck2}", json={"score": 5}, headers=hdrs).status_code == 200

        # Cumulative +1, +2
        r1 = client.post(
            f"/api/v1/satisfaction/{ck1}",
            json={"position_sec": 2400, "duration_sec": 7200, "local_hour": 23, "marked_date": "2026-12-20"},
            headers=hdrs,
        )
        assert r1.status_code == 200
        assert r1.json()["count"] == 1
        ev1 = r1.json()["id"]

        r2 = client.post(
            f"/api/v1/satisfaction/{ck1}",
            json={"position_sec": 3000, "duration_sec": 7200, "local_hour": 1, "marked_date": "2026-12-21"},
            headers=hdrs,
        )
        assert r2.status_code == 200
        assert r2.json()["count"] == 2

        # Stats aggregation check
        r_stats = client.get("/api/v1/stats/satisfaction")
        assert r_stats.status_code == 200
        body = r_stats.json()
        assert body["ok"] is True
        d = body["data"]
        assert d["total_count"] == 2
        assert d["unique_films"] == 1
        assert d["active_days"] == 2
        assert d["longest_streak"] == 2
        assert d["avg_minute"] == 45.0
        assert d["top_films"][0]["canonical_key"] == ck1
        assert d["top_films"][0]["count"] == 2
        assert d["top_actors"][0]["name"] == "三上悠亜"
        assert d["paradox"]["honest_body"][0]["canonical_key"] == ck1
        assert d["paradox"]["paper_five_star"][0]["canonical_key"] == ck2

        # D03 short-watch negative penalty neutralization (3-min watch < 15%)
        today_s = dt.date.today().isoformat()
        with ctx.db.user_db() as uconn:
            uconn.execute(
                "INSERT OR REPLACE INTO history (user_id, canonical_key, position, duration, finished, plays, played_at) "
                "VALUES (1, ?, 180, 7200, 0, 1, ?)",
                (ck1, today_s + "T23:00:00Z"),
            )
            uconn.commit()
        profile = ctx.search_curate.build_taste_profile(user_id=1)
        top_actor_map = {a["name"]: a["weight"] for a in profile["visual_axis"]["top_actors"]}
        assert top_actor_map.get("三上悠亜", 0) > 0

        # Undo latest -> count back to 1
        r_undo = client.delete(f"/api/v1/satisfaction/{ck1}/latest", headers=hdrs)
        assert r_undo.status_code == 200
        assert r_undo.json()["count"] == 1

        # Multi-user isolation: bob cannot see admin's marks, cannot access unauthorized item, cannot delete admin event
        with TestClient(app) as bob_client:
            bob_hdrs = _login(bob_client, "bob", "bob-pass-1234")
            assert bob_client.get(f"/api/v1/satisfaction/{ck1}").status_code == 403
            bob_stats = bob_client.get("/api/v1/stats/satisfaction").json()
            assert bob_stats["data"]["total_count"] == 0
            # Bob attempting to delete admin's event_id must NOT remove it
            bob_client.delete(f"/api/v1/satisfaction/events/{ev1}", headers=bob_hdrs)

        # Admin still has count == 1
        assert client.get(f"/api/v1/satisfaction/{ck1}").json()["count"] == 1

        # Clear all for admin
        r_clr = client.delete("/api/v1/satisfaction", headers=hdrs)
        assert r_clr.status_code == 200
        assert r_clr.json()["deleted"] == 1
        assert client.get(f"/api/v1/satisfaction/{ck1}").json()["count"] == 0


def test_plugin_builder_validator_script(tmp_path: Path):
    script = Path("skills/avera-plugin-builder/scripts/validate_plugin.py").resolve()
    spec = importlib.util.spec_from_file_location("validate_plugin", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    good = tmp_path / "demo_scraper"
    good.mkdir()
    (good / "manifest.json").write_text(
        json.dumps({"id": "demo_scraper", "name": "Demo", "slot": "scrapers", "entry": "plugin.py"}),
        encoding="utf-8",
    )
    (good / "plugin.py").write_text("def setup(host):\n    pass\n", encoding="utf-8")
    assert mod.validate_plugin_dir(good) == []

    bad = tmp_path / "bad_plugin"
    bad.mkdir()
    (bad / "manifest.json").write_text(
        json.dumps({"id": "BadID!", "name": "", "slot": "unknown", "entry": "../escape.py"}),
        encoding="utf-8",
    )
    errs = mod.validate_plugin_dir(bad)
    assert len(errs) >= 3

    secret_p = tmp_path / "leaky_plugin"
    secret_p.mkdir()
    (secret_p / "manifest.json").write_text(
        json.dumps({"id": "leaky_plugin", "name": "Leaky", "slot": "actions", "entry": "plugin.py"}),
        encoding="utf-8",
    )
    (secret_p / "plugin.py").write_text(
        "def setup(host):\n    k = '" + "sk-" + "1234567890" + "abcdefghijklmnop" + "'\n",
        encoding="utf-8",
    )
    assert any("Security" in e for e in mod.validate_plugin_dir(secret_p))
