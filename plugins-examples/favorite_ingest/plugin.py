"""AVera starter automation plugin inheriting legacy `favorite_ingest` server-side queue."""

from __future__ import annotations

import json
from typing import Any


def setup(api: Any) -> None:
    def _enqueue_record(canonical_key: str, *, note: str = "", source: str = "manual") -> dict[str, Any]:
        ck = str(canonical_key or "").strip()
        if not ck:
            raise ValueError("缺少 canonical_key")
        now = api.now_iso()
        target_lib = str(api.config.get("target_library_key") or "").strip()
        final_note = note.strip() or str(api.config.get("default_note") or "收藏自动入库")
        rec = {
            "canonical_key": ck,
            "target_library_key": target_lib,
            "status": "pending",
            "source": source,
            "note": final_note,
            "updated_at": now,
        }
        with api.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO legacy_ext_records(ext_name, table_name, record_key, payload_json, migrated_at) "
                "VALUES('favorite_ingest', 'ingest_queue', ?, ?, ?) "
                "ON CONFLICT(ext_name, table_name, record_key) DO UPDATE SET payload_json=excluded.payload_json, migrated_at=excluded.migrated_at",
                (ck, json.dumps(rec, ensure_ascii=False), now),
            )
        return {"queued": True, **rec}

    def on_favorite(payload: dict[str, Any]) -> dict[str, Any]:
        if not bool(api.config.get("auto_on_favorite", True)):
            return {"queued": False, "reason": "auto_on_favorite disabled"}
        return _enqueue_record(str(payload.get("canonical_key") or ""), source="on_favorite")

    def enqueue_action(payload: dict[str, Any]) -> dict[str, Any]:
        return _enqueue_record(
            str(payload.get("canonical_key") or ""),
            note=str(payload.get("note") or ""),
            source="manual_action",
        )

    def list_queue(_payload: dict[str, Any]) -> dict[str, Any]:
        with api.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT record_key, payload_json, migrated_at FROM legacy_ext_records "
                "WHERE ext_name='favorite_ingest' AND table_name='ingest_queue' ORDER BY migrated_at DESC LIMIT 100"
            ).fetchall()
        items = [json.loads(r["payload_json"] or "{}") for r in rows]
        return {"items": items, "total": len(items)}

    api.on_event("on_favorite", on_favorite)
    api.register_action("enqueue", enqueue_action)
    api.register_action("list_queue", list_queue)
