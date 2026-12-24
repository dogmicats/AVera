---
name: avera-plugin-builder
description: Build, validate, and install third-party plugins for AVera's six-slot plugin engine (scrapers, subtitle providers, subscription/radar/sniffer sources, custom actions, scheduled automations, custom content types, and themes/widgets). Use when a user wants to add a custom site adapter, subtitle source, download/webhook action, RSS/radar feed, or automation to AVera.
---

# AVera Plugin Builder

Build clean, hot-reloadable AVera plugins that drop straight into the `/plugins/<plugin_id>/` directory without modifying AVera core code.

## Quick Workflow

1. **Choose the right slot** from the 6 supported slots:
   - `scrapers`: Add a new metadata source (`host.register_scraper_source`) or custom site parser.
   - `sources`: Add subscription/RSS feeds (`host.ingest_pool`, `host.fetch_rss_items`), follow radar sources (`host.register_radar_source`), resource sniffers (`host.register_sniffer_source`), or creator trend feeds (`host.register_creator_trend_provider`).
   - `enrichers`: Add subtitle providers (`host.register_subtitle_provider`) or post-scrape enrichment hooks (`host.on_event`).
   - `actions`: Add user-triggered buttons (`host.register_action`) on movie detail pages, actor pages, or subscription pools (e.g., send links to a user-owned webhook/downloader).
   - `automations`: Register scheduled caretaker jobs (`host.register_schedule`), custom categories (`host.register_content_type`), or wash-engine protection rules (`host.register_wash_filter`).
   - `themes_widgets`: Extend appearance themes and dashboard widgets.

2. **Create the plugin folder** named with the exact plugin ID (`^[a-z0-9][a-z0-9_-]{1,48}$`):
   ```text
   <plugin_id>/
   ├── manifest.json
   └── plugin.py
   ```

3. **Write `manifest.json`** following the required schema:
   ```json
   {
     "id": "my_custom_scraper",
     "name": "My Custom Scraper",
     "version": "1.0.0",
     "slot": "scrapers",
     "description": "Short human-readable summary of what this plugin does.",
     "author": "YourName",
     "entry": "plugin.py",
     "default_enabled": true,
     "purposes": ["metadata"],
     "config_schema": {
       "type": "object",
       "properties": {
         "base_url": {
           "type": "string",
           "title": "站点地址",
           "description": "允许用户在界面里随时更换镜像域名",
           "default": "https://example.com"
         }
       }
     },
     "actions": [],
     "hooks": []
   }
   ```
   - `purposes` accepts any subset of: `discover`, `metadata`, `transfer`, `organize`, `media`, `automation`, `appearance`, `other`.
   - `entry` must be a relative path inside the plugin directory (never `..` or absolute paths).

4. **Implement `setup(host)` in `plugin.py`**:
   - Read [references/host_api.md](references/host_api.md) for exact method signatures, return dicts, and built-in ID reservations.
   - Always make outbound HTTP calls through `host.http_client(channel="scraper_proxy", target_url=url, timeout=15.0)` so AVera's proxy routing and timeouts apply automatically.
   - Always read user settings dynamically via `host.get_config("key", default)` so changes take effect without restarting the server.

5. **Validate locally before installing**:
   ```bash
   python scripts/validate_plugin.py path/to/<plugin_id>
   ```

6. **Install & Hot Reload**:
   - Copy `<plugin_id>/` into AVera's mounted `/plugins/` directory.
   - Click **Reload Plugins** in AVera's Plugin Center (or call `POST /api/v1/plugins/reload` as admin) and enable the plugin.

## Hard Guardrails (Never Violate)

- **Never hardcode credentials, cookies, tokens, or personal URLs** in `plugin.py` or `manifest.json` defaults. Put configurable endpoints/keys in `config_schema` so users enter them safely in the UI.
- **Never override built-in source IDs**: AVera rejects plugins attempting to replace built-in scraper adapters, subtitle providers, caretaker job IDs, or sniffers (`javdb`, `javbus`, `sukebei`). Always prefix your IDs (e.g., `my_site_scraper`).
- **Keep plugins fault-isolated and polite**: Wrap network parsing in clean error handling, honor timeouts, and return `None` / `[]` cleanly on misses instead of crashing.
- **Do not touch media files directly**: Never delete, move, or overwrite user video files from a scraper/source plugin.
- **Stick to stable public `host.*` methods** listed in [references/host_api.md](references/host_api.md); do not rely on internal server globals or private tables.

