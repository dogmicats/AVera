"""A saved release window must mean the same thing away from the library page."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.db.connection import DatabaseManager, utc_now_iso
from server.db.schema import CATALOG_MIGRATIONS
from server.providers.base import upsert_catalog_item, upsert_catalog_source


def _seed(db: DatabaseManager) -> list[int]:
    dates = ("2018-12-31", "2019-01-01", "2020", "2021-12-31", "2022-01-01", "", "????", "0000-00-00")
    ids = []
    with db.catalog_db() as c:
        now = utc_now_iso()
        c.execute(
            "INSERT INTO libraries(library_key,name,provider,root_path,created_at,updated_at) "
            "VALUES('reels','Reels','local','/reels',?,?)", (now, now),
        )
        for pos, date in enumerate(dates):
            key = f"ARC-{pos + 100}"
            iid = upsert_catalog_item(
                c, canonical_key=key, title=key, number=key, release_date=date,
                studio="Spring" if pos in (0, 2, 3, 4) else "Winter",
            )
            ids.append(iid)
            upsert_catalog_source(
                c, item_id=iid, provider="local", library_key="reels", file_path=f"/reels/{key}.mp4",
            )
    return ids


def test_group_preview_create_edit_recompute_and_incremental_years(tmp_path: Path):
    cfg = AveraSettings(db_dir=tmp_path / "db", assets_dir=tmp_path / "assets",
                        plugins_dir=tmp_path / "plugins", cookie_secure=False, watchdog_interval_sec=3600)
    app = create_app(cfg)
    with TestClient(app) as client:
        auth = {"username": "admin", "password": secrets.token_urlsafe(24)}
        assert client.post("/api/v1/auth/setup", json=auth).is_success
        login = client.post("/api/v1/auth/login", json=auth)
        client.headers.update({"X-AVera-CSRF": login.json()["csrf_token"]})
        ctx = app.state.ctx
        ids = _seed(ctx.db)

        def items(**params):
            r = client.get("/api/v1/catalog/items", params=params)
            assert r.is_success
            return {x["canonical_key"] for x in r.json()["items"]}

        cases = [
            ({"year_from": "2019", "year_to": "2021"}, {1, 2, 3}),
            ({"year_from": 2021}, {3, 4}),
            ({"year_to": " 2019 "}, {0, 1}),
            ({"year_from": 2020, "year_to": "2020"}, {2}),
            ({"year_from": 2021, "year_to": 2019}, set()),
            ({"year_from": 2019, "year_to": 2021, "studio": "Spring"}, {2, 3}),
        ]
        assert len(items()) == len(ids)
        group = ""
        for spec, matches in cases:
            want = {f"ARC-{100 + i}" for i in matches}
            assert items(**spec) == want
            preview = client.post("/api/v1/groups/preview", json={"filter": spec}).json()
            assert preview["total"] == len(want)
            assert {x["canonical_key"] for x in preview["sample_items"]} == want
            if not group:
                r = client.post("/api/v1/groups", json={"name": "Seasons", "pinned": True, "filter": spec})
                group = r.json()["group"]["group_key"]
            else:
                r = client.put("/api/v1/groups/" + group, json={"filter": spec})
            assert r.json()["group"]["item_count"] == len(want)
            assert items(group_key=group) == want
            assert client.post("/api/v1/groups/recompute").is_success
            assert items(group_key=group) == want
            card = next(g for g in client.get("/api/v1/groups").json()["items"] if g["group_key"] == group)
            assert card["pinned"] and card["item_count"] == len(want)

        with ctx.db.catalog_db() as c:
            c.execute("UPDATE catalog_items SET release_date='2019-02-01' WHERE id=?", (ids[0],))
            c.execute("UPDATE catalog_items SET release_date='' WHERE id=?", (ids[3],))
        for i in (0, 3):
            ctx.smart_groups.recompute_item(ids[i])
        assert items(group_key=group) == {"ARC-100", "ARC-102"}
        assert items(group_key=group, year_to=2019) == {"ARC-100"}


def test_upgrade_trims_only_out_of_window_rule_members(tmp_path: Path):
    db = DatabaseManager(tmp_path / "db", tmp_path / "backups")
    db.init_and_migrate(catalog_migrations=[x for x in CATALOG_MIGRATIONS if x[0] <= 6])
    ids = _seed(db)
    # A legacy group may depend on personal state. Don't re-evaluate it as another account.
    with db.catalog_db() as c:
        for key, filt, vis in [
            ("season", {"year_from": "2019", "year_to": 2021, "state": "fav"}, "private"),
            ("past", {"year_to": "2018"}, "hide_home"),
            ("classic", {"tags": ["Green"]}, "normal"),
        ]:
            gid = c.execute(
                "INSERT INTO smart_groups(group_key,name,filter_json,include_keys_json,exclude_keys_json,"
                "visibility_mode,item_count,created_at,updated_at) VALUES(?,?,?,?,?,?,6,'old','old')",
                (key, key, json.dumps(filt), '["ARC-104"]', '["ARC-103"]', vis),
            ).lastrowid
            for i in (0, 1, 4, 5, 6, 7):
                c.execute("INSERT INTO group_members VALUES(?,?,?)", (gid, ids[i], "pinned" if i == 4 else "rule"))

    for _ in range(2):
        db.init_and_migrate()
        with db.catalog_db() as c:
            rows = c.execute(
                "SELECT g.group_key, g.item_count, g.visibility_mode, g.updated_at, ci.canonical_key, "
                "gm.membership_source FROM smart_groups g JOIN group_members gm ON gm.group_id=g.id "
                "JOIN catalog_items ci ON ci.id=gm.item_id ORDER BY ci.id"
            ).fetchall()
            for key, expected, vis in [
                ("season", [1, 4], "private"),
                ("past", [0, 4], "hide_home"),
                ("classic", [0, 1, 4, 5, 6, 7], "normal"),
            ]:
                actual = [tuple(r)[1:] for r in rows if r["group_key"] == key]
                assert actual == [
                    (len(expected), vis, "old", f"ARC-{100 + i}", "pinned" if i == 4 else "rule")
                    for i in expected
                ]
            assert c.execute("SELECT count(*) FROM catalog_items").fetchone()[0] == len(ids)
            assert c.execute("SELECT count(*) FROM catalog_sources").fetchone()[0] == len(ids)
