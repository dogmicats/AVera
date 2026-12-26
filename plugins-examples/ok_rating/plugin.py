"""AVera starter action plugin inheriting the legacy `ok_rating` quick-pass habit externally."""

from __future__ import annotations

from typing import Any


def setup(api: Any) -> None:
    stars = max(1, min(5, int(api.config.get("default_stars") or 4)))

    def mark_ok(payload: dict[str, Any]) -> dict[str, Any]:
        ck = str(payload.get("canonical_key") or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        uid = int(payload.get("user_id") or 1)
        now = api.now_iso()
        with api.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO user_ratings(user_id, canonical_key, score, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(user_id, canonical_key) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at",
                (uid, ck, stars, now),
            )
            uconn.execute(
                "INSERT INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                "VALUES('ok_rating', 'ok_films', ?, ?, ?) "
                "ON CONFLICT(ext_name, table_name, record_key) DO UPDATE SET payload_json=excluded.payload_json, migrated_at=excluded.migrated_at",
                (f"{uid}:{ck}", f'{{"canonical_key":"{ck}","stars":{stars}}}', now),
            )
            ok_count = int(
                uconn.execute(
                    "SELECT COUNT(*) FROM legacy_ext_records WHERE ext_name='ok_rating' AND table_name='ok_films'"
                ).fetchone()[0]
            )
        return {"canonical_key": ck, "marked_ok": True, "stars": stars, "ok_count": ok_count}

    api.register_action("mark_ok", mark_ok)