## Minimal Ready-to-Use Templates

### 1. Custom Scraper Source (`slot: "scrapers"`)

```python
from __future__ import annotations
import re
from typing import Any


def setup(host: Any) -> None:
    def fetch(canonical_key: str) -> dict[str, Any] | None:
        base = str(host.get_config("base_url", "https://example.com")).rstrip("/")
        url = f"{base}/item/{canonical_key}"
        with host.http_client(channel="scraper_proxy", target_url=url, timeout=15.0) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return None
            html = resp.text
        title_m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        if not title_m:
            return None
        return {
            "number": canonical_key,
            "title": title_m.group(1).strip(),
            "actors": [],
            "tags": [],
            "cover_url": "",
            "poster_url": "",
            "release_date": "",
            "studio": "",
            "plot": "",
        }

    host.register_scraper_source(
        "my_site",
        fetch,
        label="My Site",
        tier=1,
    )
```

### 2. Custom Subtitle Provider (`slot: "enrichers"`)

```python
from __future__ import annotations
from typing import Any


def setup(host: Any) -> None:
    def search(query: str) -> list[dict[str, Any]]:
        base = str(host.get_config("base_url", "https://subs.example.com")).rstrip("/")
        url = f"{base}/api/search"
        with host.http_client(channel="scraper_proxy", target_url=url, timeout=12.0) as client:
            resp = client.get(url, params={"q": query})
            if resp.status_code != 200:
                return []
            items = resp.json().get("items") or []
        return [
            {
                "name": str(it.get("filename") or query),
                "lang": str(it.get("lang") or "中文"),
                "ext": str(it.get("ext") or "srt"),
                "note": str(it.get("note") or ""),
                "ref_payload": {"url": str(it.get("download_url") or "")},
            }
            for it in items
            if it.get("download_url")
        ]

    def download(ref_payload: dict[str, Any]) -> bytes:
        dl_url = str(ref_payload.get("url") or "")
        with host.http_client(channel="scraper_proxy", target_url=dl_url, timeout=20.0) as client:
            resp = client.get(dl_url)
            resp.raise_for_status()
            return resp.content

    host.register_subtitle_provider("my_sub_source", search, download, name="My Subtitle Source")
```

### 3. Custom User Action (`slot: "actions"`)

Declare the action in `manifest.json`:
```json
"actions": [
  {
    "id": "send_webhook",
    "label": "发送到自定义 Webhook",
    "placement": "detail",
    "requires_admin": true
  }
]
```

And handle it in `plugin.py`:
```python
from __future__ import annotations
from typing import Any


def setup(host: Any) -> None:
    def send_webhook(payload: dict[str, Any]) -> dict[str, Any]:
        endpoint = str(host.get_config("webhook_url", "")).strip()
        if not endpoint.startswith(("http://", "https://")):
            return {"ok": False, "message": "请先在插件配置中填写有效的 HTTP(S) Webhook 地址"}
        with host.http_client(channel="direct", target_url=endpoint, timeout=15.0) as client:
            resp = client.post(endpoint, json=payload)
            resp.raise_for_status()
        return {"ok": True, "message": "已发送"}

    host.register_action("send_webhook", send_webhook)
```

### 4. Scheduled RSS / Source Automation (`slot: "automations"` or `"sources"`)

```python
from __future__ import annotations
from typing import Any


def setup(host: Any) -> None:
    def sync_feed() -> dict[str, Any]:
        feed_url = str(host.get_config("rss_url", "")).strip()
        if not feed_url:
            return {"ok": False, "summary": "未配置 RSS 地址", "affected": 0}
        items = host.fetch_rss_items(feed_url, channel="scraper_proxy")
        res = host.ingest_pool(items, channel="custom:my_rss_feed")
        return {"ok": True, "summary": f"抓取 {len(items)} 条", "affected": int(res.get("added", 0))}

    host.register_schedule(
        "plugin_my_rss_sync",
        sync_feed,
        sla_minutes=720,
        schedule_mode="night_only",
        name="我的 RSS 订阅同步",
        description="定时拉取自定义 RSS 并写入订阅池",
        fix_hint="检查插件设置中的 RSS 地址与网络代理配置。",
    )
```
