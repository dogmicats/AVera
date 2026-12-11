"""SSE Real-Time Remote Canvas Hub, 7-Day `ai_stage` Snapshots & Live `client_context` (DESIGN_CARETAKER_ECOSYSTEM.md §6.2).

Zero extra processes, zero built-in LLM token burn:
  - Clients maintain a lightweight `GET /api/v1/events/stream` SSE connection scoped by `user_id`.
  - External AI assistants call MCP `present_to_client(view_type, payload)` to drive all 9 rich canvas views
    in real time (<0.2s) AND persist a 7-day reusable `ai_stage` snapshot + `avera://ai-stage/<id>` deep link.
  - `[交给我的 AI 助手 ↗]` buttons sync the active browsing focus via `PUT /api/v1/client-context`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import secrets
import threading
from typing import Any

from server.db.connection import DatabaseManager, utc_now_iso

VALID_CANVAS_VIEW_TYPES: tuple[str, ...] = (
    "curated_stage",
    "filtered_view",
    "actor_spotlight",
    "clip_playlist",
    "navigate_subpage",
    "triage_deck",
    "action_proposal",
    "item_play",
    "insight_board",
)


class ClientEventHub:
    """In-process per-user SSE pub/sub hub + memory `client_context` + 7-day `ai_stage_snapshots` store."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self._lock = threading.Lock()
        # user_id -> list[(loop, asyncio.Queue, device_id)]
        self._subscribers: dict[int, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]], str]]] = {}
        # user_id -> live client focus dict
        self._client_context: dict[int, dict[str, Any]] = {}

    def is_live_canvas_enabled(self, user_id: int = 1) -> bool:
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (f"ai_live_canvas_u{int(user_id)}",),
            ).fetchone()
        if not row:
            return True
        try:
            v = json.loads(row["value_json"])
            return bool(v.get("enabled", True)) if isinstance(v, dict) else bool(v)
        except Exception:
            return True

    def set_live_canvas_enabled(self, enabled: bool, *, user_id: int = 1) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (f"ai_live_canvas_u{int(user_id)}", json.dumps({"enabled": bool(enabled)}), now),
            )
        return {"ok": True, "enabled": bool(enabled), "user_id": int(user_id)}

    def subscribe(self, user_id: int, *, device_id: str = "") -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        with self._lock:
            self._subscribers.setdefault(int(user_id), []).append((loop, q, device_id or ""))
        return loop, q

    def unsubscribe(self, user_id: int, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            lst = self._subscribers.get(int(user_id)) or []
            self._subscribers[int(user_id)] = [item for item in lst if item[1] is not q]

    def publish(self, user_id: int, event_name: str, data: dict[str, Any]) -> int:
        """Broadcast an SSE event to all connected clients of `user_id` (thread-safe)."""
        delivered = 0
        payload = {"event": event_name, "data": data, "ts": utc_now_iso()}
        with self._lock:
            targets = list(self._subscribers.get(int(user_id)) or [])
        for loop, q, _dev in targets:
            try:
                if loop.is_closed():
                    continue
                loop.call_soon_threadsafe(self._try_put, q, payload)
                delivered += 1
            except Exception:
                continue
        return delivered

    @staticmethod
    def _try_put(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
        try:
            if q.full():
                q.get_nowait()
            q.put_nowait(payload)
        except Exception:
            pass

    def update_client_context(self, user_id: int, ctx_data: dict[str, Any]) -> dict[str, Any]:
        """Update active client browsing focus (page / item / actor / group / playback_ms)."""
        clean = {
            "page": str(ctx_data.get("page") or ""),
            "item_id": ctx_data.get("item_id"),
            "canonical_key": str(ctx_data.get("canonical_key") or "").strip(),
            "title": str(ctx_data.get("title") or "").strip(),
            "actor_id": ctx_data.get("actor_id"),
            "actor_name": str(ctx_data.get("actor_name") or "").strip(),
            "group_id": ctx_data.get("group_id"),
            "playback_ms": int(ctx_data.get("playback_ms") or 0),
            "device": str(ctx_data.get("device") or "web"),
            "updated_at": utc_now_iso(),
        }
        with self._lock:
            self._client_context[int(user_id)] = clean
        return {"ok": True, "context": clean}

    def get_client_context(self, user_id: int = 1) -> dict[str, Any]:
        with self._lock:
            cur = dict(self._client_context.get(int(user_id)) or {})
            connected = len(self._subscribers.get(int(user_id)) or [])
        return {
            "ok": True,
            "connected_clients": connected,
            "live_canvas_enabled": self.is_live_canvas_enabled(user_id),
            "context": cur,
        }

    def present_to_client(
        self,
        *,
        user_id: int = 1,
        view_type: str,
        payload: dict[str, Any],
        title: str = "",
        ttl_days: int = 7,
    ) -> dict[str, Any]:
        """Persist a 7-day `ai_stage` snapshot AND broadcast it over SSE to active clients."""
        vt = (view_type or "").strip().lower()
        if vt not in VALID_CANVAS_VIEW_TYPES:
            raise ValueError(
                f"不支持的视图类型：{vt}（仅支持 {', '.join(VALID_CANVAS_VIEW_TYPES)}）"
            )
        if not isinstance(payload, dict):
            raise ValueError("payload 必须为 JSON 对象")

        stage_id = f"stg_{secrets.token_hex(6)}"
        now_dt = dt.datetime.now(dt.timezone.utc)
        now = now_dt.isoformat().replace("+00:00", "Z")
        exp = (now_dt + dt.timedelta(days=max(1, min(30, int(ttl_days))))).isoformat().replace("+00:00", "Z")
        deep_link = f"avera://ai-stage/{stage_id}"
        eff_title = (title or str(payload.get("title") or "") or f"AI 视图 · {vt}").strip()

        with self.db.user_db() as uconn:
            # Auto-cleanup expired snapshots (rule #5: automated disk/DB cleanup!)
            uconn.execute("DELETE FROM ai_stage_snapshots WHERE expires_at < ?", (now,))
            uconn.execute(
                "INSERT INTO ai_stage_snapshots(stage_id, user_id, view_type, title, payload_json, deep_link, created_at, expires_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    stage_id,
                    int(user_id),
                    vt,
                    eff_title,
                    json.dumps(payload, ensure_ascii=False),
                    deep_link,
                    now,
                    exp,
                ),
            )

        event_body = {
            "stage_id": stage_id,
            "view_type": vt,
            "title": eff_title,
            "payload": payload,
            "deep_link": deep_link,
            "created_at": now,
            "expires_at": exp,
        }
        delivered = 0
        canvas_enabled = self.is_live_canvas_enabled(user_id)
        if canvas_enabled:
            delivered = self.publish(int(user_id), "ai_present", event_body)
        return {
            "ok": True,
            "stage_id": stage_id,
            "view_type": vt,
            "title": eff_title,
            "deep_link": deep_link,
            "web_url": f"/?ai_stage={stage_id}",
            "delivered_clients": delivered,
            "live_canvas_enabled": canvas_enabled,
            "expires_at": exp,
        }

    def get_stage_snapshot(self, stage_id: str, *, user_id: int | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            row = uconn.execute(
                "SELECT * FROM ai_stage_snapshots WHERE stage_id = ?",
                ((stage_id or "").strip(),),
            ).fetchone()
        if not row:
            raise FileNotFoundError(f"AI 舞台快照不存在：{stage_id}")
        if user_id is not None and int(row["user_id"]) != int(user_id):
            raise PermissionError("无权访问其他用户的 AI 舞台快照")
        if str(row["expires_at"]) < now:
            raise FileNotFoundError("该 AI 舞台快照已超过 7 天有效期")
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
        return {"ok": True, "stage": d}

    def list_recent_stages(self, *, user_id: int = 1, limit: int = 20) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            rows = uconn.execute(
                "SELECT stage_id, view_type, title, deep_link, created_at, expires_at "
                "FROM ai_stage_snapshots WHERE user_id = ? AND expires_at >= ? "
                "ORDER BY created_at DESC LIMIT ?",
                (int(user_id), now, max(1, min(50, int(limit)))),
            ).fetchall()
        return {"ok": True, "items": [dict(r) for r in rows], "total": len(rows)}
