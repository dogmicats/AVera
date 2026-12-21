"""Daily recommendations cross-day rotation, batch refresh, and anti-compilation-hijack tests."""
from __future__ import annotations

import json
from pathlib import Path

from server.db.connection import utc_now_iso
from server.providers.base import upsert_catalog_item
from test_m3_audit_18_fixes import _make_app_client


def test_daily_recommendations_rotate_across_days_and_batches_without_compilation_hijack(tmp_path: Path) -> None:
    client, ctx = _make_app_client(tmp_path)
    now = utc_now_iso()

    with ctx.db.catalog_db() as cconn:
        # 1 watched favorite solo item to build strong taste signal for Actor-0 & Tag-0
        upsert_catalog_item(
            cconn,
            canonical_key="FAV-001",
            number="FAV-001",
            title="Favorite Seed",
            actors=["Actor-0"],
            tags=["Tag-0", "Tag-1"],
            release_date="2025-05-01",
        )
        # 1 multi-actor compilation with 10 favorite actors (previously hijacked slot #1 forever!)
        upsert_catalog_item(
            cconn,
            canonical_key="COMP-999",
            number="COMP-999",
            title="10-Actor Compilation",
            actors=[f"Actor-{i}" for i in range(10)],
            tags=[f"Tag-{i}" for i in range(8)],
            release_date="2025-06-01",
        )
        # 80 unwatched solo films matching user taste
        for i in range(1, 81):
            upsert_catalog_item(
                cconn,
                canonical_key=f"SOLO-{i:03d}",
                number=f"SOLO-{i:03d}",
                title=f"Solo Film {i}",
                actors=[f"Actor-{i % 10}"],
                tags=[f"Tag-{i % 5}", "Tag-0" if i % 2 == 0 else "Tag-2"],
                release_date="2025-04-01",
            )

    with ctx.db.user_db() as uconn:
        uconn.execute("INSERT INTO favorites(user_id, canonical_key, created_at) VALUES(1, 'FAV-001', ?)", (now,))
        uconn.execute(
            "INSERT INTO history(user_id, canonical_key, position, duration, played_at, client_ts, finished, plays) "
            "VALUES(1, 'FAV-001', 1000, 1000, ?, 0, 1, 3)",
            (now,),
        )
        # Also favorite a couple more actors so COMP-999 has 10 matched actors
        for i in range(1, 6):
            ck = f"SOLO-{i:03d}"
            uconn.execute("INSERT OR IGNORE INTO favorites(user_id, canonical_key, created_at) VALUES(1, ?, ?)", (ck, now))

    # 1. Same day + same batch is 100% deterministic
    d1a = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-18", preset="balanced", batch=0)
    d1b = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-18", preset="balanced", batch=0)
    assert len(d1a) == 12
    assert [x["canonical_key"] for x in d1a] == [x["canonical_key"] for x in d1b]

    # 2. Consecutive days MUST rotate front-6 cards (no frozen front row!)
    d2 = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-19", preset="balanced", batch=0)
    d3 = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-20", preset="balanced", batch=0)
    top6_d1 = [x["canonical_key"] for x in d1a[:6]]
    top6_d2 = [x["canonical_key"] for x in d2[:6]]
    top6_d3 = [x["canonical_key"] for x in d3[:6]]
    assert top6_d1 != top6_d2
    assert top6_d2 != top6_d3
    assert len(set(top6_d1) & set(top6_d2)) < 6

    # 3. Same day batch=1 produces a fresh batch
    b1 = ctx.search_curate.build_daily_recommendations(limit=12, date_iso="2026-12-19", preset="balanced", batch=1)
    assert [x["canonical_key"] for x in b1[:6]] != top6_d2

    # 4. Compilation must NOT lock #1 across all 3 consecutive days
    slot1_across_days = {d1a[0]["canonical_key"], d2[0]["canonical_key"], d3[0]["canonical_key"]}
    assert slot1_across_days != {"COMP-999"}
