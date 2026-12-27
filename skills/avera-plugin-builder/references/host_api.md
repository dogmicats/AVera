# AVera Public `PluginHostAPI` Reference

When AVera loads an enabled plugin, it imports `entry` (default `plugin.py`) and calls `setup(host)`.
The table below lists the **stable public methods** on `host` verified against `server/plugins/manager.py`.

## Configuration & Network

| Method | Signature | Description |
| :--- | :--- | :--- |
| `host.get_config` | `(key: str \| None = None, default: Any = None) -> Any` | Read live persisted plugin configuration from `user.db` (no reload needed). |
| `host.http_client` | `(channel: str = "scraper_proxy", *, target_url: str = "", timeout: float = 15.0, headers: dict \| None = None) -> httpx.Client` | Create a context-managed `httpx.Client` routed through AVera's proxy policy. Channels: `"direct"`, `"scraper_proxy"`, `"plugin"`. |
| `host.now_iso` | `() -> str` | Current UTC ISO-8601 timestamp string. |
| `host.fetch_rss_items` | `(url: str, *, number_regex: str = "", timeout: float = 15.0, channel: str = "direct") -> list[dict]` | Fetch and normalize an RSS 2.0 / Atom feed into candidate items. |
| `host.query_catalog_status` | `(canonical_keys: list[str]) -> dict[str, dict]` | Check whether `canonical_key` items already exist in the library, including online/version flags. |
| `host.get_resources` | `(canonical_key: str, *, limit: int = 20) -> list[dict]` | Read sniffed magnet/ED2K resource clues for a work (scoped to current user). |

## Metadata, Subtitles, Radar & Sniffing

| Method | Signature | Notes & Constraints |
| :--- | :--- | :--- |
| `host.register_scraper_source` | `(source_id: str, fetch_fn: Callable[[str], dict \| None], *, label: str = "", tier: int = 1, applies_to: Callable[[str], bool] \| None = None)` | `source_id` must match `^[a-z0-9][a-z0-9_-]{1,48}$` and cannot overwrite built-in adapters. `tier` is `0` (fast), `1` (standard), or `2` (fallback). |
| `host.register_subtitle_provider` | `(provider_id: str, search_fn: Callable[[str], list[dict]], download_fn: Callable[[dict], bytes \| str], *, name: str = "", note: str = "", daily_quota: bool = False)` | Cannot overwrite built-in subtitle providers. Each search dict should provide `name`, `lang`, `ext`, and `ref_payload`. |
| `host.register_radar_source` | `(source_id: str, fetch_actor_fn: Callable, *, name: str = "")` | Register an additional actor/follow radar data source. |
| `host.register_sniffer_source` | `(source_id: str, sniff_fn: Callable, *, name: str = "")` | Register a magnet/ED2K resource sniffer. Cannot overwrite `javdb`, `javbus`, or `sukebei`. |
| `host.register_creator_trend_provider` | `(fn: Callable)` | Register a creator/influencer trend feed provider. |
| `host.ingest_creator_trends` | `(items: list[dict], *, source_name: str = "", distill_with_llm: bool = False) -> dict` | Push normalized creator trend entries into AVera's creator hub. |

## Actions, Pool Ingestion, Automations & Organization

| Method | Signature | Notes & Constraints |
| :--- | :--- | :--- |
| `host.register_action` | `(action_id: str, fn: Callable[[dict], dict])` | Bind a handler to an action declared in `manifest.json`'s `actions` list. Supported placements: `detail`, `actor`, `pool`, `pool_batch`, `wanted`. Set `requires_admin: true` for privileged operations. |
| `host.ingest_pool` | `(items: list[dict], *, channel: str = "", blocked_keywords: list[str] \| None = None, user_id: int = 1, subscribed: bool \| None = None, historical: bool = False) -> dict` | Submit candidate works into AVera's subscription pool with automatic deduplication and tombstone checks. |
| `host.register_schedule` | `(job_id: str, fn: Callable, *, sla_minutes: int = 1440, schedule_mode: str = "night_only", name: str = "", description: str = "", fix_hint: str = "", work_source: dict \| None = None) -> dict` | Register a caretaker-managed background job (`schedule_mode`: `"immediate"`, `"night_only"`, or `"manual"`). Cannot conflict with built-in job IDs (`subtitle_backfill`, `metadata_enrich`, `cover_polish`, `actor_dedupe`, `quality_scan`, `ai_warmup`, `creator_trends_refresh`, `file_organizer`). |
| `host.on_event` | `(event_name: str, fn: Callable)` | Check for an actual emitter in this version before promising automation. Registering a name does not establish that the event fires. |
| `host.register_content_type` | `(spec: dict) -> dict` | Register a custom library content category visible in filters and onboarding. |
| `host.register_wash_filter` | `(fn: Callable)` | Protect specific multi-version groups from automated wash/replacement suggestions. |

## Scraper Return Dict Fields

`fetch_fn(canonical_key)` may return `None` (miss) or a dict with any subset of:

```python
{
    "number": "ABC-123",
    "title": "Translated or primary title",
    "original_title": "Original title",
    "plot": "Synopsis",
    "release_date": "2026-01-15",
    "runtime_sec": 7200,
    "studio": "Studio Name",
    "series": "Series Name",
    "director": "Director Name",
    "actors": ["Actor A", "Actor B"],
    "tags": ["Tag 1", "Tag 2"],
    "cover_url": "https://...",
    "poster_url": "https://...",
    "stills": ["https://...", "https://..."],
}
```
