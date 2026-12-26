"""AVera automation plugin sending real deduplicated HTTP POST Webhooks on Caretaker alerts & events."""

from __future__ import annotations

from typing import Any

import httpx


def setup(api: Any) -> None:
    def _post_webhook(event_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = str(api.config.get("webhook_url") or "").strip()
        if not url:
            return {
                "notified": False,
                "mode": "dry_log_only",
                "event": event_name,
                "canonical_key": payload.get("canonical_key", ""),
                "job_id": payload.get("job_id", ""),
            }

        title = str(payload.get("title") or f"AVera 事件通知：{event_name}")
        body_text = str(
            payload.get("reason_human")
            or payload.get("summary")
            or payload.get("canonical_key")
            or event_name
        )
        req_body = {
            "source": "AVera",
            "event": event_name,
            "title": title,
            "text": f"{title}\n{body_text}",
            "severity": str(payload.get("severity") or "info"),
            "payload": payload,
            "sent_at": api.now_iso(),
        }
        headers = {"Content-Type": "application/json", "User-Agent": "AVera-Caretaker-Notify/1.1"}
        auth_hdr = str(api.config.get("auth_header") or "").strip()
        if auth_hdr:
            headers["Authorization"] = auth_hdr
        timeout = max(1.0, float(api.config.get("timeout_sec") or 8))

        resp = httpx.post(url, json=req_body, headers=headers, timeout=timeout)
        return {
            "notified": 200 <= resp.status_code < 300,
            "mode": "webhook",
            "event": event_name,
            "http_status": resp.status_code,
        }

    api.on_event("on_caretaker_alert", lambda p: _post_webhook("on_caretaker_alert", p))
    api.on_event("on_wanted", lambda p: _post_webhook("on_wanted", p))
    api.on_event("on_scrape_done", lambda p: _post_webhook("on_scrape_done", p))
